"""The actions behind the buttons: name, merge, hide, confirm, move or delete faces, Undo."""

import base64
import json

from ..backups import backup_if_old
from ..common import SIDE_TURN
from .. import metadata
from ..db import (
    _face_key, bump_faces_version, bump_photos_version, face_data, face_data_dropped, FACES_COLS, FACES_COLS_ALL, open_db, person_by_name,
)
from ..family import REL_GEN
from ..kinds import put_kinds
from ..grouping import merge_strays, recluster


def register(app, S):
    """Add these pages to the app. S: what the pages share (shared.build)."""
    from flask import jsonify, request
    import threading
    _in, body, chosen_covers, db, db_path, done = S._in, S.body, S.chosen_covers, S.db, S.db_path, S.done
    JOB, job_lock, nfaces, pname, snapshot = S.JOB, S.job_lock, S.nfaces, S.pname, S.snapshot

    @app.post("/api/undo")
    def undo():
        d = db()
        r = d.execute("SELECT id, label, data FROM undo ORDER BY id DESC LIMIT 1").fetchone()
        if not r:
            return jsonify(error="Nothing to undo.")
        want = body().get("step")  # what the page's Undo button says: never something else, done in another tab meanwhile
        if want and want != f"{r['id']}|{r['label']}":
            return jsonify(error="Something else was changed since, so nothing was undone. Undo now shows the newest change.", stale=True, step=f"{r['id']}|{r['label']}")
        s = json.loads(r["data"])
        touched = set(s["touched"])
        created = [p for p in s["created"] if p not in touched]
        for pid, name, locked, hidden, *more in s["persons"]:  # more: picture, ★, sex, left out of the years, mark (not in older undo steps)
            if d.execute("SELECT 1 FROM persons WHERE id=?", (pid,)).fetchone():
                d.execute("UPDATE persons SET name=?, locked=?, hidden=? WHERE id=?", (name, locked, hidden, pid))
                if len(more) > 4:
                    d.execute("UPDATE persons SET mark=? WHERE id=?", (more[4], pid))
            else:
                cover, fav, sex, no_year, mark = [*more, *(None, 0, None, 0, 0)[len(more):]]
                d.execute("INSERT INTO persons(id, name, locked, hidden, cover, fav, sex, no_year, mark) VALUES(?,?,?,?,?,?,?,?,?)",
                          (pid, name, locked, hidden, cover, fav, sex, no_year, mark))
        pc = s.get("photo_cols")
        for row in s.get("photos", []):  # copies hidden in an older version come back (their faces below)
            d.execute(f"INSERT OR IGNORE INTO photos({','.join(pc)}) VALUES({','.join('?' * len(pc))})", row)
            d.execute("DELETE FROM left_out WHERE path=?", (row[pc.index("path")],))
        if s.get("photos"):
            bump_faces_version(d, photos=True)
        for f in s.get("deleted", []):  # deleted faces come back, with their thumbnails
            row = f["row"]
            if not d.execute("SELECT 1 FROM photos WHERE id=?", (row[1],)).fetchone():
                continue  # their photo was deleted for good since
            if row[8] is not None and not d.execute("SELECT 1 FROM persons WHERE id=?", (row[8],)).fetchone():
                row[8] = None
            fcols = FACES_COLS_ALL if len(row) == len(FACES_COLS_ALL.split(",")) else FACES_COLS
            d.execute(f"INSERT OR REPLACE INTO faces({fcols}) VALUES({','.join('?' * len(row))})", row)
            d.execute("INSERT OR REPLACE INTO face_blobs(id, emb, thumb) VALUES(?,?,?)",
                      (row[0], base64.b64decode(f["emb"]), base64.b64decode(f["thumb"]) if f["thumb"] else None))
            d.execute("DELETE FROM removed_faces WHERE id=?", (row[0],))
            d.execute("UPDATE photos SET nfaces=nfaces+1 WHERE id=?", (row[1],))
        if s.get("deleted"):
            bump_faces_version(d)
        d.executemany("UPDATE faces SET person_id=NULL WHERE person_id=?", [(p,) for p in created])
        d.executemany("UPDATE faces SET person_id=?, pinned=?, not_person=?, auto=? WHERE id=?",
                      [(p, pin, notp, au, fid) for fid, p, pin, notp, au in s["faces"]])
        d.executemany("UPDATE faces SET ignored=? WHERE id=?", [(v, fid) for fid, v in s.get("ignored", [])])
        for pid, when in s.get("trash", []):  # into or out of Whoto's Trash
            d.execute("UPDATE photos SET trashed=?, missing_since=? WHERE id=?", (when, when, pid))
        if s.get("trash"):
            bump_photos_version(d)
        metadata.undo(d, s.get("meta", []))  # dates, places and captions
        put_kinds(d, s.get("kinds", []))  # what kind of picture
        d.executemany("DELETE FROM not_copies WHERE a=? AND b=?", s.get("apart", []))
        d.executemany("UPDATE faces SET not_person=NULL WHERE not_person=?", [(p,) for p in created])
        d.executemany("DELETE FROM persons WHERE id=?", [(p,) for p in created])
        both = list(touched) + created
        d.executemany("DELETE FROM not_same WHERE a=? OR b=?", [(p, p) for p in both])
        d.executemany("INSERT OR IGNORE INTO not_same SELECT ?, ? WHERE EXISTS (SELECT 1 FROM persons WHERE id=?) "
                      "AND EXISTS (SELECT 1 FROM persons WHERE id=?)", [(a, b, a, b) for a, b in s["not_same"]])
        if "relations" in s:  # undo steps saved before relations existed leave them alone
            for t in ("relations", "relation_no"):
                d.executemany(f"DELETE FROM {t} WHERE a=? OR b=?", [(p, p) for p in both])
                d.executemany(f"INSERT OR IGNORE INTO {t} SELECT ?, ?, ? WHERE EXISTS (SELECT 1 FROM persons WHERE id=?) "
                              "AND EXISTS (SELECT 1 FROM persons WHERE id=?)", [(a, b, base, a, b) for a, b, base in s[t]])
        d.execute("DELETE FROM undo WHERE id=?", (r["id"],))
        d.commit()
        nxt = d.execute("SELECT id, label FROM undo ORDER BY id DESC LIMIT 1").fetchone()  # what Undo would take back now
        return jsonify(ok=True, msg=f"Undone: {r['label']}", next=nxt[1] if nxt else None, step=f"{nxt[0]}|{nxt[1]}" if nxt else "")

    def merge_into(d, src, dst, strays=True):
        if src == dst:
            return
        if strays:
            merge_strays(d, [src], dst)
        d.execute("UPDATE faces SET person_id=?, not_person=NULL WHERE person_id=?", (dst, src))
        d.execute("UPDATE faces SET not_person=? WHERE not_person=?", (dst, src))
        # "src is not X" now means "dst is not X"
        for r in d.execute("SELECT a, b FROM not_same WHERE a=? OR b=?", (src, src)).fetchall():
            o = r["b"] if r["a"] == src else r["a"]
            if o != dst:
                d.execute("INSERT OR IGNORE INTO not_same VALUES(?,?)", (min(o, dst), max(o, dst)))
        for r in d.execute("SELECT a, b, base FROM relations WHERE a=? OR b=?", (src, src)).fetchall():  # relations move too
            a, b = (dst if r["a"] == src else r["a"]), (dst if r["b"] == src else r["b"])
            if a != b:
                if r["base"] not in REL_GEN:
                    a, b = min(a, b), max(a, b)
                d.execute("INSERT OR IGNORE INTO relations VALUES(?,?,?)", (a, b, r["base"]))
        d.execute("DELETE FROM persons WHERE id=?", (src,))  # its not_same and relations rows go with it

    @app.post("/api/suggest/answer")
    def suggest_answer():
        d = db()
        b = body()
        a, t = int(b["a"]), int(b["b"])
        rows = {r["id"]: r for r in d.execute(
            "SELECT p.id, p.name, (SELECT COUNT(*) FROM faces WHERE person_id=p.id) n FROM persons p WHERE id IN (?,?)", (a, t))}
        if len(rows) < 2 or a == t:
            return jsonify(error="These groups changed since the page loaded. Reload the page.")
        snap = snapshot(d, (a, t))
        if b.get("same"):
            if rows[a]["name"] and not rows[t]["name"]:
                a, t = t, a
            elif not rows[a]["name"] and not rows[t]["name"] and rows[a]["n"] > rows[t]["n"]:
                a, t = t, a
            merge_into(d, a, t)
            d.execute("UPDATE persons SET locked=1 WHERE id=?", (t,))
            return done(d, snap, f"Same person: merged into {pname(d, t)}")
        # answering confirms both groups, so they keep their faces through a re-group
        d.execute("UPDATE persons SET locked=1 WHERE id IN (?,?)", (a, t))
        d.execute("INSERT OR IGNORE INTO not_same VALUES(?,?)", (min(a, t), max(a, t)))
        return done(d, snap, "Different people")

    @app.post("/api/suggest/batch")
    def suggest_batch():
        """Answer for one person at once: groups `yes` are them (merged in), groups `no` aren't."""
        d = db()
        b = body()
        t = int(b["target"])
        yes, no = [int(x) for x in b.get("yes", [])], [int(x) for x in b.get("no", [])]  # those left as Not sure aren't sent
        allg = [t] + yes + no
        rows = {r["id"]: r for r in _in(d, "SELECT id, name FROM persons WHERE id IN (?)", allg)}
        if len(set(allg)) != len(allg) or any(x not in rows for x in allg) or any(rows[y]["name"] for y in yes):
            return jsonify(error="These groups changed since the page loaded. Reload the page.")
        if not yes and not no:
            return jsonify(error="Nothing was chosen.")
        snap = snapshot(d, allg)
        merge_strays(d, yes, t)
        for y in yes:
            merge_into(d, y, t, strays=False)
        d.execute("UPDATE persons SET locked=1 WHERE id=?", (t,))
        for n in no:  # like answering No: both groups are kept, and never asked about again
            d.execute("UPDATE persons SET locked=1 WHERE id=?", (n,))
            d.execute("INSERT OR IGNORE INTO not_same VALUES(?,?)", (min(n, t), max(n, t)))
        who = rows[t]["name"] or "this group"
        label = f"{who}: {len(yes)} group{'s' if len(yes) != 1 else ''} merged in, {len(no)} not {who}"
        return done(d, snap, label, msg=label)

    @app.post("/api/person/<int:pid>/rename")
    def rename(pid):
        d = db()
        name = (body().get("name") or "").strip()
        old = pname(d, pid)
        if not name:
            snap = snapshot(d, (pid,))
            d.execute("UPDATE persons SET name=NULL WHERE id=?", (pid,))
            return done(d, snap, f"Removed the name {old}")
        other = person_by_name(d, name, create=False)
        snap = snapshot(d, (pid, other))
        if other and other != pid:  # same name as an existing person -> they're the same person
            merge_into(d, pid, other)
            return done(d, snap, f"Merged {old} into {name}", go=f"/p/{other}")
        d.execute("UPDATE persons SET name=?, locked=1 WHERE id=?", (name, pid))
        return done(d, snap, f"Named {old} {name}")

    @app.post("/api/person/<int:pid>/merge")
    def merge(pid):
        d = db()
        name = body()["name"]
        snap = snapshot(d, (pid, person_by_name(d, name, create=False)))
        old = pname(d, pid)
        dst = person_by_name(d, name)
        merge_into(d, pid, dst)
        return done(d, snap, f"Merged {old} into {name}", go=f"/p/{dst}")

    @app.post("/api/person/<int:pid>/cover")
    def new_cover(pid):
        """Use this face as the group's picture."""
        d = db()
        fid = int(body().get("face", -1))
        if not d.execute("SELECT 1 FROM faces WHERE id=? AND person_id=?", (fid, pid)).fetchone():
            return jsonify(error="That face isn't in this group any more. Reload the page.")
        d.execute("UPDATE persons SET cover=? WHERE id=?", (fid, pid))
        d.commit()
        return jsonify(ok=True, cover=fid, label=f"Changed the picture of {pname(d, pid)}")

    @app.route("/api/person/<int:pid>/faces")
    def cover_choices(pid):
        """Faces to pick the group's picture from: confirmed and clearest first, a page at a time."""
        d = db()
        n, off = min(int(request.args.get("n", 24)), 100), max(int(request.args.get("offset", 0)), 0)
        ids = [r[0] for r in d.execute("SELECT id FROM faces WHERE person_id=? ORDER BY IFNULL(turn,9)<?, pinned DESC, "
                                       "score*MIN(px,160) DESC, id LIMIT ? OFFSET ?", (pid, SIDE_TURN, n, off))]
        total = d.execute("SELECT COUNT(*) FROM faces WHERE person_id=?", (pid,)).fetchone()[0]
        cur = chosen_covers(d).get(pid)
        return jsonify(ids=ids, total=total, name=pname(d, pid), current=cur)

    @app.post("/api/person/<int:pid>/hide")
    def hide(pid):
        d = db()
        h = int(body().get("hidden", 1))
        snap = snapshot(d, (pid,))
        d.execute("UPDATE persons SET hidden=?, locked=1 WHERE id=?", (h, pid))
        return done(d, snap, f"{'Hid' if h else 'Unhid'} {pname(d, pid)}")

    @app.post("/api/persons/hide")
    def hide_many():
        """Clean up strangers: hide several groups at once."""
        d = db()
        ids = sorted({int(i) for i in body().get("ids", [])})
        ids = [r[0] for r in _in(d, "SELECT id FROM persons WHERE id IN (?)", ids)]
        if not ids:
            return jsonify(error="These groups are gone. Reload the page.")
        snap = snapshot(d, ids)
        d.executemany("UPDATE persons SET hidden=1, locked=1 WHERE id=?", [(i,) for i in ids])
        return done(d, snap, f"Hid {len(ids):,} group{'s' if len(ids) != 1 else ''}")

    @app.post("/api/persons/mark")
    def mark_many():
        """Unnamed people: 1 "I know them" (kept for naming, also when the groups are updated), 2 "later", 0 neither."""
        d = db()
        mark = body().get("mark")
        ids = [r[0] for r in _in(d, "SELECT id FROM persons WHERE name IS NULL AND id IN (?)", sorted({int(i) for i in body().get("ids", [])}))]
        if mark not in (0, 1, 2) or not ids:
            return jsonify(error="These groups are gone. Reload the page.")
        snap = snapshot(d, ids, with_faces=False)
        d.executemany("UPDATE persons SET mark=?, locked=MAX(locked, ?) WHERE id=?", [(mark, int(mark == 1), i) for i in ids])
        n = f"{len(ids):,} group{'s' if len(ids) != 1 else ''}"
        return done(d, snap, (f"Put back {n}", f"Kept {n} for naming", f"Left {n} for later")[mark])

    @app.post("/api/person/<int:pid>/dissolve")
    def dissolve(pid):
        d = db()
        snap = snapshot(d, (pid,))
        label = f"Broke up {pname(d, pid)}"
        d.execute("UPDATE faces SET person_id=NULL, pinned=0, auto=0 WHERE person_id=?", (pid,))
        d.execute("UPDATE faces SET not_person=NULL WHERE not_person=?", (pid,))
        d.execute("DELETE FROM persons WHERE id=?", (pid,))
        return done(d, snap, label)

    @app.post("/api/faces/remove")
    def remove():
        d = db()
        b = body()
        pid = int(b["person"])
        snap = snapshot(d, (pid,), b["ids"])
        d.execute("UPDATE persons SET locked=1 WHERE id=?", (pid,))  # removing faces = confirming the rest
        d.executemany("UPDATE faces SET person_id=NULL, pinned=0, auto=0, not_person=? WHERE id=? AND person_id=?",
                      [(pid, int(i), pid) for i in b["ids"]])
        return done(d, snap, f"Removed {nfaces(b['ids'])} from {pname(d, pid)}")

    @app.post("/api/person/<int:pid>/fav")
    def person_fav(pid):
        """★: a favourite is shown first on the People page."""
        d = db()
        if not d.execute("SELECT 1 FROM persons WHERE id=? AND name IS NOT NULL", (pid,)).fetchone():
            return jsonify(error="Give this group a name first.")
        d.execute("UPDATE persons SET fav=? WHERE id=?", (1 if body().get("fav") else 0, pid))
        d.commit()
        return jsonify(ok=True)

    @app.post("/api/faces/assign")
    def assign():
        d = db()
        b = body()
        snap = snapshot(d, (person_by_name(d, b["name"], create=False),), b["ids"])
        dst = person_by_name(d, b["name"])
        d.executemany("UPDATE faces SET person_id=?, pinned=1, auto=0, not_person=NULL, ignored=0 WHERE id=?", [(dst, int(i)) for i in b["ids"]])
        return done(d, snap, f"Moved {nfaces(b['ids'])} to {b['name']}")

    @app.post("/api/faces/confirm")
    def confirm():
        """These faces are this person (add=1: also move them here)."""
        d = db()
        b = body()
        pid = int(b["person"])
        if not d.execute("SELECT 1 FROM persons WHERE id=?", (pid,)).fetchone():
            return jsonify(error="This person no longer exists. Reload the page.")
        snap = snapshot(d, (pid,), b["ids"])
        d.execute("UPDATE persons SET locked=1 WHERE id=?", (pid,))
        if b.get("add"):
            d.executemany("UPDATE faces SET person_id=?, pinned=1, auto=0, not_person=NULL, ignored=0 WHERE id=?",
                          [(pid, int(i)) for i in b["ids"]])
            return done(d, snap, f"Added {nfaces(b['ids'])} to {pname(d, pid)}")
        d.executemany("UPDATE faces SET pinned=1, auto=0 WHERE id=? AND person_id=?", [(int(i), pid) for i in b["ids"]])
        return done(d, snap, f"Confirmed {nfaces(b['ids'])} of {pname(d, pid)}")

    @app.post("/api/faces/delete")
    def delete_faces():
        """These aren't faces, or are wrong: remove them from the library for good (they aren't
        used for grouping, and rescanning the photo doesn't bring them back). Undo restores them."""
        d = db()
        b = body()
        ids = [int(i) for i in b.get("ids", [])]
        keep = {int(i) for i in b.get("keep", [])}
        kept = 0
        whole = b.get("persons") or ([b["person"]] if b.get("person") is not None else None)
        if whole is not None:  # every face of these groups (strangers): asked for with a typed confirmation
            whole = sorted({int(p) for p in whole})
            ids = [r[0] for r in _in(d, "SELECT id FROM faces WHERE person_id IN (?)", whole)]
            if len(ids) != int(b.get("expect", -1)):
                return jsonify(error="These faces changed since the page loaded. Reload the page and try again.")
            # no backup here: copying a 1 GB library took minutes for every delete; Undo brings the faces back
        if b.get("photo") is not None:  # every face in this photo (people you don't know), except any to keep
            allf = [r[0] for r in d.execute("SELECT id FROM faces WHERE photo_id=?", (int(b["photo"]),))]
            ids = [i for i in allf if i not in keep]
            kept = len(allf) - len(ids)
            if allf and not ids:
                return jsonify(error="There are no other faces in this photo to delete.")
        cols = ", ".join("f." + c.strip() for c in FACES_COLS_ALL.split(","))
        rows = list(_in(d, f"SELECT {cols}, b.emb, b.thumb FROM faces f JOIN face_blobs b ON b.id=f.id WHERE f.id IN (?)", ids))
        if not rows:
            return jsonify(error="These faces are already gone. Reload the page.")
        face_data(d)  # up to date now, so it can just drop these faces afterwards
        before = _face_key(d)
        snap = snapshot(d)
        n = len(FACES_COLS_ALL.split(","))
        snap["deleted"] = [{"row": list(r)[:n], "emb": base64.b64encode(r[n]).decode(),
                            "thumb": base64.b64encode(r[n + 1]).decode() if r[n + 1] else None} for r in rows]
        bump_faces_version(d)
        for r in rows:
            d.execute("INSERT OR REPLACE INTO removed_faces(id, photo_id, emb) VALUES(?,?,?)", (r[0], r[1], r[n]))
            d.execute("DELETE FROM faces WHERE id=?", (r[0],))  # its thumbnail and data go with it
            d.execute("UPDATE photos SET nfaces=MAX(nfaces-1, 0) WHERE id=?", (r[1],))
        n = len(rows)
        if whole is not None and len(whole) > 1:
            resp = done(d, snap, f"Deleted {n:,} face{'s' if n != 1 else ''} of {len(whole):,} groups")
        elif whole is not None:
            resp = done(d, snap, f"Deleted all {n:,} face{'s' if n != 1 else ''} of {pname(d, whole[0]).replace('a group', 'an unnamed group')}", go="/")
        elif b.get("photo") is not None and kept:
            resp = done(d, snap, f"Deleted {n} face{'s' if n != 1 else ''}, kept {kept}")
        elif b.get("photo") is not None:
            resp = done(d, snap, f"Deleted {'the face' if n == 1 else f'all {n} faces'} in this photo")
        else:
            resp = done(d, snap, f"Deleted {n} face{'s' if n != 1 else ''}")
        face_data_dropped(d, before, [r[0] for r in rows])
        return resp

    @app.post("/api/faces/reject")
    def reject():
        """These faces are not this person: never suggest or add them to it again."""
        d = db()
        b = body()
        pid = int(b["person"])
        snap = snapshot(d, (), b["ids"])
        d.executemany("UPDATE faces SET not_person=? WHERE id=? AND (person_id IS NULL OR person_id<>?)",
                      [(pid, int(i), pid) for i in b["ids"]])
        return done(d, snap, f"{nfaces(b['ids'])} not {pname(d, pid)}")

    @app.post("/api/recluster")
    def api_recluster():
        """Update groups, in the background like a scan (it takes 20 s to a minute on a big library): the page
        shows its steps from /api/folders/status. Never two at once, nor during a scan (which updates them too)."""
        with job_lock:
            if JOB["state"] == "running":
                return jsonify(error="Whoto is busy (scanning or updating groups). Try again when it's done.")
            JOB.update(state="running", text="Updating groups …", done=0, total=0, stop=False, folders=[])

        def run():
            con = open_db(db_path)
            try:
                try:  # updating clears Undo, so keep a copy from before (unless there's a recent one)
                    JOB.update(text="Saving a backup first …")
                    backup_if_old(db_path, "update", 3600)
                except Exception as e:
                    print(f"Couldn't save a backup before updating groups: {e}", flush=True)
                recluster(con, progress=lambda m: JOB.update(text=f"Updating groups · {m}"))
                JOB.update(state="done", text="Groups updated.")
            except Exception as e:
                JOB.update(state="error", text=f"Updating groups stopped: {type(e).__name__}: {e}")
            finally:
                con.close()
        threading.Thread(target=run, daemon=True).start()
        return jsonify(ok=True)
