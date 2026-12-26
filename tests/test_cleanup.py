"""Clean up: finding the same photo twice, and what moves to the one that's kept."""
import os
import re
import shutil
import time

import cv2
import numpy as np
import pytest

import whoto
from conftest import client_for, get, post
from whoto import copies as C
from whoto import look


def picture(seed, w=1200, h=900):
    r = np.random.default_rng(seed)
    im = cv2.resize(r.integers(0, 255, (9, 12, 3), np.uint8), (w, h), interpolation=cv2.INTER_CUBIC)
    return im


def save(path, im, q=92):
    path.write_bytes(cv2.imencode(".jpg", im, [cv2.IMWRITE_JPEG_QUALITY, q])[1].tobytes())


@pytest.fixture
def lib(tmp_path):
    """name -> photo id: a, its identical copy a2, a smaller one a3; b and b2, the same scene with one part different; c, alone."""
    db = whoto.open_db(tmp_path / "library.db")
    f, ids, vec = tmp_path / "p", {}, {}
    f.mkdir()
    a, b = picture(1), picture(2)
    save(f / "a.jpg", a)
    shutil.copy(f / "a.jpg", f / "a2.jpg")
    save(f / "a3.jpg", cv2.resize(a, (400, 300), interpolation=cv2.INTER_AREA), 70)
    save(f / "b.jpg", b)
    b2 = b.copy()
    b2[400:500, 500:640] = 255 - b2[400:500, 500:640]
    save(f / "b2.jpg", b2)
    save(f / "c.jpg", picture(3))
    for n in ("a", "a2", "a3", "b", "b2", "c"):
        p = f / f"{n}.jpg"
        h, w = cv2.imread(str(p)).shape[:2]
        st = p.stat()
        own = 0 if n == "a" else 1
        ids[n] = db.execute("INSERT INTO photos(path, mtime, size, width, height, taken, own_date, nfaces) VALUES(?,?,?,?,?,?,?,1)",
                            (str(p), st.st_mtime, st.st_size, w, h, "2020-01-01 12:00:00" if n[0] == "a" else "2021-01-01 12:00:00", own)).lastrowid
        vec[n] = np.eye(8, dtype=np.float16)["abc".index(n[0])]
    db.commit()
    with look.look_db(tmp_path / "library.db") as con:
        files = look._files(db)
        con.executemany("INSERT INTO look VALUES(?,?,?)", [(ids[n], files[ids[n]], vec[n].tobytes()) for n in ids])
        con.commit()
    look._VECTORS.clear()
    yield tmp_path / "library.db", db, ids, f
    look._VECTORS.clear()
    db.close()


def sets(db):
    return [(k["id"], [(r["id"], how) for r, how in e]) for k, e in C.copy_sets(db)]


def test_finding_copies(lib):
    path, db, ids, _ = lib
    assert C.find_copies(db, path)
    l = sets(db)
    assert len(l) == 1 and l[0][0] in (ids["a"], ids["a2"])
    other = ids["a"] + ids["a2"] - l[0][0]
    assert l[0][1] == [(other, "same"), (ids["a3"], "small")], "b and b2 differ in one place: two shots"
    assert db.execute("SELECT worst FROM copy_pairs WHERE a=? AND b=?", (ids["b"], ids["b2"])).fetchone()[0] > C.WORST
    # again: nothing is read twice, and stopping keeps what was found
    assert C.find_copies(db, path) and sets(db) == l
    assert C.find_copies(db, path, stop=lambda: True) is False and sets(db) == l
    # papers only when the file is the same
    db.execute("DELETE FROM copy_pairs")
    C.find_copies(db, path, kinds={ids["a3"]: "document", ids["a"]: "document"})
    assert sets(db) == [(l[0][0], [(other, "same")])]


def test_different_times_are_different_photos():
    p = lambda t, w=4000, h=3000: (w, h, t)
    assert C.may_be_same(p(0), p(1, 800, 600)) and C.may_be_same(p(0), p(None)) and C.may_be_same(p(0), p(7200)) and C.may_be_same(p(0), p(5, 3000, 4000)) is False
    assert not C.may_be_same(p(0), p(5)) and not C.may_be_same(p(0), p(90000)) and not C.may_be_same(p(0), p(0, 1000, 1000)) and not C.may_be_same(p(0), (None, 1, 0))


