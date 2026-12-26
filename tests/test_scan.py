"""Scanning never throws away names because something couldn't be read: a folder or photo that can't be read now
isn't a deleted one."""
import os
import re
import sqlite3

import numpy as np
import pytest

import whoto
from conftest import _jpeg, client_for, get
from whoto.paths import known_form, scan_roots, true_case


class NoFaces:
    """Stands in for the face models: finds nothing (so no models are needed)."""

    class sess:
        get_providers = staticmethod(lambda: ["CPUExecutionProvider"])

    def detect_all(self, img):
        return np.zeros((0, 4)), np.zeros((0, 5, 2)), np.zeros(0)


@pytest.fixture
def named(library, monkeypatch):
    """A scanned library with one confirmed, named face in photos/p0_0.jpg. -> (db path, photo folder, face id)"""
    monkeypatch.setattr("whoto.scan.scan_models", lambda *a: (NoFaces(), None))
    db_path, faces = library
    db = whoto.open_db(db_path)
    for pid, path in db.execute("SELECT id, path FROM photos").fetchall():  # as if just scanned: nothing changed
        st = os.stat(path)
        db.execute("UPDATE photos SET mtime=?, size=? WHERE id=?", (st.st_mtime, st.st_size, pid))
    fid = faces[0][0]
    db.execute("UPDATE faces SET pinned=1 WHERE id=?", (fid,))
    db.execute("UPDATE persons SET name='Anna', locked=1 WHERE id=(SELECT person_id FROM faces WHERE id=?)", (fid,))
    db.commit()
    db.close()
    return db_path, db_path.parent / "photos", fid


def scan(db_path, folder):
    db = whoto.open_db(db_path)
    try:
        return whoto.scan_folders(db, [str(folder)], "no-models")
    finally:
        db.close()


def name_of(db_path, fid):
    con = sqlite3.connect(str(db_path))
    try:
        r = con.execute("SELECT p.name FROM faces f JOIN persons p ON p.id=f.person_id WHERE f.id=? AND f.pinned=1", (fid,)).fetchone()
        return r and r[0]
    finally:
        con.close()


def fail_for(monkeypatch, func, bad):
    """os.<func> fails for the path `bad`, as when a drive drops out."""
    real = getattr(os, func)

    def fake(p, *a, **k):
        if str(p) == str(bad):
            raise OSError("the network path can't be reached")
        return real(p, *a, **k)
    monkeypatch.setattr(f"whoto.images.os.{func}", fake)


def test_deleted_photos_are_missing_and_keep_their_names(named):
    db_path, photos, fid = named
    (photos / "p0_0.jpg").unlink()
    assert scan(db_path, photos)[3] == 1
    assert name_of(db_path, fid) == "Anna"  # (more in test_missing.py)


def test_photos_in_an_unreadable_folder_stay(named, monkeypatch):
    """The library's folder is the parent; the folder inside it can't be read. Another photo, really deleted, goes."""
    db_path, photos, fid = named
    other = photos.parent / "other"
    other.mkdir()
    db = whoto.open_db(db_path)
    db.execute("INSERT INTO photos(path, mtime, size) VALUES(?, 1, 1)", (str(other / "deleted.jpg"),))
    db.commit()
    db.close()
    with monkeypatch.context() as m:
        fail_for(m, "scandir", photos)
        assert scan(db_path, photos.parent)[3] == 1, "only the photo that is really gone"
    assert name_of(db_path, fid) == "Anna"
    assert scan(db_path, photos.parent)[1:] == (0, 0, 0), "readable again: nothing to do"


def test_a_photo_that_cannot_be_checked_stays(named, monkeypatch):
    db_path, photos, fid = named
    fail_for(monkeypatch, "stat", photos / "p0_0.jpg")
    assert scan(db_path, photos)[3] == 0
    assert name_of(db_path, fid) == "Anna"


def test_changed_photo_that_cannot_be_read_keeps_its_faces(named):
    db_path, photos, fid = named
    p = photos / "p0_0.jpg"
    p.write_bytes(_jpeg((10, 20, 30), (400, 300))[:300])  # half copied
    assert scan(db_path, photos)[1:] == (0, 0, 0), "not counted as scanned"
    assert name_of(db_path, fid) == "Anna"
    p.write_bytes(_jpeg((10, 20, 30), (400, 300)))  # the copy is finished
    assert scan(db_path, photos)[1] == 1, "tried again"


