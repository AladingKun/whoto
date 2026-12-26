"""Favourite photos and albums. A favourite is a star on the photo; an album is a list of photo numbers. Neither moves, copies or
changes a file, and a photo keeps its number, so scanning again, moving a folder and Trash don't lose it.

Photos with a star and photos in an album are protected: Clean up never marks them on its own, and nothing moves them out of sight or
out of the library without asking first (web/albums.py)."""

import json
import time

NAME, ABOUT = 120, 2000  # the longest name and description
COLS = "id, name, description, cover_photo_id, created_at, updated_at, pinned, kind, filter_json"

SCHEMA = """
CREATE TABLE IF NOT EXISTS albums(         -- filter_json: only of a smart album (kind 'smart'), what its photos have in common
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, description TEXT NOT NULL DEFAULT '',
  cover_photo_id INTEGER REFERENCES photos(id) ON DELETE SET NULL,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL, pinned INTEGER NOT NULL DEFAULT 0,
  kind TEXT NOT NULL DEFAULT 'manual' CHECK(kind IN ('manual', 'smart')), filter_json TEXT);
CREATE TABLE IF NOT EXISTS album_photos(
  album_id INTEGER NOT NULL REFERENCES albums(id) ON DELETE CASCADE,
  photo_id INTEGER NOT NULL REFERENCES photos(id) ON DELETE CASCADE,
  added_at TEXT NOT NULL, PRIMARY KEY(album_id, photo_id)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS album_photos_photo ON album_photos(photo_id);
CREATE INDEX IF NOT EXISTS albums_cover ON albums(cover_photo_id);
"""


def now():
    return time.strftime("%Y-%m-%d %H:%M:%S")


def _some(db, sql, ids, *before, step=500):
    ids = list(ids)
    for s in range(0, len(ids), step):
        part = ids[s:s + step]
        yield from db.execute(sql.replace("(?*)", f"({','.join('?' * len(part))})"), (*before, *part))


# ---- favourites
def favourites(db):
    """The photos with a star, also those in Trash or missing."""
    return {r[0] for r in db.execute("SELECT id FROM photos WHERE favorite=1")}


def in_albums(db):
    """The photos in an album you filled yourself. (A smart album only looks for photos: it protects nothing.)"""
    return {r[0] for r in db.execute("SELECT DISTINCT photo_id FROM album_photos")}


def protected(db):
    """The photos nothing may take away without asking."""
    return favourites(db) | in_albums(db)


def set_favourite(db, ids, on):
    """Give these photos a star, or take it away. Returns how those that changed were: [[photo, had one, since when]] (for Undo)."""
    was = [list(r) for r in _some(db, "SELECT id, favorite, favorited_at FROM photos WHERE missing_since IS NULL AND id IN (?*)", sorted(set(ids))) if bool(r[1]) != on]
    put_favourites(db, [[i, int(on), now() if on else None] for i, *_ in was])
    return was


def put_favourites(db, rows):
    db.executemany("UPDATE photos SET favorite=?, favorited_at=? WHERE id=?", [(f, t, i) for i, f, t in rows])


def hand_over(db, pairs):
    """pairs: [(a photo, the same photo under another number)]. The second gets what the first has, and keeps its own."""
    db.executemany("UPDATE photos SET favorite=1, favorited_at=(SELECT favorited_at FROM photos WHERE id=?1) WHERE id=?2 AND favorite=0 "
                   "AND EXISTS (SELECT 1 FROM photos WHERE id=?1 AND favorite=1)", pairs)
    db.executemany("INSERT OR IGNORE INTO album_photos(album_id, photo_id, added_at) SELECT album_id, ?2, added_at FROM album_photos WHERE photo_id=?1", pairs)
    db.executemany("UPDATE albums SET cover_photo_id=?2 WHERE cover_photo_id=?1", pairs)