def test_a_changed_file_is_not_the_same(lib):
    path, db, ids, f = lib
    (f / "a2.jpg").write_bytes(b"x" * 10)
    C.find_copies(db, path)
    assert ids["a2"] not in {i for k, e in sets(db) for i in (k, *(x[0] for x in e))}


def test_identical_means_all_of_the_file(lib, monkeypatch):
    """Two files that only differ between the parts that are looked at first are never called identical."""
    path, db, ids, f = lib
    data = bytes(np.random.default_rng(5).integers(0, 256, 600_000, np.uint8))
    other = bytearray(data)
    other[150_000] ^= 1
    new = []
    for n, x in (("x", data), ("y", bytes(other)), ("z", data)):
        (f / f"{n}.jpg").write_bytes(x)
        st = (f / f"{n}.jpg").stat()
        new.append(db.execute("INSERT INTO photos(path, mtime, size, width, height) VALUES(?,?,?,100,100)", (str(f / f"{n}.jpg"), st.st_mtime, st.st_size)).lastrowid)
    db.commit()
    x, y, z = new
    assert C._file_mark(f / "x.jpg", len(data)) == C._file_mark(f / "y.jpg", len(data))
    C.find_copies(db, path)
    same = lambda: {(a, b) for a, b in db.execute(C.SAME) if a in new}
    assert same() == {(x, z)}
    # whole files are read once, and again only when they changed
    read = []
    monkeypatch.setattr(C, "_file_sum", lambda p, *a, was=C._file_sum: read.append(p) or was(p, *a))
    C.find_copies(db, path)
    assert not read and same() == {(x, z)}
    (f / "z.jpg").write_bytes(bytes(other))
    db.execute("UPDATE photos SET mtime=mtime+10 WHERE id=?", (z,))  # as a scan does
    assert not same(), "what was known about the file before doesn't count any more"
    st = (f / "z.jpg").stat()
    db.execute("UPDATE photos SET mtime=? WHERE id=?", (st.st_mtime + 10, z))
    C.find_copies(db, path)
    assert read == [str(f / "z.jpg")] and not same(), "not the file that was scanned"
    db.execute("UPDATE photos SET mtime=? WHERE id=?", (st.st_mtime, z))
    C.find_copies(db, path)
    assert same() == {(y, z)}


def test_pairs_of_an_older_version_are_checked_first(lib):
    """Older versions called files identical after looking at parts of them: those aren't suggested until they're compared whole."""
    path, db, ids, _ = lib
    db.execute("INSERT INTO copy_pairs VALUES(?,?,1,0,0)", (ids["b"], ids["b2"]))
    db.execute("INSERT INTO meta VALUES('copies_seen', ?)", (f"6,{ids['c']}",))
    db.commit()
    assert not sets(db)
    assert "<span>Look for copies" in get(client_for(path), "/cleanup").get_data(as_text=True)
    C.find_copies(db, path)
    assert ids["b"] not in {i for k, e in sets(db) for i in (k, *(x[0] for x in e))}


