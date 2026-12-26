"""The filter of Photos, in the address. The list, the calendar, the map, a person's page and the search all use this one:

who (people, all in the photo), alone, faces | at (places), box (a part of the map), place | when, date | favorite, caption, kind (only from Clean up: it needs the numbers of every photo) | show
(what the photo shows: this orders the photos, it doesn't take any out). as: calendar or map (else the list).
"""

import math
from urllib.parse import quote, urlencode

import numpy as np
from werkzeug.datastructures import MultiDict

from ..db import face_data
from ..places import nice_date
from ..search import Query
from ..kinds import KINDS
from .icons import ic
from .kind import NAMES as KIND_NAMES

# what can be asked besides people, places and dates themselves: {name in the address: {value: what it says}}
FILTERS = {"faces": {"named": "People you named", "unnamed": "Only people without a name", "any": "Any face", "none": "No faces"},
           "place": {"yes": "With a location", "no": "Without a location"},
           "date": {"yes": "With its own date", "no": "Only the file’s date", "none": "No date"},
           "favorite": {"1": "Favourites"}, "caption": {"yes": "With a caption", "no": "Without a caption"}, "kind": KIND_NAMES,
           "blur": {"1": "Possibly blurry"}}
# the four parts, and what in the address belongs to each
PARTS = {"people": ("who", "alone", "faces"), "places": ("at", "box", "place"), "dates": ("when", "date"), "more": ("favorite", "kind", "blur", "caption")}
CHIPS = {"people": ("people", "People"), "places": ("map", "Places"), "dates": ("calendar", "Date"), "more": ("sliders", "Filters")}
VIEWS = (("grid", "grid", "Grid"), ("calendar", "calendar", "Calendar"), ("map", "map", "Map"))
BEST = 200  # what a photo shows: this many count when they aren't listed best first (by date, on the calendar or the map)


def read_box(raw):
    """"south,west,north,east" as numbers, or None."""
    try:
        s, w, n, e = (float(x) for x in raw.split(","))
    except ValueError:
        return None
    return (s, w, n, e) if all(map(math.isfinite, (s, w, n, e))) and s <= n and w <= e else None


