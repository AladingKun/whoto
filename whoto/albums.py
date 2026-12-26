"""Favourite photos: a star on the photo. It stays with the photo's number, so scanning again, moving a folder and Trash don't lose it.

Photos you starred are protected: Clean up never marks them on its own, and nothing moves them out of sight or out of the library
without asking first (web/collections.py)."""

import time


def _some(db, sql, ids, step=500):
    ids = list(ids)
    for s in range(0, len(ids), step):
        part = ids[s:s + step]
        yield from db.execute(sql.replace("(?)", f"({','.join('?' * len(part))})"), part)


def favourites(db):
    """The photos with a star, also those in Trash or missing."""
    return {r[0] for r in db.execute("SELECT id FROM photos WHERE favorite=1")}


def protected(db):
    """The photos nothing may take away without asking."""
    return favourites(db)


def set_favourite(db, ids, on):
    """Give these photos a star, or take it away. Returns how those that changed were: [[photo, had one, since when]] (for Undo)."""
    was = [list(r) for r in _some(db, "SELECT id, favorite, favorited_at FROM photos WHERE missing_since IS NULL AND id IN (?)", sorted(set(ids))) if bool(r[1]) != on]
    put_favourites(db, [[i, int(on), time.strftime("%Y-%m-%d %H:%M:%S") if on else None] for i, *_ in was])
    return was


def put_favourites(db, rows):
    db.executemany("UPDATE photos SET favorite=?, favorited_at=? WHERE id=?", [(f, t, i) for i, f, t in rows])


def hand_over(db, pairs):
    """pairs: [(a photo, the same photo under another number)]. The second gets what the first has, and keeps its own."""
    db.executemany("UPDATE photos SET favorite=1, favorited_at=(SELECT favorited_at FROM photos WHERE id=?1) WHERE id=?2 AND favorite=0 "
                   "AND EXISTS (SELECT 1 FROM photos WHERE id=?1 AND favorite=1)", pairs)
