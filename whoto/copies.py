"""Finding the same photo twice, for Clean up: the same file in two folders, or saved again (usually smaller).

Three steps, each on what the one before left: files of the same size are compared, all of their contents (identical?); photos whose numbers in look.py are
nearly the same become candidates, unless their own dates say they're two shots; and the candidates are read and compared bit by bit
of the picture. Papers and screenshots only count when the files are identical: two pages of a letter look too much alike."""

import datetime
import hashlib
import os
from concurrent.futures import ThreadPoolExecutor

import numpy as np
from PIL import Image, ImageOps

from .kinds import said_kinds
from .look import look_vectors
from .paths import same_file

NEAR = .97  # how close two photos' numbers must be to be worth a look
SIDE, PARTS = 64, 16  # the picture's size for the comparison, and into how many parts per side
MEAN, WORST = .03, .08  # the same picture: how much it may differ on average, and in the part that differs most (closed eyes …)
CHUNK = 1 << 16


def _file_mark(path, size):
    """Tells most files of the same size apart quickly, by their beginning, middle and end. The same mark doesn't make them
    identical: _file_sum says that."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        if os.fstat(f.fileno()).st_size != size:
            return None  # changed since the scan
        for at in sorted({0, max(0, size // 2 - CHUNK // 2), max(0, size - CHUNK)}):
            f.seek(at)
            h.update(f.read(CHUNK))
    return h.digest()


def _file_sum(path, size, mtime):
    """The SHA-256 of the whole file, or None when it isn't the file that was scanned (or changed while it was read)."""
    h, n = hashlib.sha256(), 0
    with open(path, "rb") as f:
        while b := f.read(1 << 20):
            h.update(b)
            n += len(b)
        return h.digest() if n == size and unchanged(os.fstat(f.fileno()), size, mtime) else None


def unchanged(st, size, mtime):
    """Is this (from os.stat) still the file the library knows?"""
    return st.st_size == size and abs(st.st_mtime - (mtime or 0)) <= 2


# identical files: only pairs whose whole contents were compared, and that didn't change since
SAME = ("SELECT c.a, c.b FROM copy_pairs c JOIN photos p ON p.id=c.a JOIN photos q ON q.id=c.b JOIN file_sums s ON s.photo_id=c.a JOIN file_sums t ON t.photo_id=c.b "
        "WHERE c.same=1 AND s.sum=t.sum AND s.size=p.size AND s.mtime=p.mtime AND t.size=q.size AND t.mtime=q.mtime")


def small_picture(path):
    """The whole photo, small and grey, with its brightness and contrast evened out."""
    with Image.open(path) as im:
        im.draft("L", (SIDE * 4, SIDE * 4))
        a = np.asarray(ImageOps.exif_transpose(im).convert("L").resize((SIDE, SIDE), Image.BOX), np.float32)
    return ((a - a.mean()) / (a.std() + 4)).astype(np.float16)


def how_far(a, b):
    """(difference on average, in the part that differs most) of two small pictures."""
    d = a.astype(np.float32) - b.astype(np.float32)
    k = SIDE // PARTS
    return float(np.abs(d).mean()), float(np.abs(d.reshape(PARTS, k, PARTS, k).mean((1, 3))).max())


def _seconds(taken):
    try:
        return datetime.datetime.strptime(taken[:19], "%Y-%m-%d %H:%M:%S").timestamp()
    except (TypeError, ValueError):
        return None


def may_be_same(p, q):
    """p, q: (width, height, seconds or None). The same shape, and not taken at two different times. (Whole and half hours apart
    may be a time zone.)"""
    if not (p[0] and p[1] and q[0] and q[1]):
        return False
    if min(abs(p[0] * q[1] / (p[1] * q[0]) - 1), abs(p[0] * q[0] / (p[1] * q[1]) - 1)) > .02:
        return False
    if p[2] is None or q[2] is None:
        return True
    d = abs(p[2] - q[2])
    return d <= 2 or (d <= 14 * 3600 + 2 and min(d % 1800, 1800 - d % 1800) <= 2)


def _alike(ids, V, tell, stop):
    """Pairs of photos whose numbers are nearly the same."""
    V, out, step = V.astype(np.float32), [], 1024
    for s in range(0, len(V), step):
        if stop():
            break
        i, j = np.nonzero(V[s:s + step] @ V[s:].T >= NEAR)
        m = j > i
        out.append(np.stack([ids[s + i[m]], ids[s + j[m]]], 1))
        tell("Looking for photos that look the same …", s, len(V))
    return np.concatenate(out).tolist() if out else []


