"""The library database (library.db): its tables, and reading faces from it."""

import json
import os
import sqlite3
import time
from pathlib import Path

import numpy as np

from . import upgrade
from .albums import SCHEMA as ALBUMS
from .common import DEFAULTS, SIDE_TURN


FACES_DDL = """CREATE TABLE IF NOT EXISTS faces(
  id INTEGER PRIMARY KEY,
  photo_id INTEGER NOT NULL REFERENCES photos(id) ON DELETE CASCADE,
  x1 REAL, y1 REAL, x2 REAL, y2 REAL,      -- box as fractions of photo width/height
  score REAL, px INTEGER,
  person_id INTEGER REFERENCES persons(id) ON DELETE SET NULL,
  pinned INTEGER DEFAULT 0,                -- confirmed: the user put this face here or confirmed it
  not_person INTEGER,                      -- user removed it from this person
  auto INTEGER DEFAULT 0,                  -- Whoto added it to a named person on its own (never trusted)
  turn REAL);                              -- how far the face is turned: 1 straight, below SIDE_TURN side-on (9: not known)"""
FACES_COLS = "id, photo_id, x1, y1, x2, y2, score, px, person_id, pinned, not_person, auto"
FACES_COLS_ALL = FACES_COLS + ", turn"  # what Undo saves of a deleted face (older undo steps: FACES_COLS)
# a face's blobs go when the face goes (also when its photo is deleted)
BLOBS_TRIGGER = ("CREATE TRIGGER IF NOT EXISTS faces_del AFTER DELETE ON faces "
                 "BEGIN DELETE FROM face_blobs WHERE id=old.id; END")

