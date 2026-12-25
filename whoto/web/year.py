"""A year in photos: its best photo of each month, who was in it, who came back, and where."""

import time
from bisect import bisect_left

import numpy as np

from ..common import SIDE_TURN
from ..db import face_data
from .icons import ic

AWAY = 3         # "Back again": not in any photo for this many years
MOST = 12        # people listed under First photos with and Back again
PAIR_MIN = 3     # photos two people need together to be listed
CARD_MIN = 20    # photos a year needs before the People page offers it


def register(app, S):
    """Add these pages to the app. S: what the pages share (shared.build)."""
    from flask import abort, jsonify, request
    from markupsafe import escape
    _in, db, memo, photo_order, state = S._in, S.db, S.memo, S.photo_order, S.state
    MONTHS = S.MONTHS
    plural = lambda n, w="photo": f"{n:,} {w}{'' if n == 1 else 's'}"

    def year_sum(d, yr):
        """What the page shows for a year ('2025'), as a dict; None if it has no photos with a date."""
        days, _, cands, bf = S.cal_info(d)
        yk = sorted(k for k in days if k[:4] == yr)
        if not yk:
            return None
        po, fd, (person, conf, _, _) = photo_order(d), face_data(d), state(d)
        people = {r[0]: (r[1], r[2]) for r in d.execute("SELECT id, name, IFNULL(no_year, 0) FROM persons WHERE name IS NOT NULL AND hidden=0")}
        names = {i: n for i, (n, out) in people.items() if not out}
        out = [i for i, (_, o) in people.items() if o]
        skip = set(fd["photo"][np.isin(person, np.array(out, np.int64))].tolist()) if out else set()

        # the best photo of each month: the ones that look best from outside, then the sharpest, best lit face
        months, best = [0] * 12, []
        for k in yk:
            months[int(k[5:7]) - 1] += days[k][0]
        pool = {}
        for k in yk:
            pool.setdefault(int(k[5:7]) - 1, []).extend(c for c in cands[k] if c[1] not in skip)
        pool = {m: sorted(c, reverse=True)[:10] for m, c in pool.items()}
        q = S.face_q(d, [bf[p] for c in pool.values() for _, p in c if p in bf])
        for m in range(12):
            if pool.get(m):
                best.append((m, max(pool[m], key=lambda c: (c[0] + 0.5 * q.get(bf.get(c[1]), (.5, 0))[0] + q.get(bf.get(c[1]), (.5, 0))[1], c[1]))[1]))

        # who: (person, photo) once each, for the photos that have a readable date
        ok = {p: t[:4] for t, p in po["bytime"] if t[:10] in days}
        mi = np.nonzero(np.isin(person, np.array(list(names), np.int64)))[0] if names else np.zeros(0, np.int64)
        seen, inyear = {}, {}   # person: the years they're in photos; photo of this year: who's in it
        n = {}
        for i, p in np.unique(np.stack([person[mi], fd["photo"][mi]], 1), axis=0).tolist() if len(mi) else ():
            y = ok.get(p)
            if y:
                seen.setdefault(i, set()).add(y)
                if y == yr:
                    n[i] = n.get(i, 0) + 1
                    inyear.setdefault(p, []).append(i)
        order = sorted(n, key=lambda i: (-n[i], names[i]))
        pairs = {}
        for who in inyear.values():
            for a in range(len(who)):
                for b in range(a + 1, len(who)):
                    pairs[who[a], who[b]] = pairs.get((who[a], who[b]), 0) + 1
        top2 = sorted((x for x in pairs if pairs[x] >= PAIR_MIN), key=lambda x: (-pairs[x], x))[:3]
        before = {i: max((y for y in seen[i] if y < yr), default=None) for i in order}
        first_year = min(k[:4] for k in days)
        new = [i for i in order if before[i] is None] if yr > first_year else []  # in the first year everyone is new
        back = sorted(((i, before[i]) for i in order if before[i] and int(yr) - int(before[i]) >= AWAY), key=lambda x: x[1])  # longest away first
        more = (max(len(new) - MOST, 0), max(len(back) - MOST, 0))
        new, back = new[:MOST], back[:MOST]

        # a face from that year for everyone shown (not how they look now), and from the year they were last seen
        show = {(i, yr) for i in {*order[:8], *new, *(i for x in top2 for i in x), *(i for i, _ in back)}} | set(back)
        whose = {i for i, _ in show}
        key = lambda i: (int(person[i]), ok.get(int(fd["photo"][i])))
        fm = [i for i in mi.tolist() if int(person[i]) in whose and key(i) in show]
        side = {r[0] for r in _in(d, f"SELECT id FROM faces WHERE turn<{SIDE_TURN} AND id IN (?)", [int(fd["ids"][i]) for i in fm])}
        rank = lambda i: (float(fd["score"][i]) * min(int(fd["px"][i]), 220) / 220 + 0.25 * bool(conf[i]) - 0.5 * (int(fd["ids"][i]) in side), -i)
        face = {}
        for i in fm:
            w = key(i)
            if w not in face or rank(i) > rank(face[w]):
                face[w] = i
        face = {w: int(fd["ids"][i]) for w, i in face.items()}

        towns, lands, located = {}, {}, 0
        yp = [p for p, y in ok.items() if y == yr]
        for r in _in(d, "SELECT place FROM photo_gps WHERE place IS NOT NULL AND lat IS NOT NULL AND photo_id IN (?)", yp):
            parts = r[0].removeprefix("Near ").split(", ")
            located += 1
            t = ", ".join(dict.fromkeys((parts[0], parts[-1])))
            towns[t] = towns.get(t, 0) + 1
            lands[parts[-1]] = lands.get(parts[-1], 0) + 1
        by = lambda c: sorted(c, key=lambda k: (-c[k], k))
        return dict(total=sum(months), days=len(yk), months=months, best=best, people=[(i, n[i]) for i in order[:8]], npeople=len(order),
                    pairs=[(x, pairs[x]) for x in top2], new=new, back=back, more=more, counts=[(i, n[i]) for i in new], face=face, names=names,
                    towns=[(t, towns[t]) for t in by(towns)[:8]], ntowns=len(towns), lands=by(lands), located=located,
                    busy=max(yk, key=lambda k: (days[k][0], k)), nbusy=max(days[k][0] for k in yk),
                    out=[(i, people[i][0]) for i in sorted(out, key=lambda i: people[i][0])])

    def year_html(d, yr, before):
        """The page for a year. before: how many photos the year before it had (None: not compared)."""
        v = memo(("year", yr), lambda: year_sum(d, yr))
        nm = v["names"]
        now = time.strftime("%Y-%m-%d")
        pic = lambda i, y=yr: f'<img loading="lazy" src="/face/{v["face"][i, y]}.jpg" alt="">' if (i, y) in v["face"] else ""
        out_x = lambda i: f'<button class="x" title="Leave this person out of every year in photos" onclick="yearOut({i},1)">×</button>'
        who = lambda i, sub, href: (f'<div class="ywho"><a href="{href}">{pic(i)}<b class="notr">{escape(nm[i])}</b>'
                                    f'<span class="muted">{sub}</span></a>{out_x(i)}</div>')
        # then and now: the year they were last seen, and this one
        then_now = lambda i, y: (f'<div class="ywho yback"><b class="notr">{escape(nm[i])}</b><div class="ytn">'
                                 f'<a href="/photos?who={i}&when={y}" title="last seen in {y}">{pic(i, y)}<span>{y}</span></a><i>→</i>'
                                 f'<a class="now" href="{cal(i)}" title="back in {yr}">{pic(i)}<span>{yr}</span></a></div>'
                                 f'<span class="muted">after {int(yr) - int(y)} years</span>{out_x(i)}</div>')
        cal = lambda i: f"/photos?who={i}&when={yr}"
        busiest = max(range(12), key=lambda m: v["months"][m])
        tile = lambda big, small, href="", cls="": (f'<{"a" if href else "div"} class="ystat"{f" href={href}" if href else ""}><b{cls}>{big}</b>'
                                                    f'<span>{small}</span></{"a" if href else "div"}>')
        stats = [tile(f"{v['total']:,}", "photos" if v["total"] != 1 else "photo"),
                 tile(f"{v['days']:,}", "days with photos" if v["days"] != 1 else "day with photos", f"/photos?when={yr}&as=calendar")]
        if v["npeople"]:
            stats.append(tile(f"{v['npeople']:,}", "people you named" if v["npeople"] != 1 else "person you named"))
        if v["lands"]:
            stats += [tile(f"{len(v['lands']):,}", "countries" if len(v["lands"]) != 1 else "country"),
                      tile(f"{v['ntowns']:,}", "towns" if v["ntowns"] != 1 else "town")]
        stats.append(tile(MONTHS[busiest], "busiest month", f"/photos?when={yr}-{busiest + 1:02d}"))
        if v["nbusy"] > 4:
            stats.append(tile(f'{int(v["busy"][8:])} {MONTHS[int(v["busy"][5:7]) - 1]}', f"busiest day: {plural(v['nbusy'])}", f"/photos?when={v['busy']}"))
        diff = ""
        if yr == now[:4]:
            diff = f'<p class="muted">So far: {yr} isn’t over yet.</p>'
        elif before:
            c = v["total"] - before
            diff = f'<p class="muted">{plural(abs(c))} {"more" if c > 0 else "fewer"} than the year before.</p>' if c else ""
        out = [f'{diff}<div class="ystats">{"".join(stats)}</div>']
        if v["best"]:
            out.append('<h2 class="calh2">The best photo of each month</h2><div class="ybest photos">' + "".join(
                f'<a href="/photo/{p}" data-view="{p}"><img loading="lazy" src="/thumb/{p}.jpg" alt=""><span>{MONTHS[m]}</span></a>'
                for m, p in v["best"]) + '</div>')
        sec = lambda title, items, note="": out.append(f'<h2 class="calh2">{title}</h2>{note}<div class="ywhos">{"".join(items)}</div>') if items else None
        sec("In the most photos", [who(i, plural(c), cal(i)) for i, c in v["people"]])
        if v["pairs"]:
            out.append('<h2 class="calh2">Most often together</h2><div class="ypairs">' + "".join(
                f'<a class="ypair" href="/photos?who={a}&who={b}&when={yr}">{pic(a)}{pic(b)}<span><b class="notr">{escape(nm[a])} &amp; {escape(nm[b])}</b>'
                f'<span class="muted">{plural(c)}</span></span></a>' for (a, b), c in v["pairs"]) + '</div>')
        note = lambda text, more: f'<p class="muted ynote">{text}{f" <span>And {more:,} more.</span>" if more else ""}</p>'
        sec("First photos with", [who(i, plural(dict(v["counts"])[i]), cal(i)) for i in v["new"]],
            note("<span>People who weren’t in any earlier photo.</span>", v["more"][0]))
        sec("Back again", [then_now(i, y) for i, y in v["back"]],
            note(f"<span>People you hadn’t photographed for {AWAY} years or more: then and now.</span>", v["more"][1]))
        if v["towns"]:
            out.append('<h2 class="calh2">Where</h2><div class="cppl">' + "".join(
                f'<span class="cpp all"><span class="notr">{escape(t)}</span> <span class="muted">{c:,}</span></span>' for t, c in v["towns"])
                + '</div>' + (f'<p class="muted">Only photos with a location count: {v["located"]:,} of {v["total"]:,}.</p>'
                              if v["located"] < v["total"] else ""))
        if v["out"]:
            out.append('<div class="cppl yout"><span class="tlbl">Left out</span>' + "".join(
                f'<button class="cpp all" title="Show this person again" onclick="yearOut({i},0)"><span class="notr">{escape(x)}</span> ↶</button>'
                for i, x in v["out"]) + '</div>')
        return "".join(out)

    def year_now(d):
        """The year to offer: this one from mid-December, else last year; else the newest with photos. None: no photos."""
        t = time.strftime("%Y-%m-%d")
        want = t[:4] if t[5:] >= "12-15" else str(int(t[:4]) - 1)
        years = {k[:4] for k in S.cal_info(d)[0]}
        return want if want in years else max(years, default=None)

    def year_banner(d):
        """On the Calendar's first page: the way in, with some of the year's pictures."""
        yr = year_now(d)
        v = yr and memo(("year", yr), lambda: year_sum(d, yr))
        if not v or not v["best"]:
            return ""
        b = v["best"]
        pics = [b[round(i * (len(b) - 1) / 3)][1] for i in range(4)] if len(b) > 4 else [p for _, p in b]
        return (f'<a class="yban" href="/calendar?y={yr}&best=1"><span class="ybt"><b>{yr} in photos</b>'
                f'<span>The best photo of each month, who was there and where you went</span></span><span class="ybp">'
                + "".join(f'<img src="/thumb/{p}.jpg" alt="">' for p in pics) + '</span></a>')

    def year_note(d):
        """On the People page from mid-December to the end of January, until it's closed. Only counts: this page must stay quick."""
        t = time.strftime("%Y-%m-%d")
        if not (t[5:] >= "12-15" or t[5:7] == "01"):
            return ""
        yr = t[:4] if t[5:7] == "12" else str(int(t[:4]) - 1)
        bt = photo_order(d)["bytime"]
        if request.cookies.get("year_seen") == yr or bisect_left(bt, (str(int(yr) + 1),)) - bisect_left(bt, (yr,)) < CARD_MIN:
            return ""
        return (f'<div class="newnote">{ic("calendar", 18)}<span><b>{yr} in photos is ready</b></span>'
                f'<a class="btn" href="/calendar?y={yr}&best=1">Have a look</a>'
                f'<button class="x" title="Close" onclick="setCookie(\'year_seen\',\'{yr}\');this.closest(\'.newnote\').remove()">×</button></div>')

    @app.post("/api/person/<int:pid>/yearout")
    def person_yearout(pid):
        """Leave someone out of every year in photos (someone who died, an ex), or show them again."""
        d = db()
        if not d.execute("SELECT 1 FROM persons WHERE id=?", (pid,)).fetchone():
            abort(404)
        d.execute("UPDATE persons SET no_year=? WHERE id=?", (1 if S.body().get("out") else 0, pid))
        d.commit()
        return jsonify(ok=True)

    S.year_html, S.year_banner, S.year_note = year_html, year_banner, year_note
