"""The calendar and the map of Photos, and the search box."""

import bisect
import json
import math
import random
import re
import time
from urllib.parse import quote, urlencode

import cv2
import numpy as np

from ..db import face_data
from ..places import ensure_map_files, gazetteer, MAP_LIB, map_offline, nice_date
from .icons import ic


def register(app, S):
    """Add these pages to the app. S: what the pages share (shared.build)."""
    from flask import abort, jsonify, redirect, request, send_file
    from markupsafe import escape
    _in, db, LEAFLET, memo, page = S._in, S.db, S.LEAFLET, S.memo, S.page
    photo_order, PLACES, places_dir, places_start = S.photo_order, S.PLACES, S.places_dir, S.places_start
    state = S.state

    LEAFLET_CLUSTER = '<link rel="stylesheet" href="/lib/MarkerCluster.css"><script src="/lib/leaflet.markercluster.js"></script>'

    def moved(view, **more):
        """Pages that are part of Photos now: where their addresses go. ids or person: people; show: faces."""
        a = request.args
        ids = [x for x in (a.get("ids") or a.get("person") or "").split(",") if x.strip().isdigit()][:5]
        q = [("who", x.strip()) for x in ids] + ([("alone", "1")] if a.get("only") == "1" else [])
        q += [("faces", {"people": "any", "named": "named"}[a["show"]])] if a.get("show") in ("people", "named") and not ids else []
        q += [(k, v) for k, v in more.items() if v] + ([("as", view)] if view else []) + ([("sort", "old")] if a.get("sort") == "old" else [])
        return redirect("/photos" + ("?" + urlencode(q, quote_via=quote, safe=",") if q else ""))

    @app.route("/together")
    def together():
        return moved("")

    @app.route("/nopeople")
    def nopeople():
        return moved("", faces="none")

    WEEK = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
    DAY_RE = r"\d{4}-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])"

    def cal_keys(prev, nxt):  # ← → go to the one before / after
        return f"<script>calKeys({json.dumps(prev)},{json.dumps(nxt)})</script>" if prev or nxt else ""
    S.cal_keys = cal_keys

    def cal_info(d, key="", ids=None):
        """(days, photos without a readable date, candidates, faces) of these photos (None: all; key: what tells them apart). days: {'YYYY-MM-DD': (photos that day, its
        picture, picture has someone you named)} for every day with photos. The picture: the best photo with someone
        you named (if there is one that day), else the best of the day (see cal_best). candidates: {day: [(score,
        photo)]}, the 4 best by what's known without looking (cal_best then looks at their faces); faces: {photo:
        the biggest face of someone you named}."""
        def make():
            po, fd, person = photo_order(d), face_data(d), state(d)[0]
            nn = np.array([r[0] for r in d.execute("SELECT id FROM persons WHERE name IS NOT NULL AND hidden=0")], np.int64)
            ni = np.nonzero(np.isin(person, nn))[0]
            named = set(np.unique(fd["photo"][ni]).tolist())
            # how good a photo looks without opening it: its size (screenshots lose), and its biggest named face
            q = po.get("q")
            if q is None:  # photos change only in a scan
                q = po["q"] = {r[0]: 0.35 * min(max(math.log2(max(r[1], 1) / 3e5) / math.log2(8e6 / 3e5), 0), 1) - (0.3 if r[2] else 0)
                               for r in d.execute("SELECT id, IFNULL(width, 0) * IFNULL(height, 0), lower(path) LIKE '%.png' FROM photos")}
            o = ni[np.argsort(fd["px"][ni], kind="stable")]  # the biggest face of each photo last: it wins below
            bf = dict(zip(fd["photo"][o].tolist(), fd["ids"][o].tolist()))
            bpx = dict(zip(fd["photo"][o].tolist(), fd["px"][o].tolist()))
            bsc = dict(zip(fd["photo"][o].tolist(), fd["score"][o].tolist()))
            ph_, cnt_ = np.unique(fd["photo"][ni], return_counts=True)
            cnt = dict(zip(ph_.tolist(), cnt_.tolist()))
            lp300 = math.log2(300) - 5
            pre = lambda p: q.get(p, 0) + ((0.45 * min(max((math.log2(max(bpx[p], 1)) - 5) / lp300, 0), 1) + 0.2 * bsc[p]
                                           + 0.05 * min(cnt[p] - 1, 2)) if p in bpx else 0)
            keep = set(po["good"].tolist() if ids is None else ids)
            out, ok = {}, {}
            for t, pid in po["bytime"]:
                if pid not in keep:
                    continue
                day = t[:10]
                if day not in ok:
                    ok[day] = bool(re.fullmatch(DAY_RE, day))
                if not ok[day]:
                    continue
                v = out.get(day)
                if v is None:
                    v = out[day] = [0, [], []]
                v[0] += 1
                v[1].append(pid)
                if pid in named:
                    v[2].append(pid)
            days, cands = {}, {}
            for k, (n, alls, ns) in out.items():
                c = cands[k] = sorted(((pre(p), p) for p in (ns or alls)), reverse=True)[:4]
                days[k] = (n, c[0][1], bool(ns))
            return days, max(len(keep) - sum(v[0] for v in days.values()), 0), cands, bf
        some = memo("cals", dict)  # a few at a time: they are large
        if key not in some:
            if len(some) > 5:
                some.pop(next(k for k in some if k))
            some[key] = make()
        return some[key]

    CAL_SEED = random.getrandbits(32)  # the Calendar's pictures: another of the best each time Whoto starts
    QFACE = {}  # face id -> (sharpness 0..1, too dark / bright: minus): face pictures never change

    def face_q(d, fids):
        need = [f for f in set(fids) if f not in QFACE]
        for fid, th in (_in(d, "SELECT id, thumb FROM face_blobs WHERE id IN (?)", need) if need else ()):
            sh, lt = 0.5, 0.0
            a = cv2.imdecode(np.frombuffer(th, np.uint8), cv2.IMREAD_GRAYSCALE) if th else None
            if a is not None and a.size:
                g = cv2.resize(a, (112, 112))
                v, br = cv2.Laplacian(g, cv2.CV_64F).var(), float(g.mean())
                sh = min(max(math.log(max(v, 1) / 30) / math.log(1000 / 30), 0), 1)
                lt = -0.3 * min(max((70 - br) / 40, 0), 1) - 0.2 * min(max((br - 190) / 40, 0), 1)
            QFACE[fid] = (sh, lt)
        return QFACE

    S.face_q = face_q

    S.cal_info = cal_info

    def cal_best(d, info, ks):
        """The best photo of these days: of their candidates (cal_info), the one that also has the sharpest, best lit
        face of someone you named (or one nearly as good, so the pictures change a little from start to start)."""
        _, _, cands, bf = info
        cs = [c for k in ks for c in cands.get(k, ())]
        if not cs:
            return None
        fq = face_q(d, [bf[p] for _, p in cs if p in bf])
        def score(c):
            sh, lt = fq.get(bf.get(c[1]), (0.5, 0.0))
            return c[0] + 0.5 * sh + lt
        sc = [(score(c), c[1]) for c in cs]
        top = max(x for x, _ in sc)
        # any of the ones nearly as good: a new pick each time Whoto starts, the same while it runs
        return random.Random(f"{CAL_SEED}/{ks[0]}/{len(ks)}").choice(sorted(p for x, p in sc if x >= top - 0.08))

    @app.route("/calendar")
    def old_calendar():
        """A year in photos (y=, best=1). The rest is the calendar of Photos."""
        a = request.args
        y = a.get("y", "")
        if a.get("best") != "1" or not re.fullmatch(r"\d{4}", y):
            day = a.get("d", "") if re.fullmatch(DAY_RE, a.get("d", "")) else ""
            return moved("" if day else "calendar", when=day or a.get("m") or y)
        d = db()
        count = {}
        for k, v in cal_info(d)[0].items():
            count[k[:4]] = count.get(k[:4], 0) + v[0]
        if y not in count:
            return redirect("/photos?as=calendar")
        ys = sorted(count)
        i = ys.index(y)
        url = lambda x: f"/calendar?y={x}&best=1"
        prv, nxt = ys[i - 1] if i else None, ys[i + 1] if i + 1 < len(ys) else None
        nav = ('<div class="calnav">' + (f'<a class="btn" href="{url(prv)}">‹ {prv}</a>' if prv else "")
               + '<select title="Go to a year" onchange="location.href=\'/calendar?best=1&y=\'+this.value">'
               + "".join(f'<option value="{x}"{" selected" if x == y else ""}>{x} ({count[x]:,})</option>' for x in reversed(ys)) + "</select>"
               + (f'<a class="btn" href="{url(nxt)}">{nxt} ›</a>' if nxt else "") + cal_keys(prv and url(prv), nxt and url(nxt)) + "</div>")
        return page(f"{y} in photos", f'<div class="calcrumb"><a href="/photos?as=calendar">Calendar</a> › <a href="/photos?when={y}&as=calendar">{y}</a> › <b>Year in photos</b></div>'
                    f"<h1>{y} in photos</h1>{nav}" + S.year_html(d, y, count.get(str(int(y) - 1))), "calendar")

    def calendar_page(f):
        """The photos of the filter as a calendar: every year, or the year or month of its date. A day opens the list."""
        import calendar as _cal
        d, when = f.d, next((v for k, v, _ in f.parts if k == "when"), "")
        at = when if re.fullmatch(r"\d{4}(-\d\d(-\d\d)?)?", when) else ""  # one year, month or day: the ones around it are shown too
        rows, note, _ = S.fitting(f)
        f0, rows0 = f, rows
        if at:
            f0 = f.but("when")
            rows0 = S.fitting(f0)[0]
        info = cal_info(d, f0.url(view="grid") if f0 else "", [r["id"] for r in rows0] if f0 else None)
        days, nodate, cands, _ = info
        today = time.strftime("%Y-%m-%d")
        plural = lambda n, w="photo": f"{n:,} {w}{'' if n == 1 else 's'}"
        url = lambda w="": escape(f.url(drop=("when",), when=w, view="calendar"))
        day_url = lambda k: escape(f.url(when=k, view="grid"))
        best = lambda ks: cal_best(d, info, ks)
        head = S.photo_head(f, len(rows)) + f'<div class="pbar">{f.chips()}</div>{note}'

        def crumb(*parts):
            return '<div class="calcrumb">' + " › ".join(f'<a href="{u}">{escape(t)}</a>' if u else f"<b>{escape(t)}</b>" for t, u in parts) + "</div>"

        def nav(prv, nxt, name, middle=""):
            return ('<div class="calnav">' + (f'<a class="btn" href="{url(prv)}">‹ {name(prv)}</a>' if prv else "") + middle
                    + (f'<a class="btn" href="{url(nxt)}">{name(nxt)} ›</a>' if nxt else "")
                    + cal_keys(prv and f.url(when=prv, view="calendar"), nxt and f.url(when=nxt, view="calendar")) + "</div>")

        def cover(ks):  # the best picture of these days (of the 8 days that look best, with someone you named)
            pool = [k for k in ks if days[k][2]] or ks
            return best(sorted(pool, key=lambda k: -cands[k][0][0])[:8])
        mname = lambda k: f"{_cal.month_name[int(k[5:7])]} {k[:4]}"
        dname = lambda k: f"{int(k[8:])} {_cal.month_name[int(k[5:7])]}"
        longname = lambda k: nice_date(k + " 00:00:00").split(",")[0]
        allk = sorted(days)
        years = sorted({k[:4] for k in days}, reverse=True)
        if not years:
            return page("Calendar", head + (f.nofit() if f and not rows else '<p class="muted">No photos with a date yet.</p>'), "calendar")

        # ---- one month: a picture for each day
        mm = at[:7]
        if re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", mm):
            yy, mo = int(mm[:4]), int(mm[5:])
            first, nd = _cal.monthrange(yy, mo)
            mkeys = sorted({k[:7] for k in days})
            i, j = bisect.bisect_left(mkeys, mm), bisect.bisect_right(mkeys, mm)
            prv = mkeys[i - 1] if i > 0 else None
            nxt = mkeys[j] if j < len(mkeys) else None
            mdays = [k for k in allk if k.startswith(mm)]
            tot = sum(days[k][0] for k in mdays)
            cells = "".join(f'<div class="cw">{w_}</div>' for w_ in WEEK) + "<div></div>" * first
            for dd in range(1, nd + 1):
                k = f"{mm}-{dd:02d}"
                td = (" today" if k == today else "") + (" on" if k == at else "")
                if k in days:
                    n, ph = days[k][0], best([k])
                    cells += (f'<a class="cday{td}" href="{day_url(k)}" title="{escape(longname(k))}: {plural(n)}">'
                              f'<img loading="lazy" src="/thumb/{ph}.jpg" alt=""><span class="dn">{dd}</span><span class="dc">{n:,}</span></a>')
                else:
                    cells += f'<div class="cday empty{td}"><span class="dn">{dd}</span></div>'
            body = (crumb(("Calendar", url()), (mm[:4], url(mm[:4])), (_cal.month_name[mo], ""))
                    + f'<h2 class="calh1">{mname(mm)}</h2>{nav(prv, nxt, mname)}'
                    + (f'<p class="muted">{plural(tot)} on {plural(len(mdays), "day")} this month. Click a day to see its photos.</p>'
                       if tot else '<p class="muted">No photos this month.</p>')
                    + f'<div class="cmonth">{cells}</div>')
            return page(mname(mm), head + body, "calendar")

        # no date, or one that can't be read
        nodate_txt = (f' {plural(nodate)} without a date {"isn&#39;t" if nodate == 1 else "aren&#39;t"} on the calendar.' if nodate else "")
        ycount = {}
        for k, v in days.items():
            ycount[k[:4]] = ycount.get(k[:4], 0) + v[0]

        # ---- one year: twelve small months, each day shaded by how many photos
        yr = at
        if yr in years:
            yi = years.index(yr)
            older = years[yi + 1] if yi + 1 < len(years) else None
            newer = years[yi - 1] if yi > 0 else None
            sel = ('<select title="Go to a year" onchange="location.href=this.value">'
                   + "".join(f'<option value="{url(y_)}"{" selected" if y_ == yr else ""}>{y_} ({ycount[y_]:,})</option>' for y_ in years) + "</select>")
            best_of = f'<a class="btn" href="/calendar?y={yr}&best=1">{ic("image", 16)}Year in photos</a>' if not f0 else ""
            months_ = []
            for mo in range(1, 13):
                mk = f"{yr}-{mo:02d}"
                first, nd = _cal.monthrange(int(yr), mo)
                g = "".join(f'<span class="cw">{w_[0]}</span>' for w_ in WEEK) + "<span></span>" * first
                mt = 0
                for dd in range(1, nd + 1):
                    k = f"{mk}-{dd:02d}"
                    td = " today" if k == today else ""
                    if k in days:
                        n = days[k][0]
                        mt += n
                        lv = 1 if n == 1 else 2 if n <= 5 else 3 if n <= 20 else 4 if n <= 60 else 5
                        g += f'<a class="cd l{lv}{td}" href="{day_url(k)}" title="{escape(longname(k))}: {plural(n)}">{dd}</a>'
                    else:
                        g += f'<span class="cd{td}">{dd}</span>'
                hd = (f'<a class="cmt" href="{url(mk)}" title="See the month">{_cal.month_name[mo]} <span class="muted">{mt:,}</span></a>'
                      if mt else f'<span class="cmt muted">{_cal.month_name[mo]}</span>')
                months_.append(f'<div class="cmon">{hd}<div class="cgrid">{g}</div></div>')
            legend = ('<div class="calleg">Less' + "".join(f'<span class="cd l{i}"></span>' for i in range(1, 6)) + 'More photos</div>')
            body = (crumb(("Calendar", url()), (yr, "")) + f'<h2 class="calh1">{yr}</h2>{nav(older, newer, str, sel)[:-6]}{best_of}</div>'
                    f'<p class="muted">{plural(ycount[yr])} in {yr}. Click a day to see its photos, '
                    f'or a month for a picture of each day.</p>{legend}<div class="calyear">{"".join(months_)}</div>')
            return page(f"Calendar {yr}", head + body, "calendar")

        # ---- every year, and the same day in earlier years
        otd = [k for k in reversed(allk) if k[5:] == today[5:]]
        otd_html = ""
        if otd:
            cards = []
            for k in otd[:12]:
                ago = int(today[:4]) - int(k[:4])
                lbl = "Today" if ago == 0 else ("1 year ago" if ago == 1 else f"{ago} years ago")
                cards.append(f'<a href="{day_url(k)}" title="{escape(longname(k))}"><img loading="lazy" src="/thumb/{best([k])}.jpg" alt="">'
                             f'<b>{k[:4]}</b><span>{lbl} · {plural(days[k][0])}</span></a>')
            otd_html = (f'<h2 class="calh2">On this day, {escape(dname(today))}</h2><div class="cotd">{"".join(cards)}</div>')
        ycards = []
        for y_ in years:
            yk = [k for k in allk if k.startswith(y_)]
            per_m = [0] * 12
            for k in yk:
                per_m[int(k[5:7]) - 1] += days[k][0]
            top = max(per_m) or 1
            bars = "".join(f'<i class="{"" if c_ else "z"}" style="height:{max(8, round(100 * c_ / top)) if c_ else 8}%" '
                           f'title="{_cal.month_name[m_ + 1]}: {plural(c_)}"></i>' for m_, c_ in enumerate(per_m))
            ycards.append(f'<a class="cyc" href="{url(y_)}"><img loading="lazy" src="/thumb/{cover(yk)}.jpg" alt="">'
                          f'<div class="cyb"><div class="cyy">{y_}</div><div class="cyn">{plural(ycount[y_])} · {plural(len(yk), "day")}</div>'
                          f'<div class="cbars">{bars}</div></div></a>')
        tot = sum(ycount.values())
        body = (f'<p class="muted">{plural(tot)} over {plural(len(years), "year")}. Click a year to see its days.{nodate_txt}</p>'
                + ("" if f else S.year_banner(d)) + otd_html + '<h2 class="calh2">Years</h2>' + f'<div class="cyears">{"".join(ycards)}</div>')
        return page("Calendar", head + body, "calendar")
    S.calendar_page = calendar_page

    @app.route("/api/search")
    def api_search():
        """The top search box, besides people: years, months, days and places. Each opens Photos with it."""
        import calendar as _cal
        d = db()
        q = " ".join((request.args.get("q") or "").split())
        ql = q.lower()
        if not q:
            return jsonify([])
        days = cal_info(d)[0]
        yc, mc = {}, {}
        for k, v in days.items():
            yc[k[:4]] = yc.get(k[:4], 0) + v[0]
            mc[k[:7]] = mc.get(k[:7], 0) + v[0]
        out = []
        months = {}
        for i in range(1, 13):
            months[_cal.month_name[i].lower()] = i
            months[_cal.month_abbr[i].lower()] = i

        def month_no(w):
            w = w.rstrip(".")
            if w.isdigit():
                return int(w) if 1 <= int(w) <= 12 else None
            hit = [i for nm, i in months.items() if len(w) >= 3 and nm.startswith(w)]
            return hit[0] if hit else None

        def add_month(y, mo):
            k = f"{y}-{mo:02d}"
            if mo and k in mc:
                out.append(dict(kind="date", label=f"{_cal.month_name[mo]} {y}", n=mc[k], url=f"/photos?when={k}"))
        m_ = re.fullmatch(r"(\d{4})\s*[-/.年]\s*(\d{1,2})\s*[-/.月]\s*(\d{1,2})\s*日?", ql)
        if m_:
            k = f"{m_[1]}-{int(m_[2]):02d}-{int(m_[3]):02d}"
            if k in days:
                out.append(dict(kind="date", label=nice_date(k + " 00:00:00").split(",")[0], n=days[k][0], url=f"/photos?when={k}"))
        for pat, yi, mi in ((r"(\d{4})\s*[-/.年]\s*(\d{1,2})\s*月?", 1, 2), (r"(\d{1,2})\s*[-/.]\s*(\d{4})", 2, 1),
                            (r"([a-z]+)\.?\s+(\d{4})", 2, 1), (r"(\d{4})\s+([a-z]+)", 1, 2)):
            m_ = re.fullmatch(pat, ql)
            if m_:
                mo = month_no(m_[mi])
                if mo:
                    add_month(m_[yi], mo)
        m_ = re.fullmatch(r"(\d{2,4})\s*年?", ql)
        if m_:
            for y in sorted((y for y in yc if y.startswith(m_[1])), reverse=True)[:5]:
                out.append(dict(kind="date", label=y, n=yc[y], url=f"/photos?when={y}"))
        if len(ql) >= 2 and not ql.isdigit():
            plist = memo("place_list", lambda: d.execute(
                "SELECT place, COUNT(*) FROM photo_gps WHERE place IS NOT NULL AND lat IS NOT NULL GROUP BY place").fetchall())
            agg = {}
            for place, n in plist:
                parts = place.removeprefix("Near ").split(", ")
                i = next((i for i, x in enumerate(parts) if ql in x.lower()), None)
                if i is not None:
                    a = agg.setdefault(tuple(parts[i:]), [0, parts[i].lower().startswith(ql)])
                    a[0] += n
            for key, (n, starts) in sorted(agg.items(), key=lambda kv: (not kv[1][1], -kv[1][0]))[:6]:
                out.append(dict(kind="place", label=", ".join(key), n=n, url="/photos?" + urlencode([("at", x) for x in key[:3]], quote_via=quote)))
        return jsonify(out[:10])

    @app.route("/lib/<name>")
    def map_lib(name):
        """The map's code and world outline, from this computer."""
        if name not in MAP_LIB and name != "world.json":
            abort(404)
        f = places_dir / "lib" / name
        if not f.exists():
            try:
                ensure_map_files(places_dir)
            except Exception:
                abort(404)
        return send_file(f, max_age=7 * 86400)

    @app.route("/api/towns")
    def towns():
        """The biggest towns in this part of the map: [name, lat, lon], for names on the offline map."""
        try:
            s_, w, n, e = (float(request.args[k]) for k in ("s", "w", "n", "e"))
        except (KeyError, ValueError):
            abort(400)
        try:
            gz = gazetteer(places_dir)
        except Exception:
            return jsonify([])
        lat, lon = gz["lat"], gz["lon"]
        m = (lat >= s_) & (lat <= n)
        if e - w < 360:
            w0 = (w + 180) % 360 - 180  # the map may show the world more than once: compare on one copy
            x = (lon - w0) % 360
            m &= x <= e - w
        idx = np.nonzero(m)[0]
        idx = idx[np.argsort(-gz["pop"][idx], kind="stable")][:150]
        return jsonify([[gz["short"][i], float(lat[i]), float(w + (lon[i] - w) % 360) if e - w < 360 else float(lon[i])]
                        for i in idx])

    @app.route("/api/places/status")
    def places_status():
        return jsonify({k: v for k, v in PLACES.items() if k not in ("stop", "key")})

    @app.post("/api/places/stop")
    def places_stop():
        PLACES["stop"] = True
        return jsonify(ok=True)

    @app.route("/places")
    def old_places():
        return moved("map", box=request.args.get("box"), photo=request.args.get("photo"))

    def map_page(f):
        """The photos of the filter on a map. It starts at the area chosen (box) or at one photo (photo=)."""
        d, f0 = f.d, f.but("box") if f.box else f
        running = places_start(d)
        rows, note, _ = S.fitting(f)
        rows0 = S.fitting(f0)[0] if f.box else rows  # moving the map finds what's outside the area too
        ids, lat, lon = S.spots(d)
        at = dict(zip(ids.tolist(), zip(lat.round(5).tolist(), lon.round(5).tolist())))
        pts = [[r["id"], *at[r["id"]]] for r in rows0 if r["id"] in at]
        focus = request.args.get("photo", "")
        n, without = len(pts), len(rows0) - len(pts)
        line = f'<span><b>{n:,}</b> <span>on the map</span></span>'
        if without:
            line += f' · <a href="{escape(f0.url(place="no", view="grid"))}"><b>{without:,}</b> <span>without a location</span></a>'
        head = S.photo_head(f, len(rows)) + f'<div class="pbar">{f.chips()}</div>{note}<p class="muted mline">{line}</p>'
        job = ('<div id="pljob" class="scanjob"><div class="sjtext">Reading where photos were taken …</div><div class="prog"><i></i></div>'
               '<button class="sjstop" onclick="apiq(\'/api/places/stop\',{})">Stop</button></div>'
               '<p class="muted">The first time this reads every photo (only the few bytes where the location is kept, '
               'a few minutes for all of them). New photos are read after each scan.</p><script>placesPoll()</script>'
               if running else "")
        if PLACES["state"] == "error" and not running:
            job = f'<p class="note">{escape(PLACES["text"])}</p>'
        if not len(ids):
            return page("Places", head + job + ("" if running else
                        '<p class="muted">None of these photos have a location. Phones save one when location is on '
                        'for the camera; most cameras don\'t.</p>'), "places")
        data = json.dumps({"pts": pts, "box": f.box, "focus": at.get(int(focus)) if focus.isdigit() else None}).replace("</", "<\\/")
        body = (head + job + f'{LEAFLET}{LEAFLET_CLUSTER}<div id="map" class="map"></div>'
                '<div class="mhead"><div class="month" id="mvis"></div><a class="btn" id="mgo" hidden>' + ic("grid", 16) + '<span>Open these in Photos</span></a></div>'
                '<div class="photos" id="mphotos"></div><p><button id="mmore" style="display:none">Show more</button></p>'
                + ('<p class="muted" style="font-size:13px">The map is drawn on this computer (offline map: <a href="/settings">Settings</a>). '
                   'Place names: GeoNames; country outlines: Natural Earth.</p>' if map_offline(d) else
                   '<p class="muted" style="font-size:13px">The map pictures come from OpenStreetMap over the internet; your photos '
                   'and their locations stay on this computer. Without internet, a plainer map drawn on this computer '
                   'is shown instead. Place names: GeoNames; country outlines: Natural Earth.</p>')
                + f'<script type="application/json" id="mapd">{data}</script><script>placesMap()</script>')
        return page("Places", body, "places")
    S.map_page = map_page
