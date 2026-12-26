"""Similar photos: which shots belong to one moment, and that you decide about them."""
import datetime
import os

import numpy as np
import pytest

import whoto
from conftest import _jpeg, client_for, get, post
from whoto import look
from whoto import moments as M


def near(v, cos, rng):
    """Another row of numbers, this close to v."""
    r = rng.normal(size=len(v))
    r -= (r @ v) * v
    return (cos * v + np.sqrt(1 - cos * cos) * r / np.linalg.norm(r)).astype(np.float32)


def test_which_photos_are_one_moment():
    r = np.random.default_rng(1)
    a, b = np.eye(64, dtype=np.float32)[:2]
    a2 = near(a, .92, r)  # enough for a burst
    V = np.stack([a, a2, near(a2, .97, r), b, a2, a, b])  # b: something else in between; the last two: more than an hour later
    assert M.group([0, 1, 2, 3, 30, 5000, 5001], V) == [[0, 1, 2, 4]]
    assert M.group([0, 60], np.stack([a, near(a, .92, r)])) == [] and M.group([0, 60], np.stack([a, near(a, .96, r)])) == [[0, 1]]
    # each is close to the one before, but the last has nothing to do with the first
    turn = np.stack([np.cos(k * .35) * a + np.sin(k * .35) * b for k in range(8)])
    assert max(len(g) for g in M.group(list(range(8)), turn)) < 6
    assert max(len(g) for g in M.group([k * 100 for k in range(20)], np.stack([a] * 20))) == 7, "not longer than ten minutes"


def test_a_big_library_takes_seconds():
    import time
    r = np.random.default_rng(2)
    V = r.normal(size=(77_000, 768)).astype(np.float16)
    t0 = time.time()
    M.group(np.sort(r.integers(0, 10 ** 6, 77_000)).tolist(), V)
    assert time.time() - t0 < 30


@pytest.fixture
def lib(tmp_path):
    """name -> photo id. a1 a2 a3: a burst; b1 b2: a minute apart; c: alone; x: like a1 but without a date of its own; d: like b1, a paper."""
    path, f = tmp_path / "library.db", tmp_path / "p"
    f.mkdir()
    db = whoto.open_db(path)
    t0, ids, vec = datetime.datetime(2020, 5, 1, 12, 0, 0), {}, {}
    for n, s, own in (("a1", 0, 1), ("a2", 1, 1), ("a3", 3, 1), ("b1", 1000, 1), ("b2", 1060, 1), ("c", 5000, 1), ("x", 2, 0), ("d", 1010, 1)):
        p = f / f"{n}.jpg"
        p.write_bytes(_jpeg((len(ids) * 30, 90, 40)) + n.encode())
        st = p.stat()
        ids[n] = db.execute("INSERT INTO photos(path, mtime, size, width, height, taken, own_date) VALUES(?,?,?,200,150,?,?)",
                            (str(p), st.st_mtime, st.st_size, str(t0 + datetime.timedelta(seconds=s)), own)).lastrowid
        vec[n] = np.eye(8, dtype=np.float16)["abc".index({"x": "a", "d": "b"}.get(n, n[0]))]
    db.commit()
    with look.look_db(path) as con:
        files = look._files(db)
        con.executemany("INSERT INTO look VALUES(?,?,?)", [(ids[n], files[ids[n]], vec[n].tobytes()) for n in ids])
        con.commit()
    look._VECTORS.clear()
    M.find_moments(db, path, {ids["d"]: "document"})
    yield path, db, ids, f
    look._VECTORS.clear()
    db.close()


def groups(db):
    return [([r["id"] for r in g["photos"]], g["seconds"], g["burst"]) for g in M.moments(db)]