SCHEMA = """
CREATE TABLE IF NOT EXISTS photos(
  id INTEGER PRIMARY KEY, path TEXT UNIQUE NOT NULL, mtime REAL, size INTEGER,
  width INTEGER, height INTEGER, taken TEXT, nfaces INTEGER DEFAULT 0, error TEXT,
  missing_since TEXT,                      -- its file wasn't there at a scan: hidden, but its faces and names are kept
  favorite INTEGER NOT NULL DEFAULT 0, favorited_at TEXT);  -- the star (albums.py). Older libraries get these two in upgrade.py
CREATE TABLE IF NOT EXISTS persons(
  id INTEGER PRIMARY KEY, name TEXT, locked INTEGER DEFAULT 0);
""" + FACES_DDL + """
CREATE INDEX IF NOT EXISTS faces_person ON faces(person_id);
CREATE INDEX IF NOT EXISTS faces_photo ON faces(photo_id);
CREATE INDEX IF NOT EXISTS faces_notp ON faces(not_person) WHERE not_person IS NOT NULL;
-- the big, never-changing data of each face, kept apart so that changing a face's group
-- rewrites a small row instead of its thumbnail too
CREATE TABLE IF NOT EXISTS face_blobs(
  id INTEGER PRIMARY KEY,                  -- = faces.id
  emb BLOB NOT NULL,                       -- 512 float16 numbers (ArcFace)
  thumb BLOB);                             -- small JPEG of the face
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS undo(           -- what the user's last actions changed, to undo them
  id INTEGER PRIMARY KEY, time TEXT, label TEXT, data TEXT);
CREATE TABLE IF NOT EXISTS removed_faces(  -- faces the user deleted: not found again when the photo is rescanned
  id INTEGER PRIMARY KEY, photo_id INTEGER NOT NULL REFERENCES photos(id) ON DELETE CASCADE, emb BLOB NOT NULL);
CREATE INDEX IF NOT EXISTS removed_faces_photo ON removed_faces(photo_id);
CREATE TABLE IF NOT EXISTS copy_pairs(      -- photos that were compared (copies.py): identical files, or how much the pictures differ
  a INTEGER NOT NULL REFERENCES photos(id) ON DELETE CASCADE,
  b INTEGER NOT NULL REFERENCES photos(id) ON DELETE CASCADE, same INTEGER NOT NULL, mean REAL, worst REAL, PRIMARY KEY(a, b));
CREATE INDEX IF NOT EXISTS copy_pairs_b ON copy_pairs(b);
CREATE TABLE IF NOT EXISTS file_sums(       -- the SHA-256 of whole files that may be identical (copies.py), and the file it was worked out from
  photo_id INTEGER PRIMARY KEY REFERENCES photos(id) ON DELETE CASCADE, size INTEGER, mtime REAL, sum BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS not_copies(     -- user said these two photos aren't copies (a < b)
  a INTEGER NOT NULL REFERENCES photos(id) ON DELETE CASCADE,
  b INTEGER NOT NULL REFERENCES photos(id) ON DELETE CASCADE, PRIMARY KEY(a, b));
CREATE TABLE IF NOT EXISTS moments(        -- shots of the same moment (moments.py): photos with the same grp
  photo_id INTEGER PRIMARY KEY REFERENCES photos(id) ON DELETE CASCADE, grp INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS kept_photos(    -- similar photos you looked at and chose to keep: not asked about again
  photo_id INTEGER PRIMARY KEY REFERENCES photos(id) ON DELETE CASCADE);
CREATE TABLE IF NOT EXISTS photo_quality(  -- how sharp and well lit similar photos are (quality.py), and the file it was measured in
  photo_id INTEGER PRIMARY KEY REFERENCES photos(id) ON DELETE CASCADE, size INTEGER, mtime REAL,
  sharp REAL, face REAL, rough REAL, rough_face REAL, light REAL);
CREATE TABLE IF NOT EXISTS photo_blur(     -- how soft even the sharpest edges of a photo are (quality.softness; NULL: can't be said), and its light
  photo_id INTEGER PRIMARY KEY REFERENCES photos(id) ON DELETE CASCADE, size INTEGER, mtime REAL, soft REAL, light REAL);
CREATE TABLE IF NOT EXISTS photo_gps(       -- where the photo was taken (lat NULL: it has no location)
  photo_id INTEGER PRIMARY KEY REFERENCES photos(id) ON DELETE CASCADE, lat REAL, lon REAL, place TEXT);
CREATE TABLE IF NOT EXISTS photo_edits(     -- dates, places and captions you changed (metadata.py)
  photo_id INTEGER PRIMARY KEY REFERENCES photos(id) ON DELETE CASCADE,
  taken TEXT, prec TEXT DEFAULT '',         -- NULL: not changed; prec 'month' or 'year': only that much is known
  place_set INTEGER DEFAULT 0, lat REAL, lon REAL, place TEXT,  -- 1: this place, 2: taken away
  caption TEXT,
  orig_taken TEXT, orig_lat REAL, orig_lon REAL, orig_place TEXT,  -- what the file said
  written TEXT, time TEXT);                 -- written: what of this is in the file by now (JSON)
CREATE TABLE IF NOT EXISTS photo_kind(      -- what you said a photo is: a document, a receipt … (kinds.py)
  photo_id INTEGER PRIMARY KEY REFERENCES photos(id) ON DELETE CASCADE, kind TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS file_originals(  -- how to put a file Whoto wrote to back as it was
  path TEXT PRIMARY KEY, sha TEXT, sha_new TEXT, delta BLOB);
CREATE INDEX IF NOT EXISTS photos_taken ON photos(taken);
CREATE INDEX IF NOT EXISTS photo_gps_lat ON photo_gps(lat) WHERE lat IS NOT NULL;
CREATE TABLE IF NOT EXISTS relations(      -- family: a is the parent / grandparent / aunt or uncle of b;
  a INTEGER NOT NULL REFERENCES persons(id) ON DELETE CASCADE,   -- for the others (spouse, sibling, cousin …) a < b
  b INTEGER NOT NULL REFERENCES persons(id) ON DELETE CASCADE,
  base TEXT NOT NULL, PRIMARY KEY(a, b, base));
CREATE TABLE IF NOT EXISTS relation_no(    -- a suggested relation the user said No to (not asked again)
  a INTEGER NOT NULL REFERENCES persons(id) ON DELETE CASCADE,
  b INTEGER NOT NULL REFERENCES persons(id) ON DELETE CASCADE,
  base TEXT NOT NULL, PRIMARY KEY(a, b, base));
CREATE TABLE IF NOT EXISTS not_same(       -- user answered "different people" (a < b)
  a INTEGER NOT NULL REFERENCES persons(id) ON DELETE CASCADE,
  b INTEGER NOT NULL REFERENCES persons(id) ON DELETE CASCADE,
  PRIMARY KEY(a, b));
"""


