"""Dates, places and captions you change: in the library, and written into the files (with ExifTool, when it's on this computer)."""
import hashlib
import os
import random

import pytest

import whoto
from conftest import client_for, get, post
from whoto import exiftool, metadata as M

needs_tool = pytest.mark.skipif(not exiftool.find(), reason="ExifTool isn't on this computer")
sha = lambda p: hashlib.sha256(open(p, "rb").read()).hexdigest()


def row(db, pid):
    return (tuple(db.execute("SELECT taken FROM photos WHERE id=?", (pid,)).fetchone())
            + tuple(db.execute("SELECT lat, lon, place FROM photo_gps WHERE photo_id=?", (pid,)).fetchone() or (None, None, None)))


def test_changes_in_the_library(library):
    db = whoto.open_db(library[0])
    first = row(db, 1)
    b, n = M.change(db, [1, 2, 999], date=M.parse_date("1998-07", "month"), prec="month", place=(48.85, 2.35, "Paris, France"), caption=" Hi ")
    assert n == 2 and row(db, 1) == ("1998-07-01 00:00:00", 48.85, 2.35, "Paris, France") and M.edit_of(db, 1)["caption"] == "Hi"
    b2, n = M.change(db, [1], shift=-3600)
    assert row(db, 1)[0] == "1998-06-30 23:00:00"
    M.undo(db, b2)
    assert row(db, 1)[0] == "1998-07-01 00:00:00" and M.edit_of(db, 1)["prec"] == "month"
    M.undo(db, b)
    assert row(db, 1) == first and M.edit_of(db, 1) is None
    # as it was: not an edit
    assert M.change(db, [1], date=first[0])[1] == 0 and M.change(db, [1], place=False)[1] == 0
    M.change(db, [1], date="2001-01-01 00:00:00", place=(1, 2, "X"))
    assert M.reset(db, [1, 2])[1] == 1 and row(db, 1) == first and M.edit_of(db, 1) is None
    for bad in ("2019-13-01", "0019-01-01", "hello", ""):
        with pytest.raises(ValueError):
            M.parse_date(bad)
    assert M.parse_date("2019-07-04T12:30") == "2019-07-04 12:30:00"
    db.close()


def test_a_scan_keeps_what_you_changed(library):
    from whoto.scan import _process_photo
    import numpy as np
    db = whoto.open_db(library[0])
    M.change(db, [1], date="2001-02-03 04:05:06", place=(1, 2, "X"))
    path = db.execute("SELECT path FROM photos WHERE id=1").fetchone()[0]
    _process_photo(db, path, 5.0, 10, (150, 200, "2015-05-05 05:05:05", None, np.zeros((0, 4)), np.zeros(0), np.zeros((0, 512), np.float32), []))
    assert row(db, 1) == ("2001-02-03 04:05:06", 1.0, 2.0, "X")
    M.reset(db, [1])
    assert row(db, 1)[0] == "2015-05-05 05:05:05"
    db.close()


def test_going_back_to_the_first_file():
    rng = random.Random(1)
    blob = lambda n: bytes(rng.randrange(256) for _ in range(n))
    a, b, c = blob(20000), blob(30000), blob(500)
    for old, new in ((a + b, a + c + b), (a + c + b, a + b), (a, a), (a + b, b + a), (b"", a), (a, b""), (a[:100] + b, a[:90] + c + b[:9000] + c + b[9000:])):
        d = M.make_delta(old, new)
        assert M.apply_delta(new, d) == old
    assert len(M.make_delta(a + c + b, a + b)) < 1500


def picture(path, fmt, exif=True):
    """A file as a camera makes it: a date, a place, a camera, and something at the end that Whoto doesn't know."""
    from PIL import Image
    im = Image.effect_noise((320, 240), 60).convert("RGB")
    ex = Image.Exif()
    if exif:
        ex[0x010F], ex[0x0110] = "Maker", "Model 1"
        ex.get_ifd(0x8769).update({0x9003: "2015:06:07 08:09:10", 0x9004: "2015:06:07 08:09:10", 0x9011: "+02:00", 0x927C: b"secret of the maker" * 20})
        ex.get_ifd(0x8825).update({1: "S", 2: (33.0, 52.0, 0.0), 3: "E", 4: (151.0, 12.0, 0.0), 29: "2015:06:07"})
    im.save(path, fmt, exif=ex)
    if fmt == "JPEG":
        with open(path, "ab") as f:
            f.write(b"a short film after the picture" * 50)


