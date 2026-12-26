"""Favourite photos and albums: the star on a photo, the albums and their pages, and what asks before one of these photos is taken away."""

import calendar
import re
from urllib.parse import urlencode

from .. import albums as A
from .icons import ic

PINNED = 5  # this many in the menu
SORTS = {"": "Recently updated", "az": "By name", "photos": "Newest photos"}


def register(app, S):
    """Add these pages to the app. S: what the pages share (shared.build)."""
    from flask import abort, jsonify, redirect, request
    from markupsafe import escape
    _in, body, db, done, memo, page, snapshot = S._in, S.body, S.db, S.done, S.memo, S.page, S.snapshot
    photos = lambda n: f"{n:,} photo{'s' if n != 1 else ''}"
    GONE = "These photos aren’t in the library any more. Reload the page."
    NOALBUM = "That album isn’t there any more. Reload the page."

    # ---- what the other pages ask
    def starred(d):
        return memo("starred", lambda: A.favourites(d))

    def in_albums(d):
        return memo("inalbums", lambda: A.in_albums(d))

    def protected(d):
        """The photos that Clean up never marks on its own."""
        return memo("protected", lambda: starred(d) | in_albums(d))

    def star(d, i):
        """The star on a photo that has one. (The empty ones are put on by favourites.js when you point at a photo.)"""
        return ('<button type="button" class="pstar on" aria-pressed="true" title="Remove from Favourites" aria-label="Remove from Favourites">★</button>'
                if i in starred(d) else "")

    def albums_of(d, i):
        """[(number, name)] of the albums this photo was put into."""
        return [tuple(r) for r in d.execute("SELECT b.id, b.name FROM album_photos a JOIN albums b ON b.id=a.album_id WHERE a.photo_id=? ORDER BY b.name COLLATE NOCASE", (i,))]

    def ask_first(d, ids, forever=False):
        """Before photos go: None, or the question the page has to ask when some of them are protected (apiq in face-menu.js asks
        it, and sends the same again with sure: true). forever: they leave the library, not only to Trash."""
        ids = set(ids)
        if body().get("sure") is True or not ids & protected(d):
            return None
        there = ids & in_albums(d)
        names = {}
        for a, name in _in(d, "SELECT DISTINCT b.id, b.name FROM album_photos a JOIN albums b ON b.id=a.album_id WHERE a.photo_id IN (?)", there):
            names[a] = name
        return jsonify(ask={"n": len(ids), "favs": len(ids & starred(d)), "inalbums": len(there), "nalbums": len(names),
                            "albums": sorted(names.values(), key=str.casefold)[:6], "forever": forever})

    def every_album(d):
        """All albums: number, name, description, kind, pinned, updated, how many photos, from when to when, and their picture."""
        def make():
            have, out = A.summary(d), []
            starry = starred(d)
            for r in d.execute(f"SELECT {A.COLS} FROM albums ORDER BY updated_at DESC, id DESC"):
                s = have.get(r["id"]) or {"n": 0, "first": None, "last": None, "cover": None}
                if r["kind"] == "smart":
                    f = rule(d, r["filter_json"])
                    s |= {"parts": f.parts if f else [], "lost": not f, "ids": [x["id"] for x in f.rows()] if f else []}
                    when = [x["taken"] for x in f.rows() if x["taken"] and x["taken"][:4].isdigit()] if f else []
                    s |= {"n": len(s["ids"]), "first": when[-1] if when else None, "last": when[0] if when else None, "cover": smart_cover(d, s["ids"], r["cover_photo_id"], starry)}
                out.append({"id": r["id"], "name": r["name"], "about": r["description"], "kind": r["kind"], "pinned": r["pinned"], "updated": r["updated_at"], **s})
            return out
        return memo("albums", make)

    def rule(d, filter_json):
        """The filter of a smart album; None when it can't be asked any more (its person is gone, or nothing is from that place):
        then nothing fits, rather than everything."""
        parts = A.parts_of(filter_json)
        f = S.Filter(d, parts) if parts else None
        return f if f and len(f.parts) == len(parts) else None

    def smart_cover(d, ids, chosen, starry):
        if not ids:
            return None
        there = set(ids)
        if chosen in there:
            return chosen
        few = sorted(there & starry)[:300] or sorted(ids)[:300]  # the ones that came first: the picture doesn't change with every scan
        info = {r[0]: ((r[1] or 0) not in range(1, 9), (r[2] or 0) < (r[3] or 0), r[0]) for r in _in(d, "SELECT id, nfaces, width, height FROM photos WHERE id IN (?)", few)}
        return min(info, key=info.get)

    def album(d, i):
        """One of them, or None."""
        return next((a for a in every_album(d) if a["id"] == i), None) if isinstance(i, int) else None

    def album_ids(d, i):
        """The photos of an album (also those that can't be seen now)."""
        a = album(d, i)
        if a and a["kind"] == "smart":
            return a["ids"]
        return memo(("album", i), lambda: [r[0] for r in d.execute("SELECT photo_id FROM album_photos WHERE album_id=? ORDER BY added_at DESC, photo_id DESC", (i,))])

    def pinned_albums(d):
        return memo("pinned", lambda: [tuple(r) for r in d.execute("SELECT id, name, kind FROM albums WHERE pinned=1 ORDER BY name COLLATE NOCASE LIMIT ?", (PINNED,))])

    S.starred, S.in_albums, S.protected, S.star, S.ask_first, S.albums_of = starred, in_albums, protected, star, ask_first, albums_of
    S.every_album, S.album, S.album_ids, S.pinned_albums = every_album, album, album_ids, pinned_albums

    def numbers(b, k="ids"):
        """The numbers asked for, or None when it isn't a list of them."""
        ids = b.get(k)
        return ids if isinstance(ids, list) and ids and all(type(i) is int for i in ids) else None

    def finish(d, step, label, **more):
        snap = snapshot(d, with_faces=False)
        snap["albums"] = step
        return done(d, snap, label, **more)

    # ---- favourites
    @app.post("/api/photos/favorite")
    def photos_favorite():
        """ids, favorite (true or false: what it should be, so asking twice changes nothing)."""
        d, b = db(), body()
        ids, on = numbers(b), b.get("favorite")
        if ids is None or type(on) is not bool:
            return jsonify(error=GONE), 400
        found = sum(1 for _ in _in(d, "SELECT id FROM photos WHERE missing_since IS NULL AND id IN (?)", sorted(set(ids))))
        if not found:
            return jsonify(error=GONE)
        snap = snapshot(d, with_faces=False)
        snap["favs"] = A.set_favourite(d, ids, on)
        n = len(snap["favs"])
        if not n:
            return jsonify(ok=True, n=0, favorite=on)
        label = ("Added to Favourites" if on else "Removed from Favourites") if n == 1 else f"Added {photos(n)} to Favourites" if on else f"Removed {photos(n)} from Favourites"
        return done(d, snap, label, n=n, favorite=on)

    @app.post("/api/photos/marks")
    def photos_marks():
        """Of these photos: how many have a star, and how many are in each album ({album: how many})."""
        d, ids = db(), set(numbers(body()) or [])
        has = {}
        for a, _ in _in(d, "SELECT album_id, photo_id FROM album_photos WHERE photo_id IN (?)", sorted(ids)):
            has[a] = has.get(a, 0) + 1
        return jsonify(n=len(ids), favs=len(ids & starred(d)), albums=has)

    # ---- albums: what changes them
    @app.get("/api/albums")
    def api_albums():
        return jsonify([{k: v for k, v in a.items() if k not in ("ids", "parts")} for a in every_album(db())])

    def asked(d, b):
        """The conditions the page sent ([[name, value]], as in the address of Photos): (as they're kept, the filter) or (None, what's wrong)."""
        raw = b.get("conditions")
        if not isinstance(raw, list) or not all(isinstance(x, list) and len(x) == 2 and all(isinstance(y, str) for y in x) for x in raw):
            return None, "Choose what its photos have in common first."
        f = S.Filter(d, [(k, v) for k, v in raw if k not in ("album", "as", "sort")])
        if f.text:
            return None, "What a photo shows can’t be a condition: it’s only a best guess."
        if not f.parts:
            return None, "Choose what its photos have in common first."
        for i in f.q.people:
            if not d.execute("SELECT name FROM persons WHERE id=?", (i,)).fetchone()[0]:
                return None, "Give this person a name first."
        return A.conditions([(k, v) for k, v, _ in f.parts]), f

    @app.post("/api/albums/conditions")
    def albums_conditions():
        """What a new smart album would have: its conditions in words, and how many photos fit."""
        d = db()
        js, f = asked(d, body())
        return jsonify(ok=True, words=[w for *_, w in f.parts], n=len(f.rows())) if js else jsonify(error=f)

    @app.post("/api/albums/create")
    def albums_create():
        """name, description, pinned, ids (photos to start with), or conditions: then it's a smart album."""
        d, b = db(), body()
        name, about = A.clean(b.get("name"), b.get("description"))
        if not name:
            return jsonify(error=about)
        js = None
        if "conditions" in b:
            js, why = asked(d, b)
            if not js:
                return jsonify(error=why)
        a, step = A.create(d, name, about, b.get("pinned") is True, () if js else numbers(b) or (), "smart" if js else "manual", js)
        return finish(d, step, "Created an album", id=a, name=name, n=len(album_ids(d, a)))

    @app.post("/api/albums/add")
    def albums_add():
        """albums: into these; ids: these photos. The ones that are there already stay there once."""
        d, b = db(), body()
        ids, to = numbers(b), numbers(b, "albums")
        to = [a for a in dict.fromkeys(to or ()) if (r := A.row(d, a)) and r[7] == "manual"]
        if not ids or not to:
            return jsonify(error=NOALBUM if ids else GONE)
        step = A.add(d, to, ids)
        n = len({i for _, i in step["in"]})
        if not n:
            return jsonify(ok=True, n=0, albums=to)
        return finish(d, step, f"Added {photos(n)} to {'an album' if len(to) == 1 else f'{len(to)} albums'}", n=n, albums=to)

    @app.post("/api/albums/<int:a>/<what>")
    def albums_change(a, what):
        """rename (name, description), pin (pinned), cover (photo, or null: Whoto chooses), remove (ids), delete;
        of a smart album: conditions, regular (it keeps the photos it has now, and doesn't change by itself any more)."""
        d, b = db(), body()
        r = A.row(d, a)
        if not r:
            return jsonify(error=NOALBUM)
        if what == "rename":
            name, about = A.clean(b.get("name"), b.get("description", r[2]))
            if not name:
                return jsonify(error=about)
            if [name, about] == r[1:3]:
                return jsonify(ok=True, n=0)
            return finish(d, A.change(d, a, name=name, description=about), "Changed an album")
        if what == "pin":
            on = b.get("pinned") is True
            return finish(d, A.change(d, a, pinned=int(on)), "Pinned an album" if on else "Unpinned an album")
        if what == "cover":
            i = b.get("photo")
            if i is not None and i not in album_ids(d, a):
                return jsonify(error=GONE)
            return finish(d, A.change(d, a, cover_photo_id=i), "Changed an album’s cover")
        if r[7] == "smart" and what == "conditions":
            js, why = asked(d, b)
            return finish(d, A.change(d, a, filter_json=js), "Changed a smart album") if js else jsonify(error=why)
        if r[7] == "smart" and what == "regular":
            ids = album_ids(d, a)
            step = A.change(d, a, kind="manual", filter_json=None)
            step["in"] = A.add(d, [a], ids)["in"]
            return finish(d, step, "Turned a smart album into a regular one")
        if r[7] == "manual" and what == "remove":
            step = A.remove(d, a, numbers(b) or ())
            if not step["out"]:
                return jsonify(error=GONE)
            return finish(d, step, f"Removed {photos(len(step['out']))} from an album")
        if what == "delete":
            return finish(d, A.delete(d, a), "Deleted an album")
        abort(404)

    @app.get("/api/albums/<int:a>/photos")
    def albums_photos(a):
        """The numbers of its photos that can be seen, for Export."""
        d = db()
        if not album(d, a):
            abort(404)
        f = S.Filter(d, [], album=a)
        return jsonify([r["id"] for r in f.rows()])

    # ---- the pages
    def years(a):
        """From when to when its photos are."""
        y = [t[:4] for t in (a["first"], a["last"]) if t and t[:4].isdigit()]
        return "" if not y else y[0] if y[0] == y[-1] else f"{y[0]}–{y[-1]}"

    def card(a):
        pic = f'<img loading="lazy" src="/thumb/{a["cover"]}.jpg?s=l" alt="">' if a["cover"] else f'<span class="albno">{ic("albums", 34)}</span>'
        about = f'<span>{photos(a["n"])}</span>' + (f' · <span class="notr">{years(a)}</span>' if years(a) else "")
        name = escape(a["name"])
        smart = f'<i class="albs_" title="Smart album">{ic("sliders", 15)}</i>' if a["kind"] == "smart" else ""
        return (f'<div class="alb" data-album="{a["id"]}" data-name="{name}" data-kind="{a["kind"]}" data-pinned="{a["pinned"]}" data-n="{a["n"]}"><a href="/album/{a["id"]}"><span class="albc">{pic}{smart}</span>'
                f'<b class="notr">{name}</b><span class="muted">{about}</span></a>'
                f'<button type="button" class="albm" title="More" aria-label="More" aria-haspopup="menu" onclick="albMenu(this)">{ic("more", 18)}</button></div>')

    @app.route("/albums")
    def albums_page():
        d = db()
        l, how = list(every_album(d)), request.args.get("sort", "")
        how = how if how in SORTS else ""
        new = f'<button class="pri" onclick="albNew()">{ic("plus", 16)}<span>Create album</span></button>'
        if not l:
            return page("Albums", f'<div class="phead"><h1>Albums</h1></div><div class="svend"><div class="trnone">{ic("albums", 30)}</div><h2>No albums yet</h2>'
                        f'<p>Put photos together for a trip, a wedding or a person. An album takes no extra space, and your files stay where they are.</p>{new}</div>', "albums")
        if how == "az":
            l.sort(key=lambda a: a["name"].casefold())
        elif how == "photos":
            l.sort(key=lambda a: a["last"] or "", reverse=True)
        sort = (f'<details class="more psort"><summary class="btn" title="Sort">{ic("sort", 16)}<span>{SORTS[how]}</span></summary><div class="menu smenu">' + "".join(
            f'<a href="/albums{f"?sort={k}" if k else ""}" class="{"on" if k == how else ""}">{t}</a>' for k, t in SORTS.items()) + "</div></details>")
        some = lambda title, rows: f'<section class="albsec"><h2 class="clsec">{title}</h2><div class="albs">{"".join(map(card, rows))}</div></section>' if rows else ""
        pinned, rest = [a for a in l if a["pinned"]], [a for a in l if not a["pinned"]]
        return page("Albums", f'<div class="phead"><h1>Albums</h1><span class="pcount"><b>{len(l):,}</b></span><div class="bar">{new}</div></div>'
                    f'<div class="bar"><input type="search" id="albq" placeholder="Search albums" aria-label="Search albums" autocomplete="off" spellcheck="false" oninput="albFind()">{sort}</div>'
                    + some("Pinned", pinned) + some("All albums" if pinned else "", rest) + '<p class="muted" id="albnone" hidden>No album with that name.</p>', "albums")

    def where(a):
        """Photos, with the conditions of a smart album as its filter."""
        return "/photos?" + urlencode([(k, v) for k, v, _ in a.get("parts", [])]) if a.get("parts") else "/photos"

    def album_head(f, n):
        """The top of an album's page: its name, what's in it, and what can be done with it."""
        a = f.album
        name = escape(a["name"])
        first, last = (f"{calendar.month_name[int(t[5:7])]} {t[:4]}" if re.match(r"\d{4}-(0[1-9]|1[0-2])", t or "") else "" for t in (a["first"], a["last"]))
        when = f' · <span>{first}</span>' + (f' – <span>{last}</span>' if last != first else "") if first and last else ""
        add = f'<button onclick="albFill({a["id"]},this.closest(\'.phead\').dataset.name)">{ic("plus", 16)}<span>Add photos</span></button>' if a["kind"] == "manual" else ""
        return (f'<a class="crumb" href="/albums">‹ Albums</a><div class="phead albh" data-album="{a["id"]}" data-name="{name}" data-kind="{a["kind"]}" data-pinned="{a["pinned"]}" data-n="{a["n"]}" data-where="{escape(where(a))}" '
                f'data-about="{escape(a["about"])}"><h1 class="notr">{name}</h1>{S.view_links(f)}<div class="bar">{add}'
                f'<button class="icb" title="More" aria-label="More" aria-haspopup="menu" onclick="albMenu(this)">{ic("more", 16)}</button></div></div>'
                f'<p class="muted albi"><span>{photos(a["n"])}</span>{when}' + (f' · <span>{n:,} shown</span>' if f.parts else "") + "</p>"
                + (f'<p class="albt notr">{escape(a["about"])}</p>' if a["about"] else "") + (rules(a) if a["kind"] == "smart" else ""))

    def rules(a):
        """What the photos of a smart album have in common."""
        what = ('<b>Its person or place isn’t in the library any more.</b> <span>Choose others with Change conditions.</span>' if a["lost"] else "<span>Smart album:</span> "
                + " · ".join(f"<b>{w}</b>" for *_, w in a["parts"]))
        return f'<p class="albr">{ic("sliders", 15)}<span>{what}</span><button type="button" class="lnk" onclick="smartEdit(this)">Change conditions…</button></p>'
    S.album_head = album_head

    @app.route("/album/<int:a>")
    def album_page(a):
        d = db()
        if not album(d, a):
            return redirect("/albums")
        f = S.Filter(d, request.args, album=a)
        if not f.album["n"]:
            what = ("Nothing fits it now. Photos that do come by themselves." if f.album["kind"] == "smart" else
                    "Add photos to it from here, or select photos anywhere in Whoto and choose Add to album.")
            return page(f.album["name"], album_head(f, 0) + f'<div class="svend"><div class="trnone">{ic("albums", 30)}</div><h2>This album is empty</h2><p>{what}</p></div>', "albums")
        n, html = S.photo_list(f)
        return page(f.album["name"], album_head(f, n) + html, "albums")