def register(app, S):
    """Add the filter to what the pages share, and its windows. S: see shared.build."""
    from flask import jsonify, request
    from markupsafe import escape
    db, memo, month_of, photo_order = S.db, S.memo, S.month_of, S.photo_order

    def everything(d):
        """Every photo that can be shown, newest first."""
        po = photo_order(d)

        def make():
            ids = po["ids"][np.argsort(po["rank"], kind="stable")]  # rank: place when sorted newest first, undated last
            ids = ids[np.isin(ids, po["good"])]  # files that can't be opened (damaged, or not really photos) have nothing to show
            return [{"id": int(i), "taken": po["taken"].get(int(i))} for i in ids.tolist()]
        return memo(("allphotos", len(po["ids"])), make)

    def facts(d, phs):
        """(photo ids, {(name, value): which of them fit}, how many dates aren't checked yet)"""
        def make():
            ids = np.array([r["id"] for r in phs], np.int64)
            fd, person = face_data(d), S.state(d)[0]
            named = np.array([r[0] for r in d.execute("SELECT id FROM persons WHERE name IS NOT NULL")], np.int64)
            in_ = lambda q: np.isin(ids, np.array([r[0] for r in d.execute(q)], np.int64))
            face, who = np.isin(ids, fd["photo"]), np.isin(ids, fd["photo"][np.isin(person, named)])
            place, cap = in_("SELECT photo_id FROM photo_gps WHERE lat IS NOT NULL"), in_("SELECT photo_id FROM photo_edits WHERE caption<>''")
            none = np.array([not month_of(r) for r in phs], bool)
            guess = in_("SELECT id FROM photos WHERE own_date=0") & ~in_("SELECT photo_id FROM photo_edits WHERE taken IS NOT NULL") & ~none
            wait = d.execute("SELECT COUNT(*) FROM photos WHERE own_date IS NULL AND missing_since IS NULL AND error IS NULL").fetchone()[0]
            return ids, {("faces", "named"): who, ("faces", "unnamed"): face & ~who, ("faces", "any"): face, ("faces", "none"): ~face,
                         ("place", "yes"): place, ("place", "no"): ~place, ("date", "yes"): ~guess & ~none, ("date", "no"): guess, ("date", "none"): none,
                         ("favorite", "1"): np.isin(ids, np.array(sorted(S.starred(d)), np.int64)), ("caption", "yes"): cap, ("caption", "no"): ~cap}, wait
        return memo(("photofacts", len(phs)), make)

    def spots(d):
        """(photo ids, latitudes, longitudes) of the photos with a location."""
        def make():
            rows = d.execute("SELECT photo_id, lat, lon FROM photo_gps WHERE lat IS NOT NULL ORDER BY photo_id").fetchall()
            return np.array([r[0] for r in rows], np.int64), np.array([r[1] for r in rows], float), np.array([r[2] for r in rows], float)
        return memo("spots", make)

    class Filter:
        """args: the address (or [(name, value)]). of: only this person's photos (their page). album: only the photos of this one (its
        page; as a calendar or map it's in the address)."""

        def __init__(self, d, args, of=None, album=None):
            args = args if isinstance(args, MultiDict) else MultiDict(args)
            self.d, self.of, self.phs, q = d, of, everything(d), Query()
            self.ids, self.fits, self.wait = facts(d, self.phs)
            raw = args.get("album") or ""
            self.album = S.album(d, album or (int(raw) if raw.isdigit() else None))
            q.people = [of] if of else []
            self.view = args.get("as") if not of and args.get("as") in ("calendar", "map") else "grid"
            self.parts = S.add_filters(d, q, args)  # [(name, value, what it says)]
            self.q = q
            box = args.get("box") or ""
            self.box = read_box(box)
            if self.box:
                self.parts.append(("box", box, "<span>This area</span>"))
            now = {k: v for k in FILTERS if (v := args.get(k)) in FILTERS[k]}
            if q.people:
                now.pop("faces", None)
            if q.places or self.box:
                now.pop("place", None)
            self.now = now
            self.parts += [(k, v, f"<span>{FILTERS[k][v]}</span>") for k, v in now.items()]
            self.text = " ".join((args.get("show") or "").split())[:200]
            if self.text:
                self.parts.append(("show", self.text, f'<span class="notr">{escape(self.text)}</span>'))
            self.sort = args.get("sort") if args.get("sort") in ("old", "new", *self.sorts()) else ""
            self.base = np.isin(self.ids, face_data(d)["photo"][S.state(d)[0] == of]) if of else np.ones(len(self.ids), bool)
            if self.album:
                self.base &= np.isin(self.ids, np.array(S.album_ids(d, self.album["id"]), np.int64))
            self.masks = {p: self.part(p) for p in PARTS}

        def sorts(self):
            """The orders this list has besides newest and oldest first: {in the address: what it says}."""
            if self.album and self.album["kind"] == "manual":
                return {"added": "Recently added"}
            return {"starred": "Recently favourited"} if "favorite" in self.now else {}

        def ordered(self, rows):
            """The photos in one of those orders."""
            ids = S.album_ids(self.d, self.album["id"]) if self.sort == "added" else [r[0] for r in self.d.execute("SELECT id FROM photos WHERE favorite=1 ORDER BY favorited_at DESC, id DESC")]
            at = {i: n for n, i in enumerate(ids)}
            return sorted(rows, key=lambda r: at.get(r["id"], len(at)))

        def fit(self, k, v):
            """Which photos fit one choice of FILTERS. (The kinds only when they're asked for: they need the numbers of every photo.)"""
            if k == "blur":
                return np.isin(self.ids, np.array(sorted(S.blurry(self.d)), np.int64))
            return S.kinds(self.d, self.ids)[0] == KINDS.index(v) if k == "kind" else self.fits[k, v]

        def __bool__(self):
            return bool(self.parts or self.album)

        def part(self, p):
            """Which photos one part of the filter lets through."""
            q, m, f = Query(), np.ones(len(self.ids), bool), self.q
            if p == "people":
                q.people, q.only = f.people, f.only
            elif p == "places":
                q.places = f.places
                if self.box:
                    s, w, n, e = self.box
                    ids, lat, lon = spots(self.d)
                    m &= np.isin(self.ids, ids[(lat >= s) & (lat <= n) & ((lon - w) % 360 <= e - w)])
            elif p == "dates":
                q.start, q.end, q.months = f.start, f.end, f.months
            if q:
                m &= np.isin(self.ids, np.array(S.matching(self.d, q), np.int64))
            for k in PARTS[p]:
                if k in self.now:
                    m &= self.fit(k, self.now[k])
            return m

        def rest(self, *skip):
            """Which photos fit, without these parts of the filter."""
            return np.logical_and.reduce([self.base] + [m for p, m in self.masks.items() if p not in skip])

        def but(self, *names):
            """The same filter without some of it."""
            f = Filter(self.d, [(k, v) for k, v, _ in self.parts if k not in names], self.of, self.album and self.album["id"])
            f.view, f.sort = self.view, self.sort
            return f

        def rows(self):
            """The photos that fit, newest first (without looking at what they show)."""
            return [r for r, x in zip(self.phs, self.rest().tolist()) if x] if self.of or self else self.phs

        def url(self, drop=(), view=None, **put):
            """The address of this filter, without some of it and with something else put in. view: how it's shown (None: as now)."""
            view = view or self.view
            a = [(k, v) for k, v, _ in self.parts if k not in drop and k not in put] + [(k, v) for k, v in put.items() if v]
            home = f"/p/{self.of}" if self.of and view == "grid" else f"/album/{self.album['id']}" if self.album and view == "grid" else "/photos"
            if self.album and view != "grid":
                a.insert(0, ("album", self.album["id"]))
            if self.of and view != "grid":
                a.insert(0, ("who", self.of))
            if view != "grid":
                a.append(("as", view))
            return home + ("?" + urlencode(a, quote_via=quote, safe=",") if a else "")

        def chips(self):
            """The four buttons, each with what's chosen in it, and what the photo shows."""
            out, covers = "", S.pick_covers(self.d, [i for i in self.q.people if i != self.of])
            for p, (icon, name) in CHIPS.items():
                on = [x for x in self.parts if x[0] in PARTS[p]]
                more = f" +{len(on) - 2}" if len(on) > 2 else ""
                text = ", ".join(x[2] for x in on[:2]) + more if on else f"<span>{'With…' if self.of and p == 'people' else name}</span>"
                faces = "".join(f'<img src="/face/{covers[int(v)]}.jpg" alt="">' for k, v, _ in on[:2] if k == "who" and covers.get(int(v)))
                out += (f'<span class="fchip{" on" if on else ""}" data-part="{p}"><button type="button" class="fb" aria-haspopup="dialog" title="{name}">'
                        f'{faces or ic(icon, 16)}<span class="ft">{text}</span></button>'
                        + (f'<a class="x" title="Clear" href="{escape(self.url(PARTS[p]))}">×</a>' if on else "") + "</span>")
            if self.text:
                out += (f'<span class="fchip on ai" data-part="show"><button type="button" class="fb" title="What the photo shows: a best guess" data-v="{escape(self.text)}">'
                        f'✨<span class="ft notr">{escape(self.text)}</span></button><a class="x" title="Clear" href="{escape(self.url(("show",)))}">×</a></span>')
            n = sum(any(k in keys for k, *_ in self.parts) for keys in [*PARTS.values(), ("show",)])
            clear = f"/p/{self.of}" if self.of else escape(self.url([k for k, *_ in self.parts]))
            return f'<span class="fchips{" many" if n > 1 else ""}"{f" data-of={self.of}" if self.of else ""}{f" data-album={self.album['id']}" if self.album else ""}>{out}</span>' + (f'<a class="nclr" href="{clear}">Clear all</a>' if n > 1 else "") + (
                '<button type="button" class="nsave" onclick="smartSave()" title="An album that keeps itself up to date with these filters">Save as smart album…</button>'
                if (self.parts or self.of) and not self.text and not self.album and "blur" not in self.now else "")

        def nofit(self):
            """Nothing fits all of it: what does without one part, most photos first."""
            tries = []
            for i in range(len(self.parts)):
                f = Filter(self.d, [(k, v) for j, (k, v, _) in enumerate(self.parts) if j != i], self.of, self.album and self.album["id"])
                n = int(f.rest().sum())
                if n and f.parts and self.parts[i][0] != "show":
                    f.view = self.view
                    tries.append((n, f.url(), self.parts[i][2]))
            tries = sorted(tries, key=lambda t: -t[0])[:4]
            return ('<div class="nofit"><p class="muted">No photos fit all of these.</p>' + ('<p>Try it without one part:</p><div class="tryit">' + "".join(
                f'<a class="btn" href="{escape(u)}"><span>Without</span> <b>{word}</b> <span class="muted">{n:,} photo{"s" if n != 1 else ""}</span></a>'
                for n, u, word in tries) + "</div>" if tries else "") + "</div>")

    def fitting(f):
        """(the photos, a note above them, are they best first?). Photos: newest first, unless ordered by what they show."""
        rows = f.rows()
        if not f.text:
            return rows, "", False
        if f.sort in f.sorts():
            f.sort = ""  # what it shows has its own orders
        ids, note, ranked = S.by_text(f, [r["id"] for r in rows])
        if ranked and (f.sort or f.view != "grid"):
            ids, ranked = set(ids[:BEST]), False
            note += f'<p class="muted">Only the {len(ids):,} photos that fit best.</p>'
        if ranked:
            taken = photo_order(f.d)["taken"]
            return [{"id": i, "taken": taken.get(i)} for i in ids], note + '<p class="muted">The photos that fit best come first. Further down they fit less and less.</p>', True
        ids = set(ids)
        return [r for r in rows if r["id"] in ids], note, False

    def together_line(f, rows):
        """Several people: with anyone else too, or just them; their first and latest photo together."""
        if len(f.q.people) < 2:
            return ""
        first = last = ""
        when = [r["taken"] for r in rows if month_of(r)]
        if len(when) > 1:  # newest first
            first, last = (nice_date(t).split(",")[0] for t in (when[-1], when[0]))
        return (f'<div class="ptog"><span class="seg2"><a href="{escape(f.url(("alone",)))}" class="{"" if f.q.only else "on"}">With anyone else too</a>'
                f'<a href="{escape(f.url(alone="1"))}" class="{"on" if f.q.only else ""}" title="Only photos where no one else has a face">Just them</a></span>'
                + (f'<span class="muted"><span>First photo together:</span> <span>{first}</span> · <span>Latest:</span> <span>{last}</span></span>' if first else "") + "</div>")

    def day_line(f):
        """One day: the days with photos before and after it, and the same day in other years."""
        day = f.q.start
        if not (day and day == f.q.end and len(day) == 10) or f.q.months:
            return ""
        n = {}
        for r in f.but("when").rows():
            if month_of(r) and len(r["taken"]) >= 10:
                n[r["taken"][:10]] = n.get(r["taken"][:10], 0) + 1
        name = lambda k: nice_date(k + " 00:00:00").split(",")[0]
        url = lambda k: f.url(when=k)
        prv, nxt = max((k for k in n if k < day), default=None), min((k for k in n if k > day), default=None)
        other = sorted((k for k in n if k[5:] == day[5:] and k != day), reverse=True)[:12]
        out = (f'<a class="btn" href="{escape(url(prv))}" title="The day before with photos">‹ {escape(name(prv))}</a>' if prv else "")
        out += f'<a class="btn" href="{escape(url(nxt))}" title="The next day with photos">{escape(name(nxt))} ›</a>' if nxt else ""
        out += ('<span class="tlbl muted">Same day in other years</span>' + "".join(
            f'<a class="cpp all" href="{escape(url(k))}" title="{escape(name(k))}">{k[:4]} <span class="muted">{n[k]:,}</span></a>' for k in other)) if other else ""
        return f'<div class="calnav pday">{out}</div>{S.cal_keys(prv and url(prv), nxt and url(nxt))}' if out else ""

    def photo_list(f):
        """(how many photos, the filter line and the photos): for Photos and for a person's page."""
        rows, note, ranked = fitting(f)
        if "blur" in f.now:
            note = ('<p class="muted">Whoto’s guess: even the sharpest parts of these are soft. Look at each one before you decide. Select the good ones and choose They’re fine: '
                    'Whoto won’t ask about them again.</p>') + note
        notes = (day_line(f) + together_line(f, rows) if f.view == "grid" else "") + note
        if not rows:
            return 0, f'<div class="pbar">{f.chips()}</div>{notes}' + (f.nofit() if len(f.parts) > (f.text != "") or not note else "")
        pg, per, base = S.pg_arg(), S.per_arg("photos"), f.url()
        sort, own = None, {} if f.text else f.sorts()
        if f.text and (ranked or f.sort) or own:
            j = "&" if "?" in base else "?"
            now = {"": "Newest", "old": "Oldest", **own} if own else {"": "Best match", "new": "Newest", "old": "Oldest"}
            sort = (f'<details class="more psort"><summary class="btn" title="Sort">{ic("sort", 16)}<span>{now[f.sort]}</span></summary><div class="menu smenu">' + "".join(
                f'<a href="{escape(base + (f"{j}sort={k}" if k else ""))}" class="{"on" if k == f.sort else ""}">{t}</a>' for k, t in now.items()) + "</div></details>")
            if f.sort == "new":
                base += f"{j}sort=new"
        if f.sort in own:
            rows, ranked, base = f.ordered(rows), True, f"{base}{j}sort={f.sort}"
        if ranked:
            return len(rows), (S.photo_bar(f.chips(), sort, timeline=False) + notes + S.photo_cells(rows[(pg - 1) * per: pg * per]) + S.pager(pg, len(rows), per, base, "photos"))
        rows, old = S.by_time(rows)
        return len(rows), S.photo_grid(rows, pg, per, base, old, chips=f.chips(), sort=sort, notes=notes)

    def view_links(f):
        """The three ways to look at these photos."""
        return '<span class="seg2 pviews">' + "".join(f'<a href="{escape(f.url(view=k))}" class="{"on" if k == f.view else ""}">{ic(i, 16)}<span>{t}</span></a>' for k, i, t in VIEWS) + "</span>"

    def photo_head(f, n):
        """The title line of Photos: how many, what else there is to know, and the three ways to look at them."""
        if f.album:
            return S.album_head(f, n)
        every, all_ = len(f.phs), len(photo_order(f.d)["ids"])
        c = lambda k, v: int(f.fits[k, v].sum())
        line = lambda href, name, val: f'<a href="{href}"><span>{name}</span><b>{val}</b></a>'
        info = ('<details class="more pinfo_"><summary title="About these photos">ⓘ</summary><div class="menu pinf"><b>Library information</b>'
                + line("/photos", "Photos you can see", f"{every:,}")
                + (line("/photos?date=none", "No date", f'{c("date", "none"):,}') if c("date", "none") else "")
                + (line("/photos?date=no", "Only the file’s date", f'{c("date", "no"):,}') if c("date", "no") else "")
                + (f'<p class="muted">Whoto is still checking the dates of {f.wait:,} photos.</p>' if f.wait else "")
                + (line("/unreadable", "Files that can’t be opened", f"{all_ - every:,}") if all_ > every else "")
                + (line("/trash", "In Trash", f"{len(S.in_trash(f.d)):,}") if S.in_trash(f.d) else "") + "</div></details>")
        return (f'<div class="phead"><h1>{"Favourites" if "favorite" in f.now else "Photos"}</h1><span class="pcount"><b>{n:,}</b>' + (f' <span>of {every:,}</span>' if f else "")
                + f'</span>{info}{view_links(f)}</div>')

    S.Filter, S.spots, S.fitting, S.photo_list, S.photo_head, S.view_links = Filter, spots, fitting, photo_list, photo_head, view_links

    @app.route("/api/photos/facets")
    def photo_facets():
        """What the filter's windows offer, each with how many photos it would leave."""
        d, of = db(), request.args.get("of", "")
        f = Filter(d, request.args, int(of) if of.isdigit() else None)
        count = lambda k, p, m=True: {v: int((f.rest(p) & f.fits[k, v] & m).sum()) for v in FILTERS[k]}
        others = lambda k: np.logical_and.reduce([np.ones(len(f.ids), bool)] + [f.fit(o, f.now[o]) for o in PARTS["more"] if o != k and o in f.now])
        # people: with those picked already
        fd, person, q = face_data(d), S.state(d)[0], Query()
        q.people = f.q.people
        left = f.ids[f.rest("people") & (np.isin(f.ids, np.array(S.matching(d, q), np.int64)) if q else True)]
        names = {r["id"]: r["name"] for r in d.execute("SELECT id, name FROM persons WHERE name IS NOT NULL") if r["id"] != f.of}
        m = np.isin(person, np.array(list(names), np.int64)) & np.isin(fd["photo"], left)
        pairs = np.unique(np.stack([person[m], fd["photo"][m]], 1), axis=0) if m.any() else np.zeros((0, 2), np.int64)
        n = dict(zip(*(x.tolist() for x in np.unique(pairs[:, 0], return_counts=True))))
        picked = [i for i in f.q.people if i != f.of]
        covers = S.pick_covers(d, list(names) + [i for i in picked if i not in names])
        n.update({i: len(left) for i in picked})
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
                       years=sorted(years.items(), reverse=True), date=count("date", "dates"), now=f.now,
                       caption=count("caption", "more", others("caption")), favorite=count("favorite", "more", others("favorite")))