def test_new_unreadable_photo_is_recorded_once(named):
    db_path, photos, _ = named
    (photos / "broken.jpg").write_bytes(b"not a photo")
    assert scan(db_path, photos)[1] == 1
    assert scan(db_path, photos)[1] == 0


@pytest.mark.parametrize("extra, used", [([], "accurate"), (["--det-size", "960"], "standard")])
def test_terminal_scan_uses_the_chosen_finder(named, monkeypatch, capsys, extra, used):
    """Settings → Face finder counts for `python -m whoto scan` too (Accurate only works at the usual size)."""
    db_path, photos, _ = named
    db = whoto.open_db(db_path)
    db.execute("INSERT OR REPLACE INTO meta VALUES('finder', 'accurate')")
    db.commit()
    db.close()
    asked = []
    monkeypatch.setattr("whoto.scan.scan_models", lambda d, finder, provider: (asked.append(finder), (NoFaces(), None))[1])
    (photos / "new.jpg").write_bytes(_jpeg((1, 2, 3)))
    monkeypatch.setattr("sys.argv", ["whoto", "--db", str(db_path), "scan", str(photos), "--no-cluster", *extra])
    whoto.main()
    assert asked == [used]
    assert "1 new or changed" in capsys.readouterr().out


@pytest.mark.skipif(os.name != "nt", reason="the case of letters matters in paths here")
def test_the_same_folder_in_other_letters(named):
    """d:\\photos typed for D:\\Photos: the same photos, not new ones."""
    db_path, photos, fid = named
    sub = photos / "Sub"
    sub.mkdir()
    (sub / "new.jpg").write_bytes(_jpeg((1, 2, 3)))
    scan(db_path, photos)
    look = lambda: (whoto.open_db(db_path).execute("SELECT COUNT(*), COUNT(missing_since) FROM photos").fetchone()[:], list(scan_roots(whoto.open_db(db_path))))
    was = look()
    assert was[0] == (25, 0)
    for typed in (str(photos).upper(), str(photos).lower(), str(sub).upper()):
        assert scan(db_path, typed)[1] == 0 and look() == was, typed
    (sub / "new.jpg").unlink()  # noticed, however the folder was typed
    scan(db_path, str(sub).lower())
    assert look()[0] == (25, 1) and name_of(db_path, fid) == "Anna"
    # a library that has nothing yet gets the folder as the disk has it
    db = whoto.open_db(db_path.with_name("empty.db"))
    assert known_form(db, str(photos).lower()) == true_case(str(photos))
    assert true_case(str(photos).lower()).endswith(os.path.join(photos.parent.name, "photos"))
    db.close()


def test_a_page_opened_during_a_scan_is_up_to_date_after_it(named, monkeypatch):
    db_path, photos, _ = named
    p = photos / "p1_0.jpg"
    c = client_for(db_path)
    i = whoto.open_db(db_path).execute("SELECT id FROM photos WHERE path=?", (str(p),)).fetchone()[0]
    shown = lambda: re.search(rf'data-view="{i}"[^>]*title="([^"]*)"', get(c, "/photos").get_data(as_text=True))[1]
    real = whoto.scan._process_photo

    def slow(db, *a):
        db.commit()
        shown()  # someone looks at Photos just now
        return real(db, *a)
    monkeypatch.setattr("whoto.scan._process_photo", slow)
    p.write_bytes(_jpeg((9, 9, 9)))
    os.utime(p, (1e9, 1e9))
    assert not shown().startswith("2001")
    assert scan(db_path, photos)[1] == 1
    assert shown().startswith("2001-09-0")


def test_the_folders_page_lists_the_folders_inside(named):
    db_path, photos, _ = named
    (photos / "Summer").mkdir()
    (photos / "Summer" / "s.jpg").write_bytes(_jpeg((1, 2, 3)))
    scan(db_path, photos)
    h = get(client_for(db_path), "/folders").get_data(as_text=True)
    assert "2 folders inside" in h and "Summer</span>" in h
