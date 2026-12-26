"""Same person?: groups that may be someone you named. One person at a time, until you stop (static/js/same-person.js keeps where
you are in the browser), or as pairs. Each group is Same, Different or Not sure; Not sure is where they all start, and changes nothing."""

import json
import zlib

import numpy as np

from ..db import face_data, get_settings
from ..grouping import _Groups, find_suggestions, side_faces
from .icons import ic

ASK = 12  # groups asked about at once for one person, the likeliest
FACES = 8  # of each group, for looking closer


def register(app, S):
    """Add these pages to the app. S: what the pages share (shared.build)."""
    from flask import request
    from markupsafe import escape
    _in, db, memo, page, photo_order, state = S._in, S.db, S.memo, S.page, S.photo_order, S.state

    def questions(d):
        """(groups, [(a, b, how alike)]): which groups may be the same person. b is the one with a name, if there is one."""
        def make():
            gr = _Groups(d, state(d))
            return gr, find_suggestions(d, gr)
        return memo("suggest", make)

    def ask_about(d):
        """The people to ask about, favourites first, then family, then as find_suggestions has them."""
        def make():
            fav = {r[0] for r in d.execute("SELECT id FROM persons WHERE fav=1")}
            kin = {i for r in d.execute("SELECT a, b FROM relations") for i in r}
            return sorted(dict.fromkeys(b for _, b, _ in questions(d)[1]), key=lambda i: 0 if i in fav else 1 if i in kin else 2)
        return memo("suggest_people", make)
    S.questions, S.ask_about = questions, ask_about

    def year_of(t):
        return t[:4] if t and t[:4].isdigit() and t[:4] > "1000" else ""

    @app.route("/suggest")
    def suggest():
        d = db()
        if request.args.get("view") == "pairs":
            return pairs_page(d)
        gr, _ = questions(d)
        order = ask_about(d)
        want = request.args.get("for", "")
        target = int(want) if want.isdigit() and int(want) in order else None if want else next(iter(order), None)
        cands = gr.candidates(target) if target else []
        lr = d.execute("SELECT v FROM meta WHERE k='last_regroup'").fetchone()
        name = gr.info[target]["name"] if target else None
        data = {"lib": S.lib_tag(d), "people": order, "asked": int(want) if want.isdigit() else None, "target": target if cands else None, "name": name or "",
                "steps": [f"{r[0]}|{r[1]}" for r in d.execute("SELECT id, label FROM undo ORDER BY id")],  # answers that aren't there any more were taken back
                "epoch": lr[0] if lr else ""}  # ... but Undo starts anew after an update of the groups
        # the way out, where you are, and what's rarely needed. What you chose stays when you leave
        menu = ('<details class="more"><summary class="btn" title="More">' + ic("more", 16) + '</summary><div class="menu">'
                + ('<button data-all="likely" onclick="svAll(\'likely\')"><b>Mark the very likely ones Same <kbd class="kb">L</kbd></b><span>Only those you haven’t decided. You still press Apply.</span></button>'
                   '<button data-all="rest" onclick="svAll(\'rest\')"><b>Mark the rest Different</b><span>When you’ve looked at all of them.</span></button>'
                   '<button data-all="clear" onclick="svAll(\'clear\')"><b>Clear choices for this person</b></button>'
                   '<button onclick="svStop()"><b>What you’ve done so far</b></button><hr>' if cands else "")
                + '<a href="/suggest?view=pairs"><b>Answer in pairs</b><span>Two groups at a time, yes or no.</span></a><hr>'
                '<button onclick="updateGroups(\'/suggest\')"><b>Update groups…</b><span>Other groups can then join the people you confirmed.</span></button>'
                '</div></details>')
        keys = [[["Y"], "Same person"], [["N"], "Different person"], [["U"], "Not sure"], [["←", "→"], "Another group"], [["Space"], "Look closer"], [["L"], "Mark the very likely ones Same"],
                [["Enter"], "Apply"], [["S"], "Skip this person"], [["Ctrl", "Z"], "Undo"], [["Esc"], "Close"]]
        top = ('<div class="svtop"><a class="crumb" href="/todo" onclick="svLeave()">‹ Review</a><span class="svpos muted"></span><span class="sp"></span>'
               + ('<button class="kbq" onclick="kbHelp()" title="Keyboard" aria-label="Keyboard">?</button>' if cands else "") + f'{menu}</div><div class="prog svprog"><i></i></div>')
        end = lambda body: page("Same person?", f'<div id="sv" class="svwait">{top}{body}</div><script type="application/json" id="svd">'
                                + json.dumps(data).replace("</", "<\\/") + '</script><script type="application/json" id="kbd">' + json.dumps(keys) + "</script><script>svInit()</script>", "suggest")
        if not cands:
            return end("<h1>Same person?</h1>" + ("" if order else '<p class="muted">No questions right now. Naming more people, or updating groups, can bring up new ones.</p>'))

        fd, taken = face_data(d), photo_order(d)["taken"]
        person, conf = state(d)[:2]
        quality = fd["score"] * np.minimum(fd["px"], 160)
        sidef = memo("side", lambda: side_faces(d, fd["ids"]))

        def best(pid):  # not side-on, confirmed, clearest first
            m = np.nonzero(person == pid)[0]
            return m[np.lexsort((-quality[m], -conf[m], sidef[m]))]
        when = lambda i: taken.get(int(fd["photo"][i])) or ""
        # what they looked like through the years: their clearest faces of each year
        mine, by_year = best(target), {}
        for i in mine.tolist():
            y = by_year.setdefault(year_of(when(i)), [])
            if len(y) < 6:
                y.append(i)
        refs = sorted((i for y in by_year.values() for i in y), key=lambda i: (when(i) or "9", i))
        refs = refs if len(refs) <= 90 else [refs[k * len(refs) // 90] for k in range(90)]
        groups = {pid: best(pid)[:FACES].tolist() for pid, _ in cands[:ASK]}
        look = [*refs, *(i for g in groups.values() for i in g)]
        rows = {r["id"]: r for r in _in(d, "SELECT id, photo_id, x1, y1, x2, y2 FROM faces WHERE id IN (?)", [int(fd["ids"][i]) for i in look])}

        def pack(i):
            r = rows[int(fd["ids"][i])]
            return [r["id"], r["photo_id"], when(i)[:10] if year_of(when(i)) else "", *(round(float(r[k]), 4) for k in ("x1", "y1", "x2", "y2"))]
        data["refs"], data["groups"] = [pack(i) for i in refs], {p: [pack(i) for i in g] for p, g in groups.items()}
        img = lambda i: f'<img loading="lazy" src="/face/{fd["ids"][i]}.jpg" alt="">'
        sig = lambda pid: zlib.crc32(np.sort(fd["ids"][person == pid]).astype("<i8").tobytes())  # which faces are in it: a choice is about these
        letters = {pid: "ABCDEFGHIJKLMNOPQRSTUVWXYZ"[k] for k, pid in enumerate(groups)}
        data["sigs"], data["letters"] = {p: sig(p) for p in groups}, letters
        nph = lambda pid: len(np.unique(fd["photo"][person == pid]))
        photos = lambda n: f'{n:,} photo{"s" if n != 1 else ""}'
        one = len(groups) == 1
        nm = escape(name or "")
        ask = ((f'Does this group show {nm}?', "Does this group show {x}?") if one else (f'Which groups show {nm}?', "Which groups show {x}?")) if name else \
            ("Is this the same person?" if one else "Which groups show this person?", "")
        said = f' data-t="{ask[1]}" data-x="{nm}"' if name else ""
        wide = [k * len(refs) // min(len(refs), 8) for k in range(min(len(refs), 8))]  # from different years
        years = sorted({year_of(when(i)) for i in refs} - {""})
        head = (f'<h1 class="svq"><a href="/p/{target}" target="_blank" title="Open their page (new tab)"{said}>{ask[0]}</a></h1>')
        who = ('<div class="svwho"><div class="svrefs">'
               + "".join(f'<button type="button" onclick="svLook(null,{k})" title="Look closer" aria-label="Photo {n + 1}">{img(refs[k])}</button>' for n, k in enumerate(wide))
               + '</div><div class="svname">' + (f'<b class="notr">{nm}</b>' if name else "<b>Unnamed group</b>") + f'<span class="muted">{photos(nph(target))}</span></div><span class="sp"></span>'
               + ('<button type="button" class="svyr" onclick="svLook(null,0)">Compare by year</button>' if len(years) > 1 else "") + "</div>")
        thr, cards = get_settings(d)["threshold"], []
        for pid, s in cands[:ASK]:
            all_ = sorted(when(i) for i in np.nonzero(person == pid)[0].tolist() if year_of(when(i)))
            y0, y1 = (all_[0][:4], all_[-1][:4]) if all_ else ("", "")
            g, L = groups[pid], letters[pid]
            pic = "".join(f'<button type="button" class="svf" id="gf{pid}-{k}" onclick="svLook({pid},{k})" title="Look closer" aria-label="Photo {k + 1}" aria-labelledby="gn{pid} gf{pid}-{k}">{img(i)}</button>' for k, i in enumerate(g[:4]))
            dates = f'<span class="notr">{y0}{"–" + y1 if y1 != y0 else ""}</span>' if y0 else ""
            cards.append(f'<div class="scd{" likely" if s >= thr else ""}" data-gid="{pid}" tabindex="-1" role="group" aria-labelledby="gn{pid} gi{pid}"><div class="svh"><b id="gn{pid}" data-t="Group {{x}}" data-x="{L}">Group {L}</b>'
                         f'<span class="muted svi" id="gi{pid}"><span>{photos(nph(pid))}</span>{dates}<span>{"very likely" if s >= thr else "maybe"}</span></span><span class="sp"></span>'
                         f'<a href="/p/{pid}" target="_blank" title="Open this group in a new tab" aria-label="Open this group in a new tab">↗</a></div>'
                         f'<div class="svfs n{min(len(g), 4)}">{pic}</div><div class="svd">'
                         + "".join(f'<button type="button" data-d="{k}" aria-pressed="false"><i>{i}</i>{t}</button>' for k, i, t in (("same", "✓", "Same"), ("diff", "✕", "Different"), ("", "?", "Not sure")) if k or not one)
                         + "</div></div>")
        more = (f'<p class="muted">The {ASK} likeliest of {len(cands)} groups. The others come another time.</p>' if len(cands) > ASK else "")
        bar = ('<div class="bar gbar svbar"><button id="svback" class="ghost" onclick="svUndo()" hidden>' + ic("undo", 16) + '<span>Undo last answer</span></button>'
               '<span class="svsum muted" role="status" aria-live="polite"></span><span class="sp"></span>'
               f'<button id="svskip" class="ghost" onclick="svSkip()"><span>{"Skip for now" if one else "Skip"}</span> <kbd class="kb">S</kbd></button>'
               '<button class="pri" id="svgo" onclick="svApply()" disabled><span>Apply & next</span> <kbd class="kb notr">Enter</kbd></button></div>')
        n = len(groups)
        grid = f'<div class="svgrid {"g1" if one else "g2" if n == 2 else "g3" if n < 7 else "g4"}">{"".join(cards)}</div>'
        return end(head + (f'<div class="svpair">{who}{grid}</div>' if one else who + grid) + more + bar)

    def pairs_page(d):
        """Two groups at a time: yes or no."""
        thr, per, sugg = get_settings(d)["threshold"], 15, questions(d)[1]
        fd = face_data(d)  # cached, so the page doesn't read thumbnails from the database
        person, conf = state(d)[:2]
        quality = fd["score"] * np.minimum(fd["px"], 160)
        sidef = memo("side", lambda: side_faces(d, fd["ids"]))

        def faces_of(pid, k=6):
            m = np.nonzero(person == pid)[0]
            fids = fd["ids"][m[np.lexsort((-quality[m], -conf[m], sidef[m]))[:k]]]  # not side-on, confirmed, clearest first
            return "".join(f'<img loading="lazy" src="/face/{f}.jpg">' for f in fids), len(np.unique(fd["photo"][m]))

        def side(pid):
            name = d.execute("SELECT name FROM persons WHERE id=?", (pid,)).fetchone()["name"]
            imgs, nphotos = faces_of(pid)
            nm = escape(name) if name else '<span class="muted">Unnamed group</span>'
            return (f'<a class="qside" href="/p/{pid}" target="_blank" title="Open this group in a new tab">'
                    f'<div class="qfaces">{imgs}</div><div class="n">{nm}</div><div class="c">{nphotos:,} photos</div></a>'), name

        regroup = ('<div class="bar"><button onclick="updateGroups(\'/suggest?view=pairs\')">Update groups…</button>'
                   '<span class="muted">Other groups can then join the people you confirmed.</span></div>')
        cards = []
        for a, b, s in sugg[:per]:
            ha, _ = side(a)
            hb, nb = side(b)
            q = f"Is this {escape(nb)}?" if nb else "Are these the same person?"
            hint = "Very likely" if s >= thr else "Maybe"
            yes = "Yes, merge" if not nb else f"Yes, it’s {escape(nb)}"
            cards.append(
                f'<div class="qcard"><div class="qhead"><b>{q}</b><span class="muted">{hint}</span></div>'
                f'<div class="qpair">{ha}{hb}</div><div class="bar">'
                f'<button class="pri qy" onclick="pairAnswer(this,{a},{b},1)">{yes} <kbd class="kb">Y</kbd></button>'
                f'<button class="qn" onclick="pairAnswer(this,{a},{b},0)">No, different people <kbd class="kb">N</kbd></button>'
                f'<button class="qs" onclick="this.closest(\'.qcard\').remove()">Skip <kbd class="kb">S</kbd></button></div></div>')
        if cards:
            intro = (f'<p class="muted">{len(sugg):,} pair{"s" if len(sugg) != 1 else ""} of groups look alike. '
                     'Every answer is remembered: <b>Yes</b> merges them, <b>No</b> keeps them apart for good. '
                     'Both answers confirm the groups, so later scans use their faces to sort new photos. '
                     'Click a group to see all of it. New questions can appear after you answer.</p>')
        else:
            intro = ('<p class="muted">No questions right now. Naming more people, or updating groups, '
                     'can bring up new ones.</p>')
        switch = ('<div class="tabs"><span class="tlbl">Show</span><a href="/suggest">One person at a time</a>'
                  '<a href="/suggest?view=pairs" class="on">Pairs</a></div>')
        keys = ('<script>todoKeys({y:()=>qkey(".qy"),n:()=>qkey(".qn"),s:()=>qkey(".qs")})</script>' if cards else "")
        return page("Same person?", f'<h1>Same person?</h1>{switch}{intro}{regroup}<div class="qlist">{"".join(cards)}</div>{keys}', "suggest")