@needs_tool
@pytest.mark.parametrize("ext, fmt", [("jpg", "JPEG"), ("png", "PNG"), ("tif", "TIFF"), ("webp", "WEBP")])
@pytest.mark.parametrize("exif", [True, False])
def test_written_into_the_file_and_back(tmp_path, ext, fmt, exif):
    from PIL import Image
    from whoto.places import read_gps
    path = tmp_path / f"été 照片 {ext}.{ext}"
    picture(path, fmt, exif)
    os.utime(path, (1.5e9, 1.4e9))
    first, pixels = sha(path), Image.open(path).convert("RGB").tobytes()
    db = whoto.open_db(tmp_path / "l.db")
    st = os.stat(path)
    db.execute("INSERT INTO photos(id, path, mtime, size, taken) VALUES(1,?,?,?,?)", (str(path), st.st_mtime, st.st_size, "2015-06-07 08:09:10"))
    M.change(db, [1], date="1998-07-04 12:30:00", place=(48.8566, -2.3522, "X"), caption="Été chez Zoë 海边\nline 2 \\n")
    db.commit()
    assert M.pending(M.edit_of(db, 1))
    assert M.write_all(db, [1]) == (1, [])
    assert not M.pending(M.edit_of(db, 1)) and sha(path) != first and os.listdir(tmp_path).count(path.name) == 1
    assert not [f for f in os.listdir(tmp_path) if f.startswith("._")]
    with Image.open(path) as im:
        ex = im.getexif()
        assert im.convert("RGB").tobytes() == pixels and ex.get_ifd(0x8769)[0x9003] == "1998:07:04 12:30:00" and 0x9011 not in ex.get_ifd(0x8769)
        if exif:
            assert ex[0x0110] == "Model 1"
            if ext != "tif":  # (Pillow doesn't write it there)
                assert ex.get_ifd(0x8769)[0x927C] == b"secret of the maker" * 20
    assert read_gps(path) == (48.8566, -2.3522)
    s = os.stat(path)
    assert s.st_mtime == 1.4e9 and tuple(db.execute("SELECT mtime, size FROM photos").fetchone()) == (1.4e9, s.st_size)  # a scan has nothing to do
    with exiftool.ExifTool() as t:
        d = t.read(str(path), "ImageDescription", "Description", "DateCreated")
        assert d["IFD0:ImageDescription"] == d["XMP-dc:Description"] == "Été chez Zoë 海边\nline 2 \\n"
        # changed once more, only a year known, the place taken away: still from the first file
        M.change(db, [1], date="1950-01-01 00:00:00", prec="year", place=False, caption="")
        assert M.write(db, t, 1) is None and read_gps(path) is None
        d = t.read(str(path), "all")
        assert d["ExifIFD:DateTimeOriginal"] == "1950:01:01 00:00:00" and str(d["XMP-photoshop:DateCreated"]) == "1950" and "XMP-dc:Description" not in d
        # back to the first: the same file to the last bit
        M.reset(db, [1])
        assert M.pending(M.edit_of(db, 1)) and M.write(db, t, 1) is None
    assert sha(path) == first and M.edit_of(db, 1) is None and not db.execute("SELECT 1 FROM file_originals").fetchone()
    db.close()


@needs_tool
def test_what_can_go_wrong_leaves_the_file_alone(tmp_path):
    db = whoto.open_db(tmp_path / "l.db")
    paths = {1: tmp_path / "a.bmp", 2: tmp_path / "gone.jpg", 3: tmp_path / "broken.jpg", 4: tmp_path / "c.jpg"}
    picture(paths[1], "BMP")
    paths[3].write_bytes(b"not a photo")
    picture(paths[4], "JPEG")
    for i, p in paths.items():
        db.execute("INSERT INTO photos(id, path, mtime, size, taken) VALUES(?,?,1,1,'2015-06-07 08:09:10')", (i, str(p)))
    M.change(db, paths, date="1998-07-04 12:30:00")
    before = {i: sha(p) for i, p in paths.items() if p.exists()}
    ok, bad = M.write_all(db, list(paths))
    assert ok == 1 and [i for i, _ in bad] == [1, 2, 3] and all(sha(paths[i]) == before[i] for i in (1, 3))
    # changed by another program afterwards: not put back over it, and a new change is made on top
    with open(paths[4], "ab") as f:
        f.write(b"!")
    now = sha(paths[4])
    M.reset(db, [4])
    ok, bad = M.write_all(db, [4])
    assert ok == 0 and "Another program" in bad[0][1] and sha(paths[4]) == now
    M.change(db, [4], date="1999-01-01 00:00:00")
    assert M.write_all(db, [4]) == (1, []) and open(paths[4], "rb").read().endswith(b"!")
    M.reset(db, [4])
    assert M.write_all(db, [4]) == (1, []) and sha(paths[4]) == now
    assert sorted(os.listdir(tmp_path)) == sorted(["a.bmp", "broken.jpg", "c.jpg"] + [f for f in os.listdir(tmp_path) if f.startswith("l.db")])
    db.close()