# ---- albums. What changes them returns a step for Undo: {"made": [ids], "rows": [as they were], "in": [[album, photo]], "out": [[album, photo, since]]}
def clean(name, about=""):
    """(name, description) as they're kept, or (None, what's wrong)."""
    name = " ".join(name.split()) if isinstance(name, str) else ""
    about = about.strip() if isinstance(about, str) else ""
    if not name:
        return None, "Give the album a name first."
    if len(name) > NAME or len(about) > ABOUT:
        return None, "That name or description is too long."
    return name, about


def row(db, album):
    r = db.execute(f"SELECT {COLS} FROM albums WHERE id=?", (album,)).fetchone()
    return list(r) if r else None


def create(db, name, about="", pinned=False, ids=(), kind="manual", filter_json=None):
    """A new album. Returns (its number, the step for Undo)."""
    t = now()
    a = db.execute("INSERT INTO albums(name, description, created_at, updated_at, pinned, kind, filter_json) VALUES(?,?,?,?,?,?,?)",
                   (name, about, t, t, int(pinned), kind, filter_json)).lastrowid
    add(db, [a], ids)
    return a, {"made": [a]}


def change(db, album, **what):
    """Change some of its columns (its name, description, cover, pinned …)."""
    was = row(db, album)
    if not {"pinned"} >= set(what):
        what["updated_at"] = now()
    db.execute(f"UPDATE albums SET {', '.join(k + '=?' for k in what)} WHERE id=?", (*what.values(), album))
    return {"rows": [was]}


def add(db, albums, ids):
    """Put photos into albums. Those that are there already stay as they are. Returns the step for Undo."""
    ids, t = list(dict.fromkeys(ids)), now()
    ok = {r[0] for r in _some(db, "SELECT id FROM photos WHERE missing_since IS NULL AND id IN (?*)", ids)}
    new, rows = [], []
    for a in dict.fromkeys(albums):
        there = {r[0] for r in db.execute("SELECT photo_id FROM album_photos WHERE album_id=?", (a,))}
        mine = [i for i in ids if i in ok and i not in there]
        if mine:
            rows.append(row(db, a))
            new += [[a, i] for i in mine]
            db.executemany("INSERT INTO album_photos(album_id, photo_id, added_at) VALUES(?,?,?)", [(a, i, t) for i in mine])
            db.execute("UPDATE albums SET updated_at=? WHERE id=?", (t, a))
    return {"rows": rows, "in": new}


def remove(db, album, ids):
    """Take photos out of an album. They stay in the library."""
    out = [[album, *r] for r in _some(db, "SELECT photo_id, added_at FROM album_photos WHERE album_id=? AND photo_id IN (?*)", sorted(set(ids)), album)]
    was = row(db, album)
    if out:
        db.executemany("DELETE FROM album_photos WHERE album_id=? AND photo_id=?", [(a, i) for a, i, _ in out])
        db.execute("UPDATE albums SET updated_at=?, cover_photo_id=CASE WHEN EXISTS (SELECT 1 FROM album_photos WHERE album_id=albums.id AND photo_id=cover_photo_id) "
                   "THEN cover_photo_id END WHERE id=?", (now(), album))
    return {"rows": [was] if out else [], "out": out}


def delete(db, album):
    """The album goes; its photos stay in the library."""
    step = {"rows": [row(db, album)], "out": [list(r) for r in db.execute("SELECT album_id, photo_id, added_at FROM album_photos WHERE album_id=?", (album,))]}
    db.execute("DELETE FROM albums WHERE id=?", (album,))
    return step


# ---- smart albums: what their photos have in common, as the filter of Photos says it (web/filters.py): {"version": 1, "people":
# [their numbers, which stay when a name changes], "match": [[name in the address, value]]}
def conditions(parts):
    """parts of a filter ([(name, value)]) as they're kept."""
    return json.dumps({"version": 1, "people": [int(v) for k, v in parts if k == "who"], "match": [[k, v] for k, v in parts if k != "who"]}, ensure_ascii=False)


def parts_of(filter_json):
    """The other way round. [] when it can't be read (a newer Whoto wrote it, or it's damaged)."""
    try:
        f = json.loads(filter_json)
        if f["version"] != 1:
            return []
        return [("who", str(int(p))) for p in f["people"]] + [(str(k), str(v)) for k, v in f["match"]]
    except (ValueError, TypeError, KeyError):
        return []


