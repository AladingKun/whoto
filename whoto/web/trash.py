"""Trash: photos you want to delete. Moving one here only hides it, and Undo or Restore brings it back with its names. Its file stays
where it is until you delete it here: then it goes to the system's Recycle Bin (recycle.py)."""

import os
import threading
import time

from ..backups import backup_if_old
from ..db import bump_faces_version, bump_photos_version, connect_db
from ..look import forget_looks
from ..paths import same_file, shown_path
from ..recycle import Bins, recycle
from .icons import ic


def register(app, S):
    """Add these pages to the app. S: what the pages share (shared.build)."""
    from flask import jsonify
    from markupsafe import escape
    _in, body, db, db_path, done, JOB = S._in, S.body, S.db, S.db_path, S.done, S.JOB
    memo, page, snapshot = S.memo, S.page, S.snapshot
    TRASH = {"state": "idle", "text": "", "done": 0, "total": 0, "stop": False}
    S.TRASH = TRASH
    lock = threading.Lock()
    photos = lambda n: f"{n:,} photo{'s' if n != 1 else ''}"

    def in_trash(d):
        return memo("trash", lambda: d.execute("SELECT id, path, taken, mtime, size, trashed FROM photos WHERE missing_since IS NOT NULL AND trashed IS NOT NULL ORDER BY trashed DESC, id DESC").fetchall())
    S.in_trash = in_trash

    def chosen(d):
        """The photos in Trash that were asked for: ids, or all of them (expect: how many the page showed)."""
        b, rows = body(), in_trash(d)
        if b.get("ids") is None:
            return rows if len(rows) == int(b.get("expect", -1)) else None
        want = {int(i) for i in b["ids"]}
        return [r for r in rows if r["id"] in want]

    def move(d, ids, when, label):
        """Put photos into Trash (when: now) or take them out (None)."""
        snap = snapshot(d)
        snap["trash"] = [[r[0], r[1]] for r in _in(d, "SELECT id, trashed FROM photos WHERE id IN (?)", ids)]
        bump_photos_version(d)
        d.executemany("UPDATE photos SET trashed=?, missing_since=? WHERE id=?", [(when, when, i) for i in ids])
        return done(d, snap, label)

    @app.post("/api/trash/add")
    def trash_add():
        d = db()
        ids = [r[0] for r in _in(d, "SELECT id FROM photos WHERE missing_since IS NULL AND id IN (?)", sorted({int(i) for i in body().get("ids", [])}))]
        if not ids:
            return jsonify(error="These photos aren’t in the library any more. Reload the page.")
        if ask := S.ask_first(d, ids):
            return ask
        return move(d, ids, time.strftime("%Y-%m-%d %H:%M:%S"), f"Moved {photos(len(ids))} to Trash")

    @app.post("/api/trash/restore")
    def trash_restore():
        d = db()
        rows = chosen(d)
        if not rows or TRASH["state"] == "running":
            return jsonify(error="Trash changed since the page loaded. Reload the page.")
        return move(d, [r["id"] for r in rows], None, f"Restored {photos(len(rows))}")

    @app.post("/api/trash/check")
    def trash_check():
        """Before deleting from disk: what would happen to these photos."""
        d = db()
        rows = chosen(d)
        if not rows:
            return jsonify(error="Trash changed since the page loaded. Reload the page.")
        bins, nobin = Bins(), [0, set()]
        for r in rows:
            if not bins.takes(r["path"], r["size"]):
                nobin[0] += 1
                p = shown_path(r["path"])
                nobin[1].add(p[:3] if p[1:3] == ":\\" else os.path.dirname(p))
        fav = {}
        for name, i in _in(d, "SELECT DISTINCT p.name, f.photo_id FROM faces f JOIN persons p ON p.id=f.person_id WHERE p.fav=1 AND f.photo_id IN (?)", [r["id"] for r in rows]):
            fav.setdefault(name, set()).add(i)
        return jsonify(n=len(rows), stars=len({r["id"] for r in rows} & S.starred(d)), inalbums=len({r["id"] for r in rows} & S.in_albums(d)), bytes=sum(r["size"] or 0 for r in rows), nobin=nobin[0], drives=sorted(nobin[1])[:4],
                       favs=len(set().union(*fav.values())) if fav else 0, who=sorted(fav, key=lambda k: -len(fav[k]))[:4])

    def delete_files(ids, forever):
        """In the background: each file to the Recycle Bin, and only then its photo out of the library."""
        n, kept, d = 0, {}, connect_db(db_path)
        why = lambda k: kept.__setitem__(k, kept.get(k, 0) + 1)
        try:
            if len(ids) >= 20:
                TRASH.update(text="Saving a backup first …")
                backup_if_old(db_path, "trash", 3600)
            bins, stay = Bins(), {}  # stay: {size: files of the photos that aren't in Trash}
            for path, size in d.execute("SELECT path, size FROM photos WHERE trashed IS NULL"):
                stay.setdefault(size, []).append(path)
            for k, i in enumerate(ids):
                if TRASH["stop"]:
                    break
                TRASH.update(text=f"Deleting photos: {k:,} of {len(ids):,}", done=k)
                r = d.execute("SELECT path, mtime, size FROM photos WHERE id=? AND trashed IS NOT NULL", (i,)).fetchone()
                if not r:
                    continue  # restored in the meantime
                try:
                    st = os.lstat(r["path"])
                except FileNotFoundError:
                    st = None
                    if not os.path.isdir(os.path.dirname(r["path"])):
                        why("drive")  # not connected: the file may well be there
                        continue
                except OSError:
                    why("failed")
                    continue
                if st:
                    if st.st_size != r["size"] or abs(st.st_mtime - r["mtime"]) > 2:
                        why("changed")  # not the photo you saw when you put it here
                        continue
                    if any(same_file(r["path"], p) for p in stay.get(r["size"], ())):
                        why("twice")  # deleting it would take the photo that stays
                        continue
                    try:
                        if bins.takes(r["path"], st.st_size):
                            recycle(r["path"])
                        elif forever:
                            os.remove(r["path"])
                        else:
                            why("nobin")
                            continue
                    except OSError as e:
                        print(f"Couldn't delete {r['path']}: {e}", flush=True)
                        why("failed")
                        continue
                small = S.thumb_file(r)
                bump_faces_version(d, photos=True)
                d.execute("DELETE FROM file_originals WHERE path=?", (r["path"],))
                d.execute("DELETE FROM photos WHERE id=?", (i,))  # its faces go with it
                d.commit()
                small.unlink(missing_ok=True)
                n += 1
            if n:
                forget_looks(db_path, [i for i in ids if not d.execute("SELECT 1 FROM photos WHERE id=?", (i,)).fetchone()])
            TRASH.update(state="done", done=len(ids), kept=kept, n=n, text=f"Deleted {photos(n)}" + (f", {sum(kept.values()):,} still in Trash" if kept else ""))
        except Exception as e:
            TRASH.update(state="error", kept=kept, n=n, text=f"Deleting stopped: {type(e).__name__}: {e}")
        finally:
            d.close()

    @app.post("/api/trash/delete")
    def trash_delete():
        """Delete the files. forever: also those on drives without a Recycle Bin (asked for with a tick in the window)."""
        d, b = db(), body()
        rows = chosen(d)
        if not rows or len(rows) != int(b.get("expect", -1)):
            return jsonify(error="Trash changed since the page loaded. Reload the page.")
        if JOB["state"] == "running":
            return jsonify(error="Wait for the scan to finish first.")
        with lock:
            if TRASH["state"] == "running":
                return jsonify(error="Whoto is already deleting photos.")
            TRASH.update(state="running", text="Starting …", done=0, total=len(rows), stop=False, kept={}, n=0)
        threading.Thread(target=delete_files, args=([r["id"] for r in rows], b.get("forever") is True), daemon=True).start()
        return jsonify(ok=True)

    @app.route("/api/trash/status")
    def trash_status():
        return jsonify({k: v for k, v in TRASH.items() if k != "stop"})

    @app.post("/api/trash/stop")
    def trash_stop():
        TRASH["stop"] = True
        return jsonify(ok=True)

    WHY = {"nobin": "on a drive without a Recycle Bin", "drive": "on a drive that isn’t connected", "changed": "changed since they were put here. Restore them and scan again to see them as they are now",
           "twice": "the same file as a photo that’s still in Whoto", "failed": "couldn’t be deleted (open in another program, or protected)"}

    @app.route("/trash")
    def trash_page():
        d = db()
        rows = in_trash(d)
        busy = TRASH["state"] == "running"
        job = ('<div id="trjob" class="scanjob"><div class="sjtext">Deleting photos …</div><div class="prog"><i></i></div>'
               '<button class="sjstop" onclick="apiq(\'/api/trash/stop\',{})">Stop</button></div>' if busy else "")
        left = "".join(f'<li><b>{photos(n)}</b> <span>{WHY[k]}.</span></li>' for k, n in (TRASH.get("kept") or {}).items() if k in WHY) if not busy and rows else ""
        note = f'<div class="note"><b>Still here:</b><ul class="trwhy">{left}</ul></div>' if left else ""
        if not rows:
            return page("Trash", f'<h1>Trash</h1>{job}<div class="svend"><div class="trnone">{ic("trash", 30)}</div><h2>Trash is empty</h2>'
                        '<p>Photos you want to delete wait here first. Select photos and press Delete, or right-click one.</p></div><script>trPoll()</script>', "trash")
        size = sum(r["size"] or 0 for r in rows)
        cells = "".join(f'<a href="/photo/{r["id"]}" data-view="{r["id"]}" title="{escape(shown_path(r["path"]))}"><img loading="lazy" src="/thumb/{r["id"]}.jpg" alt="">{'<i class="pfav" title="In your Favourites">★</i>' if r["id"] in S.starred(d) else ""}'
                        f'<button type="button" class="trb" title="Restore" aria-label="Restore" onclick="event.preventDefault();event.stopPropagation();trBack([{r["id"]}])">{ic("undo", 16)}</button></a>'
                        for r in rows[:2000])
        more = f'<p class="muted">The newest 2,000 of {len(rows):,} are shown.</p>' if len(rows) > 2000 else ""
        size = f"{size / 1e9:.1f} GB" if size >= 1e9 else f"{max(size / 1e6, 1):.0f} MB"
        return page("Trash", f'<div class="phead"><h1>Trash</h1><span class="pcount"><b>{len(rows):,}</b> <span class="notr">· {size}</span></span></div>'
                    + '<p class="muted">Hidden from Whoto, but the files are still on your disk. Nothing here is deleted until you say so.</p>' + job + note
                    + ("" if busy else f'<div class="bar"><button class="danger" onclick="trDelete(null,{len(rows)})">{ic("trash", 16)}<span>Delete from disk…</span></button>'
                       f'<button onclick="trBack(null,{len(rows)})">{ic("undo", 16)}<span>Restore all</span></button></div>')
                    + f'<div class="photos trash">{cells}</div>{more}<script>trPoll()</script>', "trash")
