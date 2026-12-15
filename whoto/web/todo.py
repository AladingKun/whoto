"""To do, Strangers to clean up, Unsorted faces and Duplicate photos."""

import base64
import json
import os
import time

import numpy as np

from ..backups import backup_if_old
from ..copies import best_copy, copy_sets, find_copies
from ..db import bump_faces_version, connect_db, face_data, FACES_COLS_ALL, get_settings
from ..grouping import _Groups, find_suggestions, person_fit, side_faces
from ..paths import shown_path


def register(app, S):
    """Add these pages to the app. S: what the pages share (shared.build)."""
    from flask import jsonify, request
    from markupsafe import escape
    import threading
    _in, body, COPIES, copies_key, db, db_path, done, faces_grid = S._in, S.body, S.COPIES, S.copies_key, S.db, S.db_path, S.done, S.faces_grid
    is_stranger, job_lock, memo, page, pager, people_summary = S.is_stranger, S.job_lock, S.memo, S.page, S.pager, S.people_summary
    per_arg, per_select, pg_arg, snapshot, state = S.per_arg, S.per_select, S.pg_arg, S.snapshot, S.state
    unsorted_sets = S.unsorted_sets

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

        def questions():
            st = state(d)
            gr = _Groups(d, st)
            return gr, find_suggestions(d, gr)
        nq = len(memo("suggest", questions)[1])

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
        return jsonify(questions=nq, check=sum(c for _, _, c in ck), people=ck[:12])

    STRANGER_MAX = (3, 5, 10, 25, 0)  # "seen in at most N photos" (0: any number)

    @app.route("/strangers")
    def strangers():
        """Clean up strangers: unnamed groups, fewest photos first, to hide or delete many at once."""
        d = db()
        try:
            mx = int(request.args.get("max", 10))
        except ValueError:
            mx = 10
        mx = mx if mx in STRANGER_MAX else 10
        most = request.args.get("sort") == "most"
        pg, per = pg_arg(), per_arg("groups")
        fd = face_data(d)
        person = state(d)[0]

        def make():
            m = person >= 0
            ids, cnt = np.unique(person[m], return_counts=True)
            return dict(zip(ids.tolist(), cnt.tolist()))
        nf = memo("nfaces_by_person", make)
        oneday = request.args.get("days") == "1"
        naming = not mx and most  # To do's "Groups to name": the big unnamed groups seen on more than one day
        groups = [r for r in memo("people", lambda: people_summary(d)) if not r["name"] and not r["hidden"]
                  and (r.get("nd") == 1 if oneday else not is_stranger(r, 10) if naming else (not mx or is_stranger(r, mx)))]
        groups.sort(key=lambda r: (-r["np"], r["id"]) if most else (r["np"], r["id"]))
        total, tfaces = len(groups), sum(nf.get(r["id"], 0) for r in groups)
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
        dq = "&days=1" if oneday else ""
        base = f"/strangers?max={mx}" + ("&sort=most" if most else "") + dq
        lim = lambda n: f"/strangers?max={n}" + ("&sort=most" if most else "")
        filt = ('<div class="tabs sortsw"><span class="tlbl">Seen in</span>'
                + "".join(f'<a href="{lim(n)}" class="{"on" if n == mx and not oneday else ""}">{f"≤ {n} photos" if n else "Any number"}</a>'
                          for n in STRANGER_MAX)
                + '<a href="/strangers?max=0&days=1' + ("&sort=most" if most else "") + f'" class="{"on" if oneday else ""}" '
                f'title="Groups seen on one day only, however many photos: usually people at one event">One day only</a>'
                + f'<span class="tlbl" style="margin-left:18px">Sort</span>'
                f'<a href="/strangers?max={mx}{dq}" class="{"" if most else "on"}">Fewest photos first</a>'
                f'<a href="/strangers?max={mx}&sort=most{dq}" class="{"on" if most else ""}">Most photos first</a></div>')
        cards = []
        for r in rows:
            n = nf.get(r["id"], 0)
            imgs = "".join(f'<img loading="lazy" src="/face/{f}.jpg" alt="">' for f in samples.get(r["id"], []))
            cards.append(f'<div class="gcard scard" data-gid="{r["id"]}" data-nf="{n}" onclick="gtog(this,event)">'
                         f'<div class="qfaces">{imgs}</div><div class="c"><span>{r["np"]:,} photo{"s" if r["np"] != 1 else ""}'
                         + (' <span class="tag" title="All on the same day: usually someone at one event">one day</span>' if r.get("nd") == 1 and r["np"] > 1 else "")
                         + f'</span>'
                         f'<a href="/p/{r["id"]}" target="_blank" title="Open this group in a new tab (to name it, for example)" '
                         f'onclick="event.stopPropagation()">open ↗</a></div></div>')
        if rows:
            every = json.dumps([r["id"] for r in groups])  # the whole list, all pages: "Hide all"
            listing = ('<div class="bar sticky"><button onclick="gall(\'.gcard\')">Select page <kbd class="kb">A</kbd></button>'
                       '<button data-needg disabled onclick="gall(null)">Clear <kbd class="kb">C</kbd></button>'
                       '<span id="gselc" class="selc"></span><span class="selhint muted">Click groups to select them (shift-click: a range)</span>'
                       '<button data-needg disabled class="pri" onclick="hideGroups()" title="Keep them out of People; new photos of them stay hidden too">Hide selected <kbd class="kb">H</kbd></button>'
                       '<button data-needg disabled class="danger" onclick="delGroups()" title="Delete every face of the selected groups from Whoto (asks first)">Delete their faces… <kbd class="kb">D</kbd></button>'
                       + ("" if naming or total <= len(rows) else
                          f'<button onclick="hideAll(this)" data-ids="{escape(every)}" data-nf="{tfaces}" '
                          f'title="Hide every group in this list, on all {-(-total // per):,} pages (asks first; Undo takes it back)">'
                          f'Hide all {total:,} in this list…</button>')
                       + f'{per_select("groups", per, total)}</div>'
                       f'<div class="ggrid sgrid">{"".join(cards)}</div>' + pager(pg, total, per, base, "groups")
                       + '<script>todoKeys({a:()=>gall(".gcard"),c:()=>gall(null),h:hideGroups,d:delGroups})</script>')
        else:
            listing = '<p class="muted">No unnamed groups here. 🎉</p>'
        body = (f'<h1>{"Groups to name" if naming else "Clean up strangers"}</h1>'
                f'<div class="stats"><span><b>{total:,}</b> unnamed group{"s" if total != 1 else ""} · {tfaces:,} faces</span></div>'
                '<details class="help"><summary>How this works</summary><p>These are groups you haven\'t named, smallest first: '
                'mostly people in the background of your photos. Groups seen on <b>one day only</b> are here too, however many '
                'photos: usually people at one event (a tour, a wedding). Click the groups you don\'t know (shift-click selects a range), '
                'then <b>Hide selected</b> to keep them out of People, or <b>Delete their faces…</b> to remove the faces from '
                'Whoto for good (rescans don\'t bring them back; your photos aren\'t touched). Someone you know? Click '
                '<b>open ↗</b> and give them a name. ↶ Undo takes back the last step.</p></details>'
                + filt + listing)
        return page("Clean up strangers", body, "strangers")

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
