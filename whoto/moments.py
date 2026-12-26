"""Similar photos, for Clean up: several shots of the same moment. They aren't copies (copies.py): each is a photo of its own, so
Whoto only puts them next to each other, and you choose which ones to keep.

Only photos whose own date says they were taken shortly after each other are compared, by their numbers in look.py: one pass through
the photos in the order they were taken, also in a big library. How close the numbers must be depends on the time in between. Measured on
a library of 75,000 dated photos, by looking for the same details in both pictures: up to 3 seconds apart, most pairs from .90 on
show the same scene; half a minute apart that takes .92 to .94, and two minutes apart .95."""

import datetime

import numpy as np

from .copies import copy_sets
from .kinds import said_kinds
from .look import look_vectors

ALIKE = ((3, .90), (30, .93), (120, .95))  # (seconds in between, how close the numbers must be)
BURST = 3  # a burst: never more seconds than this between two of its photos, and at least BURST_N of them
BURST_N = 3
WHOLE = .90  # and this close to the group as a whole, so that one photo after the other doesn't lead to another scene
LONGEST = 600  # seconds from the first to the last
OPEN = 4  # how many groups before are tried: two cameras, or a look at something else in between


def _seconds(taken):
    try:
        return datetime.datetime.strptime(taken[:19], "%Y-%m-%d %H:%M:%S").timestamp()
    except (TypeError, ValueError):
        return None


def group(times, V):
    """The groups of two or more, as lists of places in times. times: seconds, in order; V: the photos' numbers."""
    out, live = [], []  # live: [places, sum of their numbers]
    for i, t in enumerate(times):
        v, best = V[i].astype(np.float32), None
        live = [g for g in live if t - times[g[0][-1]] <= ALIKE[-1][0] and t - times[g[0][0]] <= LONGEST][-OPEN:]
        for g in live:
            gap = t - times[g[0][-1]]
            near = float(V[g[0][-1]].astype(np.float32) @ v)
            if near >= next(a for s, a in ALIKE if gap <= s) and float(g[1] @ v) / max(float(np.linalg.norm(g[1])), 1e-9) >= WHOLE and (best is None or near > best[0]):
                best = (near, g)
        if best:
            g = best[1]
            g[0].append(i)
            g[1] += v
            live = [x for x in live if x is not g] + [g]  # the one used last is forgotten last
        else:
            live.append([[i], v.copy()])
            out.append(live[-1][0])
    return [g for g in out if len(g) > 1]


def find_moments(db, db_path, kinds=None):
    """Work out the groups and keep them in moments. kinds: as for find_copies. Returns how many."""
    ids, V = look_vectors(db, db_path)
    other = {i for i, k in (kinds or {}).items() if k != "photo"}
    # a date the photo has itself. (Not one where only the month or year is known, or without a time)
    when = {i: _seconds(t) for i, t in db.execute("SELECT p.id, p.taken FROM photos p LEFT JOIN photo_edits e ON e.photo_id=p.id WHERE p.missing_since IS NULL AND p.error IS NULL "
                                                  "AND p.own_date=1 AND p.taken NOT LIKE '%00:00:00' AND IFNULL(e.prec, '')=''")}
    at = sorted((when[i], i, k) for k, i in enumerate(ids.tolist()) if when.get(i) is not None and i not in other)
    groups = group([a[0] for a in at], V[[a[2] for a in at]]) if at else []
    db.execute("DELETE FROM moments")
    db.executemany("INSERT INTO moments(photo_id, grp) SELECT id, ? FROM photos WHERE id=?", [(n, at[k][1]) for n, g in enumerate(groups, 1) for k in g])
    db.commit()
    return len(groups)


def moments(db, copies=None):
    """[{"photos": [rows, in the order they were taken], "seconds": from the first to the last, "burst": is it one?}] of the groups you
    haven't decided about yet, the most photos first. Of photos that are there twice, only the one Whoto would keep counts: the others are
    in copy_sets (copies: what that returned, if you have it)."""
    extra = {r["id"] for _, e in (copy_sets(db) if copies is None else copies) for r, _ in e}
    said = {i for i, k in said_kinds(db).items() if k != "photo"}
    kept = {r[0] for r in db.execute("SELECT photo_id FROM kept_photos")}
    groups = {}
    for r in db.execute("SELECT m.grp, p.id, p.path, p.size, p.width, p.height, p.taken, g.lat, g.place FROM moments m JOIN photos p ON p.id=m.photo_id "
                        "LEFT JOIN photo_gps g ON g.photo_id=p.id WHERE p.missing_since IS NULL ORDER BY p.taken, p.id"):
        if r[1] not in extra and r[1] not in said:
            groups.setdefault(r[0], []).append(dict(zip(("id", "path", "size", "width", "height", "taken", "lat", "place"), tuple(r)[1:]), kept=r[1] in kept))
    out = []
    for l in groups.values():
        if len(l) < 2 or all(r["kept"] for r in l):
            continue
        t = [_seconds(r["taken"]) for r in l]
        if None in t:
            continue  # its date was changed since
        out.append({"photos": l, "seconds": int(t[-1] - t[0]), "burst": len(l) >= BURST_N and all(b - a <= BURST for a, b in zip(t, t[1:]))})
    return sorted(out, key=lambda g: (-len(g["photos"]), g["photos"][0]["id"]))


def keep_photos(db, ids):
    """You chose to keep these. Returns the ones that weren't chosen before, for Undo."""
    new = [i for i in dict.fromkeys(ids) if not db.execute("SELECT 1 FROM kept_photos WHERE photo_id=?", (i,)).fetchone()]
    db.executemany("INSERT OR IGNORE INTO kept_photos(photo_id) SELECT id FROM photos WHERE id=?", [(i,) for i in new])
    return new
