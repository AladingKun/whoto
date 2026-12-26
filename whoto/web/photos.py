"""Photos, a photo's page, photos without people, and the pictures themselves (thumbnails, faces)."""

import hashlib
import io
import math
import os
import re
from contextlib import closing

from .. import metadata
from ..db import open_db, person_by_name
from ..images import open_rgb
from ..paths import reveal_in_folder, shown_path, wsl_form
from ..places import nice_date, photo_exif
from ..scan import add_face_by_hand, find_more_faces
from . import gallery
from .icons import ic


def register(app, S):
    """Add these pages to the app. S: what the pages share (shared.build)."""
    from flask import abort, jsonify, redirect, request, Response
    from markupsafe import escape
    import threading
    from collections import OrderedDict
    body, cache, db, db_path = S.body, S.cache, S.db, S.db_path
    LEAFLET, models_dir, page = S.LEAFLET, S.models_dir, S.page

    with closing(open_db(db_path)) as d0:
        lib_tag = d0.execute("SELECT v FROM meta WHERE k='library_id'").fetchone()[0]

    def photo_strip(rows, cur=None):
        return '<div class="pstrip">' + "".join(
            f'<a href="/photo/{r[0]}" class="{"cur" if r[0] == cur else ""}" title="{escape(r[1] or "")}">'
            f'<img loading="lazy" src="/thumb/{r[0]}.jpg" alt=""></a>' for r in rows) + '</div>'

    BOX_TIP = {"named": "Named, confirmed by you", "guess": "Named by Whoto’s guess: confirm it if it’s right",
               "unnamed": "A group without a name", "none": "Not in any group yet"}

    @app.route("/photo/<int:phid>")
    def photo(phid):
        d = db()
        ph = d.execute("SELECT * FROM photos WHERE id=?", (phid,)).fetchone()
        if not ph:
            abort(404)
        faces = d.execute("SELECT f.*, p.name FROM faces f LEFT JOIN persons p ON p.id=f.person_id "
                          "WHERE photo_id=? ORDER BY f.x1", (phid,)).fetchall()
        boxes = ""
        for f in faces:
            lbl = escape(f["name"] or ("Unnamed" if f["person_id"] else "?")) + (" ✓" if f["pinned"] else "")
            href = f"/p/{f['person_id']}" if f["person_id"] else "/unsorted"
            kind = "none" if not f["person_id"] else "unnamed" if not f["name"] else "named" if f["pinned"] else "guess"
            boxes += (f'<a class="box {kind}" href="{href}" data-fid="{f["id"]}" data-pid="{f["person_id"] or ""}" '
                      f'data-name="{escape(f["name"] or "")}" data-conf="{f["pinned"]}" title="{BOX_TIP[kind]} · click to select · right-click for options" '
                      f'style="left:{f["x1"] * 100:.2f}%;top:{f["y1"] * 100:.2f}%;'
                      f'width:{(f["x2"] - f["x1"]) * 100:.2f}%;height:{(f["y2"] - f["y1"]) * 100:.2f}%"><span>{lbl}</span></a>')
        nf = len(faces)
        more = ('<details class="more"><summary class="btn" title="More: delete faces">' + ic("more", 16) + 'More</summary><div class="menu" style="left:auto;right:0">'
                + f'<button id="pdelb" class="mdanger" onclick="this.closest(\'details\').open=false;fdel({phid})" '
                f'data-all="For photos of people you don&#39;t know: removes {"every face" if nf > 1 else "the face"} in this photo from '
                f'Whoto. Undo can bring {"them" if nf > 1 else "it"} back."><b>Delete {"all " + str(nf) + " faces" if nf > 1 else "the face"}</b>'
                f'<span>For photos of people you don\'t know: removes {"every face" if nf > 1 else "the face"} in this photo from '
                f'Whoto. Undo can bring {"them" if nf > 1 else "it"} back.</span></button></div></details>' if nf else "")
        bar = (f'<div class="bar"><button onclick="history.back()">← Back</button>'
               f'<span class="pnav" id="pnav" hidden><button id="pprev" title="Previous photo (←)">‹</button>'
               f'<span class="muted" id="ppos"></span><button id="pnext" title="Next photo (→)">›</button></span>'
               f'<button onclick="findFaces({phid},this)" title="Look at this photo again, more closely, for faces the scan missed '
               f'(small or far away). Faces already here and their names are kept">{ic("scan", 16)}Find more faces</button>'
               f'<button onclick="drawFace(document.querySelector(\'.stage[data-zoom]\'))" title="Drag a box around a face Whoto '
               f'didn\'t find, then say who it is">{ic("addbox", 16)}Add a face</button>'
               + (f'<button id="pstarb" class="favb{" on" if ph["favorite"] else ""}" data-id="{phid}" onclick="favTog(this,{phid})" aria-pressed="{"true" if ph["favorite"] else "false"}" '
                  f'title="{"Remove from Favourites (F)" if ph["favorite"] else "Add to Favourites (F)"}">★</button><button onclick="albPick([{phid}])">{ic("albums", 16)}<span>Add to album…</span></button>' if not ph["missing_since"] else "") +
               f'<button onclick="metaEdit([{phid}])" title="Change when and where it was taken, or add a caption">{ic("pen", 16)}Edit</button>'
               + (f'<button id="ptrash" class="danger" onclick="trAdd([{phid}])" title="Hide it from Whoto. The file stays until you delete it in Trash (Delete key)">{ic("trash", 16)}<span>Move to Trash</span></button>'
                  if not ph["missing_since"] else "") + more +
               f'<span id="fselbar" class="fselbar"></span><span class="muted">Click faces to select them · right-click for more · scroll to zoom</span></div>')

        # --- people
        rows = []
        for f in faces:
            nm = f["name"]
            who = (f'<a href="/p/{f["person_id"]}">{escape(nm)}</a>' if nm else
                   f'<a href="/p/{f["person_id"]}" class="muted">Not named yet</a>' if f["person_id"] else '<span class="muted">Not in a group</span>')
            state_ = ('<span class="pok" title="You said this is them">✓ Confirmed</span>' if f["pinned"] and nm else
                      f'<button class="sm" onclick="faceAct(\'confirm\',{f["id"]},{f["person_id"]})" title="Yes, this is {escape(nm)}">✓ Yes</button>'
                      if nm else "")
            rows.append(f'<div class="pperson" data-fid="{f["id"]}"><img src="/face/{f["id"]}.jpg" alt="" loading="lazy">'
                        f'<div class="ppn">{who}{"" if f["pinned"] or not nm else "<span class=muted> · guessed by Whoto</span>"}</div>'
                        f'{state_}<button class="sm" onclick="faceAct(\'name\',{f["id"]},{f["person_id"] or "null"})" '
                        f'title="{"Someone else? " if nm else ""}Say who this is">{"Not them?" if nm else "Name…"}</button></div>')
        named = []
        for f in faces:
            if f["name"] and f["person_id"] not in [x[0] for x in named]:
                named.append((f["person_id"], f["name"]))
        tog = ""
        if len(named) >= 2:
            tog = (f'<a class="plink" href="/photos?{"&".join(f"who={x[0]}" for x in named[:5])}">{ic("venn", 15)}'
                   f'Other photos with {escape(", ".join(x[1] for x in named[:-1]))} and {escape(named[-1][1])} together</a>')
        people = (f'<section><h3>People <span class="muted">{nf}</span></h3>' + "".join(rows) + tog + '</section>' if nf else
                  '<section><h3>People</h3><p class="muted">No faces found. <b>Find more faces</b> looks again more closely, '
                  'or <b>Add a face</b> to draw one.</p></section>')

        # --- when
        taken = ph["taken"]
        day = taken[:10] if taken and re.match(r"\d{4}-\d\d-\d\d", taken) else None
        sameday = d.execute("SELECT id, taken FROM photos WHERE missing_since IS NULL AND taken >= ? AND taken < ? ORDER BY taken, id",
                            (day, day + "~")).fetchall() if day else []
        ed = metadata.edit_of(d, phid) or {}
        said = lambda k, was: f'<p class="muted ewas"><span>Changed by you.</span> <span>The file says:</span> {was}</p>' if ed.get(k) else ""
        cap = (f'<section><h3>Caption</h3><p class="pcap notr">{escape(ed["caption"])}</p></section>' if ed.get("caption") else "")
        when = (cap + f'<section><h3>When</h3><p class="pbig">{escape(S.about(taken, ed.get("prec")))}</p>' + said("taken", f'<span>{escape(nice_date(ed.get("orig_taken")))}</span>')
                + ('<p class="muted ewas">This photo doesn’t say when it was taken: this is its file’s date.</p>' if ph["own_date"] == 0 and not ed.get("taken") else "")
                + (f'<a class="plink" href="/photos?when={day}">{ic("together", 15)}All {len(sameday):,} photos from that day</a>'
                   if len(sameday) > 1 else "") + '</section>')

        # --- where
        gp = d.execute("SELECT lat, lon, place FROM photo_gps WHERE photo_id=? AND lat IS NOT NULL", (phid,)).fetchone()
        where, near = "", []
        if gp:
            dl, dlo = 0.009, 0.009 / max(0.05, math.cos(math.radians(gp[0])))  # about 1 km
            cand = d.execute("SELECT g.photo_id, p.taken, g.lat, g.lon FROM photo_gps g JOIN photos p ON p.id=g.photo_id "
                             "WHERE p.missing_since IS NULL AND g.lat BETWEEN ? AND ? AND g.lon BETWEEN ? AND ? AND g.photo_id != ?",
                             (gp[0] - dl, gp[0] + dl, gp[1] - dlo, gp[1] + dlo, phid)).fetchall()
            near = sorted((r for r in cand if not (day and (r[1] or "").startswith(day))),
                          key=lambda r: (r[2] - gp[0]) ** 2 + ((r[3] - gp[1]) * math.cos(math.radians(gp[0]))) ** 2)
            where = (f'<section><h3>Where</h3><p class="pbig">{escape(gp["place"] or f"{gp[0]:.4f}, {gp[1]:.4f}")}</p>'
                     f'<div id="mini" class="minimap" title="Show on the big map"></div>{LEAFLET}'
                     f'<script>miniMap({gp[0]},{gp[1]},{phid})</script>'
                     f'<a class="plink" href="/photos?as=map&photo={phid}">{ic("map", 15)}Show on the map'
                     + (f' · {len(near):,} photos within 1 km on other days' if near else "") + '</a></section>')
        else:  # no location in the file: say so
            where = ('<section><h3>Where</h3><p class="muted">No location saved in this photo '
                     f'(the camera or phone didn’t record one).</p><button onclick="metaEdit([{phid}],\'place\')">{ic("map", 16)}Add a place…</button></section>')

        # --- camera and file
        exif, real = photo_exif(ph["path"])
        if real:
            exif.append(("Size", f"{real[0]:,} × {real[1]:,} pixels ({real[0] * real[1] / 1e6:.1f} MP)"
                         + (f" · {ph['size'] / 1e6:.1f} MB" if ph["size"] else "")))
        cam = ('<section><h3>Camera</h3><dl class="pdl">' + "".join(f'<dt>{k}</dt><dd>{escape(v)}</dd>' for k, v in exif)
               + '</dl></section>' if exif else "")
        sp = shown_path(ph["path"])
        cut = max(sp.rfind("/"), sp.rfind(chr(92)))  # D:\Photos\a.jpg or /home/me/a.jpg
        folder, fname = sp[:cut], sp[cut + 1:]
        filesec = (f'<section><h3>File</h3><p class="pfile"><b>{escape(fname)}</b><br><span class="path">{escape(folder)}</span></p>'
                   f'<button onclick="reveal({phid},this)" title="Open the folder with this photo selected">Show in folder</button></section>')

        # --- strips under the photo
        under = ""
        if len(sameday) > 1:
            i = next((k for k, r in enumerate(sameday) if r[0] == phid), 0)
            lo = max(0, min(i - 12, len(sameday) - 30))
            under += (f'<div class="shead"><h3>Same day</h3><span class="muted">{len(sameday):,} photos</span>'
                      f'<a href="/photos?when={day}">See all</a></div>' + photo_strip(sameday[lo:lo + 30], phid))
        if near:
            under += (f'<div class="shead"><h3>Nearby</h3><span class="muted">{len(near):,} photos within 1 km, other days</span>'
                      f'<a href="/photos?as=map&photo={phid}">Show on the map</a></div>' + photo_strip(near[:30]))

        gone = ""
        if ph["trashed"]:
            gone = (f'<div class="newnote">{ic("trash", 18)}<span><b>This photo is in Trash.</b> <span class="muted">Its file is still on your disk.</span></span>'
                    f'<button onclick="trBack([{phid}])">Restore</button><a class="btn" href="/trash">Open Trash</a></div>')
        elif ph["missing_since"] or not os.path.exists(ph["path"]):
            gone = ('<div class="newnote">' + ic("shield", 18) + '<span><b>This photo’s file can’t be found right now.</b> <span class="muted">Its faces and names '
                    'are kept. This is the small picture Whoto saved.</span></span><a class="btn" href="/missing">See what to do</a></div>')
        mine = S.albums_of(d, phid)
        albs = '<section><h3>Albums</h3><p class="palbs">' + "".join(f'<a href="/album/{a}">{ic("albums", 15)}<span class="notr">{escape(n)}</span></a>' for a, n in mine) + "</p></section>" if mine else ""
        body = (bar + gone + '<div class="pdet"><div class="pmain">'
                f'<div class="zwrap"><div class="stage" data-zoom data-id="{phid}"><img src="/img/{phid}.jpg" draggable="false">{boxes}</div></div>'
                + ('<div class="boxkey"><span><i class="k-named"></i>named</span><span><i class="k-guess"></i>guessed</span>'
                   '<span><i class="k-unnamed"></i>no name yet</span><span><i class="k-none"></i>no group</span></div>' if faces else '')
                + f'{under}</div><aside class="pinfo">{people}{when}{where}{albs}{cam}{filesec}</aside></div>'
                f'<script>photoNav({phid})</script>')
        return page(os.path.basename(ph["path"]), body)

    @app.route("/photos")
    def all_photos():
        """Every photo in the library (duplicates too: they're only left out when you say so), as a list, a calendar or a map."""
        d = db()
        f = S.Filter(d, request.args)
        if not f.phs:
            return page("Photos", '<h1>Photos</h1><p class="muted">No photos yet: add a folder on <a href="/folders">Folders</a>.</p>', "photos")
        if f.album and f.view == "grid":  # an album has its own page
            return redirect(f.url())
        if f.view != "grid":
            return S.map_page(f) if f.view == "map" else S.calendar_page(f)
        n, body = S.photo_list(f)
        fav = "favorite" in f.now
        if fav and not n and len(f.parts) == 1:
            body = (f'<div class="svend"><div class="trnone">{ic("star", 30)}</div><h2>No favourites yet</h2><p>Point at a photo and click its star, or press F when it’s open. '
                    'Favourites are never cleaned up on their own.</p><a class="btn pri" href="/photos">Go to your photos</a></div>')
        return page("Favourites" if fav else "Photos", S.photo_head(f, n) + body, "favs" if fav else "photos")

    @app.route("/unreadable")
    def unreadable():
        """The files that couldn't be opened, and why."""
        d = db()

        def why(err, size):
            if not size:
                return "The file is empty."
            if "truncated" in err or "broken data" in err:
                return "Part of the picture is missing: the file is damaged."
            if "cannot identify" in err or "Unsupported" in err:
                return "This isn’t really a photo, or it’s badly damaged."
            return f'<span>Whoto couldn’t open it:</span> <span class="notr">{escape(err[:200])}</span>'
        rows = d.execute("SELECT id, path, size, error FROM photos WHERE error IS NOT NULL AND missing_since IS NULL ORDER BY path").fetchall()
        lst = "".join(f'<div class="erow"><div class="echg"><b class="notr">{escape(os.path.basename(r["path"]))}</b>'
                      f'<div class="muted notr">{escape(shown_path(os.path.dirname(r["path"])))} · {(r["size"] or 0) / 1024:,.0f} KB</div><div>{why(r["error"], r["size"])}</div></div>'
                      f'<button onclick="reveal({r["id"]},this)">Show in folder</button></div>' for r in rows)
        return page("Files that can’t be opened", '<a class="crumb" href="/photos">‹ Photos</a><h1>Files that can’t be opened</h1>'
                    '<p class="muted">Try opening one in another program. If it opens there, save it again as a JPEG. If you have a good copy, put it in the same place: '
                    'the next scan reads it.</p>' + (f'<div class="elist">{lst}</div>' if rows else '<p class="muted">Every photo can be opened. 🎉</p>'), "photos")

    # ---- one photo: look again for faces, or add one by hand
    @app.post("/api/photo/<int:phid>/findfaces")
    def photo_findfaces(phid):
        d = db()
        try:
            ids, back, err = find_more_faces(d, phid, models_dir)
        except Exception as e:
            return jsonify(error=f"Couldn't check the photo: {e}")
        if err:
            return jsonify(error=err)
        d.commit()
        n = len(ids)
        was = ("" if not back else " (deleted before, now back)" if back == n else f" ({back} of them deleted before, now back)")
        return jsonify(ok=True, n=n, back=back, label=(f"Found {n} more face{'s' if n != 1 else ''}{was}. Right-click one to name it."
                                            if n else "No more faces found in this photo. You can draw one with Add a face."))

    @app.post("/api/photo/<int:phid>/addface")
    def photo_addface(phid):
        d = db()
        b = body()
        box = [float(x) for x in b.get("box", [])]
        if len(box) != 4:
            return jsonify(error="Drag a box around the face.")
        x1, y1, x2, y2 = min(box[0], box[2]), min(box[1], box[3]), max(box[0], box[2]), max(box[1], box[3])
        pid = person_by_name(d, b["name"]) if b.get("name") else None
        try:
            fid, err = add_face_by_hand(d, phid, [max(0, x1), max(0, y1), min(1, x2), min(1, y2)], models_dir, pid)
        except Exception as e:
            return jsonify(error=f"Couldn't add the face: {e}")
        if err:
            d.rollback()
            return jsonify(error=err)
        d.commit()
        return jsonify(ok=True, id=fid, label=f"Added a face of {b['name']}" if b.get("name") else "Added a face")

    @app.post("/api/photo/<int:phid>/reveal")
    def reveal(phid):
        r = db().execute("SELECT path FROM photos WHERE id=?", (phid,)).fetchone()
        if not r:
            abort(404)
        err = reveal_in_folder(r["path"])
        return jsonify(error=err) if err else jsonify(ok=True)

    def _photo_row(phid):
        r = db().execute("SELECT path, mtime, size FROM photos WHERE id=?", (phid,)).fetchone()
        if not r:
            abort(404)
        return r

    def _thumb_file(r):
        # named after the file itself (path, time, size), not the photo number, which another library reuses
        return cache / (hashlib.sha1(f"{wsl_form(r['path'])}|{int(r['mtime'])}|{r['size']}".encode()).hexdigest()[:24] + ".jpg")

    S.thumb_file = _thumb_file

    def _jpeg(path, side):
        im, _ = open_rgb(path, side)
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=85)
        return buf.getvalue()

    # Image URLs only carry a photo/face number, and numbers are reused when a library is rebuilt or another
    # library is opened. So the browser must check back each time (ETag -> a cheap "304 not changed")
    # instead of trusting a cached copy, which could show a different photo than the one that opens.
    def _tag(*parts):
        return "-".join(str(x) for x in (lib_tag, *parts))

    def _cached(tag, make):
        if request.if_none_match.contains(tag):
            r = Response(status=304)
        else:
            try:
                r = Response(make(), mimetype="image/jpeg")
            except Exception:
                abort(404)
        r.set_etag(tag)
        r.headers["Cache-Control"] = "no-cache"
        return r

    @app.route("/thumb/<int:phid>.jpg")
    def thumb(phid):
        r = _photo_row(phid)
        f = _thumb_file(r)
        if not f.exists() and not os.path.exists(r["path"]):  # a small picture made earlier still shows; else the biggest face
            t = db().execute("SELECT b.thumb FROM faces f JOIN face_blobs b ON b.id=f.id WHERE f.photo_id=? AND b.thumb IS NOT NULL "
                             "ORDER BY f.px DESC LIMIT 1", (phid,)).fetchone()
            if not t:
                abort(404)
            return _cached(_tag("tf", phid, int(r["mtime"])), lambda: t[0])
        def make():
            if not f.exists():
                data = _jpeg(r["path"], gallery.USUAL)
                tmp = f.with_name(f"{f.name}.{threading.get_ident()}.part")  # whole or not at all: two pages may ask at once
                try:
                    tmp.write_bytes(data)
                    tmp.replace(f)
                except OSError:  # a full disk, or it's being read just now: shown anyway
                    tmp.unlink(missing_ok=True)
                return data
            return f.read_bytes()

        def small():  # for the contact sheet: hundreds on one screen
            from PIL import Image
            im, buf = Image.open(io.BytesIO(make())), io.BytesIO()
            im.thumbnail((gallery.SMALL, gallery.SMALL))
            im.save(buf, "JPEG", quality=80)
            return buf.getvalue()
        want = request.args.get("s")
        if want == "s":
            return _cached(_tag("ts", phid, int(r["mtime"]), r["size"]), small)
        if want == "l" and os.path.exists(r["path"]):  # not kept on disk: only for photos shown big (the browser keeps them)
            return _cached(_tag("tl", phid, int(r["mtime"]), r["size"]), lambda: _jpeg(r["path"], gallery.LARGE))
        return _cached(_tag("t", phid, int(r["mtime"]), r["size"]), make)

    recent, rlock = OrderedDict(), threading.Lock()  # the last viewer photos, so going back is instant

    @app.route("/img/<int:phid>.jpg")
    def img(phid):
        """The photo for the viewer; ?full=1: at full size, for zooming in."""
        r = _photo_row(phid)
        if not os.path.exists(r["path"]):  # missing, or its drive isn't connected: the small picture, if there is one
            f = _thumb_file(r)
            return _cached(_tag("s", phid, int(r["mtime"]), r["size"]), f.read_bytes)
        full = request.args.get("full") == "1"
        tag = _tag("I" if full else "i", phid, int(r["mtime"]), r["size"])

        def make():
            with rlock:
                if tag in recent:
                    recent.move_to_end(tag)
                    return recent[tag]
            data = _jpeg(r["path"], 8000 if full else 1800)
            with rlock:
                recent[tag] = data
                while len(recent) > 30 or sum(len(v) for v in recent.values()) > 120_000_000:
                    recent.popitem(last=False)
            return data
        return _cached(tag, make)

    @app.route("/api/photo/<int:phid>")
    def photo_info(phid):
        """For the photo viewer: date, file and the people in the photo."""
        d = db()
        ph = d.execute("SELECT path, taken, favorite FROM photos WHERE id=?", (phid,)).fetchone()
        if not ph:
            abort(404)
        faces = [{"id": f["id"], "x1": f["x1"], "y1": f["y1"], "x2": f["x2"], "y2": f["y2"], "pid": f["person_id"],
                  "name": f["name"] or ("Unnamed" if f["person_id"] else None), "conf": f["pinned"]}
                 for f in d.execute("SELECT f.id, f.x1, f.y1, f.x2, f.y2, f.person_id, f.pinned, p.name FROM faces f "
                                    "LEFT JOIN persons p ON p.id=f.person_id WHERE photo_id=?", (phid,))]
        pl = d.execute("SELECT place FROM photo_gps WHERE photo_id=?", (phid,)).fetchone()
        e = metadata.edit_of(d, phid) or {}
        return jsonify(favorite=bool(ph["favorite"]), albums=S.albums_of(d, phid), path=ph["path"], file=os.path.basename(ph["path"]), taken=ph["taken"], faces=faces,
                       place=pl[0] if pl else None, about=S.about(ph["taken"], e["prec"]) if e.get("prec") else "", caption=e.get("caption") or "")

    @app.route("/face/<int:fid>.jpg")
    def face(fid):
        r = db().execute("SELECT photo_id, x1, y1 FROM faces WHERE id=?", (fid,)).fetchone()
        if not r:
            abort(404)
        def make():
            t = db().execute("SELECT thumb FROM face_blobs WHERE id=?", (fid,)).fetchone()
            t = t and t["thumb"]
            if not t:
                raise ValueError("no thumbnail")
            return t
        return _cached(_tag("f", fid, r["photo_id"], round(r["x1"], 4), round(r["y1"], 4)), make)