def _in_threads(f, todo, tell, text, stop, workers=8, step=200, each=None):
    """each: gets the results of every step, to keep them."""
    out = {}
    with ThreadPoolExecutor(workers) as pool:
        for s in range(0, len(todo), step):
            if stop():
                break
            got = dict(zip(todo[s:s + step], pool.map(f, todo[s:s + step])))
            out.update(got)
            if each:
                each(got)
            tell(text.format(min(s + step, len(todo)), len(todo)), min(s + step, len(todo)), len(todo))
    return out


def find_copies(db, db_path, kinds=None, progress=None, stop=None):
    """Compare the photos and keep the pairs in copy_pairs. kinds: {photo id: kind} of the photos that aren't ordinary ones.
    Pairs compared before aren't read again. Returns False when it was stopped (what was found so far is kept)."""
    tell, stop = progress or (lambda *a: None), stop or (lambda: False)
    ph = {r[0]: tuple(r)[1:] for r in db.execute("SELECT id, path, size, width, height, taken, own_date, mtime FROM photos WHERE missing_since IS NULL AND error IS NULL")}
    # 1. identical files
    groups = {}
    for i, (_, size, w, h, *_) in ph.items():
        if size:
            groups.setdefault((size, w, h), []).append(i)
    todo = [i for g in groups.values() if len(g) > 1 for i in g]

    def mark(i):
        try:
            return _file_mark(ph[i][0], ph[i][1])
        except OSError:
            return None
    marks, alike = _in_threads(mark, todo, tell, "Comparing files: {:,} of {:,}", stop), {}
    for i, m in marks.items():
        if m:
            alike.setdefault((ph[i][1], m), []).append(i)
    # the beginning, middle and end are the same: now all of it. Files read before aren't read again until they change
    alike = {i for g in alike.values() if len(g) > 1 for i in g}
    sums = {i: s for i, size, mtime, s in db.execute("SELECT photo_id, size, mtime, sum FROM file_sums") if i in alike and (size, mtime) == (ph[i][1], ph[i][6])}

    def whole(i):
        try:
            return _file_sum(ph[i][0], ph[i][1], ph[i][6])
        except OSError:
            return None

    def keep(got):
        db.executemany("INSERT OR REPLACE INTO file_sums(photo_id, size, mtime, sum) SELECT id, ?, ?, ? FROM photos WHERE id=?",
                       [(ph[i][1], ph[i][6], s, i) for i, s in got.items() if s])
        db.commit()
    # few at a time: these are whole photos, and many at once are slow on a hard disk
    sums.update(_in_threads(whole, sorted(alike - set(sums)), tell, "Checking whole files: {:,} of {:,}", stop, workers=3, step=24, each=keep))
    first, pairs = {}, []
    for i in sorted(sums):
        if sums[i]:
            k = first.setdefault((ph[i][1], sums[i]), i)
            if k != i and not same_file(ph[k][0], ph[i][0]):  # one file that's in the library twice is no copy
                pairs.append((k, i))
    same = {b: a for a, b in pairs}  # each to the first of its files
    if not stop():
        db.execute("DELETE FROM copy_pairs WHERE same=1")
    db.executemany("INSERT OR REPLACE INTO copy_pairs(a, b, same, mean, worst) VALUES(?,?,1,0,0)", pairs)
    db.commit()
    # 2. those that look the same
    ids, V = look_vectors(db, db_path)
    paper = {i for i, k in {**(kinds or {}), **said_kinds(db)}.items() if k not in ("photo", "meme")}
    info = {i: (r[2], r[3], _seconds(r[4]) if r[5] else None) for i, r in ph.items()}
    known = {tuple(r) for r in db.execute("SELECT a, b FROM copy_pairs WHERE same=0")}
    cand = [(a, b) for a, b in (_alike(ids, V, tell, stop) if len(ids) else [])
            if a in ph and b in ph and a not in same and b not in same and (a, b) not in known and not paper & {a, b} and may_be_same(info[a], info[b])]

    # 3. compare the pictures
    def small(i):
        try:
            return small_picture(ph[i][0])
        except Exception:
            return None  # can't be read: never called a copy
    for s in range(0, len(cand), 4000):  # not all pictures in memory at once
        part = cand[s:s + 4000]
        got = _in_threads(small, sorted({i for c in part for i in c}), lambda t, n, m: tell(f"Comparing photos: {min(s + int(4000 * n / m), len(cand)):,} of {len(cand):,}", s + 4000 * n / m, len(cand)), "", stop)
        rows = [(a, b, *how_far(got[a], got[b])) for a, b in part if got.get(a) is not None and got.get(b) is not None
                and not (ph[a][1] == ph[b][1] and same_file(ph[a][0], ph[b][0]))]
        db.executemany("INSERT OR REPLACE INTO copy_pairs(a, b, same, mean, worst) SELECT p.id, q.id, 0, ?, ? FROM photos p, photos q WHERE p.id=? AND q.id=?",
                       [(mean, worst, a, b) for a, b, mean, worst in rows])
        db.commit()
        if stop():
            return False
    return not stop()


