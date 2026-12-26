"""How good a photo is compared with others of the same moment (moments.py): how sharp it and its faces are, and its light. For
Clean up: which one Whoto would keep, and which ones are much blurrier than the rest.

Those numbers only mean something next to those of a photo that shows the same: a foggy landscape has few sharp edges, however good it
is. For photos without a similar one, softness() looks at how wide the edges are instead, and only says "possibly blurry" when even the
sharpest ones are. Nothing is chosen for the user."""

import math
from concurrent.futures import ThreadPoolExecutor

import cv2
import numpy as np

from .images import load_for_scan_fast

FINE, ROUGH = 1200, 400  # the sizes a photo is looked at in: FINE for which one is sharpest, ROUGH for what's much blurrier
# much blurrier than the sharpest one: less than BLUR_FACE of its sharpness in the faces and less than BLUR_BOTH in the whole picture, or, without
# faces, less than BLUR_WHOLE. In 350 bursts of a real library that's 2 to 3% of the photos. When one of a burst was blurred on purpose, as if it
# was out of focus by a 400th of the picture, 92% were found, and with a movement over 1% of the picture 57%
BLUR_FACE, BLUR_WHOLE, BLUR_BOTH = .45, .5, .85
CLEAR = 1.15  # how much sharper than every other one, to say so
SURE = .04  # how much better the best one must be, to recommend it
WEIGHTS = {"sharp": 30, "face": 25, "light": 15, "pixels": 10, "place": 1}  # without faces, the others share theirs. place: only between equals


def _edges(g, even):
    """How sharp the sharpest quarter of a grey picture is. (The rest may be out of focus on purpose.)
    even: measured against its contrast, so that a darker shot of the same thing isn't called less sharp."""
    L = cv2.Laplacian(cv2.GaussianBlur(g, (3, 3), 0), cv2.CV_32F)
    v = sorted(float(x.var()) for row in np.array_split(L, 8) for x in np.array_split(row, 8, 1))
    return float(np.mean(v[-16:])) / (_contrast(g) if even else 1)


def _contrast(g):
    return max(float(g.var()), 25.0) / 1000


def _face_edges(g, faces, least, side, even):
    """How sharp the faces are, on average: those that are big enough, and not much smaller than the biggest (people in the back)."""
    h, w = g.shape
    b = [(max(int(x1 * w), 0), max(int(y1 * h), 0), int(x2 * w), int(y2 * h)) for x1, y1, x2, y2 in faces]
    b = [x for x in b if min(x[2] - x[0], x[3] - x[1]) >= least]
    most = max((x[2] - x[0] for x in b), default=0)
    v = [cv2.resize(g[y1:y2, x1:x2], (side, side), interpolation=cv2.INTER_AREA) for x1, y1, x2, y2 in b if x2 - x1 >= most / 2 and g[y1:y2, x1:x2].size]
    return float(np.mean([float(cv2.Laplacian(c, cv2.CV_32F).var()) / (_contrast(c) if even else 1) for c in v])) if v else None


def _light(g):
    """1: well lit, down to 0: nearly all of it black or white."""
    dark, white, mean = float((g <= 8).mean()), float((g >= 250).mean()), float(g.mean())
    return max(0.0, 1 - 1.5 * max(dark - .1, 0) - 2 * max(white - .05, 0) - max(60 - mean, 0) / 60 - max(mean - 200, 0) / 55)


def measure(img, faces=()):
    """(sharpness, of the faces or None, the same two at size ROUGH, light) of a picture (BGR). faces: boxes as parts of its width and height."""
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)

    def at(side):
        k = side / max(g.shape)  # always the same size, so that a small copy doesn't look sharper than a big photo
        return g if k == 1 else cv2.resize(g, (max(8, round(g.shape[1] * k)), max(8, round(g.shape[0] * k))), interpolation=cv2.INTER_AREA if k < 1 else cv2.INTER_LINEAR)
    fine, rough = at(FINE), at(ROUGH)
    return _edges(fine, False), _face_edges(fine, faces, 40, 112, False), _edges(rough, True), _face_edges(rough, faces, 24, 64, True), _light(rough)