def open_db(path):
    """Open a library: makes a new one, or brings one of an older version up to date (see upgrade.py)."""
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    upgrade.check(path)
    db = sqlite3.connect(str(path), timeout=60, check_same_thread=False)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA synchronous=NORMAL")
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='photos'").fetchone():
        db.execute(f"PRAGMA user_version={upgrade.NOW}")  # a new library has nothing to bring up to date
    db.executescript(SCHEMA + ALBUMS)
    cols = {r["name"] for r in db.execute("PRAGMA table_info(faces)")}
    if "auto" not in cols:  # library from an older version
        db.execute("ALTER TABLE faces ADD COLUMN auto INTEGER DEFAULT 0")
        db.commit()
    if "turn" not in cols and "emb" not in cols:  # filled in from the face pictures at the next update
        db.execute("ALTER TABLE faces ADD COLUMN turn REAL")
        db.commit()
    if "emb" not in cols:  # a small index: pages ask "which faces are side-on" often
        db.execute(f"CREATE INDEX IF NOT EXISTS faces_side ON faces(id) WHERE turn<{SIDE_TURN}")
        db.commit()
    if "missing_since" not in {r["name"] for r in db.execute("PRAGMA table_info(photos)")}:
        db.execute("ALTER TABLE photos ADD COLUMN missing_since TEXT")
        db.commit()
    if "own_date" not in {r["name"] for r in db.execute("PRAGMA table_info(photos)")}:
        # 1: the date in `taken` was in the photo; 0: it had none, and it's the file's; NULL: not looked at yet
        db.execute("ALTER TABLE photos ADD COLUMN own_date INTEGER")
        db.commit()
    if "trashed" not in {r["name"] for r in db.execute("PRAGMA table_info(photos)")}:
        # when it was put into Whoto's Trash (web/trash.py). missing_since is set too, so it's hidden everywhere; its file is still there
        db.execute("ALTER TABLE photos ADD COLUMN trashed TEXT")
        db.commit()
    db.execute("CREATE INDEX IF NOT EXISTS photos_missing ON photos(id) WHERE missing_since IS NOT NULL")
    if "cover" not in {r["name"] for r in db.execute("PRAGMA table_info(persons)")}:
        db.execute("ALTER TABLE persons ADD COLUMN cover INTEGER")  # face picked as the group's picture
        db.commit()
    if "fav" not in {r["name"] for r in db.execute("PRAGMA table_info(persons)")}:
        db.execute("ALTER TABLE persons ADD COLUMN fav INTEGER DEFAULT 0")  # ★ favourite: first on the People page
    for t in ("relations", "relation_no"):  # friends, classmates and colleagues are no longer kept
        if db.execute("SELECT 1 FROM sqlite_master WHERE name=?", (t,)).fetchone():
            db.execute(f"DELETE FROM {t} WHERE base IN ('friend', 'classmate', 'colleague')")
    if "sex" not in {r["name"] for r in db.execute("PRAGMA table_info(persons)")}:
        db.execute("ALTER TABLE persons ADD COLUMN sex TEXT")  # 'm' / 'f', known from relations (father, sister …)
        db.commit()
    if "no_year" not in {r["name"] for r in db.execute("PRAGMA table_info(persons)")}:
        db.execute("ALTER TABLE persons ADD COLUMN no_year INTEGER DEFAULT 0")  # left out of every "year in photos"
        db.commit()
    if "mark" not in {r["name"] for r in db.execute("PRAGMA table_info(persons)")}:
        # what you said about a group without a name: 1 "I know them" (kept for naming), 2 "later" (at the end of the list)
        db.execute("ALTER TABLE persons ADD COLUMN mark INTEGER DEFAULT 0")
        db.commit()
    if "emb" in cols:  # older versions kept the blobs in the faces table: move them out
        _move_blobs(db)
    db.execute(BLOBS_TRIGGER)
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='faces_state3'").fetchone():
        print("Updating the library (one time, can take a minute) ...", flush=True)
        # lets "which face is in which group" be read without reading every thumbnail
        db.execute("DROP INDEX IF EXISTS faces_state")
        db.execute("DROP INDEX IF EXISTS faces_state2")
        db.execute("CREATE INDEX faces_state3 ON faces(person_id, pinned, auto, not_person)")
    # a random id per library, so cached images of one library are never shown for another
    db.execute("INSERT OR IGNORE INTO meta VALUES('library_id', ?)", (os.urandom(8).hex(),))
    db.commit()
    upgrade.upgrade(db, path)
    if "favorite" in {r["name"] for r in db.execute("PRAGMA table_info(photos)")}:  # (not when the update couldn't be done)
        db.execute("CREATE INDEX IF NOT EXISTS photos_favorite ON photos(favorited_at) WHERE favorite=1")
        db.commit()
    return db