def test_moving_copies_to_trash(lib):
    path, db, ids, f = lib
    for n, pid in (("a", 1), ("a2", 2), ("a3", 3)):
        db.execute("INSERT INTO persons(id, name, locked) VALUES(?,?,1)", (pid, f"P{pid}"))
        db.execute("INSERT INTO faces(id, photo_id, x1, y1, x2, y2, score, px, turn, person_id, pinned) VALUES(?,?,.3,.3,.6,.7,.9,99,9,?,?)", (pid, ids[n], pid, int(n == "a3")))
        db.execute("INSERT INTO face_blobs(id, emb, thumb) VALUES(?,?,?)", (pid, np.ones(512, np.float16).tobytes(), b""))
    db.execute("INSERT INTO photo_gps(photo_id, lat, lon, place) VALUES(?, 1, 2, 'X')", (ids["a3"],))
    db.commit()
    whoto.metadata.change(db, [ids["a3"]], caption="Hello")
    db.commit()
    C.find_copies(db, path)
    c = client_for(path)
    keep, extra = sets(db)[0][0], [i for i, _ in sets(db)[0][1]]
    html = get(c, "/cleanup/copies").get_data(as_text=True)
    assert html.count('class="clset"') == 1 and html.count('class="clc out"') == 1 and "Move 1 identical file to Trash" in html, "only the identical file is marked"
    assert get(c, "/cleanup/copies?show=small").get_data(as_text=True).count('class="clc out"') == 0
    bad = lambda b: "error" in post(c, "/api/cleanup/trash", b).get_json()
    assert bad({"sets": [[[], extra]]}) and bad({"sets": [[[keep], [ids["c"]]]]}) and bad({"sets": [[[keep], [keep]]]}) and bad({"how": "all", "expect": 2}) and bad({"how": "small", "expect": 1}) and bad({"how": "same", "expect": 5}) and bad({"sets": []})
    before = [tuple(r) for r in db.execute("SELECT id, person_id, pinned FROM faces ORDER BY id")]
    r = post(c, "/api/cleanup/trash", {"sets": [[[keep], extra]]}).get_json()
    assert r["label"] == "Moved 2 photos to Trash" and r["lost"] == 0
    gone = {x[0] for x in db.execute("SELECT id FROM photos WHERE trashed IS NOT NULL AND missing_since IS NOT NULL")}
    assert gone == set(extra) and all((f / f"{n}.jpg").exists() for n in ("a", "a2", "a3"))
    assert tuple(db.execute("SELECT person_id, pinned FROM faces WHERE photo_id=?", (keep,)).fetchone()) == (3, 1), "the confirmed name moves"
    assert whoto.metadata.edit_of(db, keep)["caption"] == "Hello" and db.execute("SELECT place FROM photo_gps WHERE photo_id=?", (keep,)).fetchone()[0] == "X"
    assert "No copies found" in get(c, "/cleanup/copies").get_data(as_text=True)
    post(c, "/api/undo", {})
    assert not db.execute("SELECT 1 FROM photos WHERE trashed IS NOT NULL").fetchone()
    assert [tuple(r) for r in db.execute("SELECT id, person_id, pinned FROM faces ORDER BY id")] == before
    assert whoto.metadata.edit_of(db, keep) is None and not db.execute("SELECT 1 FROM photo_gps WHERE photo_id=? AND lat IS NOT NULL", (keep,)).fetchone()


def test_instructions_that_contradict_each_other_move_nothing(lib):
    """Each keeps one photo, but another one: together they'd take all three."""
    path, db, ids, _ = lib
    C.find_copies(db, path)
    c = client_for(path)
    a, a2, a3 = ids["a"], ids["a2"], ids["a3"]
    send = lambda *s: post(c, "/api/cleanup/trash", {"sets": s, "sure": True}).get_json()
    for s in ([[[a], [a2]], [[a2], [a3]], [[a3], [a]]], [[[a], [a2, a3]], [[a2], [a]]], [[[a], [a2]], [[a3], [a]]], [[[a], [a2]], [[a], [a3]]], [[[a], []], [[a2], [a]]]):
        assert "error" in send(*s), s
        assert not db.execute("SELECT 1 FROM photos WHERE trashed IS NOT NULL").fetchone() and not db.execute("SELECT 1 FROM undo").fetchone()
    assert send([[a], [a2, a2]])["label"] == "Moved 1 photo to Trash"
    assert "error" in send([[a2], [a]]) and "error" in send([[a2], [a3]]), "an old page: a2 is gone already"
    assert db.execute("SELECT COUNT(*) FROM photos WHERE trashed IS NOT NULL").fetchone()[0] == 1