def _rank(r):
    """The better copy first: not in a folder of thumbnails, the biggest, with a date and place of its own, then the larger file."""
    low = r["path"].lower().replace("\\", "/")
    junk = any(s in low for s in (".files/", "/thumb", "_thumb", "/.", "@eadir", "/cache/"))
    return (not junk, (r["width"] or 0) * (r["height"] or 0), r["own_date"] == 1, r["lat"] is not None, r["size"] or 0, -len(r["path"]), -r["id"])


def why_kept(keep, others):
    """Why this copy was chosen: what decided it against each of the others (as _rank has them), or [] if they're as good as each other."""
    WHY = ("not in a thumbnail folder", "most pixels", "has its own date", "has its place", "largest file")
    k, out = _rank(keep), set()
    for o in others:
        n = next((i for i, (a, b) in enumerate(zip(k, _rank(o))) if a != b), 9)
        if n >= len(WHY):
            return []  # one is just as good: nothing here is true of all of them
        out.add(n)
    return [WHY[n] for n in sorted(out)] if len(out) == 1 else []


def copy_sets(db, protected=()):
    """[(the photo to keep, [(a copy of it, "same" | "small" | "again")])] of the photos that can be seen, most space first. Each copy
    was compared with the one that's kept, not only with another copy. protected: of identical files, one of these is kept (your favourites)."""
    no = {tuple(r) for r in db.execute("SELECT a, b FROM not_copies")}
    pairs = [tuple(r) for r in db.execute("SELECT c.a, c.b FROM copy_pairs c JOIN photos p ON p.id=c.a AND p.missing_since IS NULL "
                                          "JOIN photos q ON q.id=c.b AND q.missing_since IS NULL WHERE c.same=0 AND c.mean<=? AND c.worst<=?", (MEAN, WORST))]
    said = {i for i, k in said_kinds(db).items() if k not in ("photo", "meme")}  # you said it's a paper after it was compared
    pairs = [p for p in pairs if not said & {p[0], p[1]}]
    # identical files count as one here. (Through pairs with photos in Trash too: a and b are both the same as c)
    top = {b: a for a, b in db.execute(SAME)}
    ids = sorted({i for p in pairs for i in p[:2]} | set(top) | set(top.values()))
    rows = {}
    for s in range(0, len(ids), 400):
        ch = ids[s:s + 400]
        for r in db.execute("SELECT p.id, p.path, p.size, p.width, p.height, p.own_date, p.taken, g.lat, g.place FROM photos p LEFT JOIN photo_gps g ON g.photo_id=p.id "
                            f"WHERE p.missing_since IS NULL AND p.id IN ({','.join('?' * len(ch))})", ch):
            rows[r[0]] = dict(zip(("id", "path", "size", "width", "height", "own_date", "taken", "lat", "place"), r))
    team = {}
    for i in rows:
        team.setdefault(top.get(i, i), []).append(i)
    near = {}
    for a, b in pairs:
        x, y = top.get(a, a), top.get(b, b)
        if x != y:
            near.setdefault(x, set()).add(y)
            near.setdefault(y, set()).add(x)
    out, used = [], set()
    apart = lambda a, b: (min(a, b), max(a, b)) in no
    for i in sorted((i for i in rows if len(team[top.get(i, i)]) > 1 or top.get(i, i) in near), key=lambda i: _rank(rows[i]), reverse=True):
        if i in used:
            continue
        t = top.get(i, i)
        extra = [(j, "same") for j in team[t] if j != i and j not in used and not apart(i, j)]
        for x in near.get(t, ()):
            for j in team.get(x, ()):
                if j not in used and not apart(i, j):
                    small = (rows[j]["width"] or 0) * (rows[j]["height"] or 0) < .95 * (rows[i]["width"] or 0) * (rows[i]["height"] or 0)
                    extra.append((j, "small" if small else "again"))
        if extra:
            used.update([i, *(j for j, _ in extra)])
            star = next((j for j, how in extra if how == "same" and j in protected), None) if i not in protected else None
            if star:  # the same file, so nothing is lost
                extra = [(j, how) for j, how in extra if j != star] + [(i, "same")]
                i = star
            out.append((rows[i], [(rows[j], how) for j, how in sorted(extra, key=lambda x: (("same", "again", "small").index(x[1]), x[0]))]))
    return sorted(out, key=lambda s: -sum(r["size"] or 0 for r, _ in s[1]))