def connect_db(path):
    """A connection to a library that open_db() has already set up: skips the setup checks,
    which cost a write on every open."""
    db = sqlite3.connect(str(path), timeout=60, check_same_thread=False)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("PRAGMA synchronous=NORMAL")
    return db


def _move_blobs(db):
    n = db.execute("SELECT COUNT(*) FROM faces").fetchone()[0]
    print(f"Updating the library (one time, a few minutes for {n:,} faces): storing face data "
          "separately so re-grouping saves faster ...", flush=True)
    t0 = time.time()
    db.commit()
    db.execute("PRAGMA foreign_keys=OFF")  # dropping the old table must not touch other tables
    try:
        db.execute("BEGIN")
        db.execute("DELETE FROM face_blobs")
        db.execute("INSERT INTO face_blobs(id, emb, thumb) SELECT id, emb, thumb FROM faces")
        db.execute("DROP TABLE IF EXISTS faces_new")
        db.execute(FACES_DDL.replace("IF NOT EXISTS faces(", "faces_new(", 1))
        db.execute(f"INSERT INTO faces_new({FACES_COLS}) SELECT {FACES_COLS} FROM faces")
        db.execute("DROP TABLE faces")  # its indexes go with it; recreated below
        db.execute("ALTER TABLE faces_new RENAME TO faces")
        db.commit()
    except BaseException:
        db.rollback()
        raise
    finally:
        db.execute("PRAGMA foreign_keys=ON")
    db.executescript(SCHEMA + ALBUMS)
    db.execute("CREATE INDEX IF NOT EXISTS faces_state3 ON faces(person_id, pinned, auto, not_person)")
    db.commit()
    print(f"  moved in {time.time() - t0:.0f}s; compacting the library file ...", flush=True)
    db.execute("VACUUM")
    print(f"  done in {time.time() - t0:.0f}s", flush=True)


def add_faces(db, rows):
    """Insert faces. rows: (photo_id, x1, y1, x2, y2, score, px, emb bytes, thumb bytes,
    person_id, pinned, not_person, auto[, turn]). Returns the new face ids."""
    out = []
    for r in rows:
        fid = db.execute("INSERT INTO faces(photo_id,x1,y1,x2,y2,score,px,person_id,pinned,not_person,auto,turn) "
                         "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", r[:7] + tuple(r[9:13]) + (r[13] if len(r) > 13 else None,)).lastrowid
        db.execute("INSERT OR REPLACE INTO face_blobs(id, emb, thumb) VALUES(?,?,?)", (fid, r[7], r[8]))
        out.append(fid)
    return out


def bump_faces_version(db, photos=False):
    """Call before adding or deleting faces: tells face_data() its cache is out of date.
    photos=True: photos are added, changed or removed too."""
    for k in ("faces_version",) + (("photos_version",) if photos else ()):
        db.execute("INSERT INTO meta VALUES(?, '1') ON CONFLICT(k) DO UPDATE SET v=CAST(v AS INTEGER)+1", (k,))


def bump_photos_version(db):
    """Photos moved, went missing or came back; their faces are the same."""
    db.execute("INSERT INTO meta VALUES('photos_version', '1') ON CONFLICT(k) DO UPDATE SET v=CAST(v AS INTEGER)+1")


_FACE_CACHE = {}


