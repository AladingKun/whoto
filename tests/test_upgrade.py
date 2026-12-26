"""A library made by an older version is brought up to date, and one of a newer version is left alone."""
import json
import sqlite3

import pytest

import whoto
from conftest import get, post
from whoto import look, upgrade
from whoto.paths import paths_here

KEPT = ("photos", "faces", "face_blobs", "persons", "removed_faces", "not_same", "relations", "photo_gps", "photo_edits", "undo")


def old(db_path):
    """As an older version left it: no number, and tables nobody needs any more."""
    db = whoto.open_db(db_path)
    db.execute("UPDATE persons SET name='Anna', locked=1 WHERE id=(SELECT person_id FROM faces WHERE person_id IS NOT NULL LIMIT 1)")
    db.execute("INSERT INTO photo_edits(photo_id, caption) VALUES(1, 'Hi')")
    db.execute("CREATE TABLE photo_sig(photo_id INTEGER PRIMARY KEY REFERENCES photos(id) ON DELETE CASCADE, sig BLOB)")
    db.executemany("INSERT INTO photo_sig VALUES(?,?)", [(r[0], b"x" * 200_000) for r in db.execute("SELECT id FROM photos").fetchall()])
    db.execute("CREATE TABLE looked_again(photo_id INTEGER PRIMARY KEY, found INTEGER)")
    db.execute("INSERT OR REPLACE INTO meta VALUES('grow_pick', '1')")
    db.execute("DROP TABLE photo_kind")
    db.execute("PRAGMA user_version=0")
    db.commit()
    was = everything(db)
    db.close()
    return was


def everything(db):
    return {t: [tuple(r) for r in db.execute(f"SELECT * FROM {t} ORDER BY 1")] for t in KEPT}


def tables(db):
    return {r[0] for r in db.execute("SELECT name FROM sqlite_master")}


def test_an_old_library_is_updated_once(library):
    path = library[0]
    was, size = old(path), path.stat().st_size
    db = whoto.open_db(path)
    assert upgrade.version_of(db) == upgrade.NOW and everything(db) == was
    assert not {"photo_sig", "looked_again"} & tables(db) and "photo_kind" in tables(db)
    assert not db.execute("SELECT 1 FROM meta WHERE k IN ('grow_pick', 'pack')").fetchone()
    assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok" and not db.execute("PRAGMA foreign_key_check").fetchall()
    db.close()
    assert path.stat().st_size < size / 2, "the space is given back"
    b = whoto.list_backups(path)
    assert [x["why"] for x in b] == ["upgrade"]
    with sqlite3.connect(str(b[0]["path"])) as con:
        assert "photo_sig" in tables(con), "saved as it was"
    whoto.open_db(path).close()
    assert len(whoto.list_backups(path)) == 1, "only once"


def test_a_new_library_needs_nothing(tmp_path):
    db = whoto.open_db(tmp_path / "library.db")
    assert upgrade.version_of(db) == upgrade.NOW and not whoto.list_backups(tmp_path / "library.db")
    db.close()


def test_steps_come_in_order_and_whole(library, monkeypatch):
    path, done = library[0], []

    def breaks(db):
        db.execute("DELETE FROM photos")
        raise RuntimeError("cut off")
    was = old(path)
    monkeypatch.setattr(upgrade, "STEPS", [(2, lambda db: done.append(2), True), (3, breaks, True)])
    monkeypatch.setattr(upgrade, "NOW", 3)
    with pytest.raises(RuntimeError, match="cut off"):
        whoto.open_db(path)
    con = sqlite3.connect(str(path))
    assert upgrade.version_of(con) == 2 and everything(con) == was, "half a step leaves nothing behind"
    con.close()
    monkeypatch.setattr(upgrade, "STEPS", [upgrade.STEPS[0], (3, lambda db: done.append(3), True)])
    whoto.open_db(path).close()
    assert done == [2, 3]


def test_a_newer_library_is_left_alone(library):
    path = library[0]
    db = whoto.open_db(path)
    db.execute(f"PRAGMA user_version={upgrade.NOW + 1}")
    db.execute("DROP TABLE photo_kind")
    db.commit()
    db.close()
    for go in (whoto.open_db, paths_here):
        with pytest.raises(upgrade.LibraryTooNew, match="newer version"):
            go(path)
    con = sqlite3.connect(str(path))
    assert "photo_kind" not in tables(con), "nothing was written"
    con.close()


def test_without_a_backup(library, monkeypatch):
    path = library[0]
    old(path)
    monkeypatch.setattr("whoto.backups.make_backup", lambda *a: (_ for _ in ()).throw(OSError("disk full")))
    monkeypatch.setattr(upgrade, "STEPS", [(2, upgrade._unused, False)])
    db = whoto.open_db(path)  # only tidying up: it opens, and tries again the next time
    assert upgrade.version_of(db) == 0 and "photo_sig" in tables(db)
    db.close()
    monkeypatch.setattr(upgrade, "STEPS", [(2, upgrade._unused, True)])
    with pytest.raises(RuntimeError, match="disk full"):
        whoto.open_db(path)


def test_numbers_of_photos_that_are_gone(library, monkeypatch):
    path = library[0]
    with look.look_db(path) as con:
        con.executemany("INSERT INTO look VALUES(?,?,?)", [(i, "x", b"") for i in range(1, 25)])
        con.commit()
    left = lambda: {r[0] for r in sqlite3.connect(str(path.with_name("library.look.db"))).execute("SELECT photo_id FROM look")}
    db = whoto.open_db(path)
    db.execute("UPDATE photos SET missing_since='2025-01-01' WHERE id IN (1, 2)")
    db.commit()
    app = whoto.create_app(str(path))
    app.testing = True
    c = app.test_client()
    assert "ok" in post(c, "/api/missing/forget", {"expect": 2, "folder": None}).get_json() and left() == set(range(3, 25))
    assert "error" in post(c, "/api/look/again", {}).get_json(), "it's off"
    db.execute("INSERT OR REPLACE INTO meta VALUES('look', 'on')")
    db.commit()
    db.close()
    monkeypatch.setattr("whoto.web.find.look_at_photos", lambda *a: 0)
    assert "ok" in post(c, "/api/look/again", {}).get_json() and not left()