def test_the_pages(library, monkeypatch):
    app = whoto.create_app(str(library[0]))
    c, started = app.test_client(), []
    monkeypatch.setattr("whoto.web.meta.threading.Thread", lambda target, args, daemon: type("T", (), {"start": lambda s: started.append(args[0]) if target.__name__ == "run" else None})())  # (the places are read in the background too)
    j = post(c, "/api/meta/get", {"ids": [1]}).get_json()
    first = j["photos"][0]
    assert j["n"] == 1 and first["taken"] == "2010-06-01 12:00:00" and not first["edited"]
    for bad in ({}, {"date": {"set": "2010-99-99"}}, {"place": {"lat": 99, "lon": 0}}, {"place": {"lat": "x"}}, {"date": {"shift": "a"}}, {"date": {"set": "2010-06-01 12:00:00"}}):
        assert "error" in post(c, "/api/meta/set", {"ids": [1], **bad}).get_json(), bad
    assert post(c, "/api/meta/set", {"ids": [1, 2], "date": {"shift": 86400}, "caption": "At 100% <b>fun</b>"}).get_json()["label"] == "Changed the details of 2 photos"
    assert [p["taken"] for p in post(c, "/api/meta/get", {"ids": [1, 2]}).get_json()["photos"]] == ["2010-06-02 12:00:00", "2011-06-02 12:00:00"]
    text = lambda u: get(c, u).get_data(as_text=True).split("<main>")[1].split("</main>")[0]
    assert text("/photos?show=100%25").count("data-view=") == 2 and "&lt;b&gt;fun" in text("/photo/1") and "Changed by you" in text("/photo/1")
    assert text("/edits").count('class="erow"') == 2 and "Write into 2 photo files" in text("/edits")
    post(c, "/api/meta/set", {"ids": [1], "date": {"set": "1998", "prec": "year"}, "write": True})
    assert "About 1998" in text("/photo/1") and get(c, "/api/photo/1").get_json()["about"] == "About 1998" and started == [[1]]
    post(c, "/api/undo", {})
    post(c, "/api/undo", {})
    assert post(c, "/api/meta/get", {"ids": [1]}).get_json()["photos"][0] == first and 'class="erow"' not in text("/edits")
    post(c, "/api/meta/set", {"ids": [1], "caption": "x"})
    assert "ok" in post(c, "/api/meta/reset", {"ids": [1]}).get_json() and "error" in post(c, "/api/meta/reset", {"ids": [1]}).get_json()


def test_finding_a_place(library, monkeypatch):
    import numpy as np
    from whoto import places
    monkeypatch.setitem(places._GAZ, "v", {"names": ["Paris, Texas, United States", "Paris, France"], "pop": np.array([25000, 2100000]), "lat": np.array([33.6, 48.85]), "lon": np.array([-95.5, 2.35])})
    monkeypatch.setitem(places._GAZ, "w", ["paris, texas, united states,paris,", "paris, france,paris,巴黎"])
    db = whoto.open_db(library[0])
    M.change(db, [1, 2], place=(1.0, 2.0, "My Paris, Home"))
    find = lambda q: [(r[0], r[3]) for r in M.find_place(db, q, "")]
    assert find("paris") == [("My Paris, Home", 2), ("Paris, France", 0), ("Paris, Texas, United States", 0)]
    assert find("巴黎") == [("Paris, France", 0)] and find("") == [] and M.find_place(db, "48.5, -2.25", "")[0][1:3] == [48.5, -2.25]
    db.close()