TODO = ("SELECT p.id, p.path, p.size, p.mtime FROM moments m JOIN photos p ON p.id=m.photo_id LEFT JOIN photo_quality q ON q.photo_id=p.id AND q.size=p.size AND q.mtime=p.mtime "
        "WHERE p.missing_since IS NULL AND q.photo_id IS NULL ORDER BY m.grp DESC, p.id")


def measure_moments(db, progress=None, stop=None, workers=6):
    """Measure the photos that are in a group of similar ones and weren't measured yet, or changed. Can be stopped and carried on.
    Returns False when it was stopped."""
    tell, stop = progress or (lambda *a: None), stop or (lambda: False)
    todo = db.execute(TODO).fetchall()

    def one(job):
        (i, path, size, mtime), faces = job
        img = load_for_scan_fast(path)[0]
        return (i, size, mtime, *(measure(img, faces) if img is not None else (None,) * 5))
    with ThreadPoolExecutor(workers) as pool:
        for s in range(0, len(todo), 48):
            if stop():
                return False
            tell("Comparing similar photos: {:,} of {:,}".format(s, len(todo)), s, len(todo))
            part, faces = [tuple(r) for r in todo[s:s + 48]], {}
            for f in db.execute(f"SELECT photo_id, x1, y1, x2, y2 FROM faces WHERE photo_id IN ({','.join('?' * len(part))})", [r[0] for r in part]):
                faces.setdefault(f[0], []).append(tuple(f)[1:])
            got = list(pool.map(one, [(r, faces.get(r[0], ())) for r in part]))
            db.executemany("INSERT OR REPLACE INTO photo_quality(photo_id, size, mtime, sharp, face, rough, rough_face, light) SELECT id, ?, ?, ?, ?, ?, ?, ? FROM photos WHERE id=?",
                           [(*r[1:], r[0]) for r in got if r[3] is not None])
            db.commit()
    return True


def _part(x, most):
    """1 for the sharpest one, 0 for an eighth of its sharpness."""
    return max(0.0, 1 + math.log2(max(x, 1e-6) / max(most, 1e-6)) / 3)


