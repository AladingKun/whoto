"""Which groups without a name are strangers, and which may be someone you know: a guess from the photos they are in, not from
the face. It only sorts the Unnamed people page; nothing is hidden or deleted by it.

Three things tell most, and a few days more help:
  - how large the face gets: someone in the background stays small, a friend is close to the camera at least once
  - how crowded their photos are
  - how many people you named are in the same photos
Measured on the author's library (77,000 photos): 699 groups of faces deleted as strangers against 124 named people, each cut
down to what one meeting leaves (the photos of one day, 3 or more). In five parts, each scored with weights from the other four,
a friend scores above a stranger 96% of the time (89% from the first two alone). More was tried and added nothing: sharpness,
place in the picture, how many photos, being the largest face, photos alone."""

import numpy as np

# score = the sum of these; log2, so twice as large (or as many) always counts the same
WEIGHTS = {"size": 1.1, "crowd": -1.5, "named": 2.2, "start": 3.25}
NO_NAMES = {"size": 1.5, "crowd": -0.7, "named": 0.0, "start": 6.67}  # before enough people have a name
ENOUGH_NAMES = 10
DAYS = 0.5              # by hand: seen again on other days (one meeting can't show how much that tells)
STRANGER, KNOWN = -2.0, 1.0  # below: 71% of those strangers, 2% of the friends; above: 73% of the friends, 6% of the strangers
LIKE = 0.45             # a group's mean face this close to a named person's: maybe the same one. (One day of a named person is
#                         this close to their other days more than 95% of the time; so is another named person in 1 case of 5.)
MAIN = 0.12             # a face this large (its side, as a share of the picture's) and the largest one: the photo is of them


def _groups(key):
    """(order, where each group starts, its key), for reduceat."""
    o = np.argsort(key, kind="stable")
    u, first = np.unique(key[o], return_index=True)
    return o, first, u


