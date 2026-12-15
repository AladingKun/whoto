"""Family: relations between people, the ones worked out from them, and impossible ones."""


# Relations, without he / she: (base, side of the person named). up: the older generation. Stored once per pair:
# a is the parent / grandparent / aunt or uncle of b; for the others a < b.
ROLES = {"parent": ("parent", "up"), "child": ("parent", "down"), "sibling": ("sibling", "same"),
         "halfsibling": ("halfsibling", "same"), "stepsibling": ("stepsibling", "same"), "spouse": ("spouse", "same"),
         "exspouse": ("exspouse", "same"),
         "grandparent": ("grandparent", "up"), "grandchild": ("grandparent", "down"), "auntuncle": ("auntuncle", "up"),
         "niecenephew": ("auntuncle", "down"), "cousin": ("cousin", "same"), "parentinlaw": ("parentinlaw", "up"),
         "childinlaw": ("parentinlaw", "down"), "siblinginlaw": ("siblinginlaw", "same"), "relative": ("relative", "same")}
ROLE_LABEL = {"parent": "Parent", "child": "Child", "sibling": "Sibling", "halfsibling": "Half-sibling", "stepsibling": "Step-sibling",
              "spouse": "Spouse", "exspouse": "Ex-spouse", "grandparent": "Grandparent", "grandchild": "Grandchild", "auntuncle": "Aunt or uncle",
              "niecenephew": "Niece or nephew", "cousin": "Cousin", "parentinlaw": "Parent-in-law", "childinlaw": "Child-in-law",
              "siblinginlaw": "Sibling-in-law", "relative": "Relative"}
ROLE_ORDER = ("parent", "child", "sibling", "halfsibling", "stepsibling", "spouse", "exspouse", "grandparent", "grandchild",
              "auntuncle", "niecenephew", "cousin", "parentinlaw", "childinlaw", "siblinginlaw", "relative")
REL_GEN = {"parent": 1, "grandparent": 2, "auntuncle": 1, "parentinlaw": 1}  # generations between a and b
FAMILY_BASES = ("parent", "sibling", "halfsibling", "stepsibling", "spouse", "exspouse", "grandparent", "auntuncle", "cousin",
                "parentinlaw", "siblinginlaw", "relative")


def role_name(base, side):
    """The role of the person on `side` of a relation: role_name('parent', 'down') -> 'child'."""
    return next((k for k, (b, sd) in ROLES.items() if b == base and sd == side), "relative")