def face_data(db):
    """Embeddings and fixed facts of every face, as numpy arrays sorted by face id:
    {ids, photo, score, px, E}. Kept in memory and in a file next to the library, because
    reading them from the database means reading every thumbnail too (slow, especially in WSL)."""
    import threading
    dbfile = Path(db.execute("PRAGMA database_list").fetchone()[2])
    key = _face_key(db)
    lock = _FACE_CACHE.setdefault(("lock", dbfile), threading.Lock())
    with lock:
        hit = _FACE_CACHE.get(dbfile)
        if hit and np.array_equal(hit[0], key):
            return hit[1]
        cfile = dbfile.with_name(dbfile.stem + ".faces.npz")
        # The file is only there to make the next start quick, so it's written again only when
        # bringing it up to date would mean reading many faces.
        pk = ("pending", dbfile)  # faces read since the file was written
        data = None
        if hit:  # in memory but out of date (faces deleted or added): read only what's new
            o = hit[1]
            data, nnew = _face_data_update(db, {"ids": o["ids"], "photo": o["photo"], "score": o["score"], "px": o["px"], "emb": o["E"]})
            _FACE_CACHE[pk] = _FACE_CACHE.get(pk, 0) + nnew
        if data is None:
            try:
                with np.load(cfile) as z:
                    old = {k: z[k] for k in ("ids", "photo", "score", "px", "emb")}
                    same = np.array_equal(z["key"], key)
                data, nnew = (old, 0) if same else _face_data_update(db, old)
                _FACE_CACHE[pk] = nnew
            except Exception:
                pass
        if data is None:
            rows = db.execute("SELECT f.id, f.photo_id, f.score, f.px, b.emb FROM faces f "
                              "JOIN face_blobs b ON b.id=f.id ORDER BY f.id").fetchall()
            data = {"ids": np.array([r[0] for r in rows], np.int64),
                    "photo": np.array([r[1] for r in rows], np.int64),
                    "score": np.array([r[2] for r in rows], np.float32),
                    "px": np.array([r[3] for r in rows], np.int32),
                    "emb": np.frombuffer(b"".join(r[4] for r in rows), np.float16).reshape(-1, 512)}
            _FACE_CACHE[pk] = 10 ** 9
        E = data["emb"] if data["emb"].dtype == np.float32 else data["emb"].astype(np.float32)
        E /= np.maximum(np.linalg.norm(E, axis=1, keepdims=True), 1e-9)
        out = {"ids": data["ids"], "photo": data["photo"], "score": data["score"], "px": data["px"], "E": E}
        _FACE_CACHE[dbfile] = (key, out)
        if _FACE_CACHE.get(pk, 0) > 2000:  # written in the background
            _FACE_CACHE[pk] = 0
            threading.Thread(target=_save_face_data, args=(cfile, key, out)).start()
        return out


def _face_key(db):
    ver = db.execute("SELECT v FROM meta WHERE k='faces_version'").fetchone()
    return np.array([int(ver[0]) if ver else 0,
                     db.execute("SELECT COUNT(*) FROM faces").fetchone()[0],
                     db.execute("SELECT IFNULL(MAX(id), 0) FROM faces").fetchone()[0]], np.int64)


def face_data_dropped(db, before, ids):
    """Faces `ids` were just deleted (and committed), and face_data was up to date with key
    `before` until then: update the copy in memory instead of reading the faces again."""
    import threading
    dbfile = Path(db.execute("PRAGMA database_list").fetchone()[2])
    with _FACE_CACHE.setdefault(("lock", dbfile), threading.Lock()):
        hit = _FACE_CACHE.get(dbfile)
        if not hit or not np.array_equal(hit[0], before):
            return
        keep = ~np.isin(hit[1]["ids"], np.asarray(list(ids), np.int64))
        out = {k: v[keep] for k, v in hit[1].items()}
        key = _face_key(db)
        if len(out["ids"]) == key[1] and (out["ids"][-1] if len(out["ids"]) else 0) == key[2]:
            _FACE_CACHE[dbfile] = (key, out)


def _save_face_data(cfile, key, out):
    try:
        tmp = cfile.with_name(f"{cfile.name}.{os.getpid()}.{time.time_ns()}.tmp")
        with open(tmp, "wb") as f:
            np.savez(f, key=key, ids=out["ids"], photo=out["photo"], score=out["score"], px=out["px"],
                     emb=out["E"].astype(np.float16))
        os.replace(tmp, cfile)
    except OSError:
        pass


