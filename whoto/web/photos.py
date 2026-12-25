"""Photos, a photo's page, photos without people, and the pictures themselves (thumbnails, faces)."""

import hashlib
import io
import math
import os
import re
from contextlib import closing
from urllib.parse import quote, urlencode

import numpy as np
from werkzeug.datastructures import MultiDict

from .. import metadata
from ..copies import copy_sets
from ..db import face_data, open_db, person_by_name
from ..images import open_rgb
from ..paths import reveal_in_folder, shown_path, wsl_form
from ..places import nice_date, photo_exif
from ..scan import add_face_by_hand, find_more_faces
from ..search import Query
from . import gallery
from .icons import ic


def register(app, S):
    """Add these pages to the app. S: what the pages share (shared.build)."""
    from flask import abort, jsonify, request, Response
    from markupsafe import escape
    import threading
    from collections import OrderedDict
    _in, body, by_time, cache, COPIES, copies_key, db, db_path = S._in, S.body, S.by_time, S.cache, S.COPIES, S.copies_key, S.db, S.db_path
    LEAFLET, memo, models_dir, month_of, page, per_arg = S.LEAFLET, S.memo, S.models_dir, S.month_of, S.page, S.per_arg
    pg_arg, photo_grid, photo_order = S.pg_arg, S.photo_grid, S.photo_order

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
        faces = d.execute("SELECT f.*, p.name, p.hidden FROM faces f LEFT JOIN persons p ON p.id=f.person_id "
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
               f'<button onclick="metaEdit([{phid}])" title="Change when and where it was taken, or add a caption">{ic("pen", 16)}Edit</button>{more}'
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
            tog = (f'<a class="plink" href="/together?ids={",".join(str(x[0]) for x in named)}">{ic("venn", 15)}'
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
                + (f'<a class="plink" href="/calendar?d={day}">{ic("together", 15)}All {len(sameday):,} photos from that day</a>'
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
                     f'<a class="plink" href="/places?photo={phid}">{ic("map", 15)}Show on the map'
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
        copies = ""
        if COPIES["state"] == "done" and COPIES["key"] == copies_key(d):
            skip = {tuple(r) for r in d.execute("SELECT a, b FROM not_copies")}
            for kind, ms in copy_sets(COPIES["pairs"], skip):
                if phid in ms:
                    others = _in(d, "SELECT id, path, width, height FROM photos WHERE id IN (?)", [m for m in ms if m != phid])
                    copies = (f'<div class="pcopies"><b>{"Copies" if kind == "same" else "Nearly the same shot"} elsewhere:</b>'
                              + "".join(f'<div class="pcopy"><a href="/photo/{o["id"]}"><img src="/thumb/{o["id"]}.jpg" alt=""></a>'
                                        f'<span class="path">{escape(shown_path(o["path"]))}</span>'
                                        f'<button class="sm" onclick="api(\'/api/copies/leaveout\',{{sets:[{{keep:{phid},drop:[{o["id"]}]}}]}})" '
                                        f'title="Keep this photo; leave that one out of Whoto (the file isn\'t touched; Undo brings it back)">'
                                        f'Leave out that one</button></div>' for o in others) + '</div>')
                    break
        filesec = (f'<section><h3>File</h3><p class="pfile"><b>{escape(fname)}</b><br><span class="path">{escape(folder)}</span></p>'
                   f'<button onclick="reveal({phid},this)" title="Open the folder with this photo selected">Show in folder</button>'
                   f'{copies}</section>')

        # --- strips under the photo
        under = ""
        if len(sameday) > 1:
            i = next((k for k, r in enumerate(sameday) if r[0] == phid), 0)
            lo = max(0, min(i - 12, len(sameday) - 30))
            under += (f'<div class="shead"><h3>Same day</h3><span class="muted">{len(sameday):,} photos</span>'
                      f'<a href="/calendar?d={day}">See all</a></div>' + photo_strip(sameday[lo:lo + 30], phid))
        if near:
            under += (f'<div class="shead"><h3>Nearby</h3><span class="muted">{len(near):,} photos within 1 km, other days</span>'
                      f'<a href="/places?photo={phid}">Show on the map</a></div>' + photo_strip(near[:30]))

        gone = ""
        if ph["missing_since"] or not os.path.exists(ph["path"]):
            gone = ('<div class="newnote">' + ic("shield", 18) + '<span><b>This photo’s file can’t be found right now.</b> <span class="muted">Its faces and names '
                    'are kept. This is the small picture Whoto saved.</span></span><a class="btn" href="/missing">See what to do</a></div>')
        body = (bar + gone + '<div class="pdet"><div class="pmain">'
                f'<div class="zwrap"><div class="stage" data-zoom data-id="{phid}"><img src="/img/{phid}.jpg" draggable="false">{boxes}</div></div>'
                + ('<div class="boxkey"><span><i class="k-named"></i>named</span><span><i class="k-guess"></i>guessed</span>'
                   '<span><i class="k-unnamed"></i>no name yet</span><span><i class="k-none"></i>no group</span></div>' if faces else '')
                + f'{under}</div><aside class="pinfo">{people}{when}{where}{cam}{filesec}</aside></div>'
                f'<script>photoNav({phid})</script>')
        return page(os.path.basename(ph["path"]), body)

    NOPEOPLE = "p.nfaces=0 AND p.error IS NULL AND p.missing_since IS NULL"

    # what the filter on Photos can ask besides people, places and dates themselves: {name in the address: {value: what it says}}
    FILTERS = {"faces": {"named": "People you named", "unnamed": "Only people without a name", "any": "Any face", "none": "No faces"},
               "place": {"yes": "With a location", "no": "Without a location"},
               "date": {"yes": "With its own date", "no": "Only the file’s date", "none": "No date"},
               "caption": {"yes": "With a caption", "no": "Without a caption"}}
    # its four parts, and what in the address belongs to each
    PARTS = {"people": ("who", "alone", "faces"), "places": ("at", "place"), "dates": ("when", "date"), "more": ("caption",)}

    def everything(d):
        """Every photo that can be shown, newest first."""
        po = photo_order(d)

        def make():
            ids = po["ids"][np.argsort(po["rank"], kind="stable")]  # rank: place when sorted newest first, undated last
            ids = ids[np.isin(ids, po["good"])]  # files that can't be opened (damaged, or not really photos) have nothing to show
            return [{"id": int(i), "taken": po["taken"].get(int(i))} for i in ids.tolist()]
        return memo(("allphotos", len(po["ids"])), make)

    class Filter:
        """The filter in the address, over all photos."""

        def __init__(self, d, args):
            self.d, self.phs = d, everything(d)

            def make():
                phs = self.phs
                ids = np.array([r["id"] for r in phs], np.int64)
                fd, person = face_data(d), S.state(d)[0]
                named = np.array([r[0] for r in d.execute("SELECT id FROM persons WHERE name IS NOT NULL AND hidden=0")], np.int64)
                in_ = lambda q: np.isin(ids, np.array([r[0] for r in d.execute(q)], np.int64))
                face, who = np.isin(ids, fd["photo"]), np.isin(ids, fd["photo"][np.isin(person, named)])
                place, cap = in_("SELECT photo_id FROM photo_gps WHERE lat IS NOT NULL"), in_("SELECT photo_id FROM photo_edits WHERE caption<>''")
                none = np.array([not month_of(r) for r in phs], bool)
                guess = in_("SELECT id FROM photos WHERE own_date=0") & ~in_("SELECT photo_id FROM photo_edits WHERE taken IS NOT NULL") & ~none
                wait = d.execute("SELECT COUNT(*) FROM photos WHERE own_date IS NULL AND missing_since IS NULL AND error IS NULL").fetchone()[0]
                return ids, {("faces", "named"): who, ("faces", "unnamed"): face & ~who, ("faces", "any"): face, ("faces", "none"): ~face,
                             ("place", "yes"): place, ("place", "no"): ~place, ("date", "yes"): ~guess & ~none, ("date", "no"): guess, ("date", "none"): none,
                             ("caption", "yes"): cap, ("caption", "no"): ~cap}, wait
            self.ids, self.fits, self.wait = memo(("photofacts", len(self.phs)), make)
            self.q = Query()
            self.mine, _ = S.add_filters(d, self.q, MultiDict([(k, v) for k in ("who", "at", "when", "alone") for v in args.getlist(k)]))
            self.now = {k: v for k in FILTERS if (v := args.get(k)) in FILTERS[k]}
            if self.q.people:
                self.now.pop("faces", None)
            if self.q.places:
                self.now.pop("place", None)
            self.on = {p: [k for k, _ in self.mine if k in keys] + [k for k in self.now if k in keys] for p, keys in PARTS.items()}
            self.masks = {p: self.part(p) for p in PARTS}

        def part(self, p):
            """Which photos one part of the filter lets through."""
            q, m = Query(), np.ones(len(self.phs), bool)
            if p == "people":
                q.people, q.only = self.q.people, self.q.only
            elif p == "places":
                q.places = self.q.places
            elif p == "dates":
                q.start, q.end, q.months = self.q.start, self.q.end, self.q.months
            if q.people or q.places or q.start or q.end or q.months:
                m &= np.isin(self.ids, np.array(S.matching(self.d, q), np.int64))
            for k in PARTS[p]:
                if k in self.now:
                    m &= self.fits[k, self.now[k]]
            return m

        def rest(self, *skip):
            return np.logical_and.reduce([np.ones(len(self.phs), bool)] + [m for p, m in self.masks.items() if p not in skip])

        def url(self, without=()):
            a = [(k, v) for k, v in [*self.mine, *self.now.items()] if k not in without]
            return "/photos" + ("?" + urlencode(a, quote_via=quote) if a else "")

        def chips(self):
            said = {p: [] for p in PARTS}
            for kind, label, v in self.q.found:
                if kind in ("person", "place"):
                    said["people" if kind == "person" else "places"].append(f'<span class="notr">{escape(label)}</span>')
                else:
                    said["dates"].append(f"<span>{S.part_label(self.q, kind, label, v)}</span>")
            if self.q.only:
                said["people"].append("<span>No one else</span>")
            for p, keys in PARTS.items():
                said[p] += [f"<span>{FILTERS[k][self.now[k]]}</span>" for k in keys if k in self.now]
            out = ""
            for p, (icon, name) in {"people": ("people", "People"), "places": ("map", "Places"), "dates": ("calendar", "Date"), "more": ("sliders", "Filters")}.items():
                on = said[p]
                text = ", ".join(on[:2]) + (f" +{len(on) - 2}" if len(on) > 2 else "") if on else f"<span>{name}</span>"
                out += (f'<span class="fchip{" on" if on else ""}" data-part="{p}"><button type="button" class="fb" aria-haspopup="dialog" title="{name}">{ic(icon, 16)}'
                        f'<span class="ft">{text}</span></button>'
                        + (f'<a class="x" title="Clear" href="{escape(self.url(PARTS[p]))}">×</a>' if on else "") + "</span>")
            return out + ('<a class="nclr" href="/photos">Clear all</a>' if sum(map(bool, said.values())) > 1 else "")

    @app.route("/api/photos/facets")
    def photo_facets():
        """What the filter's windows offer, each with how many photos it would leave."""
        d = db()
        f = Filter(d, request.args)
        count = lambda k, p: {v: int((f.rest(p) & f.fits[k, v]).sum()) for v in FILTERS[k]}
        # people: with those picked already
        fd, person = face_data(d), S.state(d)[0]
        left = f.ids[f.rest("people") & np.isin(f.ids, np.array(S.matching(d, _people(f.q)), np.int64))] if f.q.people else f.ids[f.rest("people")]
        names = {r["id"]: r["name"] for r in d.execute("SELECT id, name FROM persons WHERE name IS NOT NULL AND hidden=0")}
        m = np.isin(person, np.array(list(names), np.int64)) & np.isin(fd["photo"], left)
        pairs = np.unique(np.stack([person[m], fd["photo"][m]], 1), axis=0) if m.any() else np.zeros((0, 2), np.int64)
        n = dict(zip(*(x.tolist() for x in np.unique(pairs[:, 0], return_counts=True))))
        picked = list(f.q.people)
        covers = S.pick_covers(d, list(names))
        who = [[i, names.get(i) or "", covers.get(i), n.get(i, 0)] for i in picked + sorted((i for i in names if i not in picked and n.get(i)), key=lambda i: (-n[i], names[i]))]
        # places
        left, np_ = set(f.ids[f.rest("places")].tolist()), {}
        for pid, place in d.execute("SELECT photo_id, place FROM photo_gps WHERE place IS NOT NULL AND lat IS NOT NULL"):
            if pid in left:
                for x in set(place.removeprefix("Near ").split(", ")):
                    np_[x] = np_.get(x, 0) + 1
        years = {}
        for r, ok in zip(f.phs, f.rest("dates").tolist()):
            if ok and month_of(r):
                years[r["taken"][:4]] = years.get(r["taken"][:4], 0) + 1
        return jsonify(total=int(f.rest().sum()), who=who, picked=picked, alone=f.q.only, faces=count("faces", "people"),
                       places=sorted(np_.items(), key=lambda x: (-x[1], x[0])), at=f.q.places, place=count("place", "places"),
                       years=sorted(years.items(), reverse=True), date=count("date", "dates"), caption=count("caption", "more"), now=f.now)

    def _people(q):
        x = Query()
        x.people = q.people
        return x

    @app.route("/photos")
    def all_photos():
        """Every photo in the library, newest first (duplicates too: they're only left out when you say so)."""
        d = db()
        f = Filter(d, request.args)
        every, all_ = len(f.phs), len(photo_order(d)["ids"])
        if not every:
            return page("Photos", '<h1>Photos</h1><p class="muted">No photos yet: add a folder on <a href="/folders">Folders</a>.</p>', "photos")
        base, phs = f.url(), f.phs
        if base != "/photos":
            phs = [r for r, x in zip(phs, f.rest().tolist()) if x]
        phs, old = by_time(phs)
        n = lambda k, v: int(f.fits[k, v].sum())
        line = lambda href, name, val: f'<a href="{href}"><span>{name}</span><b>{val}</b></a>'
        info = ('<details class="more pinfo_"><summary title="About these photos">ⓘ</summary><div class="menu pinf"><b>Library information</b>'
                + line("/photos", "Photos you can see", f"{every:,}")
                + (line("/photos?date=none", "No date", f'{n("date", "none"):,}') if n("date", "none") else "")
                + (line("/photos?date=no", "Only the file’s date", f'{n("date", "no"):,}') if n("date", "no") else "")
                + (f'<p class="muted">Whoto is still checking the dates of {f.wait:,} photos.</p>' if f.wait else "")
                + (line("/unreadable", "Files that can’t be opened", f"{all_ - every:,}") if all_ > every else "")
                + line("/copies", "Duplicates", "<span>Included</span>") + "</div></details>")
        head = (f'<div class="phead"><h1>Photos</h1><span class="pcount"><b>{len(phs):,}</b>' + (f' <span>of {every:,}</span>' if base != "/photos" else "") + f"</span>{info}</div>")
        body = head + (photo_grid(phs, pg_arg(), per_arg("photos"), base, old, chips=f.chips()) if phs else
                       f'<div class="pbar">{f.chips()}</div><p class="muted">No photos fit all of these.</p>')
        return page("Photos", body, "photos")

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
        return page("Files that can’t be opened", '<a class="crumb" href="/photos">← Photos</a><h1>Files that can’t be opened</h1>'
                    '<p class="muted">Try opening one in another program. If it opens there, save it again as a JPEG. If you have a good copy, put it in the same place: '
                    'the next scan reads it.</p>' + (f'<div class="elist">{lst}</div>' if rows else '<p class="muted">Every photo can be opened. 🎉</p>'), "photos")

    @app.route("/nopeople")
    def nopeople():
        d = db()
        phs = memo("nopeople", lambda: [{"id": r[0], "taken": r[1]} for r in d.execute(
            f"SELECT p.id, p.taken FROM photos p WHERE {NOPEOPLE} ORDER BY p.taken IS NULL, p.taken DESC, p.id DESC")])
        phs, old = by_time(phs)
        body = ('<h1>Photos without people</h1>'
                f'<p class="muted">{len(phs):,} photos where Whoto found no faces: places, things, screenshots … '
                'Some may have people it missed: small, far away, turned away or in the dark. '
                'To check one, open it and click <b>Find more faces</b>, or draw a box with <b>Add a face</b>. '
                'They still show on <a href="/places">Places</a> and on the day pages.</p>'
                + (photo_grid(phs, pg_arg(), per_arg("photos"), "/nopeople", old) if phs else ""))
        return page("Photos without people", body)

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
                f.write_bytes(_jpeg(r["path"], gallery.USUAL))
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
        ph = d.execute("SELECT path, taken FROM photos WHERE id=?", (phid,)).fetchone()
        if not ph:
            abort(404)
        faces = [{"id": f["id"], "x1": f["x1"], "y1": f["y1"], "x2": f["x2"], "y2": f["y2"], "pid": f["person_id"],
                  "name": f["name"] or ("Unnamed" if f["person_id"] else None), "conf": f["pinned"]}
                 for f in d.execute("SELECT f.id, f.x1, f.y1, f.x2, f.y2, f.person_id, f.pinned, p.name FROM faces f "
                                    "LEFT JOIN persons p ON p.id=f.person_id WHERE photo_id=?", (phid,))]
        pl = d.execute("SELECT place FROM photo_gps WHERE photo_id=?", (phid,)).fetchone()
        e = metadata.edit_of(d, phid) or {}
        return jsonify(path=ph["path"], file=os.path.basename(ph["path"]), taken=ph["taken"], faces=faces,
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
