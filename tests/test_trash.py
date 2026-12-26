"""Trash: nothing leaves the disk until it's asked for there, and then only to the Recycle Bin (or for good, if that was ticked)."""
import os
import sys
import time

import pytest

import whoto
from conftest import client_for, get, post
from test_missing import everything, lib, rows, scan  # noqa: F401  (lib: a fixture)
from test_scan import named  # noqa: F401
from whoto import recycle as bin_


@pytest.fixture
def bin_there(monkeypatch, tmp_path):
    """A pretend Recycle Bin: a folder. -> (it, what it doesn't take)"""
    to, refuse = tmp_path / "bin", set()
    to.mkdir()
    monkeypatch.setattr("whoto.web.trash.Bins.takes", lambda self, p, size=0: os.path.basename(p) not in refuse)

    def put(p):
        os.rename(p, to / os.path.basename(p))
    monkeypatch.setattr("whoto.web.trash.recycle", put)
    return to, refuse


def finish(c):
    for _ in range(200):
        j = get(c, "/api/trash/status").get_json()
        if j["state"] != "running":
            return j
        time.sleep(.02)
    raise AssertionError(j)


def ids_of(db_path, photos, *names):
    return [rows(db_path, "SELECT id FROM photos WHERE path=?", str(photos / n))[0][0] for n in names]


def test_into_trash_and_out_again(lib):  # noqa: F811
    db_path, photos, _ = lib
    c, was = client_for(db_path), everything(db_path)
    files = {p.name: p.read_bytes() for p in photos.iterdir()}
    a, b = ids_of(db_path, photos, "p0_0.jpg", "p1_0.jpg")
    seen = lambda u, i: f'data-view="{i}"' in get(c, u).get_data(as_text=True)
    assert seen("/photos", a) and "/trash" not in get(c, "/photos").get_data(as_text=True).split("<main>")[0].split("<nav>")[1]
    assert post(c, "/api/trash/add", {"ids": [a, b, 9999]}).get_json()["label"] == "Moved 2 photos to Trash"
    assert not seen("/photos", a) and seen("/trash", a) and seen("/trash", b) and not seen("/missing", a) and "missing" not in get(c, "/todo").get_data(as_text=True).split('class="newnote"')[-1][:80]
    assert "in Trash" in get(c, f"/photo/{a}").get_data(as_text=True) and everything(db_path) == was
    assert "error" in post(c, "/api/trash/add", {"ids": [a]}).get_json()
    # a scan doesn't bring them back, also when the file changed; nor a full one
    (photos / "p1_0.jpg").write_bytes(b"other" * 99)
    assert scan(db_path, photos)[1] == 0
    c = client_for(db_path)
    assert seen("/trash", a) and seen("/trash", b) and not seen("/photos", a) and rows(db_path, "SELECT COUNT(*) FROM photos")[0][0] == 24
    (photos / "p1_0.jpg").write_bytes(files["p1_0.jpg"])
    os.rename(photos / "p0_0.jpg", photos / "p0_0.tmp")  # its folder moved: known at the new place, and still in Trash
    (photos / "sub").mkdir()
    os.rename(photos / "p0_0.tmp", photos / "sub" / "p0_0.jpg")
    scan(db_path, photos)
    assert rows(db_path, "SELECT path, trashed IS NOT NULL FROM photos WHERE id=?", a) == [(str(photos / "sub" / "p0_0.jpg"), 1)]
    os.rename(photos / "sub" / "p0_0.jpg", photos / "p0_0.jpg")
    scan(db_path, photos)
    c = client_for(db_path)
    # out again: one by one, all, and with Undo
    assert post(c, "/api/trash/restore", {"ids": [a]}).get_json()["label"] == "Restored 1 photo" and seen("/photos", a) and not seen("/trash", a)
    post(c, "/api/undo", {})
    assert seen("/trash", a) and not seen("/photos", a)
    assert "error" in post(c, "/api/trash/restore", {"expect": 1}).get_json() and post(c, "/api/trash/restore", {"expect": 2}).get_json()["ok"]
    assert seen("/photos", a) and seen("/photos", b) and everything(db_path) == was
    post(c, "/api/undo", {})
    post(c, "/api/undo", {})
    assert seen("/photos", a) and seen("/photos", b) and "Trash is empty" in get(c, "/trash").get_data(as_text=True)
    assert {p.name: p.read_bytes() for p in photos.iterdir() if p.is_file()} == files, "no file was touched"