def test_two_pages_at_the_same_time_leave_one(lib):
    import threading
    path, db, ids, _ = lib
    C.find_copies(db, path)
    app, a, a2, a3 = client_for(path).application, ids["a"], ids["a2"], ids["a3"]
    for _ in range(5):
        go, got = threading.Barrier(3), []

        def one(k, out):
            c = app.test_client()
            c.get("/cleanup/copies")
            go.wait()
            got.append(post(c, "/api/cleanup/trash", {"sets": [[[k], out]]}).get_json())
        l = [threading.Thread(target=one, args=x) for x in ((a, [a2, a3]), (a2, [a, a3]), (a3, [a, a2]))]
        [t.start() for t in l]
        [t.join() for t in l]
        assert sorted("ok" in j for j in got) == [False, False, True]
        assert db.execute("SELECT COUNT(*) FROM photos WHERE trashed IS NULL AND id IN (?,?,?)", (a, a2, a3)).fetchone()[0] == 1
        post(app.test_client(), "/api/undo", {})


def test_a_mark_only_counts_while_its_still_about_the_same(lib):
    path, db, ids, _ = lib
    C.find_copies(db, path)
    c = client_for(path)
    keep = sets(db)[0][0]
    team = [ids[n] for n in ("a", "a2", "a3")]
    v = "{}-{}".format(*db.execute("SELECT size, mtime FROM photos WHERE id=?", (keep,)).fetchone())
    assert f'data-id="{keep}"' in (html := get(c, "/cleanup/copies?show=same").get_data(as_text=True)) and f'data-v="{v}" data-p="0"' in html
    assert f'data-g="{",".join(map(str, team))}"' in html, "the whole group, also on a tab that shows a part of it"

    other, g = next(i for i in team[:2] if i != keep), ",".join(map(str, team))

    def went(*mark):
        """What goes when the suggested keeper was marked like this, and you kept its copy."""
        post(c, "/api/cleanup/trash", {"how": "same", "expect": 1, "mine": {keep: list(mark), other: "keep"}, "sure": True})
        r = [x[0] for x in db.execute("SELECT id FROM photos WHERE trashed IS NOT NULL")]
        if r:
            post(c, "/api/undo", {})
        return r
    assert went("out", v, 0, g) == [keep] and went("out", v, 0, f"{keep},{other}") == [keep]
    for bad in (("out", "1-1.0", 0, g), ("out", v, 0, f"{keep},98,99"), ("out",), ("out", v, 0, None), ("out", v, "x", g), ("pick", v, 0, g)):
        assert went(*bad) == [], bad


def test_a_backup_put_back_ends_what_was_marked(lib):
    from whoto.backups import make_backup, put_back
    path, db, ids, _ = lib
    C.find_copies(db, path)
    lib_of = lambda: re.search(r'data-lib="([^"]*)"', get(client_for(path), "/cleanup/copies").get_data(as_text=True))[1]
    was, b = lib_of(), make_backup(path, "test")
    assert "." not in was
    put_back(path, b)
    first = lib_of()
    assert first.startswith(was + ".")
    put_back(path, b)
    assert lib_of() not in (was, first)


def test_the_kept_file_must_be_there(lib):
    path, db, ids, f = lib
    C.find_copies(db, path)
    c = client_for(path)
    keep = sets(db)[0][0]
    (f / ("a.jpg" if keep == ids["a"] else "a2.jpg")).unlink()
    assert "can’t be found" in post(c, "/api/cleanup/trash", {"how": "same", "expect": 1}).get_json()["error"]
    (f / ("a.jpg" if keep == ids["a"] else "a2.jpg")).write_bytes(b"something else")  # there, but not that photo any more
    assert "changed" in post(c, "/api/cleanup/trash", {"how": "same", "expect": 1}).get_json()["error"]
    assert not db.execute("SELECT 1 FROM photos WHERE trashed IS NOT NULL").fetchone()


