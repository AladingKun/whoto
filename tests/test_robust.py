"""Things that went wrong once: errors that left Whoto busy or silent, half-written files, results kept too long."""
import os
import shutil
import threading
import time

import numpy as np
import pytest

import whoto
from conftest import client_for, get, post, settled_app
from whoto import export, grouping, look


def test_a_button_that_fails_says_so(library, capsys):
    app = whoto.create_app(str(library[0]))  # as when Whoto runs: errors are answered
    c = app.test_client()
    r = post(c, "/api/faces/confirm", {"person": "abc", "ids": []})
    assert r.status_code == 500 and r.get_json()["error"] == "Something went wrong: ValueError."
    assert "Traceback" in capsys.readouterr().out, "the log has the rest"
    assert get(c, "/nowhere").status_code == 404


def test_the_daily_look_never_stays_busy(library, monkeypatch):
    app = whoto.create_app(str(library[0]))
    S = app.whoto
    db = whoto.open_db(library[0])
    whoto.save_roots(db, {str(library[0].parent / "photos"): {"scanned": None}})
    db.commit()
    db.close()

    def breaks(con, roots, models, progress=None, **kw):
        progress("Scanning photos: 25 of 90", 25, 90)
        raise RuntimeError("the drive went away")
    monkeypatch.setattr("whoto.web.shared.scan_folders", breaks)
    naps, sleep, t = [], time.sleep, threading.Thread(target=S.auto_scan)

    def nap(s):
        if threading.current_thread() is not t:  # the daily backup sleeps too, and may be first
            return sleep(s)
        naps.append(s)
        if len(naps) > 1:
            raise SystemExit
    monkeypatch.setattr("whoto.web.shared.time.sleep", nap)
    monkeypatch.setattr(threading, "excepthook", lambda a: None)
    t.start()
    t.join(10)
    assert S.JOB["state"] == "error" and "the drive went away" in S.JOB["text"]


def test_a_changed_photo_gets_its_place_read_again(library, monkeypatch):
    app = settled_app(library[0], monkeypatch)
    S = app.whoto
    d = whoto.open_db(library[0])
    d.execute("INSERT OR REPLACE INTO photo_gps(photo_id) SELECT id FROM photos")
    d.execute("UPDATE photos SET own_date=1")
    d.commit()
    assert S.places_start(d) is False
    whoto.db.bump_photos_version(d)  # as a scan does
    d.execute("DELETE FROM photo_gps WHERE photo_id=1")
    d.commit()
    assert S.places_start(d) is True
    for _ in range(200):
        if S.PLACES["state"] != "running":
            break
        time.sleep(.02)
    assert d.execute("SELECT 1 FROM photo_gps WHERE photo_id=1").fetchone()
    d.close()


def test_a_preview_is_whole_or_not_there(library, monkeypatch):
    c = client_for(library[0])
    S = None
    first = get(c, "/thumb/1.jpg").data
    assert first[:2] == b"\xff\xd8" and first[-2:] == b"\xff\xd9" and get(c, "/thumb/1.jpg").data == first
    from whoto.common import APP_DIR
    assert not list((APP_DIR / "cache").glob("*.part")), S


def test_export_keeps_two_photos_with_one_name(tmp_path):
    src, out = tmp_path / "a" / "x.jpg", tmp_path / "x.jpg"
    src.parent.mkdir()
    src.write_bytes(b"one")
    shutil.copy2(src, out)
    assert export._is_copy(out, src)
    os.utime(src, (1000, 1000))
    assert not export._is_copy(out, src), "the same size, but another photo"


def test_fits_are_remembered_and_right():
    rng = np.random.default_rng(0)
    E = rng.normal(size=(60, 512)).astype(np.float32)
    E[:30] += 3 * rng.normal(size=512)
    E[30:] += 3 * rng.normal(size=512)
    E /= np.linalg.norm(E, axis=1, keepdims=True)
    fd = {"ids": np.arange(60), "E": E}
    person, conf, auto = np.repeat([1, 2], 30), np.zeros(60, np.int64), np.zeros(60, np.int64)
    whole = lambda: grouping.person_fit(E, person, conf, auto, .5)[1]
    grouping._FITS.clear()
    mi, calls, real = np.arange(60), [], grouping.person_fit
    assert np.array_equal(grouping.person_fits(fd, mi, person, conf, auto, .5), whole())
    with pytest.MonkeyPatch.context() as m:
        m.setattr(grouping, "person_fit", lambda *a: calls.append(len(a[0])) or real(*a))
        grouping.person_fits(fd, mi, person, conf, auto, .5)
        assert not calls
        auto[3], person[35] = 1, 1  # person 1: another trusted set and one more face; person 2: one less
        got = grouping.person_fits(fd, mi, person, conf, auto, .5)
        assert sorted(calls) == [29, 31]
        conf[40] = 1
        grouping.person_fits(fd, mi, person, conf, auto, .5)
        assert len(calls) == 3, "only the person that changed"
        E[50] = E[0]  # the number of a deleted face, used again for another one
        assert np.array_equal(grouping.person_fits(fd, mi, person, conf, auto, .5), whole()) and len(got) == 60


def test_the_search_numbers_follow_both_files(library):
    path = library[0]
    look._VECTORS.clear()
    d = whoto.open_db(path)
    files = look._files(d)
    with look.look_db(path) as con:
        con.executemany("INSERT INTO look VALUES(?,?,?)", [(i, files[i], np.full(4, i, np.float16).tobytes()) for i in range(1, 11)])
        con.commit()
    a = look.look_vectors(d, path)
    assert a[0].tolist() == list(range(1, 11)) and look.look_vectors(d, path) is a
    d.execute("UPDATE photos SET taken='2001-01-01 00:00:00' WHERE id=20")
    whoto.db.bump_photos_version(d)
    d.commit()
    assert look.look_vectors(d, path) is a, "a date changes nothing here"
    d.execute("UPDATE photos SET missing_since='x' WHERE id=3")
    d.execute("UPDATE photos SET size=size+1 WHERE id=4")
    whoto.db.bump_photos_version(d)
    d.commit()
    ids, V = look.look_vectors(d, path)
    assert ids.tolist() == [1, 2, 5, 6, 7, 8, 9, 10] and V[:, 0].tolist() == ids.tolist()
    with look.look_db(path) as con:  # looked at again: the same number of rows as before
        con.execute("INSERT OR REPLACE INTO look VALUES(4, ?, ?)", (look._files(d)[4], np.full(4, 44, np.float16).tobytes()))
        con.commit()
    ids, V = look.look_vectors(d, path)
    assert ids.tolist() == [1, 2, 4, 5, 6, 7, 8, 9, 10] and V[2, 0] == 44
    d.close()
    look._VECTORS.clear()


def test_two_pages_wait_for_one_answer(library):
    S = whoto.create_app(str(library[0])).whoto
    made = []

    def slow():
        made.append(1)
        time.sleep(.2)
        return 7
    got = []
    ts = [threading.Thread(target=lambda: got.append(S.memo("x", slow))) for _ in range(4)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert got == [7] * 4 and len(made) < 4  # (once, or twice if something in the background just saved)


def test_warming_up(library):
    S = whoto.create_app(str(library[0])).whoto
    S.warm()
    assert "todo_check" in S.memos and "people" in S.memos
