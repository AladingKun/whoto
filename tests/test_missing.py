"""Names are never lost because files aren't where they were: missing photos are kept and come back, moved photos are
recognised, a folder can be relocated, and only the user removes missing photos for good."""
import json
import os
import shutil
import sqlite3

import pytest

import whoto
from conftest import _jpeg, client_for, get, post
from test_scan import name_of, named, scan  # noqa: F401  (named: a fixture)
from whoto import metadata as M
from whoto.paths import relocate


def rows(db_path, q, *a):
    con = sqlite3.connect(str(db_path))
    try:
        return con.execute(q, a).fetchall()
    finally:
        con.close()


def everything(db_path):
    """What must never change: every face with its person, and what was confirmed."""
    return rows(db_path, "SELECT id, photo_id, person_id, pinned, auto FROM faces ORDER BY id"), rows(db_path, "SELECT id, name, locked FROM persons ORDER BY id")


def missing(db_path):
    return rows(db_path, "SELECT COUNT(*) FROM photos WHERE missing_since IS NOT NULL")[0][0]


def make_different(photos):
    """The test photos of one person are the same picture: give every file its own size and date."""
    for i, p in enumerate(sorted(photos.glob("*.jpg"))):
        p.write_bytes(p.read_bytes() + b"\0" * i)
        os.utime(p, (1.5e9 + i * 100, 1.5e9 + i * 100))


@pytest.fixture
def lib(named):  # noqa: F811
    """-> (db path, photo folder, a confirmed face of Anna), each file different, scanned."""
    db_path, photos, fid = named
    make_different(photos)
    db = whoto.open_db(db_path)
    for pid, path in db.execute("SELECT id, path FROM photos").fetchall():
        st = os.stat(path)
        db.execute("UPDATE photos SET mtime=?, size=? WHERE id=?", (st.st_mtime, st.st_size, pid))
    db.execute("INSERT OR REPLACE INTO meta VALUES('folders', json_object(?, json_object('scanned', NULL)))", (str(photos),))
    db.commit()
    db.close()
    return db_path, photos, fid


def test_a_drive_that_looks_empty_and_comes_back(lib):
    """The worst case: the folder is there, but empty. Everything is kept, hidden, and back at the next scan."""
    db_path, photos, _ = lib
    was = everything(db_path)
    away = photos.with_name("away")
    photos.rename(away)
    photos.mkdir()
    assert scan(db_path, photos)[1:] == (0, 0, 24)
    assert missing(db_path) == 24 and everything(db_path) == was
    assert scan(db_path, photos)[3] == 0, "counted once"
    db = whoto.open_db(db_path)
    whoto.recluster(db)  # grouping while they're away
    db.close()
    assert everything(db_path)[1] == was[1] and [r[:4] for r in everything(db_path)[0]] == [r[:4] for r in was[0]]
    photos.rmdir()
    away.rename(photos)
    assert scan(db_path, photos)[1:] == (0, 0, 0), "nothing is read again"
    assert missing(db_path) == 0 and [r[:4] for r in everything(db_path)[0]] == [r[:4] for r in was[0]]


@pytest.mark.parametrize("scan_new_only", [False, True])
def test_a_renamed_folder_keeps_its_names(lib, scan_new_only):
    db_path, photos, _ = lib
    db = whoto.open_db(db_path)
    db.execute("UPDATE meta SET v=json_object(?, json_object('scanned', NULL)) WHERE k='folders'", (str(photos.parent),))
    db.commit()
    db.close()
    was = everything(db_path)
    new = photos.with_name("Summer")
    photos.rename(new)
    info = {}
    db = whoto.open_db(db_path)
    r = whoto.scan_folders(db, [str(new if scan_new_only else photos.parent)], "no-models", info=info)
    db.close()
    assert r[1:] == (0, 0, 0) and info["moved"] == 24
    assert everything(db_path) == was and missing(db_path) == 0
    assert {os.path.dirname(p) for p, in rows(db_path, "SELECT path FROM photos")} == {str(new)}


def test_a_copy_is_not_a_move(lib):
    db_path, photos, fid = lib
    (photos / "copy").mkdir()
    shutil.copy2(photos / "p0_0.jpg", photos / "copy" / "p0_0.jpg")
    assert scan(db_path, photos)[1] == 1, "read as a new photo"
    assert name_of(db_path, fid) == "Anna"
    assert rows(db_path, "SELECT path FROM photos WHERE id=(SELECT photo_id FROM faces WHERE id=?)", fid) == [(str(photos / "p0_0.jpg"),)]


