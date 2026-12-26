"""Missing photos (their file isn't there any more; names are kept) and folders that moved."""

import os


from ..backups import make_backup
from ..db import bump_faces_version
from ..look import forget_looks
from ..paths import known_form, local_path, relocate, relocate_check, scan_roots, shown_path
from .icons import ic


def register(app, S):
    """Add these pages to the app. S: what the pages share (shared.build)."""
    from flask import jsonify
    from markupsafe import escape
    body, db, db_path, JOB, page = S.body, S.db, S.db_path, S.JOB, S.page
    pager, per_arg, pg_arg = S.pager, S.per_arg, S.pg_arg

    @app.route("/missing")
    def missing_page():
        d = db()
        rows = d.execute("SELECT id, path, taken, missing_since, nfaces FROM photos WHERE missing_since IS NOT NULL AND trashed IS NULL "
                         "ORDER BY taken IS NULL, taken DESC, id DESC").fetchall()
        crumb = '<a class="crumb" href="/folders">‹ Folders</a><h1>Missing photos</h1>'
        if not rows:
            return page("Missing photos", crumb + '<p class="muted">No photos are missing.</p>', "folders")
        named = d.execute("SELECT COUNT(*) FROM faces f JOIN photos h ON h.id=f.photo_id JOIN persons p ON p.id=f.person_id "
                          "WHERE h.missing_since IS NOT NULL AND h.trashed IS NULL AND p.name IS NOT NULL").fetchone()[0]
        folders = {}
        for r in rows:
            k = os.path.dirname(r["path"])
            v = folders.setdefault(k, [0, r["missing_since"]])
            v[0] += 1
            v[1] = max(v[1], r["missing_since"])
        flist = "".join(f'<div class="frow"><span class="fname notr">{ic("folder", 16)}{escape(shown_path(k))}</span>'
                        f'<span class="muted">{n:,} photos · <span class="notr">{escape(t)}</span></span>'
                        f'<button class="sm danger" data-folder="{escape(k)}" onclick="forgetMissing({n},this.dataset.folder)">Remove for good…</button></div>'
                        for k, (n, t) in sorted(folders.items(), key=lambda x: -x[1][0])[:100])
        pg, per = pg_arg(), per_arg("photos")
        cells = "".join(f'<a href="/photo/{r["id"]}" data-view="{r["id"]}" title="{escape(shown_path(r["path"]))}">'
                        f'<img loading="lazy" src="/thumb/{r["id"]}.jpg" alt=""></a>' for r in rows[(pg - 1) * per: pg * per])
        return page("Missing photos", crumb
                    + f'<p>The files of {len(rows):,} photos weren’t there at the last scan. Whoto hides these photos, but keeps their faces and names '
                    f'({named:,} named faces).</p>'
                    '<ul class="mtips"><li><b>On a drive that isn’t connected?</b> Connect it and scan again. Everything comes back by itself.</li>'
                    '<li><b>Moved or renamed?</b> Scan the folder they’re in now. Whoto recognises them and moves their names along.</li>'
                    '<li><b>A whole folder moved, or the drive has another letter?</b> Use “The folder moved…” on <a href="/folders">Folders</a>.</li>'
                    '<li><b>Deleted on purpose?</b> Remove them for good here.</li></ul>'
                    f'<div class="bar"><button class="pri" onclick="missScan(this)">{ic("refresh", 16)}Scan again</button>'
                    f'<button class="danger" onclick="forgetMissing({len(rows)},null)">Remove all {len(rows):,} for good…</button></div>'
                    f'<details class="fsubs"{" open" if len(folders) <= 12 else ""}><summary>By folder</summary>{flist}</details>'
                    f'<div class="photos gone">{cells}</div>' + pager(pg, len(rows), per, "/missing", "photos"), "folders")

    @app.post("/api/missing/forget")
    def missing_forget():
        """The only way a missing photo leaves the library: the user says so. A backup first, as Undo can't bring them back."""
        d, b = db(), body()
        if JOB["state"] == "running":
            return jsonify(error="Wait for the scan to finish first.")
        folder = b.get("folder")
        ids = [r[0] for r in d.execute("SELECT id, path FROM photos WHERE missing_since IS NOT NULL AND trashed IS NULL")
               if folder is None or os.path.dirname(r[1]) == folder]
        if not ids or len(ids) != int(b.get("expect", -1)):
            return jsonify(error="The library changed since the page loaded. Reload the page.")
        if ask := S.ask_first(d, ids, forever=True):
            return ask
        try:
            make_backup(db_path, "missing")
        except Exception as e:
            return jsonify(error=f"Couldn't save a backup first, so nothing was changed: {e}")
        bump_faces_version(d, photos=True)
        d.executemany("DELETE FROM photos WHERE id=? AND missing_since IS NOT NULL AND trashed IS NULL", [(i,) for i in ids])
        d.commit()
        forget_looks(db_path, ids)
        return jsonify(ok=True, label=f"Removed {len(ids):,} missing photos")

    @app.post("/api/folders/relocate")
    def folders_relocate():
        """A folder of the list is somewhere else now: its photos' paths change, everything else stays."""
        d, b = db(), body()
        old, typed = b.get("path"), (b.get("to") or "").strip().strip('"')
        if old not in scan_roots(d):
            return jsonify(error="That folder isn't in the list any more. Reload the page.")
        if JOB["state"] == "running":
            return jsonify(error="Wait for the scan to finish first.")
        if not typed:
            return jsonify(error="Type where the folder is now.")
        new = os.path.abspath(local_path(typed))
        if not os.path.isdir(new):
            return jsonify(error=f"Can't find the folder {typed}. Check the spelling (for example D:\\Photos).")
        new = known_form(d, new)
        a, z = os.path.join(old, ""), os.path.join(new, "")
        if a.startswith(z) or z.startswith(a):
            return jsonify(error="That's the same folder, or one inside the other. Scan it instead: moved photos are recognised.")
        ok, n = relocate_check(d, old, new)
        if not n or ok < max(1, n / 2):
            return jsonify(error=f"This doesn't look like the same folder: of {n:,} photos checked, {ok:,} are there. Nothing was changed.")
        try:
            make_backup(db_path, "relocate")
        except Exception as e:
            return jsonify(error=f"Couldn't save a backup first, so nothing was changed: {e}")
        moved, _ = relocate(d, old, new)
        return jsonify(ok=True, path=new, label=f"Moved {moved:,} photos to their new place, with their names")

    def missing_note(d):
        """On Review and Folders: photos that went missing, and that nothing is lost."""
        n = d.execute("SELECT COUNT(*) FROM photos WHERE missing_since IS NOT NULL AND trashed IS NULL").fetchone()[0]
        if not n:
            return ""
        what = "1 photo is" if n == 1 else f"{n:,} photos are"
        return (f'<div class="newnote">{ic("shield", 18)}<span><b>{what} missing.</b> <span class="muted">Their files weren’t there at the last scan. '
                'Their faces and names are kept.</span></span><a class="btn" href="/missing">See what to do</a></div>')
    S.missing_note = missing_note
