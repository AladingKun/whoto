"""People, a person's page, Same person? and Review faces."""

import json

import numpy as np

from .. import nvidia
from ..common import SIDE_TURN
from ..db import face_data, get_settings
from ..grouping import _Groups, find_suggestions, person_fit, side_faces
from ..paths import scan_roots
from .icons import ic


def register(app, S):
    """Add these pages to the app. S: what the pages share (shared.build)."""
    from flask import jsonify, request
    from markupsafe import escape
    _in, addf_html, body, db, done, JOB, memo, named_people = S._in, S.addf_html, S.body, S.db, S.done, S.JOB, S.memo, S.named_people
    new_photos_note, nfaces, page, pager, people_summary = S.new_photos_note, S.nfaces, S.page, S.pager, S.people_summary
    per_arg, pg_arg, pname, snapshot, state = S.per_arg, S.pg_arg, S.pname, S.snapshot, S.state

    @app.route("/api/people")
    def api_people():
        return jsonify(named_people(db()))

    @app.route("/")
    def home():
        hidden = 1 if request.args.get("hidden") else 0
        pg, per = pg_arg(), per_arg("people")
        import calendar as _cal
        people = [r for r in memo("people", lambda: people_summary(db())) if r["hidden"] == hidden]
        srt = request.args.get("sort") or request.cookies.get("people_sort", "")
        srt = srt if srt in ("most", "az", "recent") else "most"
        people.sort(key=lambda r: -r["np"])
        if srt == "az":
            people.sort(key=lambda r: (r["name"] or "").casefold())
        elif srt == "recent":
            people.sort(key=lambda r: r["last"], reverse=True)
        people.sort(key=lambda r: (r["name"] is None, not (r["name"] and r["fav"])))  # favourites, then named, then the rest
        sec = lambda r: "fav" if r["name"] and r["fav"] else "named" if r["name"] else "unnamed"
        SECS = {"fav": "★ Favourites", "named": "Named", "unnamed": "Not named yet"}
        cnt = {}
        for r in people:
            cnt[sec(r)] = cnt.get(sec(r), 0) + 1
        fold = set(request.cookies.get("people_fold_hidden" if hidden else "people_fold", "").split(".")) & set(cnt)
        cards_of = [r for r in people if sec(r) not in fold]  # a folded group: only its heading
        total = len(cards_of)
        st = request.args.get("start", "")
        start = int(st) if st.isdigit() else (pg - 1) * per
        pg = start // per + 1
        rows = cards_of[start: start + per]
        nnamed = cnt.get("fav", 0) + cnt.get("named", 0)
        seen = lambda t: f"{_cal.month_abbr[int(t[5:7])]} {t[:4]}" if len(t) >= 7 and t[5:7].isdigit() and 1 <= int(t[5:7]) <= 12 else ""
        out, last = [], None

        def heading(k):
            shut = k in fold
            return (f'<div class="gsec{" folded" if shut else ""}" data-sec="{k}"><button class="gfold" aria-expanded="{"false" if shut else "true"}" '
                    f'title="{"Show this group" if shut else "Fold this group"}" onclick="secFold(this)"><i></i>{SECS[k]} '
                    f'<span class="muted gn">{cnt[k]:,}</span></button>'
                    + ('<span class="muted gsub">click one to name it, or hide strangers</span>' if k == "unnamed" and not shut else "") + '</div>')

        def folded(a, b):  # the headings of the folded groups between these two (None: the start / the end)
            ks = [x for x in SECS if x in cnt]
            return "".join(heading(x) for x in ks[ks.index(a) + 1 if a else 0:ks.index(b) if b else None] if x in fold)
        for i, r in enumerate(rows, start):
            named, k = bool(r["name"]), sec(r)
            if k != last:  # a heading where favourites, named people and unnamed groups start
                prev = sec(cards_of[i - 1]) if i else None
                if prev != k:  # not when a group just goes on from the page before
                    out.append(folded(prev, k))
                out.append(heading(k))
                last = k
            sub = f'{r["np"]:,} photos' + (f' · {seen(r["last"])}' if srt == "recent" and seen(r["last"]) else "")
            out.append(
                f'<div class="pcw" data-pid="{r["id"]}" data-sec="{k}" data-name="{escape(r["name"] or "")}">'
                f'<a class="pcard {"" if named else "unnamed"}" href="/p/{r["id"]}"><img loading="lazy" src="/face/{r["cover"]}.jpg">'
                f'<div class="n">{escape(r["name"] or "Add a name")}</div><div class="c">{sub}</div></a>'
                f'<button class="cb fav{" on" if r["fav"] else ""}" title="{"Favourite: shown first. Click to remove" if r["fav"] else "Make a favourite: shown first"}" '
                f'onclick="favToggle({r["id"]},this)"{"" if named else " hidden"}>★</button>'
                f'<button class="cb shuf" title="Change picture…" onclick="coverPick({r["id"]},this)">{ic("together", 15)}</button>'
                f'<button class="cb ren" title="{"Rename" if named else "Give a name"}" onclick="cardRename({r["id"]},this)">✎</button>'
                f'<button class="cb hid" title="{"Unhide: show in People again" if hidden else "Hide: keep out of People (strangers)"}" '
                f'onclick="cardHide({r["id"]},this,{0 if hidden else 1})">{ic("eye" if hidden else "hidden", 15)}</button></div>')
        if start + per >= total:
            out.append(folded(sec(cards_of[-1]) if cards_of else None, None))
        cards = "".join(out)
        if not people and not hidden and (JOB["state"] == "running" or not scan_roots(db())):
            return page("Welcome", welcome_html(), "people")  # the first start: no folders yet, or the first scan
        if not people:
            cards = ('<div class="ftask" style="grid-column:1/-1;max-width:560px"><h2 class="fh2">No people found yet</h2><p class="muted">Whoto didn\'t find '
                         'faces in your folders yet. Add the folder with your photos, or scan your folders again.</p>'
                         f'<a class="btn pri" href="/folders">{ic("folder", 16)}Folders</a></div>') if not hidden else '<p class="muted">No hidden people.</p>'
        head = "Hidden people" if hidden else "People"
        exp = ("" if hidden or not nnamed else
               f'<button class="hbtn" onclick="exportDlg(null,\'everyone you named\')" title="Copy everyone\'s photos into a folder per person">'
               f'{ic("export", 16)}Export…</button>')
        hq = "hidden=1&" if hidden else ""
        nhid = sum(1 for r in memo("people", lambda: people_summary(db())) if r["hidden"])
        htabs = ('<div class="tabs"><span class="tlbl">Show</span>'
                 f'<a href="/" class="{"" if hidden else "on"}">Everyone</a>'
                 f'<a href="/?hidden=1" class="{"on" if hidden else ""}" title="People you hid: strangers, people you don’t want to see">'
                 f'Hidden <span class="muted">{nhid:,}</span></a></div>')
        sortsw = ('<div class="tabs sortsw"><span class="tlbl">Sort</span>' + "".join(
            f'<a href="/?{hq}sort={k}" class="{"on" if k == srt else ""}" title="{tip}" '
            f'onclick="document.cookie=\'people_sort={k};path=/;max-age=31536000;SameSite=Lax\'">{t}</a>'
            for k, t, tip in (("most", "Most photos", "The people in the most photos first"),
                              ("az", "Name", "By name"),
                              ("recent", "Recently seen", "The people in your newest photos first")))
            + '<span class="muted gsub">★ on a person makes them a favourite: always first</span></div>')
        body = f'<div class="hrow"><h1>{head}</h1>{exp}</div>{"" if hidden else S.year_note(db()) + new_photos_note(db())}{htabs if nhid or hidden else ""}{sortsw if people else ""}<div class="grid">{cards}</div>{pager(pg, total, per, "/?hidden=1" if hidden else "/", "people")}'
        return page(head, body, "hidden" if hidden else "people")

    def welcome_html():
        """The first start: what Whoto does, in three steps, and the first folder to add (with the scan's progress)."""
        running = JOB["state"] == "running"
        steps = (("Choose your photo folder",
                  "For example your Pictures folder: the folders inside it are included too. "
                  "Whoto never moves, deletes or uploads your photos, and only changes a file when you ask it to write a date, place or caption into it."),
                 ("Whoto finds the faces",
                  "The first time, it downloads its face models once (about 280 MB). A big library can take a few hours: "
                  "you can keep using your computer, and stop and carry on later."),
                 ("Name the people",
                  "Click a group of faces and give it a name: Whoto then finds that person in your other photos. "
                  "The To do list walks you through the rest."))
        ol = "".join(f'<li class="{"on" if (i == 1 if running else i == 0) else ""}"><b>{t}</b><span>{s}</span></li>'
                     for i, (t, s) in enumerate(steps))
        return (f'<div class="welcome"><div class="wicon">{ic("scan", 34)}</div><h1>Welcome to Whoto</h1>'
                '<p class="wlead">Whoto finds the people in your photos and groups them by person, like the People album on a phone. '
                'It all happens on this computer: your photos and faces never leave it.</p>'
                f'<ol class="wsteps">{ol}</ol>'
                '<div id="scanjob" class="scanjob" style="display:none"><div class="sjtext"></div><div class="prog"><i></i></div>'
                '<button class="sjstop" onclick="stopScan()">Stop</button></div>'
                + ("" if running else addf_html())
                + ('<div id="devst" class="devst wgpu" data-offer="1"></div><script>devCheck()</script>' if nvidia.can_download() and not nvidia.have() else "")
                + '<p class="muted wmore">You can add more folders later, in Settings → Folders.</p></div>'
                '<script>scanPoll()</script>')

    @app.route("/suggest")
    def suggest():
        d = db()
        thr = get_settings(d)["threshold"]
        st = state(d)

        def make():
            gr = _Groups(d, st)
            return gr, find_suggestions(d, gr)
        groups, sugg = memo("suggest", make)
        per = 15

        fd = face_data(d)  # cached, so the page doesn't read thumbnails from the database
        person, conf = st[:2]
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

        regroup = ('<div class="bar"><button onclick="regroup(\'/suggest\')" '
                   'title="Sort all faces again using everyone you have confirmed, then show the new questions">'
                   'Update groups now</button><span class="muted">After some answers, click this so the other groups '
                   'can join the people you confirmed. (Undo isn\'t possible for earlier answers after that.)</span></div>')

        if request.args.get("view") != "pairs":
            # one person at a time, with every group that might be them
            skip = {int(x) for x in request.args.get("skip", "").split(",") if x.isdigit()}
            target, cands = None, []
            for _, b, _ in sugg:
                if b not in skip:
                    cands = groups.candidates(b)
                    if cands:
                        target = b
                        break
            switch = ('<div class="tabs"><span class="tlbl">Show</span><a href="/suggest" class="on">One person at a time</a>'
                      '<a href="/suggest?view=pairs">Pairs</a></div>')
            if target is None:
                msg = ("No questions right now. Naming more people, or updating groups, can bring up new ones."
                       if not skip else 'No more people to ask about. <a href="/suggest"><u>Start again</u></a> '
                                        'to see the ones you skipped.')
                return page("Same person?", f'<h1>Same person?</h1>{switch}<p class="muted">{msg}</p>{regroup}', "suggest")
            tname = groups.info[target]["name"]
            who = escape(tname) if tname else "this person"
            imgs, nph = faces_of(target, 8)
            head = (f'<div class="gtarget"><a class="qside" href="/p/{target}" target="_blank" title="Open in a new tab">'
                    f'<div class="qfaces wide">{imgs}</div></a><div><h2>Which of these are {who}?</h2>'
                    f'<div class="muted">{escape(tname) if tname else "Unnamed group"} · {nph:,} photos · '
                    f'{len(cands)} group{"s" if len(cands) != 1 else ""} that look alike, likeliest first</div></div></div>')
            cards = []
            for k, (pid, s) in enumerate(cands, 1):
                im, n = faces_of(pid)
                likely = s >= thr
                cards.append(f'<div class="gcard{" likely" if likely else ""}" data-gid="{pid}" onclick="gtog(this,event)">'
                             + (f'<kbd class="kb gnum" title="Press {k} to select or unselect">{k}</kbd>' if k <= 9 else "")
                             + f'<div class="qfaces">{im}</div><div class="c"><span>{n:,} photo{"s" if n != 1 else ""} · '
                             f'{"very likely" if likely else "maybe"}</span>'
                             f'<a href="/p/{pid}" target="_blank" title="Open this group in a new tab" '
                             f'onclick="event.stopPropagation()">open ↗</a></div></div>')
            nxt = ",".join(str(x) for x in sorted(skip | {target}))
            body = (f'<h1>Same person?</h1>{switch}'
                    f'<div class="stats"><span><b>{len(sugg):,}</b> questions left</span></div>'
                    f'<details class="help"><summary>How this works</summary><p>Click the groups that are {who}, then '
                    f'<b>Yes for selected, No for the rest</b>: the selected groups are merged into {who}, and you '
                    f'won\'t be asked about the others again. Not sure about some? <b>Yes for selected only</b> '
                    f'leaves the others to be asked again later. ↶ Undo (Ctrl+Z) takes back the last answer.</p></details>{head}'
                    f'<div class="bar"><button onclick="gall(\'.gcard.likely\')">Select very likely <kbd class="kb">L</kbd></button>'
                    f'<button onclick="gall(\'.gcard\')">Select all <kbd class="kb">A</kbd></button>'
                    f'<button onclick="gall(null)">Clear <kbd class="kb">C</kbd></button>'
                    f'<span id="gselc" class="muted"></span><span class="muted kbhint">Keys: 1–9 select a group</span></div>'
                    f'<div class="ggrid">{"".join(cards)}</div>'
                    f'<div class="bar gbar"><button class="pri" onclick="gsend({target},1)">Yes for selected, No for the rest <kbd class="kb">Y</kbd></button>'
                    f'<button data-needg disabled onclick="gsend({target},0)">Yes for selected only <kbd class="kb">O</kbd></button>'
                    f'<a class="btn" href="/suggest?skip={nxt}" id="gskip">Skip {who} <kbd class="kb">S</kbd></a></div>{regroup}'
                    f'<script>todoKeys({{num:i=>{{const c=document.querySelectorAll(".gcard")[i-1];if(c)gtog(c)}},'
                    f'l:()=>gall(".gcard.likely"),a:()=>gall(".gcard"),c:()=>gall(null),y:()=>gsend({target},1),'
                    f'o:()=>{{if(selGroups().length)gsend({target},0)}},s:()=>document.getElementById("gskip").click()}})</script>')
            return page("Same person?", body, "suggest")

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

    def check_queue(d):
        """Faces of named people you haven't confirmed, the least sure first: [(fit, face id, person id)]."""
        def make():
            fd = face_data(d)
            person, conf, _, auto = state(d)
            thr = get_settings(d)["threshold"]
            named = np.array([r[0] for r in d.execute("SELECT id FROM persons WHERE name IS NOT NULL AND hidden=0")], np.int64)
            mi = np.nonzero(np.isin(person, named))[0]
            if not len(mi):
                return []
            fit = person_fit(fd["E"][mi], person[mi], conf[mi], auto[mi], thr)[1]
            un = conf[mi] == 0
            q, f = mi[un], fit[un]
            o = np.argsort(f, kind="stable")
            return list(zip(f[o].tolist(), fd["ids"][q[o]].tolist(), person[q[o]].tolist()))
        return memo("check_queue", make)

    @app.post("/api/check")
    def api_check():
        """The next guesses to check: {total: how many are left (not counting `skip`), items}."""
        d, b = db(), body()
        skip = {int(x) for x in b.get("skip", []) if str(x).isdigit()}
        who = b.get("person")
        q = [x for x in check_queue(d) if x[1] not in skip and (not who or x[2] == int(who))]
        if b.get("sure"):  # the surest first
            q = q[::-1]
        items = q[:max(1, min(int(b.get("n", 20)), 50))]
        rows = {r["id"]: r for r in _in(d, "SELECT id, photo_id, x1, y1, x2, y2, person_id FROM faces WHERE id IN (?)", [f for _, f, _ in items])} if items else {}
        pids = sorted({p for _, _, p in items})
        names = {r[0]: r[1] for r in _in(d, "SELECT id, name FROM persons WHERE id IN (?)", pids)} if pids else {}
        refs = {}
        for p in pids:  # what they look like: their clearest confirmed faces
            refs[p] = [r[0] for r in d.execute("SELECT id FROM faces WHERE person_id=? ORDER BY pinned DESC, IFNULL(turn,9)<?, "
                                                "score*MIN(px,160) DESC LIMIT 5", (p, SIDE_TURN))]
        out = []
        for fit, fid, p in items:
            r = rows.get(fid)
            if not r or r["person_id"] != p:
                continue
            out.append({"fid": fid, "photo": r["photo_id"], "box": [r["x1"], r["y1"], r["x2"], r["y2"]], "pid": p,
                        "name": names.get(p, ""), "fit": round(fit, 3), "refs": [x for x in refs[p] if x != fid][:4]})
        return jsonify(total=len(q) - len(items), items=out)  # total: left besides these

    @app.route("/api/check/people")
    def api_check_people():
        """Named people with guesses to check, the most first: [[id, name, count]]."""
        d = db()
        cnt = {}
        for _, _, p in check_queue(d):
            cnt[p] = cnt.get(p, 0) + 1
        names = {r[0]: r[1] for r in _in(d, "SELECT id, name FROM persons WHERE id IN (?)", list(cnt))} if cnt else {}
        return jsonify(sorted(([p, names.get(p, "?"), n] for p, n in cnt.items()), key=lambda x: -x[2]))

    def named_centres(d):
        """{person id: the average of their confirmed faces} for the people you named (to suggest a name)."""
        def make():
            fd = face_data(d)
            person, conf = state(d)[:2]
            named = [r[0] for r in d.execute("SELECT id FROM persons WHERE name IS NOT NULL AND hidden=0")]
            out = {}
            for p in named:
                m = (person == p) & (conf == 1)
                if m.sum() < 2:
                    m = person == p
                if m.any():
                    c = fd["E"][m].mean(0)
                    out[p] = c / max(np.linalg.norm(c), 1e-9)
            return out
        return memo("named_centres", make)

    def whoto_names(d, ids):
        """What Whoto would call these faces: {face id: (person id, name, kind)}; kind: named (confirmed), guess (in a
        named person, not confirmed) or suggest (no name yet: the named person they look most like, if fairly sure)."""
        rows = _in(d, "SELECT f.id, f.person_id, f.pinned, f.not_person, p.name FROM faces f LEFT JOIN persons p ON p.id=f.person_id "
                      "WHERE f.id IN (?)", ids) if ids else []
        out, need = {}, []
        for r in rows:
            if r["person_id"] and r["name"]:
                out[r["id"]] = (r["person_id"], r["name"], "named" if r["pinned"] else "guess")
            else:
                need.append((r["id"], r["not_person"]))
        if need:
            fd, cen = face_data(d), named_centres(d)
            if cen:
                pids = list(cen)
                C = np.stack([cen[p] for p in pids])
                thr = get_settings(d)["threshold"] + 0.05  # a little stricter than grouping: it's a suggestion
                names = {r[0]: r[1] for r in _in(d, "SELECT id, name FROM persons WHERE id IN (?)", pids)}
                for fid, notp in need:
                    i = np.searchsorted(fd["ids"], fid)
                    if i >= len(fd["ids"]) or fd["ids"][i] != fid:
                        continue
                    sims = C @ fd["E"][i]
                    for j in np.argsort(-sims)[:2]:
                        if pids[j] != notp and sims[j] >= thr:  # never someone you said it isn't
                            out[fid] = (pids[j], names[pids[j]], "suggest")
                            break
        return out

    @app.post("/api/faces/names")
    def faces_names():
        """For the selection bar: what Accept would do with these faces."""
        d, b = db(), body()
        w = whoto_names(d, [int(i) for i in b.get("ids", [])])
        return jsonify({str(f): {"pid": p, "name": n, "kind": k} for f, (p, n, k) in w.items()})

    @app.post("/api/faces/accept")
    def faces_accept():
        """Accept Whoto's names for these faces: its guesses are confirmed, its suggestions given and confirmed."""
        d, b = db(), body()
        w = {f: v for f, v in whoto_names(d, [int(i) for i in b.get("ids", [])]).items() if v[2] != "named"}
        if not w:
            return jsonify(error="Whoto has no name for these faces. Use Name them… instead.")
        pids = sorted({p for p, _, _ in w.values()})
        snap = snapshot(d, pids, list(w))
        for p in pids:
            d.execute("UPDATE persons SET locked=1 WHERE id=?", (p,))
        d.executemany("UPDATE faces SET person_id=?, pinned=1, auto=0, not_person=NULL, ignored=0 WHERE id=?",
                      [(p, f) for f, (p, _, _) in w.items()])
        who = list(dict.fromkeys(n for _, n, _ in w.values()))
        return done(d, snap, f"Confirmed {nfaces(list(w))}: " + ", ".join(who[:4]) + (" …" if len(who) > 4 else ""))

    @app.post("/api/faces/review")
    def faces_review():
        """Checked in bulk: `yes` are this person (confirmed), `no` aren't (taken off them). One Undo step."""
        d, b = db(), body()
        pid = int(b["person"])
        yes, no = [int(i) for i in b.get("yes", [])], [int(i) for i in b.get("no", [])]
        if not d.execute("SELECT 1 FROM persons WHERE id=?", (pid,)).fetchone():
            return jsonify(error="This person no longer exists. Reload the page.")
        snap = snapshot(d, (pid,), yes + no)
        d.execute("UPDATE persons SET locked=1 WHERE id=?", (pid,))
        d.executemany("UPDATE faces SET pinned=1, auto=0 WHERE id=? AND person_id=?", [(i, pid) for i in yes])
        d.executemany("UPDATE faces SET person_id=NULL, pinned=0, auto=0, not_person=? WHERE id=? AND person_id=?",
                      [(pid, i, pid) for i in no])
        return done(d, snap, f"Confirmed {nfaces(yes)} of {pname(d, pid)}" + (f", took off {nfaces(no)}" if no else ""))

    @app.route("/check")
    def check_page():
        d = db()
        who = request.args.get("person", "")
        who = int(who) if who.isdigit() else None
        wname = d.execute("SELECT name FROM persons WHERE id=?", (who,)).fetchone() if who else None
        only = (f'<p class="muted">Only {escape(wname[0])}’s guesses · <a href="/check">everyone’s</a></p>' if wname and wname[0] else "")
        bulk = request.args.get("mode") == "bulk"
        pq = f"&person={who}" if who else ""
        modes = ('<div class="tabs"><span class="tlbl">Show</span>'
                 f'<a href="/check?mode=one{pq}" class="{"" if bulk else "on"}" title="The least sure first, one face at a time">One at a time</a>'
                 f'<a href="/check?mode=bulk{pq}" class="{"on" if bulk else ""}" title="The surest first, 30 faces of one person at a time">Sure ones, in bulk</a></div>')
        if bulk:
            body = ('<h1>Check guesses</h1>' + modes + '<p class="muted">The guesses Whoto is surest of, 30 faces of one person at a time. '
                    'Click the ones that <b>aren’t</b> them, then confirm the rest.</p>'
                    f'<div id="bkp" class="chips bkpeople"></div><div id="bk"></div><script>bulkInit({json.dumps(who)})</script>')
            return page("Check guesses", body, "todo")
        body = ('<h1>Check guesses</h1>' + modes + '<p class="muted">Whoto’s guesses for the people you named, the least sure first. '
                'Each answer teaches Whoto: confirmed faces make the next group update more accurate.</p>' + only
                + '<div id="ck"></div><p class="muted ckkeys">Keys: <kbd>Y</kbd> yes · <kbd>N</kbd> no · <kbd>S</kbd> someone else · '
                '<kbd>→</kbd> skip · <kbd>Z</kbd> undo</p>'
                f'<script>checkInit({json.dumps(who)})</script>')
        return page("Check guesses", body, "todo")