def test_a_different_file_with_the_same_name_is_not_a_move(lib):
    db_path, photos, fid = lib
    (photos / "p0_0.jpg").unlink()
    (photos / "sub").mkdir()
    (photos / "sub" / "p0_0.jpg").write_bytes(_jpeg((9, 9, 9), (333, 222)))
    r = scan(db_path, photos)
    assert (r[1], r[3]) == (1, 1) and missing(db_path) == 1 and name_of(db_path, fid) == "Anna"


def test_a_copy_on_another_drive_while_the_first_is_away_is_not_a_move(lib, tmp_path):
    db_path, photos, fid = lib
    backup = tmp_path / "backup"
    shutil.copytree(photos, backup)
    away = photos.with_name("away")
    photos.rename(away)  # its whole folder isn't there: a drive that isn't connected
    scan(db_path, backup)
    away.rename(photos)
    assert rows(db_path, "SELECT path FROM photos WHERE id=(SELECT photo_id FROM faces WHERE id=?)", fid)[0][0].startswith(str(photos))
    assert name_of(db_path, fid) == "Anna" and missing(db_path) == 0


def test_a_stopped_or_failed_scan_loses_nothing(lib, monkeypatch):
    db_path, photos, fid = lib
    was = everything(db_path)
    for i in range(30):
        (photos / f"new{i}.jpg").write_bytes(_jpeg((i, i, i)))
    db = whoto.open_db(db_path)
    whoto.scan_folders(db, [str(photos)], "no-models", stop=lambda: True)
    monkeypatch.setattr("whoto.scan.scan_models", lambda *a: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        whoto.scan_folders(db, [str(photos)], "no-models")
    db.close()
    assert everything(db_path) == was and missing(db_path) == 0


def test_missing_photos_are_hidden_but_people_keep_their_faces(lib):
    db_path, photos, fid = lib
    phid, pid = rows(db_path, "SELECT photo_id, person_id FROM faces WHERE id=?", fid)[0]
    c = client_for(db_path)
    get(c, f"/thumb/{phid}.jpg")  # a small picture is saved
    (photos / "p0_0.jpg").unlink()
    scan(db_path, photos)
    c = client_for(db_path)
    text = lambda u: get(c, u).get_data(as_text=True)
    view = f'data-view="{phid}"'
    for u in ("/photos", "/photos?when=2010-06-01", f"/photos?who={pid}", "/photos?as=map", f"/p/{pid}"):
        assert view not in text(u), u
    assert view in text("/missing") and "/missing" in text("/todo") and "/missing" in text("/folders")
    assert "can’t be found right now" in text(f"/photo/{phid}")
    assert get(c, f"/thumb/{phid}.jpg").status_code == 200 and get(c, f"/img/{phid}.jpg").status_code == 200
    assert get(c, f"/face/{fid}.jpg").status_code == 200 and name_of(db_path, fid) == "Anna"


def test_a_missing_photo_without_a_small_picture_shows_a_face(lib):
    db_path, photos, fid = lib
    phid = rows(db_path, "SELECT photo_id FROM faces WHERE id=?", fid)[0][0]
    (photos / "p0_0.jpg").unlink()
    scan(db_path, photos)
    assert get(client_for(db_path), f"/thumb/{phid}.jpg").status_code == 200


def test_only_the_user_removes_them_for_good(lib):
    db_path, photos, fid = lib
    for f in ("p0_0.jpg", "p1_0.jpg"):
        (photos / f).unlink()
    scan(db_path, photos)
    c = client_for(db_path)
    assert "error" in post(c, "/api/missing/forget", {"expect": 24}).get_json()
    assert missing(db_path) == 2
    assert "error" in post(c, "/api/missing/forget", {"expect": 2, "folder": "/somewhere"}).get_json()
    assert post(c, "/api/missing/forget", {"expect": 2, "folder": str(photos)}).get_json()["ok"]
    assert missing(db_path) == 0 and name_of(db_path, fid) is None
    assert rows(db_path, "SELECT COUNT(*) FROM photos") == [(22,)], "photos that are there stay"
    assert whoto.list_backups(db_path)[0]["why"] == "missing"


@pytest.mark.parametrize("scanned_before", [False, True])
def test_relocate_a_folder(lib, tmp_path, scanned_before):
    """D: became F:. Also if F: was already added and scanned as if it were new."""
    db_path, photos, fid = lib
    was = everything(db_path)
    f = tmp_path / "F" / "Photos"
    f.parent.mkdir()
    photos.rename(f)
    if scanned_before:
        assert scan(db_path, f)[1] == 24
    c = client_for(db_path)
    go = lambda to, old=str(photos): post(c, "/api/folders/relocate", {"path": old, "to": str(to)}).get_json()
    (tmp_path / "wrong").mkdir()
    for bad in ("", tmp_path / "nowhere", tmp_path / "wrong", tmp_path):
        assert "error" in go(bad), bad
    assert "error" in go(f, "/not/listed")
    assert go(f)["ok"]
    assert everything(db_path) == was and rows(db_path, "SELECT COUNT(*) FROM photos") == [(24,)]
    db = whoto.open_db(db_path)
    assert list(whoto.scan_roots(db)) == [str(f)]
    db.close()
    assert scan(db_path, f)[1:] == (0, 0, 0) and missing(db_path) == 0 and name_of(db_path, fid) == "Anna"


def test_a_library_from_before_is_updated(lib):
    db_path, photos, fid = lib
    con = sqlite3.connect(str(db_path))
    con.execute("DROP INDEX photos_missing")
    con.execute("ALTER TABLE photos DROP COLUMN missing_since")
    con.commit()
    con.close()
    (photos / "p0_0.jpg").unlink()
    assert scan(db_path, photos)[3] == 1 and missing(db_path) == 1 and name_of(db_path, fid) == "Anna"


def test_an_upgraded_library_finds_every_file_again(lib):
    """Files the scans of version 1.0 passed over are photos like any other."""
    db_path, photos, _ = lib
    p = str(photos / "p0_0.jpg")
    db = whoto.open_db(db_path)
    db.execute("DELETE FROM photos WHERE path=?", (p,))
    db.execute("CREATE TABLE left_out(path TEXT PRIMARY KEY, kept TEXT, time TEXT)")
    db.execute("INSERT INTO left_out VALUES(?,?,'2025-01-01')", (p, str(photos / "p0_1.jpg")))
    db.execute("INSERT INTO undo(time, label, data) VALUES('', 'Hid 1 copy', ?)", (json.dumps({"photo_cols": ["id", "path"], "photos": [[1, p]]}),))
    db.execute("INSERT INTO undo(time, label, data) VALUES('', 'Named Anna', '{}')")
    db.execute("PRAGMA user_version=2")
    db.commit()
    db.close()
    db = whoto.open_db(db_path)
    assert not db.execute("SELECT 1 FROM sqlite_master WHERE name='left_out'").fetchone()
    assert [r[0] for r in db.execute("SELECT label FROM undo WHERE time=''")] == ["Named Anna"]
    db.close()
    scan(db_path, photos)
    assert rows(db_path, "SELECT 1 FROM photos WHERE path=? AND missing_since IS NULL", p)


@pytest.mark.parametrize("how", ["relocated", "scanned"])
def test_a_written_file_can_be_put_back_after_its_folder_moved(lib, how):
    """What's kept of the first file goes along to the new place."""
    db_path, photos, _ = lib
    p, new = photos / "p0_0.jpg", photos.with_name("elsewhere")
    now = p.read_bytes()
    first = now + b"as it was"  # (stands for the file before Whoto wrote a caption into it)
    db = whoto.open_db(db_path)
    pid = db.execute("SELECT id FROM photos WHERE path=?", (str(p),)).fetchone()[0]
    db.execute("INSERT INTO file_originals VALUES(?,?,?,?)", (str(p), M._sha(first), M._sha(now), M.make_delta(first, now)))
    db.execute("INSERT INTO photo_edits(photo_id, written) VALUES(?,?)", (pid, json.dumps({**M.NOTHING, "caption": "x"})))
    db.commit()
    photos.rename(new)
    if how == "relocated":
        relocate(db, str(photos), str(new))
    else:
        scan(db_path, new.parent)  # (the main folder alone being gone may be a drive that is away)
    assert [r[0] for r in db.execute("SELECT path FROM file_originals")] == [str(new / "p0_0.jpg")]
    assert M.write(db, None, pid) is None and (new / "p0_0.jpg").read_bytes() == first
    db.close()
