"""Photos together, Calendar, Places and the search box."""

import json
import math
import random
import re
import time

import cv2
import numpy as np

from ..db import face_data
from ..places import ensure_map_files, gazetteer, MAP_LIB, map_offline, nice_date
from .icons import ic


def register(app, S):
    """Add these pages to the app. S: what the pages share (shared.build)."""
    from flask import abort, jsonify, redirect, request, send_file
    from markupsafe import escape
    _in, by_time, db, LEAFLET, memo, page = S._in, S.by_time, S.db, S.LEAFLET, S.memo, S.page
    people_summary, per_arg, pg_arg, photo_grid = S.people_summary, S.per_arg, S.pg_arg, S.photo_grid
    photo_order, pick_covers, PLACES, places_dir, places_start = S.photo_order, S.pick_covers, S.PLACES, S.places_dir, S.places_start
    state = S.state

    SHOWS = (("", "All photos"), ("people", "With people"), ("named", "With people you named"))

    def show_arg():
        s_ = request.args.get("show", "")
        return s_ if s_ in ("people", "named") else ""

    def show_sql(show, a):
        """SQL that keeps only the photos (table alias a) with people, or with people you named."""
        if show == "people":
            return f" AND {a}.nfaces > 0"
        if show == "named":
            return (f" AND EXISTS(SELECT 1 FROM faces sf JOIN persons sq ON sq.id=sf.person_id "
                    f"WHERE sf.photo_id={a}.id AND sq.name IS NOT NULL)")
        return ""

    def show_tabs(base, show, extra=""):
        return ('<div class="tabs"><span class="tlbl">Show</span>'
                + "".join(f'<a href="{base}{"?show=" + k if k else ""}" class="{"on" if k == show else ""}">{t}</a>' for k, t in SHOWS)
                + f'{extra}</div>')

    @app.route("/together")
    def together():
        """Photos that several people are all in (only=1: and no one else)."""
        d = db()
        want = list(dict.fromkeys(int(x) for x in request.args.get("ids", "").split(",") if x.strip().isdigit()))[:PEOPLE_MAX]
        only = request.args.get("only") == "1"
        names = {r["id"]: r["name"] for r in _in(d, "SELECT id, name FROM persons WHERE id IN (?)", want)}
        ids = [i for i in want if i in names]
        covers = {p["id"]: p["cover"] for p in memo("people", lambda: people_summary(d))}

        def make():
            fd, person, po = face_data(d), state(d)[0], photo_order(d)
            ph = None
            for i in ids:
                s = np.unique(fd["photo"][person == i])
                ph = np.intersect1d(s, po["ids"]) if ph is None else np.intersect1d(ph, s, assume_unique=True)
            if only:  # no faces of anyone else (ungrouped faces count too)
                ph = np.setdiff1d(ph, np.unique(fd["photo"][~np.isin(person, ids)]), assume_unique=True)
            if len(ph) and len(po["ids"]):
                pos = np.clip(np.searchsorted(po["ids"], ph), 0, len(po["ids"]) - 1)
                ph = ph[np.argsort(po["rank"][pos], kind="stable")]
            return [{"id": int(x), "taken": po["taken"].get(int(x))} for x in ph]
        phs = memo(("together", tuple(ids), only), make) if ids else []

        q = lambda **kw: "/together?" + "&".join(f"{k}={v}" for k, v in
                                                 {"ids": ",".join(map(str, ids)), "only": "1" if only else "",
                                                  "sort": "old" if request.args.get("sort") == "old" else "", **kw}.items() if v)
        chips = "".join(
            '<span class="chip">' + (f'<img src="/face/{covers[i]}.jpg" alt="">' if i in covers else "")
            + f'<a href="/p/{i}">{escape(names[i] or "Unnamed group")}</a>'
            f'<a class="x" href="{q(ids=",".join(str(j) for j in ids if j != i))}" title="Take out">×</a></span>' for i in ids)
        pick = (f'<div class="chips">{chips}<input type="text" id="tadd" data-ids="{",".join(map(str, ids))}" '
                f'placeholder="{"Add someone else…" if ids else "Type a name…"}" autocomplete="off" spellcheck="false"></div>'
                if len(ids) < PEOPLE_MAX else f'<div class="chips">{chips}<span class="muted wmax">Up to {PEOPLE_MAX} people</span></div>')
        if not ids:
            body = ('<h1>Photos together</h1>'
                    '<p class="muted">Pick two or more people to see the photos they\'re all in. '
                    'Type part of a name, ↑↓ and Enter to add someone; Backspace in the empty box takes out the last one.</p>' + pick)
            return page("Together", body, "together")
        nm = [str(escape(names[i] or "Unnamed group")) for i in ids]
        who = nm[0] if len(nm) == 1 else ", ".join(nm[:-1]) + " and " + nm[-1]
        pg, per = pg_arg(), per_arg("photos")
        rows = phs[(pg - 1) * per: pg * per]
        sw = (f'<div class="tabs"><span class="tlbl">Show</span><a href="{q(only="")}" class="{"" if only else "on"}">With anyone else too</a>'
              f'<a href="{q(only="1")}" class="{"on" if only else ""}" title="Only photos where no one else has a face">Just them</a></div>')
        n = len(phs)
        summary = (f'{n:,} photo{"s" if n != 1 else ""} with {"all " if len(ids) > 2 else ("both " if len(ids) == 2 else "")}'
                   f'{who}{" and no one else" if only else ""}' if len(ids) > 1 else f'{n:,} photos of {who}. Add someone else to narrow it down.')
        if len(ids) > 1:
            when = [r["taken"] for r in phs if (r["taken"] or "")[:4].isdigit()]
            if len(when) > 1:  # newest first
                first, last = (nice_date(t).split(",")[0] for t in (when[-1], when[0]))
                summary += f'</p><p class="muted"><span>First photo together:</span> <span>{first}</span> · <span>Latest:</span> <span>{last}</span>'
        sp, old = by_time(phs)
        pq = ",".join(map(str, ids))
        them = who if len(ids) == 1 else ("both of them" if len(ids) == 2 else "all of them")
        go = (f'<div class="bar"><div class="btngroup">'
              f'<a class="btn" href="/places?person={pq}" title="Where the photos with {them} were taken">{ic("map", 16)}Places</a>'
              f'<a class="btn" href="/calendar?person={pq}" title="The days with {them} in photos">{ic("calendar", 16)}Calendar</a>'
              f'</div></div>')
        body = (f'<h1>Photos together</h1>{pick}{sw}{go}<p class="muted">{summary}</p>'
                + (photo_grid(sp, pg, per, q(sort=""), old) if rows else '<p class="muted">No photos with all of them.</p>'))
        return page(" + ".join(names[i] or "Unnamed" for i in ids), body, "together")
    LEAFLET_CLUSTER = '<link rel="stylesheet" href="/lib/MarkerCluster.css"><script src="/lib/leaflet.markercluster.js"></script>'

    WEEK = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
    SHOW_WHAT = {"": "", "people": " with people", "named": " with people you named"}
    DAY_RE = r"\d{4}-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])"

    PEOPLE_MAX = 5  # people picked at once (Photos together, Calendar, Places)

    def people_arg(d, key="person"):
        """[(id, name)] from ?person=1,2,3: the people picked (up to PEOPLE_MAX, ones that exist)."""
        want = list(dict.fromkeys(int(x) for x in request.args.get(key, "").split(",") if x.strip().isdigit()))[:PEOPLE_MAX]
        names = {r["id"]: r["name"] for r in _in(d, "SELECT id, name FROM persons WHERE id IN (?)", want)} if want else {}
        return [(i, names[i] or "Unnamed group") for i in want if i in names]

    def who_text(ppl):
        nm = [n for _, n in ppl]
        return nm[0] if len(nm) == 1 else ", ".join(nm[:-1]) + " and " + nm[-1]

    def who_bar(d, param, ppl, label=""):
        """The people picked, like Photos together: a chip each (× takes them out), then a box to type the next
        name (↑↓ Enter; Backspace in the empty box takes out the last one). Up to PEOPLE_MAX."""
        covers = pick_covers(d, [i for i, _ in ppl])
        chips = "".join('<span class="chip">' + (f'<img src="/face/{covers[i]}.jpg" alt="">' if covers.get(i) else "")
                        + f'<a href="/p/{i}">{escape(n)}</a>'
                        f'<button class="x wx" title="Take {escape(n)} out" data-param="{param}" data-id="{i}" onclick="whoDel(this)">×</button></span>'
                        for i, n in ppl)
        box = (f'<input type="text" class="whoin" data-param="{param}" autocomplete="off" spellcheck="false" '
               f'placeholder="{"Add someone else…" if ppl else "Type a name to see only their photos…"}" '
               f'title="Only the photos all of them are in">' if len(ppl) < PEOPLE_MAX else
               f'<span class="muted wmax">Up to {PEOPLE_MAX} people</span>')
        return f'<div class="chips whochips">{chips}{box}</div>'

    def cal_sql(show, who):
        """SQL keeping only the photos (alias p) of the Show filter, and that all of these people (`who`) are in."""
        ids = (who,) if isinstance(who, int) else (who or ())
        return show_sql(show, "p") + "".join(f" AND EXISTS(SELECT 1 FROM faces cf{k} WHERE cf{k}.photo_id=p.id AND cf{k}.person_id={int(i)})"
                                             for k, i in enumerate(ids))

    def cal_photos(d, show, who=None):
        """The photos of the Show filter that all of these people (`who`) are in: a numpy array of ids, or None for all.
        From the face cache (in the database this is one subquery per photo: seconds on a big library)."""
        ids = (who,) if isinstance(who, int) else tuple(who or ())
        fd, person = face_data(d), state(d)[0]
        keep = None
        for i in ids:
            ph = np.unique(fd["photo"][person == i])
            keep = ph if keep is None else np.intersect1d(keep, ph, assume_unique=True)
        if not ids and show:
            if show == "people":
                ph = np.unique(fd["photo"])
            else:  # named: anyone with a name (hidden too, like show_sql)
                named = np.array([r[0] for r in d.execute("SELECT id FROM persons WHERE name IS NOT NULL")], np.int64)
                ph = np.unique(fd["photo"][np.isin(person, named)])
            keep = ph
        return keep

    def cal_info(d, show, who=None):
        """(days, photos without a readable date, candidates, faces). days: {'YYYY-MM-DD': (photos that day, its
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
            keep = cal_photos(d, show, who)
            keep_s = None if keep is None else set(keep.tolist())
            out, ok = {}, {}
            for t, pid in po["bytime"]:
                if keep_s is not None and pid not in keep_s:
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
            good = len(po["good"]) if keep is None else len(np.intersect1d(po["good"], keep, assume_unique=True))
            return days, max(good - sum(v[0] for v in days.values()), 0), cands, bf
        return memo(("cal", show, who), make)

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

    def cal_best(d, show, who, ks):
        """The best photo of these days: of their candidates (cal_info), the one that also has the sharpest, best lit
        face of someone you named (or one nearly as good, so the pictures change a little from start to start)."""
        _, _, cands, bf = cal_info(d, show, who)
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

    def cal_days(d, show, who=None):
        return cal_info(d, show, who)[0]

    @app.route("/calendar")
    def calendar_page():
        import calendar as _cal
        import bisect
        d = db()
        show = show_arg()
        ppl = people_arg(d)
        person = tuple(i for i, _ in ppl)  # only the photos all of them are in
        pname = who_text(ppl) if ppl else ""
        show = "" if person else show
        days = cal_days(d, show, person or None)
        sq = (f"&show={show}" if show else "") + (f"&person={','.join(map(str, person))}" if person else "")
        what = f" with {escape(pname)}" if person else SHOW_WHAT[show]
        today = time.strftime("%Y-%m-%d")
        plural = lambda n, w="photo": f"{n:,} {w}{'' if n == 1 else 's'}"
        url = lambda q: f"/calendar?{q}{sq}" if q else ("/calendar" + ("?" + sq[1:] if sq else ""))
        pbar = who_bar(d, "person", ppl, "Whose photos")

        def stabs(q):
            if person:
                return pbar
            return pbar + ('<div class="tabs"><span class="tlbl">Show</span>' + "".join(
                f'<a href="/calendar?{q + "&" if q else ""}{"show=" + k if k else ""}" class="{"on" if k == show else ""}">{t}</a>'
                for k, t in SHOWS) + '</div>')

        def crumb(*parts):
            return ('<div class="calcrumb">' + " › ".join(
                f'<a href="{u}">{escape(t)}</a>' if u else f'<b>{escape(t)}</b>' for t, u in parts) + '</div>')

        def keys(prev, nxt, what_):  # ← → go to the previous / next one
            return (f'<script>calKeys({json.dumps(prev)},{json.dumps(nxt)})</script>'
                    + (f'<span class="calhint">← → keys: {what_}</span>' if prev or nxt else ""))

        cands = cal_info(d, show, person or None)[2]
        best = lambda ks: cal_best(d, show, person or None, ks)

        def cover(ks):  # the best picture of these days (of the 8 days that look best, with someone you named)
            pool = [k for k in ks if days[k][2]] or ks
            return best(sorted(pool, key=lambda k: -cands[k][0][0])[:8])
        mname = lambda k: f"{_cal.month_name[int(k[5:7])]} {k[:4]}"
        dname = lambda k: f"{int(k[8:])} {_cal.month_name[int(k[5:7])]}"
        longname = lambda k: nice_date(k + " 00:00:00").split(",")[0]
        allk = sorted(days)
        years = sorted({k[:4] for k in days}, reverse=True)
        if not years:
            body = ('<h1>Calendar</h1>' + stabs("") + f'<p class="muted">No photos{what} with a date yet.</p>')
            return page("Calendar" + (f" · {pname}" if person else ""), body, "calendar")

        # ---- one day: all its photos, who's in them, and the same day in other years
        day = request.args.get("d", "")
        if re.fullmatch(DAY_RE, day):
            ppl = d.execute("SELECT q.id, q.name, COUNT(DISTINCT p.id) FROM photos p JOIN faces f ON f.photo_id=p.id "
                            "JOIN persons q ON q.id=f.person_id WHERE p.missing_since IS NULL AND p.taken >= ? AND p.taken < ? AND q.name IS NOT NULL "
                            "AND q.hidden=0" + cal_sql(show, person) + " GROUP BY q.id ORDER BY 3 DESC, q.name", (day, day + "~")).fetchall()
            w = request.args.get("who", "")
            who = int(w) if w.isdigit() and int(w) in {r[0] for r in ppl} else None
            wq = f"&who={who}" if who else ""
            phs = [{"id": r[0], "taken": r[1]} for r in d.execute(
                "SELECT p.id, p.taken FROM photos p WHERE p.missing_since IS NULL AND p.taken >= ? AND p.taken < ?" + cal_sql(show, person)
                + (" AND EXISTS(SELECT 1 FROM faces wf WHERE wf.photo_id=p.id AND wf.person_id=?)" if who else "")
                + " ORDER BY p.taken DESC, p.id DESC", (day, day + "~") + ((who,) if who else ()))]
            old = request.args.get("sort") == "old"
            if old:
                phs.reverse()
            i, j = bisect.bisect_left(allk, day), bisect.bisect_right(allk, day)
            prv = allk[i - 1] if i > 0 else None
            nxt = allk[j] if j < len(allk) else None
            nav = ('<div class="calnav">'
                   + (f'<a class="btn" href="{url("d=" + prv)}" title="The day before with photos">‹ {escape(longname(prv))}</a>' if prv else "")
                   + (f'<a class="btn" href="{url("d=" + nxt)}" title="The next day with photos">{escape(longname(nxt))} ›</a>' if nxt else "")
                   + keys(prv and url("d=" + prv), nxt and url("d=" + nxt), "the day before / after") + '</div>')
            mdays = [k for k in allk if k.startswith(day[:7])]
            strip = (f'<div class="cstrip"><span class="tlbl">{_cal.month_name[int(day[5:7])]}</span>' + "".join(
                f'<a class="cd{" on" if k == day else ""}{" today" if k == today else ""}" href="{url("d=" + k)}" '
                f'title="{escape(longname(k))}: {plural(days[k][0])}">{int(k[8:])}</a>' for k in mdays) + '</div>') if len(mdays) > 1 else ""
            covers = {r["id"]: r["cover"] for r in memo("people", lambda: people_summary(d))}
            chips = ""
            if ppl:
                chips = ('<div class="cppl"><span class="tlbl">Who</span>'
                         f'<a class="cpp all{"" if who else " on"}" href="{url("d=" + day)}">Everyone</a>'
                         + "".join(f'<a class="cpp{" on" if pid_ == who else ""}{" xtra" if ix >= 12 and pid_ != who else ""}" '
                                   f'href="{url(f"d={day}&who={pid_}")}" title="Only the photos with {escape(nm)}">'
                                   + (f'<img src="/face/{covers[pid_]}.jpg" alt="">' if covers.get(pid_) else "")
                                   + f'{escape(nm)} <span class="muted">{n_:,}</span></a>' for ix, (pid_, nm, n_) in enumerate(ppl))
                         + (f'<button class="cpp all cmore" onclick="this.parentNode.classList.add(\'open\')">+{len(ppl) - 12} more</button>'
                            if len(ppl) > 12 else "") + '</div>')
            other = [k for k in reversed(allk) if k[5:] == day[5:] and k != day]
            otd = ('<div class="cppl"><span class="tlbl">Same day in other years</span>' + "".join(
                f'<a class="cpp all" href="{url("d=" + k)}" title="{escape(longname(k))}">{k[:4]} <span class="muted">{days[k][0]:,}</span></a>'
                for k in other[:12]) + '</div>') if other else ""
            n_all = days.get(day, (0,))[0]
            whoname = next((nm for pid_, nm, _ in ppl if pid_ == who), "")
            title = longname(day)
            body = (crumb(("Calendar", url("")), (day[:4], url("y=" + day[:4])), (_cal.month_name[int(day[5:7])], url("m=" + day[:7])), (dname(day), ""))
                    + f'<h1>{escape(title)}{" · Today" if day == today else ""}</h1>{nav}{strip}{chips}{otd}{stabs("d=" + day + wq)}'
                    + (f'<p class="muted">{plural(len(phs))} with {escape(whoname)}, of {plural(n_all)}{what} that day.</p>' if who else
                       f'<p class="muted">{plural(len(phs))}{what} taken that day.</p>')
                    + (photo_grid(phs, pg_arg(), per_arg("photos"), url(f"d={day}{wq}"), old) if phs else ""))
            return page(title + (f" · {pname}" if person else ""), body, "calendar")

        # ---- one month: a picture for each day
        mm = request.args.get("m", "")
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
                td = " today" if k == today else ""
                if k in days:
                    n, ph = days[k][0], best([k])
                    cells += (f'<a class="cday{td}" href="{url("d=" + k)}" title="{escape(longname(k))}: {plural(n)}">'
                              f'<img loading="lazy" src="/thumb/{ph}.jpg" alt=""><span class="dn">{dd}</span><span class="dc">{n:,}</span></a>')
                else:
                    cells += f'<div class="cday empty{td}"><span class="dn">{dd}</span></div>'
            nav = ('<div class="calnav">'
                   + (f'<a class="btn" href="{url("m=" + prv)}">‹ {mname(prv)}</a>' if prv else "")
                   + (f'<a class="btn" href="{url("m=" + nxt)}">{mname(nxt)} ›</a>' if nxt else "")
                   + keys(prv and url("m=" + prv), nxt and url("m=" + nxt), "the month before / after") + '</div>')
            body = (crumb(("Calendar", url("")), (mm[:4], url("y=" + mm[:4])), (_cal.month_name[mo], ""))
                    + f'<h1>{mname(mm)}</h1>{nav}{stabs("m=" + mm)}'
                    + (f'<p class="muted">{plural(tot)}{what} on {plural(len(mdays), "day")} this month. Click a day to see its photos.</p>'
                       if tot else f'<p class="muted">No photos{what} this month.</p>')
                    + f'<div class="cmonth">{cells}</div>')
            return page(mname(mm) + (f" · {pname}" if person else ""), body, "calendar")

        # no date, or one that can't be read
        nodate = cal_info(d, show, person or None)[1]
        nodate_txt = (f' {plural(nodate)} without a date {"isn&#39;t" if nodate == 1 else "aren&#39;t"} on the calendar.' if nodate else "")
        ycount = {}
        for k, v in days.items():
            ycount[k[:4]] = ycount.get(k[:4], 0) + v[0]

        # ---- one year: twelve small months, each day shaded by how many photos
        yr = request.args.get("y", "")
        if yr in years:
            yi = years.index(yr)
            older = years[yi + 1] if yi + 1 < len(years) else None
            newer = years[yi - 1] if yi > 0 else None
            view = request.args.get("best") == "1" and not person
            url0, vq = url, "&best=1" if view else ""
            yurl = lambda y_: (f"/calendar?y={y_}&best=1" if view else url0("y=" + y_))
            ytabs = ("" if person else f'<div class="tabs"><a href="{url("y=" + yr)}" class="{"" if view else "on"}">Days</a>'
                     f'<a href="/calendar?y={yr}&best=1" class="{"on" if view else ""}">Year in photos</a></div>')
            sel = ('<select title="Go to a year" onchange="location.href=\'/calendar?y=\'+this.value+\'' + (vq or sq) + '\'">'
                   + "".join(f'<option value="{y_}"{" selected" if y_ == yr else ""}>{y_} ({ycount[y_]:,})</option>' for y_ in years)
                   + '</select>')
            nav = ('<div class="calnav">'
                   + (f'<a class="btn" href="{yurl(older)}">‹ {older}</a>' if older else "")
                   + sel + (f'<a class="btn" href="{yurl(newer)}">{newer} ›</a>' if newer else "")
                   + keys(older and yurl(older), newer and yurl(newer), "the year before / after") + '</div>')
            if view:
                prev = ycount.get(str(int(yr) - 1)) if not show else None
                return page(f"{yr} in photos", crumb(("Calendar", "/calendar"), (yr, f"/calendar?y={yr}"), ("Year in photos", ""))
                            + f'<h1>{yr} in photos</h1>{nav}{ytabs}' + S.year_html(d, yr, prev), "calendar")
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
                        g += f'<a class="cd l{lv}{td}" href="{url("d=" + k)}" title="{escape(longname(k))}: {plural(n)}">{dd}</a>'
                    else:
                        g += f'<span class="cd{td}">{dd}</span>'
                hd = (f'<a class="cmt" href="{url("m=" + mk)}" title="See the month">{_cal.month_name[mo]} <span class="muted">{mt:,}</span></a>'
                      if mt else f'<span class="cmt muted">{_cal.month_name[mo]}</span>')
                months_.append(f'<div class="cmon">{hd}<div class="cgrid">{g}</div></div>')
            legend = ('<div class="calleg">Fewer' + "".join(f'<span class="cd l{i}"></span>' for i in range(1, 6)) + 'More photos</div>')
            body = (crumb(("Calendar", url("")), (yr, ""))
                    + f'<h1>{yr}</h1>{nav}{ytabs}{stabs("y=" + yr)}'
                    f'<p class="muted">{plural(ycount[yr])}{what} in {yr}. Click a day to see its photos, '
                    f'or a month for a picture of each day.</p>{legend}<div class="calyear">{"".join(months_)}</div>')
            return page(f"Calendar {yr}" + (f" · {pname}" if person else ""), body, "calendar")

        # ---- every year, and the same day in earlier years
        otd = [k for k in reversed(allk) if k[5:] == today[5:]]
        otd_html = ""
        if otd:
            cards = []
            for k in otd[:12]:
                ago = int(today[:4]) - int(k[:4])
                lbl = "Today" if ago == 0 else ("1 year ago" if ago == 1 else f"{ago} years ago")
                cards.append(f'<a href="{url("d=" + k)}" title="{escape(longname(k))}"><img loading="lazy" src="/thumb/{best([k])}.jpg" alt="">'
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
            ycards.append(f'<a class="cyc" href="{url("y=" + y_)}"><img loading="lazy" src="/thumb/{cover(yk)}.jpg" alt="">'
                          f'<div class="cyb"><div class="cyy">{y_}</div><div class="cyn">{plural(ycount[y_])} · {plural(len(yk), "day")}</div>'
                          f'<div class="cbars">{bars}</div></div></a>')
        tot = sum(ycount.values())
        body = (f'<h1>Calendar{" · " + escape(pname) if person else ""}</h1>' + stabs("")
                + f'<p class="muted">{plural(tot)}{what} over {plural(len(years), "year")}. Click a year to see its days.{nodate_txt}</p>'
                + ("" if person else S.year_banner(d)) + otd_html + '<h2 class="calh2">Years</h2>' + f'<div class="cyears">{"".join(ycards)}</div>')
        return page("Calendar" + (f" · {pname}" if person else ""), body, "calendar")

    @app.route("/api/search")
    def api_search():
        """The top search box, besides people: years, months and days (to the Calendar), and places (to Places)."""
        import calendar as _cal
        d = db()
        q = " ".join((request.args.get("q") or "").split())
        ql = q.lower()
        if not q:
            return jsonify([])
        days = cal_days(d, "")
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
                out.append(dict(kind="date", label=f"{_cal.month_name[mo]} {y}", n=mc[k], url=f"/calendar?m={k}"))
        m_ = re.fullmatch(r"(\d{4})\s*[-/.年]\s*(\d{1,2})\s*[-/.月]\s*(\d{1,2})\s*日?", ql)
        if m_:
            k = f"{m_[1]}-{int(m_[2]):02d}-{int(m_[3]):02d}"
            if k in days:
                out.append(dict(kind="date", label=nice_date(k + " 00:00:00").split(",")[0], n=days[k][0], url=f"/calendar?d={k}"))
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
                out.append(dict(kind="date", label=y, n=yc[y], url=f"/calendar?y={y}"))
        if len(ql) >= 2 and not ql.isdigit():
            plist = memo("place_list", lambda: d.execute(
                "SELECT place, COUNT(*), MIN(lat), MIN(lon), MAX(lat), MAX(lon) FROM photo_gps "
                "WHERE place IS NOT NULL AND lat IS NOT NULL GROUP BY place").fetchall())
            agg = {}
            for place, n, s_, w_, n_, e_ in plist:
                parts = place.split(", ")
                for i, part in enumerate(parts):
                    pl = part.lower()
                    if ql in pl:
                        a = agg.setdefault(", ".join(parts[i:]), [0, 90.0, 180.0, -90.0, -180.0, pl.startswith(ql) or pl.startswith("near " + ql)])
                        a[0] += n
                        a[1], a[2], a[3], a[4] = min(a[1], s_), min(a[2], w_), max(a[3], n_), max(a[4], e_)
                        break
            for key, (n, s_, w_, n_, e_, starts) in sorted(agg.items(), key=lambda kv: (not kv[1][5], -kv[1][0]))[:6]:
                out.append(dict(kind="place", label=key, n=n, url=f"/places?box={s_:.5f},{w_:.5f},{n_:.5f},{e_:.5f}"))
        return jsonify(out[:10])

    @app.route("/day/<day>")
    def day_page(day):
        show = show_arg()
        return redirect(f"/calendar?d={day}" + (f"&show={show}" if show else ""))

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

    def places_who(pids, show):
        """SQL for Places: only photos that all these people are in (or the Show filter)."""
        pids = (pids,) if isinstance(pids, int) else tuple(pids or ())
        return ("".join(f" AND g.photo_id IN (SELECT photo_id FROM faces WHERE person_id={int(i)})" for i in pids)
                if pids else show_sql(show, "p"))

    def places_points(d, pids, show=""):
        """[photo, lat, lon] of every photo with a location (that these people are all in; or only with people), newest first."""
        def make():
            q = ("SELECT g.photo_id, g.lat, g.lon FROM photo_gps g JOIN photos p ON p.id=g.photo_id WHERE g.lat IS NOT NULL AND p.missing_since IS NULL"
                 + places_who(pids, show) + " ORDER BY p.taken IS NULL, p.taken DESC, p.id DESC")
            return [[r[0], round(r[1], 5), round(r[2], 5)] for r in d.execute(q)]
        return memo(("places", pids, show), make)

    @app.route("/places")
    def places_page():
        d = db()
        try:
            focus = int(request.args.get("photo") or 0) or None
            box = [float(x) for x in request.args.get("box", "").split(",")] if request.args.get("box") else None
            if box and (len(box) != 4 or not all(math.isfinite(x) for x in box)):
                box = None
        except ValueError:
            abort(404)
        running = places_start(d)
        ppl = people_arg(d)
        pids = tuple(i for i, _ in ppl)  # only the photos all of them are in
        show = "" if pids else show_arg()
        pts = places_points(d, pids, show)
        whon = escape(who_text(ppl)) if ppl else ""
        fc = None
        if focus:
            r = d.execute("SELECT lat, lon FROM photo_gps WHERE photo_id=? AND lat IS NOT NULL", (focus,)).fetchone()
            fc = [r[0], r[1]] if r else None
        n = len(pts)
        what = {"": "", "people": " with people", "named": " with people you named"}[show]
        head = (f'<h1>Places{" · " + whon if ppl else ""}</h1>'
                f'<p class="muted">{n:,} photos{(" with " + whon) if ppl else what} have a location: where the phone or camera was when '
                'it took them. Click a bubble to zoom in, click a photo to open it. The photos in view are listed under the map.</p>'
                + who_bar(d, "person", ppl, "Whose photos")
                + ("" if ppl else show_tabs("/places", show, '<a href="/nopeople" class="tright">Photos without people →</a>')))
        job = ('<div id="pljob" class="scanjob"><div class="sjtext">Reading where photos were taken …</div><div class="prog"><i></i></div>'
               '<button class="sjstop" onclick="apiq(\'/api/places/stop\',{})">Stop</button></div>'
               '<p class="muted">The first time this reads every photo (only the few bytes where the location is kept, '
               'a few minutes for all of them). New photos are read after each scan.</p><script>placesPoll()</script>'
               if running else "")
        if PLACES["state"] == "error" and not running:
            job = f'<p class="note">{escape(PLACES["text"])}</p>'
        if not n:
            return page("Places", head + job + ("" if running else
                        '<p class="muted">None of these photos have a location. Phones save one when location is on '
                        'for the camera; most cameras don\'t.</p>'), "places")
        data = json.dumps({"pts": pts, "focus": fc, "box": box}).replace("</", "<\\/")
        body = (head + job + f'{LEAFLET}{LEAFLET_CLUSTER}<div id="map" class="map"></div>'
                + '<div class="mhead"><div class="month" id="mvis"></div></div><div class="photos" id="mphotos"></div>'
                '<p><button id="mmore" style="display:none">Show more</button></p>'
                + ('<p class="muted" style="font-size:13px">The map is drawn on this computer (offline map: <a href="/settings">Settings</a>). '
                   'Place names: GeoNames; country outlines: Natural Earth.</p>' if map_offline(d) else
                   '<p class="muted" style="font-size:13px">The map pictures come from OpenStreetMap over the internet; your photos '
                   'and their locations stay on this computer. Without internet, a plainer map drawn on this computer '
                   'is shown instead. Place names: GeoNames; country outlines: Natural Earth.</p>')
                + 
                f'<script>PLACESDATA={data};placesMap()</script>')
        return page("Places", body, "places")