def all_relations(db):
    """Every relation: {(a, b, base): None for one you set, or the relations it follows from [(x, y): y is x's …]}.
    Worked out each time, so they follow what you change; one removed with × (relation_no) isn't worked out again.
    1. Parents, until nothing changes: a child's sibling is a child too; when only one parent of a child is shown and
       they have one spouse, the spouse is a parent too; the two parents of a child are a couple.
    2. Then siblings: children of one person are siblings, or half-siblings when both have two parents shown and
       share one (a child with only one parent shown isn't guessed at when that parent has children with more than
       one partner); a sibling's sibling is a sibling.
    3. The rest: grandparents, aunts and uncles (also by marriage), cousins, step-siblings (a parent's spouse's child)
       and in-laws (a spouse's parents and siblings, a sibling's spouse).
    Half- and step-siblings you set pass no parents on. Ex-spouses pass nothing on (and aren't made a couple)."""
    rows = db.execute("SELECT r.a, r.b, r.base FROM relations r JOIN persons pa ON pa.id=r.a JOIN persons pb ON pb.id=r.b "
                      "WHERE pa.name IS NOT NULL AND pb.name IS NOT NULL").fetchall()
    out = {tuple(r): None for r in rows}
    no = {tuple(r) for r in db.execute("SELECT a, b, base FROM relation_no")}

    def add(a, b, base, why):
        if a == b:
            return False
        if base not in REL_GEN:
            a, b = min(a, b), max(a, b)
        if (a, b, base) in out or (a, b, base) in no:
            return False
        if any((x, y, bb) in out for bb in FAMILY_BASES for x, y in ((a, b), (b, a))):
            return False  # already related another way
        out[(a, b, base)] = why
        return True
    apart = {}  # half- and step-siblings you set
    for a, b, base in list(out):
        if base in ("halfsibling", "stepsibling"):
            apart.setdefault(a, set()).add(b)
            apart.setdefault(b, set()).add(a)

    def maps():
        m = {k: {} for k in ("kid", "par", "sib", "half", "sp")}
        for a, b, base in out:
            if base == "parent":
                m["kid"].setdefault(a, set()).add(b)
                m["par"].setdefault(b, set()).add(a)
            elif base in ("sibling", "halfsibling", "spouse"):
                t = {"sibling": "sib", "halfsibling": "half", "spouse": "sp"}[base]
                m[t].setdefault(a, set()).add(b)
                m[t].setdefault(b, set()).add(a)
        return m["kid"], m["par"], m["sib"], m["half"], m["sp"]
    for _ in range(12):
        kid, par, sib, half, sp = maps()
        new = False
        for p, cs in list(kid.items()):
            for c in sorted(cs):
                for s_ in sib.get(c, ()):  # a child's sibling is a child too
                    if not apart.get(s_, set()) & cs:
                        new |= add(p, s_, "parent", [(c, s_), (p, c)])
                if len(par.get(c, ())) == 1 and len(sp.get(p, ())) == 1:  # the only parent shown, with one spouse:
                    for m in sp.get(p, ()):                                  # the spouse is a parent too
                        if not apart.get(c, set()) & kid.get(m, set()):
                            new |= add(m, c, "parent", [(p, m), (p, c)])
        for c, ps in par.items():  # the two parents of a child: a couple
            if len(ps) == 2:
                p1, p2 = sorted(ps)
                new |= add(p1, p2, "spouse", [(c, p1), (c, p2)])
        if new:
            continue  # parents first: siblings are worked out once the parents are settled
        for p, cs in kid.items():  # children of one person: siblings (half-siblings when their other parents differ)
            cl = sorted(cs)
            partners = {frozenset(par.get(c, set()) - {p}) for c in cl if len(par.get(c, ())) >= 2}
            for i, c1 in enumerate(cl):
                for c2 in cl[i + 1:]:
                    p1, p2 = par.get(c1, set()), par.get(c2, set())
                    if (len(p1) < 2 or len(p2) < 2) and len(partners) > 1:
                        continue  # this parent has children with more than one partner: which one is theirs isn't known
                    new |= add(c1, c2, "halfsibling" if len(p1) >= 2 and len(p2) >= 2 and p1 != p2 else "sibling", [(p, c1), (p, c2)])
        for a, ss in sib.items():
            for s_ in ss:
                for t in sib.get(s_, ()):
                    new |= add(a, t, "sibling", [(a, s_), (s_, t)])
        if not new:
            break
    kid, par, sib, half, sp = maps()
    for p, cs in kid.items():
        for c in sorted(cs):
            for g in par.get(p, ()):
                add(g, c, "grandparent", [(g, p), (p, c)])
            for u in sib.get(p, set()) | half.get(p, set()):
                add(u, c, "auntuncle", [(c, p), (p, u)])
                for m in sp.get(u, ()):  # an aunt's or uncle's spouse
                    add(m, c, "auntuncle", [(c, p), (p, u), (u, m)])
                for k_ in kid.get(u, ()):
                    add(c, k_, "cousin", [(c, p), (p, u), (u, k_)])
            for s_ in sp.get(p, ()):  # a parent's spouse's child, who isn't that parent's: a step-sibling
                if c in kid.get(s_, set()):
                    continue
                for b in kid.get(s_, ()):
                    if b not in cs:
                        add(c, b, "stepsibling", [(c, p), (p, s_), (s_, b)])
    for a, ss in sp.items():  # in-laws
        for s_ in ss:
            for q in par.get(s_, ()):
                add(q, a, "parentinlaw", [(a, s_), (s_, q)])
            for t in sib.get(s_, set()) | half.get(s_, set()):
                add(a, t, "siblinginlaw", [(a, s_), (s_, t)])
    for a, ss in sib.items():  # a sibling's spouse
        for s_ in ss:
            for m in sp.get(s_, ()):
                add(a, m, "siblinginlaw", [(a, s_), (s_, m)])
    return out


SAME_GEN = ("sibling", "halfsibling", "stepsibling", "spouse", "exspouse", "cousin", "siblinginlaw")