def test_groups_of_a_library(lib):
    path, db, ids, f = lib
    A, B = [ids[n] for n in ("a1", "a2", "a3")], [ids["b1"], ids["b2"]]
    assert groups(db) == [(A, 3, True), (B, 60, False)]
    # the same photo twice belongs under The same photo twice: only the one that's kept is here
    db.execute("INSERT INTO copy_pairs VALUES(?,?,0,0,0)", (ids["b1"], ids["b2"]))
    assert groups(db) == [(A, 3, True)]
    db.execute("DELETE FROM copy_pairs")
    db.execute("INSERT INTO photo_kind VALUES(?, 'document')", (ids["b1"],))
    assert groups(db) == [(A, 3, True)]


def test_you_decide(lib):
    path, db, ids, f = lib
    a1, a2, a3, b1, b2 = (ids[n] for n in ("a1", "a2", "a3", "b1", "b2"))
    c = client_for(path)
    html = get(c, "/cleanup/similar").get_data(as_text=True)
    assert html.count('class="clset near"') == 2 and html.count('class="clc keep"') == 5 and 'class="clc out"' not in html, "nothing is chosen for you"
    assert get(c, "/cleanup/similar?show=burst").get_data(as_text=True).count('class="clset near"') == 1
    home = get(c, "/cleanup").get_data(as_text=True)
    assert '<span class="cln">Bursts</span><b>3</b>' in home and '<span class="cln">Similar photos</span><b>2</b>' in home
    assert "<b>3</b> photos you may not need" in home, "one of each group stays, in the estimate too"
    go = lambda keep, trash: post(c, "/api/cleanup/similar", {"keep": keep, "trash": trash}).get_json()
    trashed = lambda: {r[0] for r in db.execute("SELECT id FROM photos WHERE trashed IS NOT NULL")}
    for keep, out in (([], [a1, a2, a3]), ([a1], [a2]), ([a1, a2], [a2, a3]), ([a1], [a2, a3, b1]), ([a1, a2, a3, b1], [b2]), ([ids["c"]], [a1])):
        assert "error" in go(keep, out)
    assert "error" in post(c, "/api/cleanup/trash", {"sets": [[[a1], [a2, a3]]]}).get_json(), "not through the button of the copies"
    assert not trashed()
    # a file to keep must be there, and still be that photo
    os.rename(f / "a1.jpg", f / "a1.away")
    assert "can’t be found" in go([a1], [a2, a3])["error"] and not trashed()
    os.rename(f / "a1.away", f / "a1.jpg")
    assert go([a1, a3], [a2])["label"] == "Moved 1 photo to Trash" and trashed() == {a2} and (f / "a2.jpg").exists()
    assert groups(db) == [([b1, b2], 60, False)], "the two that stay were chosen: not asked again"
    assert go([b1, b2], [])["label"] == "Kept 2 photos" and not groups(db)
    M.find_moments(db, path)
    assert not groups(db) or [ids["d"]] == [i for i in groups(db)[0][0] if i not in (b1, b2)], "also after looking again"
    assert post(c, "/api/undo", {}).get_json()["ok"] and post(c, "/api/undo", {}).get_json()["ok"]
    M.find_moments(db, path, {ids["d"]: "document"})
    assert not trashed() and len(groups(db)) == 2 and not db.execute("SELECT 1 FROM kept_photos").fetchone()


def test_a_photo_counts_once(lib):
    """In a group, and a screenshot too: it takes its space only once."""
    path, db, ids, f = lib
    before = get(client_for(path), "/cleanup").get_data(as_text=True)
    for n in ("a1", "c"):
        db.execute("INSERT INTO photo_kind VALUES(?, 'meme')", (ids[n],))
    db.commit()
    home = get(client_for(path), "/cleanup").get_data(as_text=True)
    assert "<b>3</b> photos you may not need" in before and '<span class="cln">Memes and greeting cards</span><b>2</b>' in home
    assert '<span class="cln">Bursts</span>' in home and "<b>4</b> photos you may not need" in home  # a2 or a3, b1 or b2, a1 and c