def compare(photos, q, faces, names=None):
    """Photos of one moment next to each other. photos: rows of moments(); q: {id: (sharp, face, rough, rough_face, light)};
    faces: {id: [(person or None, turn)]} as far as they're big enough to count; names: {person: name} of those with a name.
    Returns {"best": id or None, "why": [...], "blurry": {ids}, "also": {id: person}}: also are people who aren't in the best one.
    None when not all of them were measured."""
    if any(p["id"] not in q for p in photos):
        return None
    ids = [p["id"] for p in photos]
    top = lambda n: max((q[i][n] for i in ids if q[i][n] is not None), default=None)
    m_sharp, m_face, m_rough, m_rough_face = (top(n) for n in range(4))
    blurry = set()
    for i in ids:
        _, _, rough, face, _ = q[i]
        if face is not None and m_rough_face:
            if face < BLUR_FACE * m_rough_face and rough < BLUR_BOTH * m_rough:
                blurry.add(i)
        elif rough < BLUR_WHOLE * m_rough:
            blurry.add(i)
    all_faces = all(q[i][1] is not None for i in ids)
    crowd = max(len(faces.get(i, ())) for i in ids)
    most_px = max((p["width"] or 0) * (p["height"] or 0) for p in photos) or 1
    score = {}
    for p in photos:
        i, fs = p["id"], faces.get(p["id"], ())
        # the subject: the faces, where there are some in every photo. The background may be out of focus on purpose
        have = {"sharp": _part(q[i][1], m_face) if all_faces else _part(q[i][0], m_sharp), "light": q[i][4], "pixels": (p["width"] or 0) * (p["height"] or 0) / most_px, "place": float(p["lat"] is not None)}
        if crowd:  # everyone there, looking at the camera, and sharp
            front = sum(min(max(t if t is not None else .5, 0), .6) / .6 for _, t in fs) / crowd
            have["face"] = .5 * front + .5 * (_part(q[i][1], m_face) if q[i][1] is not None and m_face else 0)
        score[i] = sum(WEIGHTS[k] * v for k, v in have.items()) / sum(WEIGHTS[k] for k in have) - (.3 if i in blurry else 0)
    order = sorted(ids, key=lambda i: (-score[i], i))
    out = {"best": None, "why": [], "blurry": blurry, "also": {}}
    if score[order[0]] - score[order[1]] < SURE:
        return out  # one is as good as the other
    best, rest = order[0], [i for i in ids if i != order[0]]
    why, px = [], {p["id"]: (p["width"] or 0) * (p["height"] or 0) for p in photos}
    # sharper, and not only because the others are darker
    clear = lambda n: all(q[i][n] is None or (q[best][n] >= CLEAR * q[i][n] and q[best][n + 2] >= 1.03 * (q[i][n + 2] or 0)) for i in rest)
    if q[best][1] is not None and q[best][3] is not None and clear(1):
        why.append("Sharpest faces")
    elif clear(0):
        why.append("Sharpest")
    if len(faces.get(best, ())) > max(len(faces.get(i, ())) for i in rest):
        why.append("Most faces")
    if q[best][4] >= max(q[i][4] for i in rest) + .1:
        why.append("Best light")
    if px[best] > 1.05 * max(px[i] for i in rest):
        why.append("Most pixels")
    if not why:
        return out  # better in many small ways: nothing that could be said, so nothing is claimed
    out.update(best=best, why=why)
    seen = {w for w, _ in faces.get(best, ())}
    for i in order[1:]:  # someone who'd be lost with the others: the best photo of them
        for w, _ in faces.get(i, ()):
            if w in (names or {}) and w not in seen:
                seen |= {x for x, _ in faces[i]}
                out["also"][i] = w
                break
    return out


def judge_moments(db, groups):
    """compare() for each of the groups of moments()."""
    ids = [p["id"] for g in groups for p in g["photos"]]
    q, faces = {}, {}
    for s in range(0, len(ids), 400):
        ch = ids[s:s + 400]
        at = f"IN ({','.join('?' * len(ch))})"
        for r in db.execute(f"SELECT q.photo_id, q.sharp, q.face, q.rough, q.rough_face, q.light FROM photo_quality q JOIN photos p ON p.id=q.photo_id AND p.size=q.size AND p.mtime=q.mtime WHERE p.id {at}", ch):
            q[r[0]] = tuple(r)[1:]
        for r in db.execute(f"SELECT photo_id, person_id, turn FROM faces WHERE px>=40 AND photo_id {at}", ch):
            faces.setdefault(r[0], []).append((r[1], None if r[2] is None or r[2] > 1 else r[2]))
    names = dict(db.execute("SELECT id, name FROM persons WHERE name IS NOT NULL").fetchall())
    return [compare(g["photos"], q, faces, names) for g in groups], names


# ---- blurry by itself: photos without a sharper one next to them. Edges say how wide they are: blur a picture a little more, and a
# sharp edge loses much of its slope, while one that was soft already hardly changes (Zhuo and Sim 2011)
# possibly blurry: even the sharpest edges are this wide (in pixels, at size FINE). Of 35 sharp landscapes and close-ups the most was 1.4. The
# same ones blurred by a 300th of the picture: 29 were over it, and the other 6 have too few edges to say. A movement in one direction leaves the edges along it sharp, so it's found less often
SOFT = 2.0
LEAST_SIDE, LEAST_LIGHT, LEAST_YEAR = 1000, .45, "2000"  # smaller, darker and older ones (scans) aren't judged


