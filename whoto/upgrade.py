"""Bringing a library made by an older Whoto up to date, and not touching one made by a newer Whoto.

What only adds something (a new table, column or index) is done in open_db (db.py): it looks whether it's there. What changes or
takes away something is a numbered step here. The library keeps the number of the last step it had (PRAGMA user_version), so each
one is done once, in order, however many versions were skipped. Before the first of them, the library is backed up.

A new step: a function that gets the open library and only uses db.execute (no commit, no executescript), at the end of STEPS with
the next number, and whether Whoto needs it to work. Never change or renumber a step that was released."""

import json
import os
import shutil
import sqlite3
import time
from contextlib import closing
from pathlib import Path


class LibraryTooNew(RuntimeError):
    """Made by a newer version: this one could damage it."""


def _unused(db):
    """Left from features that are gone: the fingerprints of Duplicate photos, and two things only tests of old versions wrote."""
    db.execute("DROP TABLE IF EXISTS photo_sig")
    db.execute("DROP TABLE IF EXISTS looked_again")
    db.execute("DELETE FROM meta WHERE k='grow_pick'")
    db.execute("INSERT OR REPLACE INTO meta VALUES('pack', '1')")  # give the space back: see _pack


def _every_file(db):
    """Scans read every photo in the folders: no list of files to pass over, and no undo steps that need it."""
    db.execute("DROP TABLE IF EXISTS left_out")
    db.execute("DELETE FROM undo WHERE data LIKE '%\"photo_cols\"%'")


def _everyone(db):
    """Everyone is in People: nobody is kept out. Groups without a name become ordinary ones; names and confirmed faces stay."""
    if "hidden" not in {r[1] for r in db.execute("PRAGMA table_info(persons)")}:
        return
    db.execute("UPDATE persons SET locked=0 WHERE hidden=1 AND name IS NULL AND IFNULL(mark, 0)<>1 "
               "AND NOT EXISTS (SELECT 1 FROM faces WHERE person_id=persons.id AND pinned=1)")
    db.execute("ALTER TABLE persons DROP COLUMN hidden")
    db.execute("DELETE FROM undo WHERE label LIKE 'Hid %' OR label LIKE 'Unhid %'")
    for i, data in db.execute("SELECT id, data FROM undo").fetchall():  # the people in saved undo steps have it too
        s = json.loads(data)
        if s.get("persons"):
            s["persons"] = [p[:3] + p[4:] for p in s["persons"]]
            db.execute("UPDATE undo SET data=? WHERE id=?", (json.dumps(s), i))


def _settled(db):
    """What only older versions wrote: the mark "not important" of faces (saved undo steps have it too), a face finder that isn't
    offered any more, and a note about new photos without any."""
    if "ignored" in {r[1] for r in db.execute("PRAGMA table_info(faces)")}:
        db.execute("DROP INDEX IF EXISTS faces_ignored")
        db.execute("ALTER TABLE faces DROP COLUMN ignored")
    for i, data in db.execute("SELECT id, data FROM undo WHERE data LIKE '%\"deleted\"%' OR data LIKE '%\"ignored\"%'").fetchall():
        s = json.loads(data)
        s.pop("ignored", None)
        for f in s.get("deleted", []):
            f["row"] = f["row"][:13]
        db.execute("UPDATE undo SET data=? WHERE id=?", (json.dumps(s), i))
    db.execute("UPDATE meta SET v='accurate' WHERE k='finder' AND v='both'")
    note = db.execute("SELECT v FROM meta WHERE k='autoscan_new'").fetchone()
    if note and not any(json.loads(note[0]).get(k) for k in ("photos", "faces")):
        db.execute("DELETE FROM meta WHERE k='autoscan_new'")


def _favourites(db):
    """Photos can have a star. It only adds something, but it's a step so that the library is backed up first, and so that an older
    version, which knows nothing of protected photos, doesn't clean up in it."""
    have = {r[1] for r in db.execute("PRAGMA table_info(photos)")}
    if "favorite" not in have:
        db.execute("ALTER TABLE photos ADD COLUMN favorite INTEGER NOT NULL DEFAULT 0")
    if "favorited_at" not in have:
        db.execute("ALTER TABLE photos ADD COLUMN favorited_at TEXT")


STEPS = [(2, _unused, False), (3, _every_file, False), (4, _everyone, True), (5, _settled, True), (6, _favourites, True)]  # (number, what it does, does this version need it?). 1: everything before the steps had numbers
NOW = STEPS[-1][0]
SAY = [lambda text: print(text, flush=True)]  # who's told that an update runs (the window shows it: desktop.py)


def version_of(db):
    return db.execute("PRAGMA user_version").fetchone()[0]


def check(path):
    """Raises LibraryTooNew. Before anything is written to the library."""
    if Path(path).exists():
        with closing(sqlite3.connect(str(path), timeout=60)) as db:
            v = version_of(db)
        if v > NOW:
            raise LibraryTooNew("This library was made by a newer version of Whoto. Install the newest version to open it. Nothing was changed.")


def upgrade(db, path):
    """The steps this library didn't have yet. db: just opened, by open_db."""
    if version_of(db) >= NOW:
        return _pack(db, path)  # if it couldn't be done the last time
    from .backups import backup_if_old  # here, not at the top: backups uses db.py
    db.commit()
    for tell in SAY:
        tell("Updating the library …")
    try:
        backup_if_old(path, "upgrade", 0)
    except (sqlite3.Error, OSError) as e:  # a full disk, for example
        if any(must for n, _, must in STEPS if n > version_of(db)):
            raise RuntimeError(f"The library has to be updated, but a backup couldn't be saved first ({e}). Nothing was changed. Is the disk full?") from e
        print(f"The library isn't updated now: a backup couldn't be saved first ({e}).", flush=True)
        return
    for n, step, _ in STEPS:
        db.execute("BEGIN IMMEDIATE")  # all of a step or nothing. (Another Whoto may have just done it: look again)
        try:
            if version_of(db) < n:
                step(db)
                db.execute(f"PRAGMA user_version={n}")
            db.commit()
        except BaseException:
            db.rollback()
            raise
    _pack(db, path)


_TRIED = set()


def _pack(db, path):
    """Files don't get smaller when something is deleted from them: write them again without the empty parts. Needs room on the
    disk for a second copy. When it can't be done now, the library works all the same, and the next start tries again."""
    if str(path) in _TRIED or not db.execute("SELECT 1 FROM meta WHERE k='pack'").fetchone():
        return
    _TRIED.add(str(path))  # once each start: not again while Whoto is in use
    look = Path(path).with_name(Path(path).stem + ".look.db")
    files = [Path(path), *([look] if look.exists() else [])]
    try:
        if shutil.disk_usage(Path(path).resolve().parent).free < 2.3 * max(os.path.getsize(f) for f in files):
            print("Not enough room on the disk to make the library file smaller.", flush=True)
            return
        t = time.time()
        before = sum(os.path.getsize(f) for f in files)
        db.execute("VACUUM")
        db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()
        if look.exists():
            with closing(sqlite3.connect(str(look), timeout=60)) as con:
                con.execute("VACUUM")
        db.execute("DELETE FROM meta WHERE k='pack'")
        db.commit()
        print(f"The library files are {(before - sum(os.path.getsize(f) for f in files)) / 1e6:,.0f} MB smaller ({time.time() - t:.0f}s).", flush=True)
    except (sqlite3.Error, OSError) as e:
        print(f"Couldn't make the library file smaller: {e}", flush=True)