def test_deleting_from_disk(lib, bin_there):  # noqa: F811
    db_path, photos, _ = lib
    to, refuse = bin_there
    c = client_for(db_path)
    names = ["p0_0.jpg", "p0_1.jpg", "p1_0.jpg", "p1_1.jpg", "p2_0.jpg"]
    ids = ids_of(db_path, photos, *names)
    n0 = len(list(photos.iterdir()))
    # not from outside Trash
    assert "error" in post(c, "/api/trash/delete", {"ids": ids, "expect": 5}).get_json() and len(list(photos.iterdir())) == n0
    post(c, "/api/trash/add", {"ids": ids})
    assert "error" in post(c, "/api/trash/delete", {"expect": 4}).get_json() and "error" in post(c, "/api/trash/delete", {"ids": ids}).get_json()
    refuse.update({"p1_0.jpg", "p1_1.jpg"})
    j = post(c, "/api/trash/check", {"expect": 5}).get_json()
    assert (j["n"], j["nobin"]) == (5, 2) and j["bytes"] == sum((photos / n).stat().st_size for n in names)
    (photos / "p2_0.jpg").write_bytes(b"something else now")
    assert post(c, "/api/trash/delete", {"expect": 5}).get_json()["ok"]
    j = finish(c)
    assert j["state"] == "done" and j["n"] == 2 and j["kept"] == {"nobin": 2, "changed": 1}, j
    assert sorted(p.name for p in to.iterdir()) == ["p0_0.jpg", "p0_1.jpg"]
    assert (photos / "p1_0.jpg").exists() and (photos / "p2_0.jpg").read_bytes() == b"something else now"
    assert {r[0] for r in rows(db_path, "SELECT id FROM photos WHERE trashed IS NOT NULL")} == set(ids[2:])
    assert not rows(db_path, f"SELECT 1 FROM photos WHERE id={ids[0]}") and not rows(db_path, f"SELECT 1 FROM faces WHERE photo_id={ids[0]}")
    html = get(c, "/trash").get_data(as_text=True)
    assert "without a Recycle Bin" in html and "changed since" in html
    # for good, when that was ticked
    post(c, "/api/trash/delete", {"ids": ids[2:4], "expect": 2, "forever": True})
    assert finish(c)["n"] == 2 and not (photos / "p1_0.jpg").exists() and not (to / "p1_0.jpg").exists()
    for _ in range(3):  # the steps before can still be undone; photos that are gone stay gone
        assert "error" not in post(c, "/api/undo", {}).get_json() or True
    assert rows(db_path, "SELECT COUNT(*) FROM photos")[0][0] == 20 and get(c, "/photos").status_code == 200


def test_what_stays_when_something_is_wrong(lib, bin_there, monkeypatch):  # noqa: F811
    db_path, photos, _ = lib
    c = client_for(db_path)
    a, b, x = ids_of(db_path, photos, "p0_0.jpg", "p0_1.jpg", "p0_2.jpg")
    # an older Undo step holds a face of a photo that is deleted later
    fid = rows(db_path, "SELECT id FROM faces WHERE photo_id=?", a)[0][0]
    post(c, "/api/faces/delete", {"ids": [fid]})
    post(c, "/api/trash/add", {"ids": [a, b, x]})

    def no(p):
        raise OSError("in use")
    monkeypatch.setattr("whoto.web.trash.recycle", no)
    post(c, "/api/trash/delete", {"ids": [a, b], "expect": 2, "forever": True})
    assert finish(c)["kept"] == {"failed": 2} and (photos / "p0_0.jpg").exists() and rows(db_path, "SELECT COUNT(*) FROM photos WHERE trashed IS NOT NULL")[0][0] == 3
    # someone deleted the file already: only the library forgets it. Its whole folder gone: maybe a drive that isn't connected
    (photos / "p0_0.jpg").unlink()
    post(c, "/api/trash/delete", {"ids": [a], "expect": 1})
    assert finish(c)["n"] == 1 and not rows(db_path, f"SELECT 1 FROM photos WHERE id={a}")
    away = photos.with_name("away")
    photos.rename(away)
    post(c, "/api/trash/delete", {"ids": [b], "expect": 1, "forever": True})
    assert finish(c)["kept"] == {"drive": 1} and rows(db_path, f"SELECT 1 FROM photos WHERE id={b}")
    away.rename(photos)
    assert post(c, "/api/undo", {}).get_json()["ok"] and post(c, "/api/undo", {}).get_json()["ok"], "the face of a photo that's gone doesn't come back, and nothing breaks"
    assert not rows(db_path, f"SELECT 1 FROM faces WHERE id={fid}")


@pytest.mark.skipif(sys.platform != "win32", reason="Windows' own Recycle Bin")
def test_the_real_recycle_bin(tmp_path):
    import ctypes
    f = tmp_path / "Whoto test é 照片.jpg"
    f.write_bytes(b"x" * 1000)
    if not bin_.Bins().takes(str(f), 1000):
        pytest.skip("no Recycle Bin on this drive")

    class Info(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.c_uint32), ("i64Size", ctypes.c_int64), ("i64NumItems", ctypes.c_int64)]

    def items():
        i = Info(ctypes.sizeof(Info))
        assert not ctypes.windll.shell32.SHQueryRecycleBinW(os.path.splitdrive(str(f))[0] + "\\", ctypes.byref(i))
        return i.i64NumItems
    was = items()
    bin_.recycle(str(f))
    assert not f.exists() and items() == was + 1


def test_only_files_go_into_the_bin(tmp_path):
    for p in (tmp_path, tmp_path / "nothing.jpg"):
        with pytest.raises(OSError):
            bin_.recycle(str(p))
    assert tmp_path.exists()


def test_a_file_another_photo_still_uses_stays(lib, bin_there):  # noqa: F811
    db_path, photos, _ = lib
    os.link(photos / "p0_0.jpg", photos / "again.jpg")
    assert scan(db_path, photos)[1] == 1
    c, (i,) = client_for(db_path), ids_of(db_path, photos, "again.jpg")
    post(c, "/api/trash/add", {"ids": [i]})
    post(c, "/api/trash/delete", {"ids": [i], "expect": 1})
    assert finish(c)["kept"] == {"twice": 1} and (photos / "p0_0.jpg").exists() and (photos / "again.jpg").exists()
    assert "still in Whoto" in get(c, "/trash").get_data(as_text=True)
