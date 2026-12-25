"""Finding copies of the same photo (copied to another folder, or saved smaller). No page uses this now: it's kept for one that helps
to clean up (copies, blurry photos, smaller versions). Copies that were hidden in an older version (left_out) stay hidden."""

from concurrent.futures import ThreadPoolExecutor

import numpy as np
from PIL import Image, ImageOps

from .db import face_data
from .grouping import knn


COPY_SAME = 0.015  # fingerprints this close: the same photo (maybe resized or saved again)
COPY_NEAR = 0.035  # this close: nearly the same shot (taken a second apart on a tripod): maybe another shot


def photo_fingerprint(path):
    """The whole photo, tiny and grey (32x32): copies match closely even when resized or saved again,
    while shots taken a second apart differ where people moved."""
    im = Image.open(path)
    im.draft("L", (128, 128))
    im = ImageOps.exif_transpose(im).convert("L").resize((32, 32), Image.BILINEAR)
    return np.asarray(im, np.uint8).tobytes()


def _fp_dist(a, b):
    a = np.frombuffer(a, np.uint8).astype(np.float32)
    b = np.frombuffer(b, np.uint8).astype(np.float32)
    a = (a - a.mean()) / (a.std() + 1e-6)
    b = (b - b.mean()) / (b.std() + 1e-6)
    return float(np.abs(a - b).mean())


def find_copies(db, progress=None, stop=None):
    """Pairs of photos that are copies of each other: [(a, b, distance)], distance <= COPY_NEAR.
    Only photos with faces matter here (they're the ones counted twice). Photos are candidates when
    every face in one matches a face in the other at the same spot; then their fingerprints decide.
    Fingerprints are kept in the library, so only new candidates are read from disk."""
    progress = progress or (lambda *a: None)
    stop = stop or (lambda: False)
    progress("Comparing faces …", 0, 0)
    fd = face_data(db)
    E, ph = fd["E"], fd["photo"]
    if len(E) < 2:
        return []
    idx, sim = knn(E, 4, min_sim=0.9)
    cur = db.cursor()
    cur.row_factory = None
    rows = cur.execute("SELECT id, x1, y1, x2, y2 FROM faces ORDER BY id").fetchall()
    rid = np.array([r[0] for r in rows], np.int64)
    rb = np.array([r[1:] for r in rows], np.float32).reshape(-1, 4)
    B = rb[np.clip(np.searchsorted(rid, fd["ids"]), 0, max(len(rid) - 1, 0))]
    nf = {}
    for p in ph.tolist():
        nf[p] = nf.get(p, 0) + 1
    cand = {}
    for k in range(idx.shape[1]):
        j = idx[:, k]
        m = (sim[:, k] >= 0.9) & (ph[j] != ph)
        i, j = np.nonzero(m)[0], j[m]
        close = np.abs(B[i] - B[j]).max(1) < 0.03
        for x, y in zip(i[close].tolist(), j[close].tolist()):
            a, b = int(ph[x]), int(ph[y])
            cand.setdefault((a, b) if a < b else (b, a), set()).update((x, y))
    pairs = [k for k, v in cand.items() if nf[k[0]] == nf[k[1]] and len(v) == nf[k[0]] * 2]
    gone = {r[0] for r in db.execute("SELECT id FROM photos WHERE missing_since IS NOT NULL")}  # never "keep" a missing one
    pairs = [k for k in pairs if not gone.intersection(k)]
    need = sorted({p for k in pairs for p in k})
    have = {}
    for s in range(0, len(need), 500):
        ch = need[s:s + 500]
        have.update(cur.execute(f"SELECT photo_id, sig FROM photo_sig WHERE photo_id IN ({','.join('?' * len(ch))})", ch).fetchall())
    todo = [p for p in need if p not in have]
    if todo:
        tset = set(todo)
        paths = {r[0]: r[1] for r in cur.execute("SELECT id, path FROM photos") if r[0] in tset}

        def one(p):
            try:
                return p, photo_fingerprint(paths[p])
            except Exception:
                return p, b""  # can't be read: never called a copy
        done = 0
        with ThreadPoolExecutor(16) as pool:
            for s in range(0, len(todo), 400):
                if stop():
                    break
                got = list(pool.map(one, todo[s:s + 400]))
                db.executemany("INSERT OR REPLACE INTO photo_sig(photo_id, sig) VALUES(?,?)", got)
                db.commit()
                have.update(got)
                done += len(got)
                progress(f"Comparing photos: {done:,} of {len(todo):,}", done, len(todo))
    out = []
    for a, b in pairs:
        sa, sb = have.get(a), have.get(b)
        if sa and sb:
            dd = _fp_dist(sa, sb)
            if dd <= COPY_NEAR:
                out.append((a, b, round(dd, 4)))
    return out


def copy_sets(pairs, skip=()):
    """Group pairs into sets of copies: [(kind, [photo ids])], kind 'same' (copies) or 'near'
    (nearly the same shot). skip: pairs the user said aren't copies."""
    skip = set(skip)
    pairs = [(a, b, x) for a, b, x in pairs if (a, b) not in skip]

    def finder():
        par = {}

        def find(x):
            while par.setdefault(x, x) != x:
                par[x] = par[par[x]]
                x = par[x]
            return x
        return par, find
    par, find = finder()
    same, find2 = finder()
    for a, b, x in pairs:
        par[find(a)] = find(b)
        if x <= COPY_SAME:
            same[find2(a)] = find2(b)
    sets = {}
    for x in list(par):
        sets.setdefault(find(x), []).append(x)
    return [("same" if len({find2(m) for m in ms}) == 1 else "near", sorted(ms)) for ms in sets.values()]


def best_copy(rows):
    """Which copy to keep: not one in a folder of thumbnails, the biggest, then the larger file."""
    def rank(r):
        low = r["path"].lower()
        junk = any(s in low for s in (".files/", "/thumb", "_thumb", "/.", "@eadir", "/cache/"))
        return (not junk, (r["width"] or 0) * (r["height"] or 0), r["size"] or 0, -len(r["path"]), -r["id"])
    return max(rows, key=rank)["id"]


def skip_left_out(db, files):
    """Scans skip copies that were hidden in an older version."""
    left = {r[0] for r in db.execute("SELECT path FROM left_out")}
    return [f for f in files if f[0] not in left] if left else files
