"""How photos are shown on every page with a list of them: squares, whole photos, masonry, by day, contact sheet or one at a
time, and how big. Chosen above the photos (static/js/gallery.js), kept in cookies."""

import json

from flask import abort, jsonify, request
from markupsafe import escape

# view: (icon, name, what it is, smallest and largest size in pixels, usual size, photos fetched at a time (None: the usual))
VIEWS = {
    "squares": ("grid", "Squares", "Every photo cut to a square", (90, 480), 200, None),
    "whole": ("rows", "Whole photos", "In rows, nothing cut off", (90, 480), 190, None),
    "masonry": ("bricks", "Masonry", "In columns, nothing cut off", (110, 520), 230, None),
    "timeline": ("calendar", "Timeline", "Day by day, with the place", (70, 360), 150, None),
    "contact": ("dots", "Contact sheet", "Very small, to look over a lot at once", (28, 110), 56, 600),
    "focus": ("image", "Focus", "One large photo at a time", None, None, 40),
}
SMALL, USUAL, LARGE = 160, 400, 1100  # how big the pictures made for the lists are (their longest side)


def view_now():
    v = request.cookies.get("gv", "")
    return v if v in VIEWS else "squares"


def size_now(view):
    """The size chosen for this view, or None: as usual (smaller on a phone, see whoto.css)."""
    s, span = request.cookies.get("gs_" + view, ""), VIEWS[view][3]
    return max(span[0], min(int(s), span[1])) if span and s.isdigit() else None


def view_for(timeline):
    """timeline: are the photos in the order they were taken?"""
    v = view_now()
    return "whole" if v == "timeline" and not timeline else v


def per_view(usual):
    return VIEWS[view_now()][5] or usual


def picture(view, size, ratio=1.0):
    """Which of the pictures is sharp enough: "?s=s" (small), "" or "?s=l" (large)."""
    try:
        dpr = max(1.0, min(float(request.cookies.get("dpr", "1")), 3.0))
    except ValueError:
        dpr = 1.0
    need = (size or VIEWS[view][4]) * dpr * (1.15 if view in ("squares", "contact") else max(ratio, 1.0) if view != "masonry" else max(1 / ratio, 1.0))
    return "?s=s" if need <= SMALL else "?s=l" if need > USUAL * 1.2 else ""