def rel_problems(db, rel=None):
    """Family that can't be right, across everyone: [{"kind", "key", "people", "rels"}], where rels are the
    relations involved [(a, b, base, set by the user?)] (removing one of them fixes it). Kinds:
      loop:     someone is their own ancestor (A is B's parent, and B is A's parent or grandparent …)
      parents:  a child with more than two parents
      twice:    two people set as two kinds of family (both parent and sibling …)
      gen:      a sibling, spouse or cousin who is also an ancestor (a spouse who is also your grandparent …)
    Uses what you set and what Whoto worked out from it."""
    rel = rel if rel is not None else all_relations(db)
    out = []
    up = {}  # child -> its parents and grandparents (who are above it)
    for (a, b, base) in rel:
        if base in ("parent", "grandparent"):
            up.setdefault(b, set()).add(a)
    anc_memo = {}

    def ancestors(x):
        if x not in anc_memo:
            seen, todo = set(), list(up.get(x, ()))
            while todo:
                y = todo.pop()
                if y not in seen:
                    seen.add(y)
                    todo.extend(up.get(y, ()))
            anc_memo[x] = seen
        return anc_memo[x]
    looped = set()
    for x in sorted(up):
        if x in looped or x not in ancestors(x):
            continue
        comp = {x} | {y for y in ancestors(x) if x in ancestors(y)}
        looped |= comp
        rels = sorted((a, b, base, why is None) for (a, b, base), why in rel.items()
                      if base in ("parent", "grandparent") and a in comp and b in comp)
        out.append({"kind": "loop", "key": ("loop", frozenset(comp)), "people": sorted(comp), "rels": rels})
    par = {}
    for (a, b, base) in rel:
        if base == "parent":
            par.setdefault(b, set()).add(a)
    many = {}  # the same parents too many for several children (siblings pass them on): one problem
    for c, ps in sorted(par.items()):
        if len(ps) > 2:
            many.setdefault(frozenset(ps), []).append(c)
    for ps, cs in sorted(many.items(), key=lambda kv: kv[1]):
        rels = sorted((p, c, "parent", rel[(p, c, "parent")] is None) for c in cs for p in ps)
        out.append({"kind": "parents", "key": ("parents", min(cs)), "people": [*cs, *sorted(ps)], "kids": len(cs), "rels": rels})
    pairs = {}
    for (a, b, base), why in rel.items():
        if why is None and base != "relative":
            pairs.setdefault(frozenset((a, b)), []).append((a, b, base, True))
    for k, rs in sorted(pairs.items(), key=lambda kv: sorted(kv[0])):
        bases = {r[2] for r in rs}
        rest = bases - {"spouse", "exspouse"}
        # people do marry a cousin, a step-sibling or a late spouse's sibling: that's two kinds of family, rightly
        if len(bases) > 1 and not (len(rest) == 1 and rest <= {"cousin", "stepsibling", "siblinginlaw"}):
            out.append({"kind": "twice", "key": ("twice", k), "people": sorted(k), "rels": sorted(rs)})
    twice = {p["key"][1] for p in out if p["kind"] == "twice"}
    for (a, b, base), why in sorted(rel.items()):
        if frozenset((a, b)) in twice:
            continue  # already said: set as two kinds of family
        if base in SAME_GEN and why is None and (a in ancestors(b) or b in ancestors(a)):
            older, younger = (a, b) if a in ancestors(b) else (b, a)
            out.append({"kind": "gen", "key": ("gen", frozenset((a, b))), "people": [younger, older],
                        "rels": [(a, b, base, True)]})
    return out


def rel_role(rel, x, y):
    """y's role to x ('parent', 'sibling' …) among these relations, or None (family first)."""
    best = None
    for (a, b, base) in rel:
        if {a, b} == {x, y}:
            r = role_name(base, "same" if base not in REL_GEN else ("up" if a == y else "down"))
            if base in FAMILY_BASES:
                return r
            best = best or r
    return best


def relations_of(rel, pid):
    """[(other, their role to pid, base, a, b, why)]: pid's relations (why: None if set, else what it follows from)."""
    out = []
    for (a, b, base), why in rel.items():
        if pid in (a, b):
            other = b if a == pid else a
            out.append((other, role_name(base, "same" if base not in REL_GEN else ("up" if a == other else "down")), base, a, b, why))
    order = list(ROLES)
    return sorted(out, key=lambda x: (order.index(x[1]), x[5] is not None))