def test_what_you_chose_counts(lib):
    path, db, ids, _ = lib
    C.find_copies(db, path)
    c = client_for(path)
    a, a2, a3 = ids["a"], ids["a2"], ids["a3"]
    out = lambda i: ["out", "{}-{}".format(*db.execute("SELECT size, mtime FROM photos WHERE id=?", (i,)).fetchone()), 0, f"{a},{a2},{a3}"]
    assert "ok" in post(c, "/api/cleanup/trash", {"how": "same", "expect": 1, "mine": {a: "keep", a2: out(a2)}}).get_json()
    assert [r[0] for r in db.execute("SELECT id FROM photos WHERE trashed IS NOT NULL")] == [a2]
    post(c, "/api/undo", {})
    # what you keep is kept, and never both of them go
    assert "error" in post(c, "/api/cleanup/trash", {"how": "same", "expect": 1, "mine": {a: "keep", a2: "keep"}}).get_json()
    assert post(c, "/api/cleanup/trash", {"how": "same", "expect": 1, "mine": {a: out(a), a2: out(a2)}}).get_json()["label"] == "Moved 1 photo to Trash"
    assert not db.execute("SELECT 1 FROM photos WHERE id=? AND trashed IS NOT NULL", (a3,)).fetchone(), "a smaller copy never goes on its own"
    post(c, "/api/undo", {})
    assert "ok" in post(c, "/api/cleanup/apart", {"ids": [a, a2, a3]}).get_json() and not sets(db)
    post(c, "/api/undo", {})
    assert sets(db)


def test_the_pages_and_the_job(lib):
    path, db, ids, _ = lib
    c = client_for(path)
    assert "Look for copies" in get(c, "/cleanup").get_data(as_text=True) and "/cleanup" in get(c, "/todo").get_data(as_text=True)
    post(c, "/api/cleanup/find", {})
    for _ in range(200):
        j = get(c, "/api/cleanup/status").get_json()
        if j["state"] != "running":
            break
        time.sleep(.05)
    assert j["state"] == "done" and j["text"] == "Found 2 extra copies"
    html = get(c, "/cleanup").get_data(as_text=True)
    assert "Start reviewing" in html and "<span>Look again" not in html and "Look for copies" not in html
    assert "<b>3</b> photos you may not need" in html, "two copies of a, and one of b and b2 (two shots of the same moment)"
    post(c, "/api/kind", {"ids": [ids["c"]], "kind": "receipt"})


def test_why_a_copy_is_kept():
    """Only what decided it, and only when it's true of all of them."""
    from whoto.copies import why_kept
    r = lambda i, path="/p/a.jpg", w=4000, h=3000, own=1, lat=1.0, size=5: {"id": i, "path": path, "width": w, "height": h, "own_date": own, "lat": lat, "size": size}
    assert why_kept(r(1), [r(2, w=800, h=600)]) == ["most pixels"]
    assert why_kept(r(1), [r(2, path="/p/cache/a.jpg")]) == ["not in a thumbnail folder"]
    assert why_kept(r(1), [r(2, own=0), r(3, own=0)]) == ["has its own date"]
    assert why_kept(r(1), [r(2, lat=None)]) == ["has its place"] and why_kept(r(1), [r(2, size=4)]) == ["largest file"]
    assert why_kept(r(1), [r(2, path="/p/long/a.jpg")]) == []  # the same file twice: one is as good as the other
    assert why_kept(r(1), [r(2, w=800), r(3, own=0)]) == []


def test_one_file_that_is_there_twice_is_no_copy(lib):
    """Another path to the same file: deleting "the copy" would delete the photo."""
    db_path, db, ids, f = lib
    (f / "a2.jpg").unlink()
    os.link(f / "a.jpg", f / "a2.jpg")
    db.execute("UPDATE photos SET mtime=? WHERE id=?", ((f / "a2.jpg").stat().st_mtime, ids["a2"]))
    db.commit()
    C.find_copies(db, db_path)
    assert not any({ids["a"], ids["a2"]} <= {k, *(i for i, _ in e)} for k, e in sets(db))
    # found by an older version: still not moved
    db.execute("DELETE FROM copy_pairs")
    db.execute("INSERT INTO copy_pairs VALUES(?,?,0,0,0)", (ids["a"], ids["a2"]))
    db.commit()
    c = client_for(db_path)
    r = post(c, "/api/cleanup/trash", {"sets": [[[ids["a"]], [ids["a2"]]]]}).get_json()
    assert "one file" in r["error"] and not db.execute("SELECT 1 FROM photos WHERE trashed IS NOT NULL").fetchone()