def _face_data_update(db, old):
    """Bring a saved copy of face_data up to date by reading only the faces that are new
    (deleting faces, or a scan adding some, shouldn't mean reading all of them again).
    A face counts as the same if its number, photo and detection score are the same."""
    cur = db.cursor()
    cur.row_factory = None
    now = np.array(cur.execute("SELECT id, photo_id, score FROM faces ORDER BY id").fetchall(), np.float64).reshape(-1, 3)
    ids = now[:, 0].astype(np.int64)
    pos = np.clip(np.searchsorted(old["ids"], ids), 0, max(len(old["ids"]) - 1, 0))
    same = np.zeros(len(ids), bool)
    if len(old["ids"]):
        same = ((old["ids"][pos] == ids) & (old["photo"][pos] == now[:, 1].astype(np.int64))
                & (old["score"][pos] == now[:, 2].astype(np.float32)))
    new = ids[~same]
    if len(new) > max(20000, len(ids) // 2):  # mostly new: reading everything is just as quick
        return None, 0
    rows = {}
    for s in range(0, len(new), 500):
        ch = new[s:s + 500].tolist()
        for r in cur.execute(f"SELECT f.id, f.photo_id, f.score, f.px, b.emb FROM faces f JOIN face_blobs b ON b.id=f.id "
                             f"WHERE f.id IN ({','.join('?' * len(ch))})", ch):
            rows[r[0]] = r
    if len(rows) != len(new):  # changed while reading
        return None, 0
    keep = pos[same]
    out = {k: np.empty((len(ids),) + old[k].shape[1:], old[k].dtype) for k in ("ids", "photo", "score", "px", "emb")}
    for k in out:
        out[k][same] = old[k][keep]
    out["ids"][~same] = new
    if len(new):
        nr = [rows[i] for i in new.tolist()]
        out["photo"][~same] = [r[1] for r in nr]
        out["score"][~same] = [r[2] for r in nr]
        out["px"][~same] = [r[3] for r in nr]
        out["emb"][~same] = np.frombuffer(b"".join(r[4] for r in nr), np.float16).reshape(-1, 512)
    return out, len(new)


def face_state(db, ids, with_auto=False):
    """Who each face belongs to right now, aligned with `ids`: person, confirmed (0/1), not_person
    (-1 = none), and with_auto: also whether Whoto added it to its person on its own.
    Read from a small index, so it's fast."""
    cur = db.cursor()
    cur.row_factory = None  # plain tuples: much faster to turn into an array
    rows = np.array(cur.execute("SELECT id, IFNULL(person_id,-1), IFNULL(pinned,0), IFNULL(not_person,-1), IFNULL(auto,0) "
                                "FROM faces INDEXED BY faces_state3").fetchall(), np.int64).reshape(-1, 5)
    pos = np.searchsorted(ids, rows[:, 0])
    ok = (pos < len(ids))
    ok[ok] &= ids[pos[ok]] == rows[ok, 0]
    out = []
    for col, fill in ((1, -1), (2, 0), (3, -1), (4, 0)):
        a_ = np.full(len(ids), fill, np.int64)
        a_[pos[ok]] = rows[ok, col]
        out.append(a_)
    return tuple(out) if with_auto else tuple(out[:3])


def get_settings(db):
    s = dict(DEFAULTS)
    row = db.execute("SELECT v FROM meta WHERE k='cluster'").fetchone()
    if row:
        s.update(json.loads(row["v"]))
    return s


def emb_matrix(blobs):
    E = np.frombuffer(b"".join(blobs), dtype=np.float16).reshape(-1, 512).astype(np.float32)
    return E / np.linalg.norm(E, axis=1, keepdims=True)


def person_by_name(db, name, create=True):
    name = name.strip()
    row = db.execute("SELECT id FROM persons WHERE name=? COLLATE NOCASE", (name,)).fetchone()
    if row:
        return row["id"]
    if not create:
        return None
    return db.execute("INSERT INTO persons(name, locked) VALUES(?,1)", (name,)).lastrowid