def make(db, _in, pager, months, month_of):
    """(photo_grid, photo_cells, view_bar): what the pages use. months: their names."""
    from ..places import nice_date
    from .icons import ic
    plural = lambda n: f'{n:,} photo{"s" if n != 1 else ""}'

    def details(rows, view):
        """{photo: width / height}, {photo: where}, {photo: who}, as far as the view needs them."""
        ids = [r["id"] for r in rows]
        if view in ("squares", "contact") or not ids:
            return {}, {}, {}
        d = db()
        shape = {r[0]: max(0.4, min(r[1] / r[2], 3.2)) for r in _in(d, "SELECT id, width, height FROM photos WHERE id IN (?)", ids) if r[1] and r[2]}
        where, who = {}, {}
        if view in ("timeline", "focus"):
            where = {r[0]: ", ".join(dict.fromkeys((p := r[1].removeprefix("Near ").split(", "))[:1] + p[-1:])) for r in
                     _in(d, "SELECT photo_id, place FROM photo_gps WHERE place IS NOT NULL AND lat IS NOT NULL AND photo_id IN (?)", ids)}
        if view == "focus":
            for r in _in(d, "SELECT DISTINCT f.photo_id, p.name FROM faces f JOIN persons p ON p.id=f.person_id WHERE p.name IS NOT NULL AND p.hidden=0 "
                         "AND f.photo_id IN (?)", ids):
                who.setdefault(r[0], []).append(r[1])
        return shape, where, who

    def photo_cells(rows, headings=None):
        """The photos of one page. headings: {month: how many photos}, to put a heading above each month (None: no headings)."""
        view = view_for(headings is not None)
        size = size_now(view)
        shape, where, who = details(rows, view)
        rowed = view in ("whole", "timeline")
        out, last, last_day, ys = [], None, None, set()
        days = {}
        if view == "timeline":
            for r in rows:
                days.setdefault((r["taken"] or "")[:10], []).append(where.get(r["id"]))
        for r in rows:
            i, taken = r["id"], r["taken"] or ""
            m, day = month_of(r) if headings is not None else "", taken[:10]
            part = m[:4] if view in ("contact", "focus") else m  # small and large ones: only a mark for each year
            new_month = headings is not None and part != last
            if rowed and out and (new_month or (view == "timeline" and day != last_day)):
                out.append('<i class="fill"></i>')  # the last row of a group keeps its height
            if new_month:
                label = f"{months[int(m[5:7]) - 1]} {m[:4]}" if m else "No date"
                y_ = m[:4] if m else "nodate"
                if y_ not in ys:  # where "Jump to" lands (not the heading itself: it sticks to the top)
                    out.append(f'<div class="yanchor" id="y{y_}"></div>')
                ys.add(y_)
                if view == "contact":
                    out.append(f'<div class="month">{part or "No date"}</div>')
                elif view != "focus":
                    out.append(f'<div class="month">{label} <span class="muted">· {plural(headings[m])}</span></div>')
                last = part
            if view == "timeline" and day != last_day:
                if m:
                    places = [p for p in days[day] if p]
                    top = sorted(set(places), key=lambda p: (-places.count(p), p))[:2]
                    label = nice_date(day + " 00:00:00").split(",")[0] if len(day) == 10 else day
                    out.append(f'<div class="day" data-day="{escape(day)}"><b>{escape(label)}</b>'
                               + (f' <span class="muted notr">{escape(" · ".join(top))}</span>' if top else "") + "</div>")
                last_day = day
            ratio = shape.get(i, 1.5)
            style = "" if view in ("squares", "contact") else f' style="--r:{ratio:.3f}"'
            src = f"/img/{i}.jpg" if view == "focus" else f"/thumb/{i}.jpg{picture(view, size, ratio)}"
            cap = ""
            if view == "focus":
                bits = [f"<span>{escape(nice_date(taken))}</span>"] if m or taken[:4].isdigit() else []
                bits += [f'<span class="notr">{escape(x)}</span>' for x in (where.get(i), ", ".join(who.get(i, ()))) if x]
                cap = f'<span class="cap">{" · ".join(bits)}</span>'
            out.append(f'<a href="/photo/{i}" data-view="{i}"{style} title="{escape(taken or "No date")}"><img loading="lazy" src="{src}">{cap}</a>')
        if rowed and rows:
            out.append('<i class="fill"></i>')
        style = f' style="--gs:{size}px"' if size else ""
        return f'<div class="photos gal v-{view}"{style}>{"".join(out)}</div>'

    def view_bar(timeline=True, label=None):
        """The control above the photos: which view, and how big."""
        view = view_for(timeline)
        size = size_now(view)
        icon, name, _, span, usual, _ = VIEWS[view]
        menu = "".join(f'<button class="{"on" if k == view else ""}" data-gv="{k}" onclick="gvSet(this)">{ic(i, 18)}<span><b>{n}</b><i>{t}</i></span></button>'
                       for k, (i, n, t, *_) in VIEWS.items() if timeline or k != "timeline")
        per = json.dumps({k: v[5] for k, v in VIEWS.items() if v[5]})  # (others: the usual)
        return (f'<div class="gview" data-per="{escape(per)}">'
                f'<details class="more"><summary class="btn" title="How the photos are shown">{ic(icon, 18)}<span>{label or name}</span></summary>'
                f'<div class="menu gmenu">{menu}</div></details>'
                + (f'<label class="gsize" title="Size of the photos (+ and - keys)">{ic("image", 13)}<input type="range" min="{span[0]}" max="{span[1]}" value="{size or usual}" '
                   f'data-gs="{view}" aria-label="Size of the photos">{ic("image", 20)}</label>' if span else "") + "</div>")

    def photo_grid(phs, pg, per, base, old, chips=None):
        """One page of photos with a heading for each month, a newest/oldest switch, a
        way to jump to a date and how to show them. base: the page's URL without sort/page. chips: the filter (Photos):
        then all of it is one line, which stays while you scroll."""
        rows = phs[(pg - 1) * per: pg * per]
        sep = "&" if "?" in base else "?"
        count = {}
        for r in phs:
            m = month_of(r)
            count[m] = count.get(m, 0) + 1
        sbase = base + (f"{sep}sort=old" if old else "")
        if request.args.get("rail"):  # the line at the side asks for the days: [[day (or month, or ""), photos, [a few of them]]]
            days = []
            for r in phs:
                m = month_of(r)
                k = r["taken"][:10] if m and r["taken"][8:10].isdigit() else m
                if not days or days[-1][0] != k:
                    days.append([k, []])
                days[-1][1].append(r["id"])
            abort(jsonify([[k, len(l), [l[i * len(l) // min(len(l), 4)] for i in range(min(len(l), 4))]] for k, l in days]))
        year = lambda r: r["taken"][:4] if month_of(r) else "No date"
        years = {}  # year -> the page its first photo is on
        for i, r in enumerate(phs):
            years.setdefault(year(r), i // per + 1)
        jump = rail = ""
        if len(phs) > 60 and len(count) > 5:  # a line at the side to drag along (static/js/rail.js): the months, in this order
            rail = f'<script type="application/json" id="raild">{json.dumps({"per": per, "months": list(count.items())})}</script>'
        elif len(years) > 1:
            now = year(rows[0]) if rows else None
            ss = "&" if "?" in sbase else "?"
            opts = "".join(f'<option value="{sbase}{ss}page={p_}#y{y if y != "No date" else "nodate"}"{" selected" if y == now else ""}>{y}</option>'
                           for y, p_ in years.items())
            jump = (f'<select class="jump" data-pg="{pg}" onchange="jumpTo(this)" title="Jump to a year">'
                    f'<option value="" disabled>Jump to…</option>{opts}</select>')
        if chips is not None:
            flip = (f'<a class="btn psort" href="{base if old else base + sep + "sort=old"}" title="{"Newest first" if old else "Oldest first"}">'
                    f'{"↑" if old else "↓"} <span>{"Oldest" if old else "Newest"}</span></a>')
            return (rail + f'<div class="pbar">{chips}<span class="pmonth"></span>{flip}{view_bar(label="Layout")}</div>' + photo_cells(rows, count)
                    + pager(pg, len(phs), per, sbase, "photos"))
        sw = (f'{view_bar()}<div class="tabs sortsw withview"><span class="tlbl">Sort</span><a href="{base}" class="{"" if old else "on"}">Newest first</a>'
              f'<a href="{base}{sep}sort=old" class="{"on" if old else ""}">Oldest first</a>{jump}</div>')
        return rail + sw + photo_cells(rows, count) + pager(pg, len(phs), per, sbase, "photos")
    return photo_grid, photo_cells, view_bar