def judge(db, fd, person, named, days, cache=None):
    """{group: {score, kind ("stranger", "known" or "unsure"), like (a named person it resembles, or None), why}} for every group
    not in `named`. fd: face_data; person: each face's group (-1: none); named: ids of the people with a name; days: {group: on
    how many days}; cache: a dict kept between calls (mean faces of groups that didn't change).
    why: {size, crowd, main, alone: numbers; with: [named people, most often first]; days}."""
    cache = {} if cache is None else cache
    ids, photo = fd["ids"], fd["photo"]
    if cache.get("ids") is not ids:  # the places of the faces: they only change with the faces themselves
        a = dict(db.execute("SELECT id, (x2-x1)*(y2-y1) FROM faces").fetchall())
        gone = np.array([r[0] for r in db.execute("SELECT photo_id FROM removed_faces")], np.int64)  # deleted ones were in the photo too
        phs, inv = np.unique(photo, return_inverse=True)
        n = np.bincount(inv, minlength=len(phs))
        gone = gone[np.isin(gone, phs)]
        n = n + np.bincount(np.searchsorted(phs, gone), minlength=len(phs))
        size = np.sqrt(np.clip([a.get(i, 0) or 0 for i in ids.tolist()], 0, 1))
        big = np.zeros(len(phs))
        np.maximum.at(big, inv, size)
        cache.update(ids=ids, size=size, crowd=n[inv], main=(size >= big[inv]) & (size >= MAIN), means={})
    size, crowd, main = cache["size"], cache["crowd"], cache["main"]
    names = np.array(sorted(named), np.int64)
    is_named = np.isin(person, names)
    m = np.nonzero((person >= 0) & ~is_named)[0]
    if not len(m):
        return {}
    # one row per group and photo (someone can be twice in one: a mirror)
    o = m[np.lexsort((-size[m], photo[m], person[m]))]
    one = np.ones(len(o), bool)
    one[1:] = (person[o[1:]] != person[o[:-1]]) | (photo[o[1:]] != photo[o[:-1]])
    rows = o[one]
    g, p = person[rows], photo[rows]
    ug, first, inv, count = np.unique(g, return_index=True, return_inverse=True, return_counts=True)
    best = np.maximum.reduceat(size[rows], first)
    crowds = np.bincount(inv, crowd[rows]) / count
    mains, alone = np.bincount(inv, main[rows]).astype(int), np.bincount(inv, crowd[rows] == 1).astype(int)
    # the named people in those photos: how often each is with the group
    np_ = np.unique(np.stack([photo[is_named], person[is_named]], 1), axis=0) if is_named.any() else np.zeros((0, 2), np.int64)
    lo, hi = np.searchsorted(np_[:, 0], p), np.searchsorted(np_[:, 0], p, "right")
    n = hi - lo
    at = np.repeat(lo - np.r_[0, np.cumsum(n)[:-1]], n) + np.arange(n.sum())
    pairs, often = np.unique(np.stack([np.repeat(inv, n), np_[at, 1]], 1), axis=0, return_counts=True) if n.sum() else (np.zeros((0, 2), np.int64), np.zeros(0, int))
    company = np.bincount(pairs[:, 0], minlength=len(ug)) if len(pairs) else np.zeros(len(ug), int)
    nd = np.array([days.get(i, 0) for i in ug.tolist()])
    w = WEIGHTS if len(names) >= ENOUGH_NAMES else NO_NAMES
    score = (w["start"] + w["size"] * np.log2(np.clip(best, 0.02, 0.5)) + w["crowd"] * np.log2(np.clip(crowds, 1, 40))
             + w["named"] * np.minimum(np.log2(1 + company), 4) + DAYS * np.minimum(np.log2(np.maximum(nd, 1)), 5))
    like = _like(db, fd["E"], ids, person, ug, names, cache)
    out, with_ = {}, {}
    for (i, who), c in sorted(zip(map(tuple, pairs.tolist()), often.tolist()), key=lambda x: -x[1]):
        with_.setdefault(i, []).append(who)
    for i, pid in enumerate(ug.tolist()):
        s = float(score[i])
        out[pid] = {"score": s, "like": like.get(pid), "kind": "known" if pid in like or s > KNOWN else "stranger" if s < STRANGER else "unsure",
                    "why": {"size": float(best[i]), "crowd": float(crowds[i]), "main": int(mains[i]), "alone": int(alone[i]),
                            "with": with_.get(i, []), "days": int(nd[i])}}
    return out


def _like(db, E, ids, person, groups, names, cache):
    """{group: the named person it resembles most, if close enough}. Not one you already said it isn't."""
    if not len(names):
        return {}
    o, first, u = _groups(person)
    last = np.r_[first[1:], len(o)]
    means, want = cache["means"], set(groups.tolist()) | set(names.tolist())
    for a, b, pid in zip(first.tolist(), last.tolist(), u.tolist()):
        if pid not in want:
            continue
        ix = o[a:b]
        key = (b - a, int(ids[ix].sum()))  # the same faces as last time: the same mean
        if means.get(pid, (None,))[0] != key:
            v = np.asarray(E[ix], np.float32).mean(0)
            means[pid] = (key, v / max(float(np.linalg.norm(v)), 1e-9))
    names = [n for n in names.tolist() if n in means]
    gs = [g for g in groups.tolist() if g in means]
    if not names or not gs:
        return {}
    S = np.stack([means[g][1] for g in gs]) @ np.stack([means[n][1] for n in names]).T
    no = {tuple(r) for r in db.execute("SELECT a, b FROM not_same")}
    out = {}
    for i, j in zip(*np.nonzero(S >= LIKE)):
        g, n = gs[i], names[j]
        if (min(g, n), max(g, n)) not in no and S[i, j] > out.get(g, (0, -1))[1]:
            out[g] = (n, float(S[i, j]))
    return {g: n for g, (n, _) in out.items()}
