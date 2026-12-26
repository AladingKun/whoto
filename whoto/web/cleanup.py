"""Clean up: what you may not need twice, or not any more. The same photo twice (copies.py), and screenshots, receipts and memes
(kinds.py). Everything goes to Trash, never straight off the disk, and names, dates and places move to the photo you keep."""

import os
import threading

from .. import metadata
from ..copies import copy_sets, find_copies, why_kept
from ..db import bump_photos_version, connect_db
from ..kinds import KINDS, guess_kinds
from ..look import LookError
from ..paths import shown_path
from .icons import ic

HOW = {"same": "Identical file", "small": "Smaller", "again": "Saved again"}
TABS = {"all": "All", "same": "Identical files", "small": "Smaller", "again": "Saved again"}
KIND_CARDS = (("screenshot", "Screenshots"), ("receipt", "Receipts and bills"), ("meme", "Memes and greeting cards"))
PER = 40


def register(app, S):
    """Add these pages to the app. S: what the pages share (shared.build)."""
    import time
    from flask import jsonify, request
    from markupsafe import escape
    _in, body, db, db_path, done, JOB = S._in, S.body, S.db, S.db_path, S.done, S.JOB
    memo, models_dir, page, snapshot = S.memo, S.models_dir, S.page, S.snapshot
    COPIES = {"state": "idle", "text": "", "done": 0, "total": 0, "stop": False}
    S.COPIES = COPIES
    lock = threading.Lock()
    photos = lambda n: f"{n:,} photo{'s' if n != 1 else ''}"
    size = lambda b: f"{b / 1e9:.1f} GB" if b >= 1e9 else f"{max(b / 1e6, 1):.0f} MB" if b else "0 MB"

    def sets(d):
        return memo("copy_sets", lambda: copy_sets(d))

    def of_kind(d, how):
        """The sets with only the copies of one sort (all: every one)."""
        out = [(k, [x for x in e if how == "all" or x[1] == how]) for k, e in sets(d)]
        return [s for s in out if s[1]]

    def looked(d):
        """The photos when copies were last looked for: (how many, the newest)."""
        r = d.execute("SELECT v FROM meta WHERE k='copies_seen'").fetchone()
        return tuple(int(x) for x in r[0].split(",")) if r else None

    def now(d):
        return tuple(d.execute("SELECT COUNT(*), IFNULL(MAX(id), 0) FROM photos").fetchone())

    def run():
        d = connect_db(db_path)
        try:
            def tell(text, n, total):
                COPIES.update(text=text, done=n, total=total)
                while JOB["state"] == "running" and not COPIES["stop"]:  # a scan goes first
                    COPIES["text"] = "Waiting for the scan to finish …"
                    time.sleep(1)
            seen, kinds = now(d), {}
            tell("Starting …", 0, 0)
            try:
                if S.look_on(d):
                    ids, k = guess_kinds(d, db_path, models_dir)
                    kinds = {i: KINDS[x] for i, x in zip(ids.tolist(), k.tolist()) if x}
            except (LookError, OSError):
                pass
            whole = find_copies(d, db_path, kinds, tell, lambda: COPIES["stop"])
            if whole:
                d.execute("INSERT OR REPLACE INTO meta VALUES('copies_seen', ?)", (f"{seen[0]},{seen[1]}",))
                d.commit()
            n = sum(len(e) for _, e in copy_sets(d))
            COPIES.update(state="done" if whole else "stopped", text=f"Found {n:,} extra {'copy' if n == 1 else 'copies'}" if whole else "Stopped looking for copies")
        except Exception as e:
            COPIES.update(state="error", text=f"Looking for copies stopped: {type(e).__name__}: {e}")
        finally:
            d.close()

    @app.post("/api/cleanup/find")
    def cleanup_find():
        with lock:
            if COPIES["state"] == "running":
                return jsonify(ok=True)
            COPIES.update(state="running", text="Starting …", done=0, total=0, stop=False)
        threading.Thread(target=run, daemon=True).start()
        return jsonify(ok=True)

    @app.route("/api/cleanup/status")
    def cleanup_status():
        return jsonify({k: v for k, v in COPIES.items() if k != "stop"})

    @app.post("/api/cleanup/stop")
    def cleanup_stop():
        COPIES["stop"] = True
        return jsonify(ok=True)

    def carry(d, plan):
        """What the kept photos take over from their copies: ([(face, person)], [(photo, what to change)]). Names you confirmed, for faces
        at the same place in the picture; and a caption, date or place the kept photo doesn't have."""
        want = {i for k, e in plan for i in (k, *e)}
        faces, info, edits = {}, {}, {}
        for r in _in(d, "SELECT id, photo_id, x1, y1, x2, y2, person_id, pinned FROM faces WHERE photo_id IN (?)", want):
            faces.setdefault(r[1], []).append(tuple(r))
        for r in _in(d, "SELECT p.id, p.taken, p.own_date, g.lat, g.lon, g.place FROM photos p LEFT JOIN photo_gps g ON g.photo_id=p.id WHERE p.id IN (?)", want):
            info[r[0]] = tuple(r)[1:]
        for r in _in(d, "SELECT photo_id, taken, prec, place_set, caption FROM photo_edits WHERE photo_id IN (?)", want):
            edits[r[0]] = tuple(r)[1:]
        names, change, none = {}, [], (None, "", 0, None)
        for k, extra in plan:
            kw, mine = {}, edits.get(k, none)
            for e in extra:
                for f in faces.get(e, ()):
                    if not (f[7] and f[6]):
                        continue
                    near = min(faces.get(k, ()), key=lambda g: max(abs(a - b) for a, b in zip(f[2:6], g[2:6])), default=None)
                    if near and not near[7] and max(abs(a - b) for a, b in zip(f[2:6], near[2:6])) < .03:
                        names.setdefault(near[0], f[6])
                (taken, own, lat, lon, place), (t, prec, _, cap) = info[e], edits.get(e, none)
                if cap and not mine[3]:
                    kw.setdefault("caption", cap)
                if mine[0] is None and "date" not in kw and taken and (t or own == 1) and info[k][1] == 0:
                    kw.update(date=taken, prec=prec or "")
                if not mine[2] and info[k][2] is None and lat is not None:
                    kw.setdefault("place", (lat, lon, place))
            if kw:
                change.append((k, kw))
        return list(names.items()), change

    @app.post("/api/cleanup/trash")
    def cleanup_trash():
        """sets: [[the photo to keep, …], [its copies for Trash, …]], as chosen on the page. how, expect: also every other set of this
        tab, as Whoto suggests it."""
        d, b = db(), body()
        known = {}
        for k, e in sets(d):
            for i in (k["id"], *(r["id"] for r, _ in e)):
                known[i] = k["id"]
        plan, touched = [], set()
        for keep, extra in b.get("sets", []):
            keep, extra = [int(i) for i in keep], [int(i) for i in extra]
            home = {known.get(i) for i in keep + extra}
            if len(home) != 1 or None in home or not keep or set(keep) & set(extra):
                return jsonify(error="These photos changed since the page loaded. Reload the page.")
            touched |= home
            if extra:
                plan.append((keep, extra))
        if b.get("how"):
            l = of_kind(d, b["how"] if b["how"] in TABS else "all")
            if sum(len(e) for _, e in l) != int(b.get("expect", -1)):
                return jsonify(error="These photos changed since the page loaded. Reload the page.")
            plan += [([k["id"]], [r["id"] for r, _ in e]) for k, e in l if k["id"] not in touched]
        path = {r[0]: r[1] for r in _in(d, "SELECT id, path FROM photos WHERE id IN (?)", {i for k, _ in plan for i in k})}
        there = [([i for i in k if os.path.isfile(path[i])], e) for k, e in plan]
        ok = [(k[0], e) for k, e in there if k]  # never the last one: the photo that's kept must be on the disk now
        lost = len(there) - len(ok)
        ids = [i for _, e in ok for i in e]
        if not ids:
            return jsonify(error="The files to keep can’t be found right now. Is their drive connected?" if lost else "Nothing is marked for Trash.")
        names, change = carry(d, ok)
        snap = snapshot(d, (), [f for f, _ in names])
        snap["trash"] = [[i, None] for i in ids]
        d.executemany("UPDATE faces SET person_id=?, pinned=1, auto=0, not_person=NULL, ignored=0 WHERE id=?", [(p, f) for f, p in names])
        snap["meta"] = [x for k, kw in change for x in metadata.change(d, [k], **kw)[0]]
        bump_photos_version(d)
        when = time.strftime("%Y-%m-%d %H:%M:%S")
        d.executemany("UPDATE photos SET trashed=?, missing_since=? WHERE id=?", [(when, when, i) for i in ids])
        return done(d, snap, f"Moved {photos(len(ids))} to Trash", lost=lost)

    @app.post("/api/cleanup/apart")
    def cleanup_apart():
        """These aren't copies of each other: not asked again."""
        d, ids = db(), sorted({int(i) for i in body().get("ids", [])})[:200]
        pairs = [[a, b] for n, a in enumerate(ids) for b in ids[n + 1:]]
        new = [p for p in pairs if not d.execute("SELECT 1 FROM not_copies WHERE a=? AND b=?", p).fetchone()]
        if not new:
            return jsonify(error="Nothing changed.")
        snap = snapshot(d, (), with_faces=False)
        snap["apart"] = new
        d.executemany("INSERT OR IGNORE INTO not_copies(a, b) SELECT p.id, q.id FROM photos p, photos q WHERE p.id=? AND q.id=?", new)
        return done(d, snap, f"Not copies: {photos(len(ids))}")

    @app.post("/api/cleanup/hidden")
    def cleanup_hidden():
        """Copies hidden in an older version become photos again with the next scan, so they can be cleaned up here."""
        d = db()
        n = d.execute("SELECT COUNT(*) FROM left_out").fetchone()[0]
        if not n or n != int(body().get("expect", -1)):
            return jsonify(error="These photos changed since the page loaded. Reload the page.")
        if JOB["state"] == "running":
            return jsonify(error="Wait for the scan to finish first.")
        d.execute("DELETE FROM left_out")
        d.commit()
        return jsonify(ok=True)

    def job_box():
        return ('<div id="cljob" class="scanjob"><div class="sjtext">Looking for copies …</div><div class="prog"><i></i></div>'
                '<button class="sjstop" onclick="apiq(\'/api/cleanup/stop\',{})">Stop</button></div>' if COPIES["state"] == "running" else "")

    def strip(ids):
        return '<div class="clthumbs">' + "".join(f'<img loading="lazy" src="/thumb/{i}.jpg" alt="">' for i in ids[:5]) + "</div>"

    @app.route("/cleanup")
    def cleanup():
        d = db()
        seen, busy, l = looked(d), COPIES["state"] == "running", sets(d)
        n, b = sum(len(e) for _, e in l), sum(r["size"] or 0 for _, e in l for r, _ in e)
        find = lambda text, cls="": f'<button class="{cls}" onclick="clFind(this)">{ic("copy", 16)}<span>{text}</span></button>'
        if busy:
            first = f'<p class="muted">You can keep using Whoto.</p>{job_box()}'
        elif not seen and not n:
            first = ('<p class="muted">The same file in two folders, or a smaller copy from a chat. Whoto compares your photos once: this can take some minutes.</p>'
                     + f'<div class="bar">{find("Look for copies", "pri")}</div>')
        else:
            new = seen != now(d)
            first = (strip([k["id"] for k, _ in l]) + f'<p><b>{n:,}</b> extra {"copy" if n == 1 else "copies"} <span class="muted notr">· {size(b)}</span></p>' if n
                     else '<p class="muted">No copies found. 🎉</p>')
            first += ('<div class="bar">' + ('<a class="btn pri" href="/cleanup/copies">Look through them</a>' if n else "") + (find("Look again") if new or not seen else "") + "</div>")
        err = f'<p class="lookerr">{escape(COPIES["text"])}</p>' if COPIES["state"] == "error" else ""
        off = "" if S.look_on(d) else ('<p class="muted">Without searching by what’s in a photo, only identical files are found. <a href="/search">Turn it on to find smaller copies too</a></p>')
        cards = f'<section class="clcard"><h2>{ic("copy", 20)}<span>The same photo twice</span></h2>{first}{err}{off}</section>'
        f = S.Filter(d, [])
        kinds, on = S.kinds(d, f.ids)
        sizes = memo("sizes", lambda: dict(d.execute("SELECT id, size FROM photos WHERE missing_since IS NULL").fetchall()))
        for k, name in KIND_CARDS:
            ids = f.ids[kinds == KINDS.index(k)].tolist()
            if not ids and on is None:
                continue
            what = (strip(ids) + f'<p><b>{len(ids):,}</b> <span class="muted notr">· {size(sum(sizes.get(i) or 0 for i in ids))}</span></p>'
                    f'<div class="bar"><a class="btn" href="/photos?kind={k}">Look through them</a></div>' if ids else '<p class="muted">None found.</p>')
            cards += f'<section class="clcard"><h2>{ic("image", 20)}<span>{name}</span></h2>{what}</section>'
        hid = d.execute("SELECT COUNT(*) FROM left_out").fetchone()[0]
        old = (f'<div class="tupd box">{ic("hidden", 20)}<div><b>Copies you hid earlier</b><div class="muted"><span>{hid:,} files are still on your disk, but not in Whoto.</span> '
               f'<span>Bring them back to delete them here.</span></div></div><button onclick="clHidden({hid})">Bring them back…</button></div>' if hid else "")
        return page("Clean up", '<h1>Clean up</h1><p class="muted">Photos you may not need. You decide, and everything goes to Trash first. <a class="lnk" href="/trash">Open Trash</a></p>'
                    f'<div class="clgrid">{cards}</div><p class="muted">Documents, cards and IDs are never suggested here, except when the same file is there twice.</p>{old}<script>clPoll()</script>', "cleanup")

    @app.route("/cleanup/copies")
    def cleanup_copies():
        d = db()
        how = request.args.get("show") if request.args.get("show") in TABS else "all"
        l = of_kind(d, how)
        total, pg = len(l), max(1, request.args.get("page", 1, type=int))
        pg = min(pg, max(1, -(-total // PER)))
        n = {t: sum(len(e) for _, e in of_kind(d, t)) for t in TABS}
        tabs = '<div class="tabs">' + "".join(f'<a href="/cleanup/copies{"" if t == "all" else f"?show={t}"}" class="{"on" if t == how else ""}">{name} <span class="muted">{n[t]:,}</span></a>'
                                              for t, name in TABS.items() if n[t] or t in ("all", how)) + "</div>"

        def cell(r, tag, keep):
            p = shown_path(r["path"])
            cut = max(p.rfind("/"), p.rfind(chr(92)))
            dims = f'{r["width"]:,} × {r["height"]:,}' if r["width"] and r["height"] else ""
            return (f'<div class="clc {"keep" if keep else "out"}" data-id="{r["id"]}"><a href="/photo/{r["id"]}" data-view="{r["id"]}"><img loading="lazy" src="/thumb/{r["id"]}.jpg" alt=""></a>'
                    f'<button type="button" class="clt" onclick="clTog(this)" aria-pressed="{"false" if keep else "true"}"><span class="k">{ic("shield", 14)}Keep</span><span class="o">{ic("trash", 14)}Trash</span></button>'
                    f'<div class="clw"><b>{tag}</b> <span class="notr">{dims} · {(r["size"] or 0) / 1e6:.1f} MB</span></div>'
                    f'<div class="path notr" title="{escape(p)}"><bdi>{escape(p[:cut])}</bdi></div></div>')
        rows = ""
        for k, e in l[(pg - 1) * PER:pg * PER]:
            best = "Suggested keeper" + "".join(f": {w}" for w in why_kept(k, [r for r, _ in e]))
            rows += (f'<section class="clset"><div class="clr">{cell(k, best, True)}{"".join(cell(r, HOW[h], False) for r, h in e)}</div>'
                     f'<div class="cla"><button class="clgo danger" onclick="clGo([this.closest(\'.clset\')])"></button>'
                     '<button onclick="clApart(this)" title="Whoto won’t ask about them again">Not the same photo</button></div></section>')
        base = "/cleanup/copies" + ("" if how == "all" else f"?show={how}")
        say = {"all": "", "same": "Exactly the same file, in two places.", "small": "The same picture with fewer pixels: often from a chat or an export.",
               "again": "The same picture and size, but not the same file. One may have been edited or saved by another program."}[how]
        head = (f'<h1>The same photo twice</h1>{tabs}<p class="muted"><span>Whoto keeps the best one of each. Click Keep or Trash to change that.</span> <span>{say}</span></p>')
        if not l:
            return page("The same photo twice", head + '<p class="muted">No copies found. 🎉</p>', "cleancopies")
        bar = (f'<div class="bar sticky clbar"><button class="danger" id="clpage" onclick="clGo([...document.querySelectorAll(\'.clset\')])"></button>'
               f'<button class="danger" onclick="clAll(\'{how}\',{n[how]})">{ic("trash", 16)}<span>Move all {n[how]:,} to Trash…</span></button>'
               f'<span class="muted notr">{size(sum(r["size"] or 0 for _, e in l for r, _ in e))}</span></div>')
        return page("The same photo twice", head + bar + rows + S.pager(pg, total, PER, base) + "<script>clCount()</script>", "cleancopies")
