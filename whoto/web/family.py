"""Family: the family tree, relations, and adding or removing them."""

import json

import numpy as np

from ..db import face_data
from ..family import all_relations, FAMILY_BASES, REL_GEN, rel_problems, relations_of, ROLE_LABEL, role_name, ROLES


def register(app, S):
    """Add these pages to the app. S: what the pages share (shared.build)."""
    from flask import jsonify, request
    from markupsafe import escape
    _in, _rel_phrase, body, db, done, memo = S._in, S._rel_phrase, S.body, S.db, S.done, S.memo
    server_words = S.server_words
    page, pick_covers, pname, rel_markup, rel_problem_text = S.page, S.pick_covers, S.pname, S.rel_markup, S.rel_problem_text
    snapshot, state = S.snapshot, S.state

    def people_photos(d):
        """{person id: photos they're in}, for the people you named (not hidden): the size of a person on the maps."""
        def make():
            fd, person = face_data(d), state(d)[0]
            named = np.array([r[0] for r in d.execute("SELECT id FROM persons WHERE name IS NOT NULL AND hidden=0")], np.int64)
            m = np.isin(person, named)
            if not m.any():
                return {}
            pp = np.unique(np.stack([fd["photo"][m], person[m]], 1), axis=0)  # each person once per photo
            return dict(zip(*[x.tolist() for x in np.unique(pp[:, 1], return_counts=True)]))
        return memo("people_photos", make)

    @app.post("/api/relations")
    def relation_add():
        """On pid's page: other is pid's role (other is pid's parent …)."""
        d, b = db(), body()
        pid, other, role = b.get("pid"), b.get("other"), b.get("role")
        if role not in ROLES:
            return jsonify(error="Pick a relation.")
        names = {r[0]: r[1] for r in d.execute("SELECT id, name FROM persons WHERE id IN (?, ?)", (pid, other))}
        if pid == other or len(names) < 2 or not all(names.values()):
            return jsonify(error="Pick someone else you named.")
        base, side = ROLES[role]
        a, b_ = (other, pid) if side == "up" else (pid, other) if side == "down" else (min(pid, other), max(pid, other))
        before = {p["key"] for p in rel_problems(d)}
        snap = snapshot(d, (pid, other), with_faces=False)
        d.execute("DELETE FROM relation_no WHERE a=? AND b=? AND base=?", (a, b_, base))
        if base in ("spouse", "exspouse"):  # married now or before: one or the other
            d.execute("DELETE FROM relations WHERE a=? AND b=? AND base=?", (a, b_, "exspouse" if base == "spouse" else "spouse"))
        d.execute("INSERT OR IGNORE INTO relations VALUES(?,?,?)", (a, b_, base))
        new = [p for p in rel_problems(d) if p["key"] not in before]  # what this one would make impossible
        if new:  # say the most direct one: other problems often only follow from it
            d.rollback()
            new.sort(key=lambda p: ("twice", "loop", "gen", "parents").index(p["kind"]))
            return jsonify(error=server_words()["cant_add"] + rel_problem_text(d, new[0], would=True))
        return done(d, snap, f"Set {names[other]} as {names[pid]}’s {ROLE_LABEL[role].lower()}")

    def rel_phrase(names, a, b, base, html=False):
        """'张三 is 李四’s parent' (a's role to b), or in Chinese '张三是李四的父母' when the pages are in Chinese."""
        return rel_markup(_rel_phrase(names, a, b, base), html)

    @app.post("/api/relations/reject")
    def relation_no():
        """× on a worked-out relation: it isn't worked out again."""
        d, b = db(), body()
        k = (b.get("a"), b.get("b"), b.get("base"))
        snap = snapshot(d, k[:2], with_faces=False)
        d.execute("INSERT OR IGNORE INTO relation_no VALUES(?,?,?)", k)
        return done(d, snap, rel_label("Removed", d, *k))

    @app.post("/api/relations/delete")
    def relation_del():
        d, b = db(), body()
        k = (b.get("a"), b.get("b"), b.get("base"))
        snap = snapshot(d, k[:2], with_faces=False)
        d.execute("DELETE FROM relations WHERE a=? AND b=? AND base=?", k)
        return done(d, snap, rel_label("Removed", d, *k))

    def rel_label(verb, d, a, b, base):
        """'Removed 张三 as 李四’s parent' (a's role to b)."""
        return f"{verb} {pname(d, a)} as {pname(d, b)}’s {ROLE_LABEL[role_name(base, 'up' if base in REL_GEN else 'same')].lower()}"

    def family_map_data(d):
        """Everyone in a relation: nodes [id, name, photos, cover, family, generation], links [a, b, base, a's role, b's role, worked out]."""
        rel = {k: v for k, v in memo("relall", lambda: all_relations(d)).items() if k[2] in FAMILY_BASES}
        ids = sorted({k[0] for k in rel} | {k[1] for k in rel})
        if not ids:
            return [], []
        names = {r[0]: r[1] for r in _in(d, "SELECT id, name FROM persons WHERE id IN (?)", ids)}
        nph = people_photos(d)
        # generations: parents a row above their children, spouses and siblings on the same row
        adj = {}
        for a, b, base in rel:
            g_ = REL_GEN.get(base, 0)
            adj.setdefault(a, []).append((b, g_))
            adj.setdefault(b, []).append((a, -g_))
        lvl, fam = {}, {}
        for k, start in enumerate(sorted(ids, key=lambda i: -nph.get(i, 0))):
            if start in lvl:
                continue
            lvl[start], q, comp = 0, [start], []
            while q:
                u = q.pop()
                comp.append(u)
                fam[u] = k
                for v, g_ in adj.get(u, []):
                    if v not in lvl:
                        lvl[v] = lvl[u] + g_
                        q.append(v)
            m = min(lvl[u] for u in comp)
            for u in comp:
                lvl[u] -= m
        famno = {f: n for n, f in enumerate(sorted(set(fam.values())))}
        covers = pick_covers(d, ids)
        nodes = [[i, names[i], nph.get(i, 0), covers.get(i), famno[fam[i]], lvl[i]] for i in ids]
        links = []
        for (a, b, base), why in rel.items():
            sa, sb = ("up", "down") if base in REL_GEN else ("same", "same")
            links.append([a, b, base, ROLE_LABEL[role_name(base, sa)], ROLE_LABEL[role_name(base, sb)], 0 if why is None else 1])
        return nodes, links

    @app.route("/peoplemap")
    def people_map():
        d = db()
        view = request.args.get("view")
        view = view if view in ("family", "problems") else "tree"
        probs = memo("relprob", lambda: rel_problems(d, memo("relall", lambda: all_relations(d))))
        vsw = ('<div class="tabs"><span class="tlbl">Show</span>'
               f'<a href="/peoplemap?view=tree" class="{"on" if view == "tree" else ""}" title="Generations in rows: parents above their children">Family tree</a>'
               f'<a href="/peoplemap?view=family" class="{"on" if view == "family" else ""}" title="Family as a web: drag people around">Relations</a>'
               + (f'<a href="/peoplemap?view=problems" class="{"on" if view == "problems" else ""}" title="Family that can’t be right: fix it here">'
                  f'Problems{f" <span class=pbad>{len(probs)}</span>" if probs else ""}</a>' if probs or view == "problems" else "") + '</div>')
        if view == "problems":
            return page("Family", f'<h1>Family</h1>{vsw}' + rel_problems_html(d, probs), "peoplemap")
        if probs:  # on the other views: say so, once, above them
            vsw += (f'<div class="note rbad"><b>{len(probs)} thing{"s" if len(probs) != 1 else ""} in the family don’t add up.</b> '
                    f'<a href="/peoplemap?view=problems">See and fix</a></div>')
        nodes, links = family_map_data(d)
        if not nodes:
            body = (f'<h1>Family</h1>{vsw}<p class="muted">No family yet. Open a person, then the <b>Family</b> tab: '
                    f'say who are their parents, children, siblings …</p>')
            return page("Family", body, "peoplemap")
        focus = request.args.get("focus", "")
        focus = int(focus) if focus.isdigit() else None
        ids = {n[0] for n in nodes}
        deg = request.args.get("deg", "2")
        deg = int(deg) if deg in ("1", "2", "3", "4") else 2
        if view == "tree" and focus is None:  # nobody picked yet: ask whose family, with the people with the most family set
            close = {}
            for a, b, base, *_ in links:
                if base in ("parent", "spouse", "exspouse", "sibling", "halfsibling", "stepsibling"):
                    close[a], close[b] = close.get(a, 0) + 1, close.get(b, 0) + 1
            top = sorted(ids, key=lambda i: (-close.get(i, 0), -next(n[2] for n in nodes if n[0] == i)))[:10]
            names = {n[0]: n[1] for n in nodes}
            cv = pick_covers(d, top)
            picks = "".join(f'<a class="chip" href="/peoplemap?view=tree&deg={deg}&focus={i}">'
                            + (f'<img src="/face/{cv[i]}.jpg" alt="">' if cv.get(i) else "") + f'{escape(names[i])}</a>' for i in top)
            body = (f'<h1>Family</h1>{vsw}<div class="ftask"><h2 class="fh2">Whose family?</h2>'
                    f'<input type="text" class="ftwho" placeholder="Type a name…" autocomplete="off" spellcheck="false">'
                    f'<p class="muted">Or pick one of the people with the most family set:</p><div class="chips ftpicks">{picks}</div></div>'
                    f'<script>ftWho({deg})</script>')
            return page("Family", body, "peoplemap")
        if view == "tree" and focus is not None:
            rl = {o: ROLE_LABEL[r] for o, r, *_ in relations_of(memo("relall", lambda: all_relations(d)), focus)}
            nodes = [n + [rl.get(n[0], "")] for n in nodes]
        data = json.dumps({"nodes": nodes, "links": links, "family": 1, "focus": focus, "deg": deg if view == "tree" else 0}, ensure_ascii=False)
        if view == "tree":
            fname = d.execute("SELECT name FROM persons WHERE id=?", (focus,)).fetchone()
            fname = fname[0] if fname else ""
            cov = pick_covers(d, [focus]).get(focus)
            steps = (f'<div class="ftlvl" id="ftlvl" data-lv="{deg}">'
                     f'<a class="ftdn{" off" if deg <= 1 else ""}" href="/peoplemap?view=tree&deg={max(1, deg - 1)}&focus={focus}" aria-label="Show less">'
                     '<svg viewBox="0 0 24 24"><path d="M15 6l-6 6 6 6"/></svg></a>'
                     '<span class="ftmid"><span class="ftname"></span><span class="ftpips">'
                     + "".join(f'<i class="ftpip{" on" if k <= deg else ""}"></i>' for k in range(1, 5))
                     + '</span><span class="ftn"></span></span>'
                     f'<a class="ftup{" off" if deg >= 4 else ""}" href="/peoplemap?view=tree&deg={min(4, deg + 1)}&focus={focus}" aria-label="Show more">'
                     '<svg viewBox="0 0 24 24"><path d="M9 6l6 6-6 6"/></svg></a></div>')
            pick = (f'<div class="ftbar"><span class="tlbl">Whose family</span><a class="chip" href="/p/{focus}?tab=family">'
                    + (f'<img src="/face/{cov}.jpg" alt="">' if cov else "") + f'{escape(fname)}</a>'
                    f'<input type="text" class="ftwho" placeholder="Type another name…" autocomplete="off" spellcheck="false">{steps}</div>')
            if focus not in ids:
                body = (f'<h1>Family</h1>{vsw}{pick}<p class="muted">No family set for {escape(fname)} yet. '
                        f'<a href="/p/{focus}?tab=family">Add some on their page</a>.</p>'
                        f'<script>ftWho({deg})</script>')
                return page("Family", body, "peoplemap")
            body = (f'<h1>Family</h1>{vsw}{pick}<p class="muted">Their family in generations: parents '
                    f'above their children, couples side by side. Click someone to see all their relations, or to show their family instead. '
                    f'Drag to move, scroll to zoom.</p>'
                    f'<div class="pmapw"><svg id="pmap" class="pmap ftree"></svg><div id="pmside" class="pmside" hidden></div></div>'
                    '<div class="relkey"><span><i class="k-line"></i>parents and their children</span><span><i class="k-spouse"></i>couples</span>'
                    '<span><i class="k-ex"></i>exes</span>'
                    '<span><i class="k-half2"></i>half- · step-siblings</span></div>'
                    f'<script>familyTree({data})</script>')
        else:
            body = (f'<h1>Family</h1>{vsw}<p class="muted">Family as you set it on each person’s page, and what follows from it: '
                    f'parents above their children, spouses and siblings side by side. Click someone to see their relations. '
                    f'Drag to move, scroll to zoom.</p>'
                    f'<div class="pmapw"><svg id="pmap" class="pmap"></svg><div id="pmside" class="pmside" hidden></div></div>'
                    '<div class="relkey"><span><i class="k-parent"></i>parent · child</span><span><i class="k-grand"></i>grandparent · grandchild</span>'
                    '<span><i class="k-aunt"></i>aunt or uncle · niece or nephew</span><span><i class="k-cousin"></i>cousins</span>'
                    '<span><i class="k-spouse"></i>spouses</span><span><i class="k-ex"></i>exes</span><span><i class="k-sibling"></i>siblings</span>'
                    '<span><i class="k-half"></i>half- · step-siblings</span><span><i class="k-inlaw"></i>in-laws</span><span><i class="k-rel"></i>relatives</span></div>'
                    f'<script>peopleMap({data})</script>')
        return page("Family", body, "peoplemap")

    def rel_problems_html(d, probs):
        """Family → Problems: each thing that can't be right, in words, with the relations behind it and Remove."""
        if not probs:
            return ('<div class="ftask"><h2 class="fh2">Nothing to fix</h2><p class="muted">All the family you set adds up.</p></div>')
        ids = sorted({x for p in probs for x in (*p["people"], *(y for r in p["rels"] for y in r[:2]))})
        names = {r[0]: r[1] for r in _in(d, "SELECT id, name FROM persons WHERE id IN (?)", ids)}
        covers = pick_covers(d, ids)
        title = {"loop": "Someone is their own ancestor", "parents": "More than two parents",
                 "twice": "Set as two kinds of family", "gen": "Family across generations"}
        cards = ""
        for p in probs:
            who = "".join(f'<a class="chip" href="/p/{i}?tab=family">'
                          + (f'<img src="/face/{covers[i]}.jpg" alt="">' if covers.get(i) else "") + f'{escape(names.get(i, ""))}</a>'
                          for i in p["people"])
            rows = "".join(
                f'<div class="frow"><span class="fname notr"><span>{rel_phrase(names, a, b, base, html=True)}</span>'
                + ("" if mine else ' <span class="rauto" title="Whoto worked this out from other relations">worked out</span>')
                + f'</span><button class="sm danger" onclick="{"relDel" if mine else "relNo"}({a},{b},\'{base}\')" '
                f'title="{"Remove this relation" if mine else "Remove: it won’t be worked out again"}">Remove</button></div>'
                for a, b, base, mine in p["rels"])
            cards += (f'<div class="fcard rprob"><div class="ftitle">{title[p["kind"]]}</div>'
                      f'<p class="rptext notr">{rel_problem_text(d, p, names, html=True)}</p><div class="chips">{who}</div>'
                      f'<div class="rprels">{rows}</div></div>')
        return (f'<p class="muted">Family that can’t be right. Remove the relation that’s wrong: the others follow. '
                f'Whoto doesn’t let new ones like these in; these were set before, or follow from several together. '
                f'↶ Undo takes back a removal.</p><div class="flist">{cards}</div>')
