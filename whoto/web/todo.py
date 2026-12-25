"""To do, Unnamed people (strangers), Unsorted faces and Duplicate photos."""

import base64
import calendar
import json
import os
import re
import time

import numpy as np

from ..backups import backup_if_old
from ..copies import best_copy, copy_sets, find_copies
from ..db import bump_faces_version, connect_db, face_data, FACES_COLS_ALL, get_settings
from ..grouping import person_fit, side_faces
from ..paths import shown_path
from ..places import nice_date
from ..strangers import ENOUGH_NAMES
from .icons import ic


def register(app, S):
    """Add these pages to the app. S: what the pages share (shared.build)."""
    from flask import jsonify, request
    from markupsafe import escape
    import threading
    _in, body, COPIES, copies_key, db, db_path, done, faces_grid = S._in, S.body, S.COPIES, S.copies_key, S.db, S.db_path, S.done, S.faces_grid
    job_lock, memo, page, pager, people_summary = S.job_lock, S.memo, S.page, S.pager, S.people_summary
    per_arg, per_select, pg_arg, snapshot, state = S.per_arg, S.per_select, S.pg_arg, S.snapshot, S.state
    unnamed, unsorted_sets = S.unnamed, S.unsorted_sets

    UTABS = (("worth", "Worth a look", "Clear faces in photos where people you named are: often relatives and friends."),
             ("other", "Other clear faces", "Clear faces in photos without anyone you named."),
             ("small", "Small or unclear", "Faces too small or blurry to group: mostly background and crowds."),
             ("all", "All", "Every face that isn't in a group."))

    @app.route("/unsorted")
    def unsorted():
        d = db()
        tab = request.args.get("show", "worth")
        tab = tab if tab in dict((k, 1) for k, *_ in UTABS) else "worth"
        byph = request.args.get("by") == "photo"
        sets = unsorted_sets(d)
        fd = face_data(d)
        idx = sets[tab]
        q = lambda **kw: "/unsorted?" + "&".join(f"{k}={v}" for k, v in {"show": tab, **({"by": "photo"} if byph else {}), **kw}.items() if v)
        tabs = ('<div class="tabs">' + "".join(
            f'<a href="/unsorted?show={k}{"&by=photo" if byph else ""}" class="{"on" if k == tab else ""}" title="{tip}">{t} '
            f'<span class="muted">{len(sets[k]):,}</span></a>' for k, t, tip in UTABS)
            + f'<a class="tright" href="{q(by="" if byph else "photo")}">{"Show faces" if byph else "Show by photo"}</a></div>')
        help_ = dict((k, tip) for k, _, tip in UTABS)[tab]
        if byph:  # one row per photo: its faces of this tab, and one button for all of them
            per = per_arg("groups")
            pg = pg_arg()
            ph = fd["photo"][idx]
            ups, first, cnt = np.unique(ph, return_index=True, return_counts=True)
            o = np.lexsort((first, -cnt))  # most faces first
            ups, cnt = ups[o], cnt[o]
            total = len(ups)
            rows = []
            for p, n in zip(ups[(pg - 1) * per: pg * per].tolist(), cnt[(pg - 1) * per: pg * per].tolist()):
                allf = fd["ids"][idx[ph == p]].tolist()
                fids = allf[:24]
                btn = (f'<button onclick="delRow({allf})" title="Strangers, a crowd, a poster: removes these faces from Whoto '
                       f'(the photo stays). Undo can bring them back">Delete{f" {n} faces" if n > 1 else ""}</button>')
                rows.append(f'<div class="urow"><a href="/photo/{p}" data-view="{p}" class="uph"><img loading="lazy" src="/thumb/{p}.jpg" alt=""></a>'
                            f'<div class="ufaces">' + "".join(f'<img loading="lazy" src="/face/{f}.jpg" alt="">' for f in fids)
                            + (f'<span class="muted">+{n - len(fids)}</span>' if n > len(fids) else "") + f'</div>{btn}</div>')
            body = (f'<h1>Unsorted faces</h1>{tabs}<p class="muted">{help_} {total:,} photos, the most faces first. '
                    f'Click a photo to open it.</p>' + ("".join(rows) or '<p class="muted">Nothing here.</p>')
                    + pager(pg, total, per, q(), "groups"))
            return page("Unsorted faces", body, "unsorted")
        pg, per = pg_arg(), per_arg("faces")
        total = len(idx)
        sl = idx[(pg - 1) * per: pg * per]
        rows = [{"id": int(i), "photo_id": int(p)} for i, p in zip(fd["ids"][sl], fd["photo"][sl])]
        body = (f'<h1>Unsorted faces</h1>{tabs}<p class="muted">{help_} {total:,} faces, clearest first. '
                f'Select faces (shift-click selects a range) and assign them to someone'
                f', or delete the ones that don\'t matter.</p>'
                f'<div class="bar sticky"><button onclick="selAll()">Select page</button><button data-needsel disabled onclick="selNone()">Clear</button><span id="selc" class="selc"></span><span class="selhint muted">Click faces to select them (shift-click: a range)</span>'
                f'<button data-needsel disabled class="pri" onclick="pickPerson(\'Assign the selected faces to…\').then(p=>p&&selAct(\'/api/faces/assign\',{{ids:[...sel],name:p.name}}))">Assign to…</button>'
                f'<button data-needsel disabled onclick="delSel()" title="Not a face, or a face that shouldn\'t be used at all: removes it from Whoto">Delete faces</button>'
                f'{per_select("faces", per, total)}</div>'
                + (faces_grid(rows) if rows else '<p class="muted">Nothing here.</p>') + pager(pg, total, per, q(), "faces"))
        return page("Unsorted faces", body, "unsorted")

    @app.route("/api/todo/counts")
    def todo_counts():
        d = db()

        nq, who = len(S.questions(d)[1]), S.ask_about(d)
        covers = S.pick_covers(d, who[:5])

        def check():  # unsure faces in each named person (as marked on Review faces)
            fd = face_data(d)
            person, conf, _, auto = state(d)
            thr = get_settings(d)["threshold"]
            named = np.array([r[0] for r in d.execute("SELECT id FROM persons WHERE locked=1 AND hidden=0")], np.int64)
            mi = np.nonzero(np.isin(person, named))[0]
            if not len(mi):
                return []
            fit = person_fit(fd["E"][mi], person[mi], conf[mi], auto[mi], thr)[1]
            bad = mi[(fit < thr) & (conf[mi] == 0)]
            pids, cnt = np.unique(person[bad], return_counts=True)
            names = {r[0]: r[1] for r in _in(d, "SELECT id, COALESCE(name, 'Unnamed group') FROM persons WHERE id IN (?)", pids.tolist())}
            return sorted(([int(p), names.get(int(p), "?"), int(c)] for p, c in zip(pids, cnt)), key=lambda x: -x[2])
        ck = memo("todo_check", check)
        cc = S.pick_covers(d, [p for p, _, _ in ck[:5]])
        return jsonify(questions=nq, check=sum(c for _, _, c in ck), people=ck[:12], ask=len(who), lib=S.lib_tag(d),
                       faces={"q": [covers[i] for i in who[:5] if covers.get(i)], "check": [cc[p] for p, _, _ in ck[:5] if cc.get(p)]})

    @app.route("/strangers")
    def strangers():
        """Unnamed people: likely strangers to hide, people you know to name, or all of them. Filtered by how many photos and
        days they're in (static/js/strangers.js has the keys, the filter and the preview)."""
        d = db()
        tab = request.args.get("tab")
        tab = tab if tab in ("unsure", "name", "all") else "likely"

        def num(k):
            v = request.args.get(k, "")
            return max(1, min(int(v), 999999)) if v.isdigit() and len(v) < 9 else None
        lim = {k: num(k) for k in ("pmin", "pmax", "dmin", "dmax")}
        SORTS = {"sure": "Most likely strangers first", "few": "Fewest photos first", "most": "Most photos first", "new": "Newest first"}
        usual = "most" if tab == "name" else "sure"
        sort = request.args.get("sort")
        sort = sort if sort in SORTS else usual
        fd = face_data(d)
        person = state(d)[0]

        def make():
            m = person >= 0
            ids, cnt = np.unique(person[m], return_counts=True)
            return dict(zip(ids.tolist(), cnt.tolist()))
        nf = memo("nfaces_by_person", make)
        tabs = unnamed(d)
        fits = lambda v, lo, hi: (lo is None or v >= lo) and (hi is None or v <= hi)
        groups = [r for r in tabs[tab] if fits(r["np"], lim["pmin"], lim["pmax"]) and fits(r["nd"], lim["dmin"], lim["dmax"])]
        groups.sort(key=lambda r: r["id"])
        groups.sort(key={"sure": lambda r: r["score"], "few": lambda r: r["np"], "most": lambda r: -r["np"], "new": lambda r: r["last"]}[sort], reverse=sort == "new")
        groups.sort(key=lambda r: r["mark"] == 2)  # "later": after the others
        total, tfaces, per = len(groups), sum(nf.get(r["id"], 0) for r in groups), per_arg("groups")
        pg = min(pg_arg(), max(1, -(-total // per)))
        rows = groups[(pg - 1) * per: pg * per]
        # up to 4 of each group's clearest faces
        want = np.array([r["id"] for r in rows], np.int64)
        idx = np.nonzero(np.isin(person, want))[0]
        q = fd["score"][idx] * np.minimum(fd["px"][idx], 160)
        idx = idx[np.lexsort((-q, side_faces(d, fd["ids"][idx]), person[idx]))]  # side-on faces last
        samples = {}
        for i in idx.tolist():
            s = samples.setdefault(int(person[i]), [])
            if len(s) < 4:
                s.append(int(fd["ids"][i]))
        set_ = {k: v for k, v in lim.items() if v is not None}

        def link(tab_, **kw):
            a = {**({"tab": tab_} if tab_ != "likely" else {}), **kw}
            return "/strangers" + ("?" + "&".join(f"{k}={v}" for k, v in a.items()) if a else "")
        base = link(tab, **set_, **({"sort": sort} if sort != usual else {}))
        NAMES = {"likely": "Likely strangers", "unsure": "Unsure", "name": "Groups to name", "all": "All unnamed"}
        head = ('<div class="tabs">' + "".join(f'<a href="{link(k, **set_)}" class="{"on" if k == tab else ""}">{NAMES[k]} '
                                               f'<span class="muted">{len(v):,}</span></a>' for k, v in tabs.items()) + "</div>")
        rule = {"likely": "Small in the picture, in crowds, or never with people you named. This is Whoto’s guess: have a look before you hide them.",
                "unsure": "Whoto can’t tell, or you left them for later.",
                "name": "They may be people you know: close to the camera, with people you named, or alike to someone you named.",
                "all": "Every group without a name that isn’t hidden."}[tab]
        few = len(next(iter(tabs["all"]), {"names": ()})["names"]) < ENOUGH_NAMES
        if few and tab != "all":
            rule = f"<span>{rule}</span> <span>The guess gets better once more people have a name.</span>"

        def because(r):
            """Why Whoto thinks so, in a few words: the two things that say most."""
            w = r["why"]
            if not w:
                return ""
            n = lambda k, one, many: f"<span>{one if w[k] == 1 else many.format(w[k])}</span>"
            for_, against = [], []
            if w["with"]:
                more = f' <span class="muted">+{len(w["with"]) - 2}</span>' if len(w["with"]) > 2 else ""
                for_.append(f'<span>With</span> <span class="notr">{escape(", ".join(r["names"][i] for i in w["with"][:2]))}</span>{more}')
            if w["main"]:
                for_.append(n("main", "Main person in 1 photo", "Main person in {} photos"))
            if w["alone"]:
                for_.append(n("alone", "Alone in 1 photo", "Alone in {} photos"))
            if w["days"] > 3:
                for_.append(n("days", "", "Seen on {} days"))
            if w["size"] < 0.07:
                against.append("<span>Always small in the picture</span>")
            if w["crowd"] >= 8:
                against.append("<span>In crowds</span>")
            if not w["with"]:
                against.append("<span>Never with people you named</span>")
            l = against[:2] if r["kind"] == "stranger" else for_[:2] if r["kind"] == "known" else for_[:1] + against[:1]
            return " · ".join(l or for_[:1] or against[:1])
        box = lambda k, what: (f'<input type="number" id="f-{k}" name="{k}" min="1" step="1" inputmode="numeric" placeholder="{"any" if k.endswith("max") else "1"}" '
                               f'value="{lim[k] or ""}" aria-label="{what}">')
        opts = "".join(f'<option value="{"" if k == usual else k}"{" selected" if k == sort else ""}>{v}</option>' for k, v in SORTS.items())
        filt = ('<form class="nfilt" onsubmit="return false">'
                f'<span class="nf"><b>Photos</b>{box("pmin", "Photos, at least")}<i>–</i>{box("pmax", "Photos, at most")}</span>'
                f'<span class="nf"><b>Days</b>{box("dmin", "Days, at least")}<i>–</i>{box("dmax", "Days, at most")}</span>'
                f'<span class="nf"><b>Sort</b><select id="f-sort" name="sort">{opts}</select></span>'
                f'<span class="ncount"><b>{total:,} group{"s" if total != 1 else ""}</b> · <span>{tfaces:,} face{"s" if tfaces != 1 else ""}</span></span>'
                + (f'<a class="nclr" href="{link(tab)}">Clear</a>' if set_ else "") + "</form>")
        cards = []
        for r in rows:
            n = nf.get(r["id"], 0)
            imgs = "".join(f'<img loading="lazy" src="/face/{f}.jpg" alt="">' for f in samples.get(r["id"], []))
            when = f'<span>{calendar.month_name[int(r["last"][5:7])]} {r["last"][:4]}</span>' if re.match(r"\d{4}-(0[1-9]|1[0-2])", r["last"]) else ""
            tag = {1: '<span class="tag ok">you know them</span>', 2: '<span class="tag">later</span>'}.get(r["mark"], "")
            cards.append(f'<div class="gcard scard" data-gid="{r["id"]}" data-nf="{n}" onclick="gtog(this,event)">'
                         f'<div class="qfaces">{imgs}</div><div class="c"><span><span>{r["np"]:,} photo{"s" if r["np"] != 1 else ""}</span>'
                         + (f' · <span>{r["nd"]:,} day{"s" if r["nd"] != 1 else ""}</span>' if r["nd"] else "") + "</span>"
                         f'<a href="/p/{r["id"]}" target="_blank" title="Open this group in a new tab" onclick="event.stopPropagation()">open ↗</a></div>'
                         f'<div class="c">{when or "<span>No date</span>"}{tag}</div><div class="why">{because(r)}</div>'
                         + (f'<button class="glike" data-name="{escape(r["names"][r["like"]])}" title="Yes, the same person: merge them" '
                            f'onclick="event.stopPropagation();gSame(this.closest(\'.gcard\'))"><span>Looks like</span> <b class="notr">{escape(r["names"][r["like"]])}?</b>'
                            f' <kbd class="kb">Y</kbd></button>' if r["like"] else "") +
                         f'<button class="gpk" title="Show the photo (Space)" onclick="event.stopPropagation();gPeek(this.closest(\'.gcard\'))">{ic("eye", 16)}</button></div>')
        if rows:
            likely = [r["id"] for r in groups if r["kind"] == "stranger" and not r["mark"]]
            rest = [r["id"] for r in groups if r["kind"] != "stranger" or r["mark"]]
            B = lambda key, cls, do, text, tip: f'<button {cls} onclick="{do}" title="{tip}">{text} <kbd class="kb">{key}</kbd></button>'
            listing = ('<div class="bar sticky gbar">'
                       + B("S", 'class="pri"', "gAct('hide')", "Stranger", "Hide: keep them out of People; new photos of them stay hidden too")
                       + ("" if tab == "name" else B("K", "", "gAct(1)", "I know them", "Keep for naming: moves to Groups to name"))
                       + B("N", "", "gName()", "Name…", "Say who it is now") + B("L", "", "gAct(2)", "Later", "Not sure: moves to Unsure")
                       + '<span id="gselc" class="selc"></span><span class="selhint muted">Point at a group, press a key</span>'
                       '<span class="sp"></span>' + B("A", "", "gall('.gcard')", "Select page", "Select every group on this page")
                       + '<button data-needg disabled onclick="gall(null)">Clear <kbd class="kb">C</kbd></button>'
                       f'<button onclick="gMore(this)" data-tab="{tab}">More ⋯</button>'
                       f'<script type="application/json" id="gids">{json.dumps({"likely": likely, "rest": rest})}</script></div>'
                       f'<div class="ggrid sgrid">{"".join(cards)}</div>' + pager(pg, total, per, base, "groups"))
        else:
            listing = ('<p class="muted">No groups fit these numbers.</p>' if set_ else '<p class="muted">No unnamed groups here. 🎉</p>')
        body = (f'<h1>Unnamed people</h1>{head}<p class="muted">{rule}</p>'
                '<details class="help"><summary>How this works</summary><p>Point at a group, or go there with the arrow keys, and press a key: S hides a stranger, K keeps someone you know for later naming, N names them now, L leaves them for later, under Unsure.</p>'
                '<p>Whoto’s guess comes from the photos, not the face: how large the face gets, how crowded the photos are, how many people you named are in them, and on how many days.</p>'
                '<p>Space shows the whole photo with the face marked: often you recognise someone by where they were and with whom.</p>'
                '<p>To do many at once, click them (shift-click selects a range), then press the key.</p>'
                '<p>Hiding deletes nothing: hidden groups are under People › Hidden, and new photos of them stay hidden too.</p>'
                '<p>“Delete their faces…” (under More) removes the faces from Whoto. Your photos aren’t touched.</p></details>'
                + filt + listing)
        return page("Unnamed people", body, "strangers")

    @app.route("/api/group/<int:pid>/photos")
    def group_photos(pid):
        """For the preview: a group's photos, those where the face is largest first (they tell most about whether you know them)."""
        d = db()
        out, seen = [], set()
        for f in d.execute("SELECT f.id, f.photo_id, f.x1, f.y1, f.x2, f.y2, p.taken, g.place FROM faces f JOIN photos p ON p.id=f.photo_id "
                           "LEFT JOIN photo_gps g ON g.photo_id=p.id WHERE f.person_id=? ORDER BY (f.x2-f.x1)*(f.y2-f.y1) DESC", (pid,)):
            if f["photo_id"] in seen:
                continue
            seen.add(f["photo_id"])
            if len(out) < 24:
                out.append({"id": f["photo_id"], "box": [f["x1"], f["y1"], f["x2"], f["y2"]], "place": (f["place"] or "").removeprefix("Near "),
                            "when": nice_date(f["taken"]) if (f["taken"] or "")[:4].isdigit() else "", "who": []})
        who = {o["id"]: o["who"] for o in out}
        for r in _in(d, "SELECT DISTINCT f.photo_id, n.name FROM faces f JOIN persons n ON n.id=f.person_id WHERE n.name IS NOT NULL AND n.hidden=0 "
                        "AND f.photo_id IN (?)", list(who)):
            who[r[0]].append(r[1])
        return jsonify(photos=out, total=len(seen))

    @app.route("/api/photo/<int:phid>/near")
    def photo_near(phid):
        """The photos taken just before and after this one, on the same day."""
        d = db()
        r = d.execute("SELECT taken FROM photos WHERE id=?", (phid,)).fetchone()
        t = r and r["taken"]
        if not t or not t[:4].isdigit() or len(t) < 10:
            return jsonify([])
        l = d.execute("SELECT id FROM photos WHERE taken>=? AND taken<? AND missing_since IS NULL ORDER BY taken, id", (t[:10], t[:10] + "~")).fetchall()
        l = [x[0] for x in l]
        i = l.index(phid) if phid in l else 0
        a = max(0, min(i - 4, len(l) - 9))
        return jsonify(l[a:a + 9] if len(l) > 1 else [])

    def run_copies(key):
        con = connect_db(db_path)
        try:
            def prog(text, done, total):
                COPIES.update(text=text, done=done, total=total)
            pairs = find_copies(con, prog, lambda: COPIES["stop"])
            if COPIES["stop"]:
                COPIES.update(state="stopped", text="Stopped. Open the page again to carry on.")
            else:
                COPIES.update(state="done", key=key, pairs=pairs, text="")
        except Exception as e:
            COPIES.update(state="error", text=f"Couldn't look for copies: {type(e).__name__}: {e}")
        finally:
            con.close()

    def copies_ready(d, start=True):
        """The pairs of copies if they're up to date; else None (and the search is started)."""
        key = copies_key(d)
        if COPIES["key"] == key and COPIES["state"] == "done":
            return COPIES["pairs"]
        if start:
            with job_lock:
                if COPIES["state"] != "running":
                    COPIES.update(state="running", text="Starting …", done=0, total=0, stop=False)
                    threading.Thread(target=run_copies, args=(key,), daemon=True).start()
        return None

    def copies_now(d):
        """Sets of copies: [(kind, [photo rows], suggested keeper id)], biggest groups of copies first."""
        pairs = copies_ready(d, start=False) or []
        skip = {tuple(r) for r in d.execute("SELECT a, b FROM not_copies")}
        sets = copy_sets(pairs, skip)
        ids = sorted({p for _, ms in sets for p in ms})
        info = {r["id"]: r for r in _in(d, "SELECT id, path, width, height, size, taken, nfaces FROM photos WHERE id IN (?)", ids)}
        out = []
        for kind, ms in sets:
            rows = [info[m] for m in ms if m in info]
            if len(rows) > 1:
                out.append((kind, rows, best_copy(rows)))
        out.sort(key=lambda s: (s[0] != "same", -len(s[1]), s[1][0]["path"]))
        return out

    @app.route("/api/copies/status")
    def copies_status():
        return jsonify({k: v for k, v in COPIES.items() if k not in ("stop", "pairs", "key")})

    @app.route("/copies")
    def copies_page():
        d = db()
        tab = request.args.get("tab", "same")
        nleft = d.execute("SELECT COUNT(*) FROM left_out").fetchone()[0]
        intro = ('<h1>Duplicate photos</h1><p class="muted">The same photo in more than one place: copied into another folder, '
                 'or saved again smaller. Each copy counts the people in it again (in photo counts, Together and the groups). '
                 '<b>Leave out</b> the extra copies: Whoto keeps the best one (the biggest), moves names and confirmations '
                 'to it, and won\'t scan the copies again. <b>Your files aren\'t touched.</b> ↶ Undo brings copies back.</p>')
        if tab == "left":
            rows = d.execute("SELECT path, kept, time FROM left_out ORDER BY time DESC, path").fetchall()
            items = "".join(
                f'<div class="frow" data-path="{escape(r["path"])}"><span class="fname">{escape(shown_path(r["path"]))}'
                f'<span class="muted"> · copy of {escape(shown_path(r["kept"] or ""))} · {escape(r["time"] or "")}</span></span>'
                f'<button onclick="unleave(this)">Bring back</button></div>' for r in rows)
            body = (intro + copies_tabs(tab, None, None, nleft)
                    + (f'<p class="muted">Bring back: the next scan of its folder adds the photo again (as new: its faces '
                       f'aren\'t named).</p><div class="fcard">{items}</div>' if rows else '<p class="muted">No copies left out yet.</p>'))
            return page("Duplicate photos", body, "copies")
        if copies_ready(d) is None:
            body = (intro + '<div id="cpjob" class="scanjob"><div class="sjtext">Looking for copies …</div><div class="prog"><i></i></div>'
                    '<button class="sjstop" onclick="apiq(\'/api/copies/stop\',{})">Stop</button></div>'
                    '<p class="muted">The first time this reads the photos that look alike (about a minute for every 10,000); '
                    'after that it\'s quick.</p><script>copiesPoll()</script>')
            return page("Duplicate photos", body, "copies")
        sets = copies_now(d)
        same = [s for s in sets if s[0] == "same"]
        near = [s for s in sets if s[0] == "near"]
        show = same if tab == "same" else near
        pg, per = pg_arg(), per_arg("groups")
        rows = show[(pg - 1) * per: pg * per]

        def card(kind, phs, keep):
            k0 = next(r for r in phs if r["id"] == keep)
            tiles = []
            for r in phs:
                same_file = r["id"] != keep and r["size"] == k0["size"] and r["width"] == k0["width"]
                what = ("Identical file" if same_file else
                        f'Smaller ({r["width"]}×{r["height"]})' if (r["width"] or 0) * (r["height"] or 0) < (k0["width"] or 0) * (k0["height"] or 0)
                        else "Same size" if (r["width"], r["height"]) == (k0["width"], k0["height"]) else f'Bigger ({r["width"]}×{r["height"]})')
                tiles.append(
                    f'<label class="ctile{" keep" if r["id"] == keep else ""}" data-id="{r["id"]}">'
                    f'<a class="cimg" href="/photo/{r["id"]}" data-view="{r["id"]}" title="View photo"><img loading="lazy" src="/thumb/{r["id"]}.jpg"></a>'
                    f'<span class="crad"><input type="radio" name="k{phs[0]["id"]}" value="{r["id"]}"{" checked" if r["id"] == keep else ""} '
                    f'onchange="ckeep(this)"><b>Keep</b><i class="cwhat" data-what="{escape(what)}">{"Keep this one" if r["id"] == keep else escape(what)}</i></span>'
                    f'<span class="cpath" title="{escape(shown_path(r["path"]))}">{escape(shown_path(os.path.dirname(r["path"])))}'
                    f'<b>{escape(os.path.basename(r["path"]))}</b></span>'
                    f'<span class="muted cmeta">{r["width"]}×{r["height"]} · {(r["size"] or 0) / 1e6:.1f} MB · {r["nfaces"]} face{"s" if r["nfaces"] != 1 else ""}</span></label>')
            return (f'<div class="cset" data-kind="{kind}">{"".join(tiles)}<div class="cact">'
                    f'<button class="pri" onclick="leaveOut([this.closest(\'.cset\')])">Leave out the other{"s" if len(phs) > 2 else ""}</button>'
                    f'<button onclick="notCopies(this.closest(\'.cset\'))" title="They\'re different photos: don\'t show them here again">Not copies</button></div></div>')
        cards = "".join(card(*s) for s in rows)
        nout = sum(len(s[1]) - 1 for s in rows)
        bar = ""
        if tab == "same" and rows:
            bar = (f'<div class="bar sticky"><button class="pri" onclick="leaveOut([...document.querySelectorAll(\'.cset\')])">'
                   f'Leave out all {nout:,} copies on this page</button><span class="muted">keeps the one marked <b>Keep</b> in each</span>'
                   f'{per_select("groups", per, len(show))}</div>')
        elif rows:
            bar = ('<p class="note">These look almost the same but may be different shots taken a second apart. '
                   'Look at each (click to see it big) and only leave out real copies.</p>')
        empty = ('<p class="muted">No copies found. 🎉</p>' if tab == "same" else '<p class="muted">Nothing here.</p>')
        body = (intro + copies_tabs(tab, len(same), len(near), nleft) + bar
                + (f'<div class="csets">{cards}</div>' if rows else empty)
                + pager(pg, len(show), per, f"/copies?tab={tab}", "groups"))
        return page("Duplicate photos", body, "copies")

    def copies_tabs(tab, ns, nn, nl):
        t = lambda k, label, n: f'<a href="/copies?tab={k}" class="{"on" if tab == k else ""}">{label}{f" <span class=muted>{n:,}</span>" if n is not None else ""}</a>'
        return '<div class="tabs">' + t("same", "Copies", ns) + t("near", "Nearly the same shot", nn) + t("left", "Left out", nl) + '</div><br>'

    @app.post("/api/copies/stop")
    def copies_stop():
        COPIES["stop"] = True
        return jsonify(ok=True)

    @app.post("/api/copies/notcopies")
    def not_copies():
        d = db()
        ids = sorted({int(i) for i in body().get("photos", [])})
        d.executemany("INSERT OR IGNORE INTO not_copies(a, b) VALUES(?,?)", [(a, b) for i, a in enumerate(ids) for b in ids[i + 1:]])
        d.commit()
        return jsonify(ok=True, label="Won't show these as copies again")

    @app.post("/api/copies/bringback")
    def copies_bringback():
        d = db()
        d.execute("DELETE FROM left_out WHERE path=?", (body().get("path", ""),))
        d.commit()
        return jsonify(ok=True, label="The next scan of its folder adds it again")

    @app.post("/api/copies/leaveout")
    def copies_leaveout():
        """Leave out copies: each set is {keep: photo, drop: [photos]}. Names and confirmations of the
        dropped copies' faces move to the matching faces of the photo kept; the copies leave the library
        and scans skip them. Undo puts them back."""
        d = db()
        fresh = COPIES["state"] == "done" and COPIES["key"] == copies_key(d)
        sets = []
        for s in body().get("sets", []):
            keep, drop = int(s["keep"]), sorted({int(x) for x in s.get("drop", [])} - {int(s["keep"])})
            if drop:
                sets.append((keep, drop))
        allp = [p for k, dr in sets for p in [k] + dr]
        have = {r[0]: r for r in _in(d, "SELECT * FROM photos WHERE id IN (?)", allp)}
        if not sets or any(p not in have for p in allp):
            return jsonify(error="Some of these photos are already gone. Reload the page.")
        ndrop = sum(len(dr) for _, dr in sets)
        if ndrop >= 20:
            try:
                backup_if_old(db_path, "copies", 3600)
            except Exception as e:
                return jsonify(error=f"Couldn't save a backup first, so nothing was changed: {e}")
        fd = face_data(d)
        pos = {int(f): i for i, f in enumerate(fd["ids"].tolist())}
        cols = [c.strip() for c in FACES_COLS_ALL.split(",")]
        fsel = ", ".join("f." + c for c in cols)
        faces = {}
        for r in _in(d, f"SELECT {fsel}, b.emb, b.thumb FROM faces f JOIN face_blobs b ON b.id=f.id WHERE f.photo_id IN (?)", allp):
            faces.setdefault(r[1], []).append(r)
        kept_faces = [r[0] for k, _ in sets for r in faces.get(k, [])]
        snap = snapshot(d, (), kept_faces)
        n = len(cols)
        snap["deleted"] = [{"row": list(r)[:n], "emb": base64.b64encode(r[n]).decode(),
                            "thumb": base64.b64encode(r[n + 1]).decode() if r[n + 1] else None}
                           for _, dr in sets for p in dr for r in faces.get(p, [])]
        pcols = [k for k in have[allp[0]].keys()]
        snap["photos"] = [[(0 if c == "nfaces" else have[p][c]) for c in pcols] for _, dr in sets for p in dr]
        snap["photo_cols"] = pcols
        rank = lambda r: 0 if r[8] is None else 3 if r[9] else 1 if r[11] else 2  # confirmed > came with the group > auto
        moved = 0
        now = time.strftime("%Y-%m-%d %H:%M")
        bump_faces_version(d, photos=True)
        for keep, drop in sets:
            kf = faces.get(keep, [])
            for p in drop:
                for r in faces.get(p, []):
                    if r[8] is None or r[0] not in pos or not kf:
                        continue
                    best = max(kf, key=lambda k: float(fd["E"][pos[r[0]]] @ fd["E"][pos[k[0]]]) if k[0] in pos else -2)
                    if best[0] in pos and float(fd["E"][pos[r[0]]] @ fd["E"][pos[best[0]]]) > 0.8 and rank(r) > rank(best):
                        d.execute("UPDATE faces SET person_id=?, pinned=?, auto=? WHERE id=?", (r[8], r[9], r[11], best[0]))
                        kf = [k if k[0] != best[0] else tuple(list(k[:8]) + [r[8], r[9], k[10], r[11]] + list(k[12:])) for k in kf]
                        moved += 1
                d.execute("INSERT OR REPLACE INTO left_out(path, kept, time) VALUES(?,?,?)", (have[p]["path"], have[keep]["path"], now))
                d.execute("DELETE FROM photos WHERE id=?", (p,))  # its faces go with it
        dropped = {p for _, dr in sets for p in dr}
        COPIES["pairs"] = [x for x in COPIES["pairs"] if x[0] not in dropped and x[1] not in dropped]
        label = (f"Left out {ndrop:,} cop{'ies' if ndrop != 1 else 'y'}" + (f", kept {len(sets):,} photos" if len(sets) > 1 else "")
                 + (f" ({moved:,} names moved to the photo kept)" if moved else ""))
        resp = done(d, snap, label)
        if fresh:
            COPIES["key"] = copies_key(d)  # the list above is already up to date: no need to look again
        return resp

    @app.route("/api/copies/count")
    def copies_count():
        d = db()
        if copies_ready(d) is None:
            return jsonify(n=None)
        return jsonify(n=sum(len(phs) - 1 for kind, phs, _ in copies_now(d) if kind == "same"))