def test_a_damaged_search_file_is_made_again(library):
    path = library[0]
    path.with_name("library.look.db").write_bytes(b"nonsense" * 1000)
    c = whoto.create_app(str(path)).test_client()
    assert get(c, "/settings").status_code == 200


def test_packing_is_tried_again_at_the_next_start(library, monkeypatch):
    from collections import namedtuple
    path = library[0]
    old(path)
    size = path.stat().st_size
    with monkeypatch.context() as m:
        m.setattr(upgrade.shutil, "disk_usage", lambda p: namedtuple("U", "free")(1000))
        db = whoto.open_db(path)
        assert upgrade.version_of(db) == upgrade.NOW and db.execute("SELECT 1 FROM meta WHERE k='pack'").fetchone()
        db.close()
    whoto.open_db(path).close()
    assert path.stat().st_size > size / 2, "not while it's in use"
    upgrade._TRIED.clear()  # the next start
    whoto.open_db(path).close()
    assert path.stat().st_size < size / 2


def test_everyone_is_in_people_after_the_update(library):
    """Version 1.0 could keep people out of People: they are back, with their names and confirmed faces."""
    path = library[0]
    db = whoto.open_db(path)
    a, b, c_ = [r[0] for r in db.execute("SELECT id FROM persons WHERE id IN (SELECT person_id FROM faces) ORDER BY id LIMIT 3")]
    db.execute("ALTER TABLE persons ADD COLUMN hidden INTEGER DEFAULT 0")
    db.execute("UPDATE persons SET hidden=1, locked=1, name=CASE id WHEN ? THEN 'Anna' END WHERE id IN (?,?,?)", (a, a, b, c_))
    db.execute("UPDATE faces SET pinned=0 WHERE person_id=?", (b,))
    db.execute("UPDATE faces SET pinned=1 WHERE person_id=?", (c_,))
    step = lambda label, **kw: db.execute("INSERT INTO undo(time, label, data) VALUES('', ?, ?)", (label, json.dumps(
        {"touched": [a], "created": [], "faces": [], "not_same": [], "persons": [[a, "Ann", 1, 1, None, 1, None, 0, 2]], **kw})))
    step("Hid Anna")
    step("Renamed to Anna")
    db.execute("PRAGMA user_version=3")
    db.commit()
    faces = [tuple(r) for r in db.execute("SELECT id, person_id, pinned FROM faces ORDER BY id")]
    db.close()
    db = whoto.open_db(path)
    assert "hidden" not in {r[1] for r in db.execute("PRAGMA table_info(persons)")}
    assert [tuple(r) for r in db.execute("SELECT name, locked FROM persons WHERE id IN (?,?,?) ORDER BY id", (a, b, c_))] == [("Anna", 1), (None, 0), (None, 1)]
    assert [tuple(r) for r in db.execute("SELECT id, person_id, pinned FROM faces ORDER BY id")] == faces
    assert [r[0] for r in db.execute("SELECT label FROM undo WHERE time=''")] == ["Renamed to Anna"]
    app = whoto.create_app(str(path))
    c = app.test_client()
    html = get(c, "/").get_data(as_text=True)
    assert all(f'data-pid="{i}"' in html for i in (a, b, c_))
    assert "ok" in post(c, "/api/undo", {}).get_json()
    assert tuple(db.execute("SELECT name, locked, mark FROM persons WHERE id=?", (a,)).fetchone()) == ("Ann", 1, 2)
    db.close()


def test_what_only_older_versions_wrote_is_gone(library):
    """An old undo step still brings deleted faces back, and the face finder that was chosen is the nearest one there is."""
    path = library[0]
    c = whoto.create_app(str(path)).test_client()
    db = whoto.open_db(path)
    face = tuple(db.execute("SELECT * FROM faces ORDER BY id LIMIT 1").fetchone())
    assert "ok" in post(c, "/api/faces/delete", {"ids": [face[0]]}).get_json()
    i, data = db.execute("SELECT id, data FROM undo ORDER BY id DESC LIMIT 1").fetchone()
    s = json.loads(data)
    s["deleted"][0]["row"].append(1)
    db.execute("UPDATE undo SET data=? WHERE id=?", (json.dumps({**s, "ignored": [[face[0], 0]]}), i))
    db.execute("ALTER TABLE faces ADD COLUMN ignored INTEGER DEFAULT 0")
    db.execute("CREATE INDEX faces_ignored ON faces(id) WHERE ignored=1")
    db.execute("INSERT OR REPLACE INTO meta VALUES('finder', 'both')")
    db.execute("INSERT OR REPLACE INTO meta VALUES('autoscan_new', '{\"photos\": 0, \"faces\": 0, \"gone\": 3, \"time\": \"\"}')")
    db.execute("PRAGMA user_version=4")
    db.commit()
    db.close()
    db = whoto.open_db(path)
    assert "ignored" not in {r[1] for r in db.execute("PRAGMA table_info(faces)")} and whoto.get_finder(db) == "accurate"
    assert not db.execute("SELECT 1 FROM meta WHERE k='autoscan_new'").fetchone()
    assert "ok" in post(c, "/api/undo", {}).get_json()
    assert tuple(db.execute("SELECT * FROM faces WHERE id=?", (face[0],)).fetchone()) == face
    db.close()