def about_people(db, persons):
    """The conditions of the smart albums about these people: [[album, conditions]] (for Undo)."""
    persons = {str(p) for p in persons}
    return [[a, f] for a, f in db.execute("SELECT id, filter_json FROM albums WHERE kind='smart'") if any(k == "who" and v in persons for k, v in parts_of(f))]


def person_became(db, src, dst):
    """Two people are one now: the smart albums about the first are about the other."""
    for a, f in about_people(db, [src]):
        parts = [(k, str(dst) if (k, v) == ("who", str(src)) else v) for k, v in parts_of(f)]
        db.execute("UPDATE albums SET filter_json=? WHERE id=?", (conditions(dict.fromkeys(parts)), a))


def person_gone(db, persons):
    """These people leave the library. Their numbers may be given to someone else later, so the smart albums about them keep a number
    nobody has: they're empty and say so, instead of showing another person. (Undo puts the number back.)"""
    persons = {str(p) for p in persons}
    put_conditions(db, [[a, conditions([(k, f"-{v}" if k == "who" and v in persons else v) for k, v in parts_of(f)])] for a, f in about_people(db, persons)])


def put_conditions(db, rows):
    db.executemany("UPDATE albums SET filter_json=? WHERE id=?", [(f, a) for a, f in rows])


def undo(db, s):
    """Take back one of these steps."""
    if not s:
        return
    db.executemany("DELETE FROM albums WHERE id=?", [(a,) for a in s.get("made", [])])
    db.executemany("DELETE FROM album_photos WHERE album_id=? AND photo_id=?", s.get("in", []))
    db.executemany(f"INSERT INTO albums({COLS}) VALUES(?,?,?,(SELECT id FROM photos WHERE id=?),?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET "
                   + ", ".join(f"{c}=excluded.{c}" for c in COLS.split(", ")[1:]), s.get("rows", []))
    db.executemany("INSERT OR IGNORE INTO album_photos(album_id, photo_id, added_at) SELECT a.id, p.id, ?3 FROM albums a, photos p WHERE a.id=?1 AND p.id=?2", s.get("out", []))


# The picture of an album nobody chose one for: a favourite, else one with people in it, wide rather than tall, and of those the one
# that was added first. So it only changes when a better one comes, or when it goes.
_COVER = "p.favorite DESC, IFNULL(p.nfaces, 0) BETWEEN 1 AND 8 DESC, IFNULL(p.width, 0) >= IFNULL(p.height, 0) DESC, a.added_at, a.photo_id"


def summary(db):
    """{album: {n, first, last (when its photos were taken), cover}} of the photos that can be seen, for albums you filled yourself."""
    out = {}
    for r in db.execute("SELECT a.album_id, COUNT(*), MIN(p.taken), MAX(p.taken) FROM album_photos a JOIN photos p ON p.id=a.photo_id "
                        "WHERE p.missing_since IS NULL AND p.error IS NULL GROUP BY a.album_id"):
        out[r[0]] = {"n": r[1], "first": r[2], "last": r[3], "cover": None}
    for a, i in db.execute(f"SELECT album_id, photo_id FROM (SELECT a.album_id, a.photo_id, ROW_NUMBER() OVER (PARTITION BY a.album_id ORDER BY {_COVER}) k "
                           "FROM album_photos a JOIN photos p ON p.id=a.photo_id WHERE p.missing_since IS NULL AND p.error IS NULL) WHERE k=1"):
        out[a]["cover"] = i
    for a, i in db.execute("SELECT b.id, b.cover_photo_id FROM albums b JOIN album_photos a ON a.album_id=b.id AND a.photo_id=b.cover_photo_id "
                           "JOIN photos p ON p.id=a.photo_id WHERE p.missing_since IS NULL AND p.error IS NULL"):
        out[a]["cover"] = i  # the one you chose, as long as it can be seen
    return out
