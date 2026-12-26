"""Someone through the years: their best photo of every year, who they were with and where."""

import numpy as np

from ..common import SIDE_TURN
from ..db import face_data
from .icons import ic


def register(app, S):
    """Add these pages to the app. S: what the pages share (shared.build)."""
    from markupsafe import escape
    _in, memo, photo_order, state = S._in, S.memo, S.photo_order, S.state

    def life(d, pid):
        """[(year, photo, face, where the face is in it (x, y: 0 to 1), photos that year, [(person, name)], [place])], oldest first."""
        fd, po, (person, conf, _, _) = face_data(d), photo_order(d), state(d)
        mine = np.nonzero(person == pid)[0]
        mine = mine[np.isin(fd["photo"][mine], po["good"])]
        years = {}
        for i in mine.tolist():
            t = po["taken"].get(int(fd["photo"][i])) or ""
            if t[:4].isdigit() and int(t[:4]) >= 1826:  # the first photograph
                years.setdefault(t[:4], []).append(i)
        if not years:
            return []
        ids = fd["ids"]
        side = {r[0] for r in _in(d, f"SELECT id FROM faces WHERE turn<{SIDE_TURN} AND id IN (?)", ids[mine].tolist())}
        # big, clear, confirmed and facing the camera; then the sharpest of the 8 best
        rough = lambda i: (float(fd["score"][i]) * min(int(fd["px"][i]), 220) / 220 + 0.25 * bool(conf[i]) - 0.5 * (int(ids[i]) in side))
        top = {y: sorted(fs, key=lambda i: (-rough(i), int(ids[i])))[:8] for y, fs in years.items()}
        q = S.face_q(d, [int(ids[i]) for fs in top.values() for i in fs])
        best = {y: max(fs, key=lambda i: rough(i) + 0.5 * q[int(ids[i])][0] + q[int(ids[i])][1]) for y, fs in top.items()}
        box = {r[0]: ((r[1] + r[2]) / 2, (r[3] + r[4]) / 2) for r in _in(d, "SELECT id, x1, x2, y1, y2 FROM faces WHERE id IN (?)",
                                                                       [int(ids[i]) for i in best.values()])}
        names = dict(d.execute("SELECT id, name FROM persons WHERE name IS NOT NULL AND id<>?", (pid,)).fetchall())
        others = np.isin(person, np.array(list(names), np.int64)) if names else np.zeros(len(person), bool)
        out = []
        for y in sorted(years):
            phs = np.unique(fd["photo"][years[y]])
            seen = others & np.isin(fd["photo"], phs)
            who, n = np.unique(person[seen], return_counts=True)
            places = {}
            for r in _in(d, "SELECT place FROM photo_gps WHERE place IS NOT NULL AND lat IS NOT NULL AND photo_id IN (?)", phs.tolist()):
                parts = r[0].removeprefix("Near ").split(", ")
                k = ", ".join(dict.fromkeys((parts[0], parts[-1])))
                places[k] = places.get(k, 0) + 1
            f = int(ids[best[y]])
            out.append((y, int(fd["photo"][best[y]]), f, box.get(f, (.5, .5)), len(phs),
                        [(int(who[i]), names[int(who[i])]) for i in np.argsort(-n, kind="stable")[:4]],
                        sorted(places, key=lambda k: (-places[k], k))[:2]))
        return out

    def life_html(d, pid):
        rows = memo(("life", pid), lambda: life(d, pid))
        if not rows:
            return '<p class="muted">No photos with a date yet.</p>'
        faces = "".join(f'<a href="#life{y}" title="{y}"><img src="/face/{f}.jpg" alt=""><span>{y}</span></a>' for y, _, f, *_ in rows)
        cards = []
        for y, ph, f, (x, z), n, who, places in reversed(rows):
            cards.append(
                f'<div class="lcard" id="life{y}"><a class="lpic" href="/photo/{ph}" data-view="{ph}"><img loading="lazy" src="/thumb/{ph}.jpg" alt="" '
                f'style="object-position:{100 * x:.0f}% {100 * z:.0f}%">{S.star(d, ph)}</a><div class="ltext"><h2>{y}</h2>'
                f'<a class="plink" href="/photos?who={pid}&when={y}">{n:,} photo{"s" if n != 1 else ""}</a>'
                + (f'<p>{ic("people", 16)}' + " ".join(f'<a class="notr" href="/photos?who={pid}&who={i}">{escape(nm)}</a>' for i, nm in who) + '</p>' if who else "")
                + (f'<p class="muted">{ic("map", 16)}<span class="notr">{escape(" · ".join(places))}</span></p>' if places else "") + '</div></div>')
        return (f'<p class="muted">The best photo of each year, chosen by Whoto. Newest first.</p><div class="lfaces">{faces}</div>'
                f'<div class="lcards">{"".join(cards)}</div>')
    S.life_html = life_html