def softness(img):
    """How wide the sharpest edges of a picture (BGR) are, or None when it has too few to say: fog, sky, a wall. Only the sharpest
    parts count, so a background that's blurred on purpose doesn't matter."""
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    k = FINE / max(g.shape)
    g = cv2.GaussianBlur(cv2.resize(g, None, fx=k, fy=k, interpolation=cv2.INTER_AREA if k < 1 else cv2.INTER_LINEAR).astype(np.float32), (0, 0), .8)  # (against noise)
    more = cv2.GaussianBlur(g, (0, 0), 1.5)
    dx, dy = cv2.Sobel(g, cv2.CV_32F, 1, 0, scale=.125), cv2.Sobel(g, cv2.CV_32F, 0, 1, scale=.125)
    was, now = cv2.magnitude(dx, dy), cv2.magnitude(cv2.Sobel(more, cv2.CV_32F, 1, 0, scale=.125), cv2.Sobel(more, cv2.CV_32F, 0, 1, scale=.125))
    top = cv2.dilate(was, np.ones((3, 3), np.uint8))
    edge = (was >= top) & (was > max(1.5, 2 * float(np.median(was))))  # the ridge of each edge, well above noise
    ratio = np.where(edge, was / np.maximum(now, 1e-3), 0)
    width = np.where(ratio > 1.001, 1.5 / np.sqrt(np.maximum(ratio * ratio - 1, 1e-4)), 30)
    way = np.round(np.degrees(np.arctan2(dy, dx)) % 180 / 45).astype(np.int8) % 4
    out = []
    for w in range(4):
        parts = []
        for r in range(8):
            for c in range(8):
                y, x = slice(r * g.shape[0] // 8, (r + 1) * g.shape[0] // 8), slice(c * g.shape[1] // 8, (c + 1) * g.shape[1] // 8)
                v = width[y, x][edge[y, x] & (way[y, x] == w)]
                if len(v) >= 12:
                    parts.append(float(np.percentile(v, 25)))
        if len(parts) >= 4:
            out.append(float(np.percentile(parts, 15)))
    return min(out) if len(out) >= 2 else None


BLUR_TODO = ("SELECT p.id, p.path, p.size, p.mtime FROM photos p LEFT JOIN photo_blur b ON b.photo_id=p.id AND b.size=p.size AND b.mtime=p.mtime "
             f"WHERE p.missing_since IS NULL AND p.error IS NULL AND max(p.width, p.height)>={LEAST_SIDE} AND b.photo_id IS NULL ORDER BY p.id DESC")


def measure_blur(db, progress=None, stop=None, workers=6):
    """softness() of every photo that wasn't measured yet, or changed. Can be stopped and carried on. Returns False when it was stopped."""
    tell, stop = progress or (lambda *a: None), stop or (lambda: False)
    todo = [tuple(r) for r in db.execute(BLUR_TODO).fetchall()]

    def one(job):
        i, path, size, mtime = job
        img = load_for_scan_fast(path)[0]
        return None if img is None else (size, mtime, softness(img), _light(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)), i)
    with ThreadPoolExecutor(workers) as pool:
        for s in range(0, len(todo), 48):
            if stop():
                return False
            tell("Looking for blurry photos: {:,} of {:,}".format(s, len(todo)), s, len(todo))
            db.executemany("INSERT OR REPLACE INTO photo_blur(photo_id, size, mtime, soft, light) SELECT id, ?, ?, ?, ? FROM photos WHERE id=?",
                           [r for r in pool.map(one, todo[s:s + 48]) if r])  # (a file that can't be read now is tried again next time)
            db.commit()
    return True


def possibly_blurry(db):
    """The photos where even the sharpest edges are soft, without the ones you said are fine (kept_photos)."""
    return {r[0] for r in db.execute("SELECT p.id FROM photo_blur b JOIN photos p ON p.id=b.photo_id AND p.size=b.size AND p.mtime=b.mtime WHERE b.soft>=? AND b.light>=? "
                                     "AND p.taken>=? AND p.missing_since IS NULL AND p.id NOT IN (SELECT photo_id FROM kept_photos)", (SOFT, LEAST_LIGHT, LEAST_YEAR))}
