"""Favourite photos: the star, what it protects, and that nothing loses it."""
import re
import shutil
from pathlib import Path

import pytest

import whoto
from conftest import client_for, get, post
from test_cleanup import lib  # noqa: F401  (a fixture)
from whoto import albums as A
from whoto import copies as C


def star(c, ids, on=True):
    return post(c, "/api/photos/favorite", {"ids": ids, "favorite": on}).get_json()


def stars(db):
    return [r[0] for r in db.execute("SELECT id FROM photos WHERE favorite=1 ORDER BY id")]


@pytest.fixture
def opened(library):
    db = whoto.open_db(library[0])
    yield library[0], db, client_for(library[0])
    db.close()


def test_the_star(opened):
    path, db, c = opened
    r = star(c, [1, 2, 2])
    assert r["n"] == 2 and r["label"] == "Added 2 photos to Favourites" and stars(db) == [1, 2]
    assert star(c, [1])["n"] == 0 and star(c, [1, 3])["label"] == "Added to Favourites", "asking twice changes nothing"
    since = db.execute("SELECT favorited_at FROM photos WHERE id=1").fetchone()[0]
    assert since and star(c, [1], False)["n"] == 1 and stars(db) == [2, 3]
    post(c, "/api/undo", {})
    assert stars(db) == [1, 2, 3] and db.execute("SELECT favorited_at FROM photos WHERE id=1").fetchone()[0] == since
    for bad in ({"ids": [1]}, {"ids": [1], "favorite": "yes"}, {"ids": ["1"], "favorite": True}, {"ids": [], "favorite": True}, {"favorite": True}):
        assert "error" in post(c, "/api/photos/favorite", bad).get_json()
    assert "error" in star(c, [99999]) and stars(db) == [1, 2, 3]
    assert post(c, "/api/photos/marks", {"ids": [1, 2, 9]}).get_json()["favs"] == 2
    assert get(c, "/api/photo/1").get_json()["favorite"] is True and get(c, "/api/photo/9").get_json()["favorite"] is False


def test_many_at_once(opened):
    path, db, c = opened
    db.executemany("INSERT INTO photos(path, mtime, size, width, height, taken) VALUES(?,1,1,9,9,'2020-01-01 00:00:00')", [(f"/x/{i}.jpg",) for i in range(700)])
    db.commit()
    ids = [r[0] for r in db.execute("SELECT id FROM photos")]
    n = db.execute("SELECT COUNT(*) FROM undo").fetchone()[0]
    assert star(c, ids)["n"] == len(ids) and db.execute("SELECT COUNT(*) FROM undo").fetchone()[0] == n + 1
    post(c, "/api/undo", {})
    assert not stars(db)


def test_the_page_and_the_filter(opened):
    path, db, c = opened
    assert "No favourites yet" in get(c, "/photos?favorite=1").get_data(as_text=True)
    star(c, [5])
    star(c, [2])
    db.execute("UPDATE photos SET favorited_at='2024-01-01 00:00:00' WHERE id=5")
    db.execute("UPDATE photos SET favorited_at='2023-01-01 00:00:00' WHERE id=2")
    db.commit()
    shown = lambda u: [int(x) for x in re.findall(r'data-view="(\d+)"', get(c, u).get_data(as_text=True))]
    assert set(shown("/photos?favorite=1")) == {2, 5} and shown("/photos?favorite=1&sort=starred") == [5, 2]
    assert len(shown("/photos?sort=starred")) == 24, "that order is only for favourites"
    html = get(c, "/photos").get_data(as_text=True)
    assert html.count('class="pstar on"') == 2 and "<h1>Photos</h1>" in html and '<h1>Favourites</h1>' in get(c, "/photos?favorite=1").get_data(as_text=True)
    j = get(c, "/api/photos/facets?favorite=1").get_json()
    assert j["total"] == 2 and j["favorite"] == {"1": 2} and j["caption"]["no"] == 2
    for v in ("as=calendar", "as=map", "when=2014"):
        assert get(c, "/photos?favorite=1&" + v).status_code == 200


def test_favourite_people_are_something_else(family_library):
    path, ids = family_library
    c, db = client_for(path), whoto.open_db(path)
    post(c, f"/api/person/{ids['A']}/fav", {"fav": True})
    assert not stars(db)
    star(c, [1])
    assert [r[0] for r in db.execute("SELECT id FROM persons WHERE fav=1")] in ([ids["A"]], [])
    db.close()


def test_going_away_asks_first(opened):
    path, db, c = opened
    star(c, [1, 2])
    trashed = lambda: [r[0] for r in db.execute("SELECT id FROM photos WHERE trashed IS NOT NULL ORDER BY id")]
    r = post(c, "/api/trash/add", {"ids": [1, 2, 3]}).get_json()
    assert r["ask"]["favs"] == 2 and r["ask"]["n"] == 3 and "ok" not in r and not trashed()
    assert "ok" in post(c, "/api/trash/add", {"ids": [3]}).get_json(), "others go without a question"
    assert "ok" in post(c, "/api/trash/add", {"ids": [1, 2], "sure": True}).get_json() and trashed() == [1, 2, 3]
    assert 'data-view="1"' not in get(c, "/photos?favorite=1").get_data(as_text=True) and stars(db) == [1, 2]
    assert post(c, "/api/trash/check", {"ids": [1, 3]}).get_json()["stars"] == 1
    assert "ok" in post(c, "/api/trash/restore", {"ids": [1, 2]}).get_json()
    assert 'data-view="1"' in get(c, "/photos?favorite=1").get_data(as_text=True)
    # missing photos, and a folder that's taken out
    db.execute("UPDATE photos SET missing_since='2025-01-01' WHERE id IN (1, 4)")
    db.commit()
    r = post(c, "/api/missing/forget", {"expect": 2, "folder": None}).get_json()
    assert r["ask"]["favs"] == 1 and r["ask"]["n"] == 2 and r["ask"]["forever"] and db.execute("SELECT 1 FROM photos WHERE id=1").fetchone()
    folder = str((path.parent / "photos").resolve())
    whoto.save_roots(db, {folder: {"scanned": None}})
    db.execute("UPDATE photos SET path=REPLACE(path, ?, ?)", (str(path.parent / "photos"), folder))
    db.commit()
    n = db.execute("SELECT COUNT(*) FROM photos").fetchone()[0]
    assert post(c, "/api/folders/remove", {"path": folder, "expect": n}).get_json()["ask"]["favs"] == 2
    assert db.execute("SELECT COUNT(*) FROM photos").fetchone()[0] == n
    assert "ok" in post(c, "/api/missing/forget", {"expect": 2, "folder": None, "sure": True}).get_json() and stars(db) == [2]


def test_clean_up_leaves_favourites_alone(lib):  # noqa: F811
    path, db, ids, f = lib
    C.find_copies(db, path)
    c = client_for(path)
    a, a2, a3 = ids["a"], ids["a2"], ids["a3"]
    keep = C.copy_sets(db)[0][0]["id"]
    other = a + a2 - keep
    big = lambda: re.search(r'clbig">([^<]*)', get(c, "/cleanup").get_data(as_text=True))
    assert "<b>2</b> photos you may not need" in get(c, "/cleanup").get_data(as_text=True)
    # the smaller copy: the best one stays too, and only the identical file goes
    star(c, [a3])
    s = C.copy_sets(db, A.protected(db))
    assert s[0][0]["id"] == keep and "<b>1</b> photo you may not need" in get(c, "/cleanup").get_data(as_text=True) and big()
    html = get(c, "/cleanup/copies").get_data(as_text=True)
    assert html.count("In your Favourites</span></div>") == 1 and html.count('class="clc out"') == 1
    r = post(c, "/api/cleanup/trash", {"sets": [[[keep], [other, a3]]]}).get_json()
    assert r["ask"]["favs"] == 1
    # the other of two identical files: that's the one that stays
    star(c, [other])
    assert C.copy_sets(db, A.protected(db))[0][0]["id"] == other
    assert post(c, "/api/cleanup/trash", {"how": "same", "expect": 1, "mine": {other: "out", a3: "out"}}).get_json()["label"] == "Moved 1 photo to Trash"
    assert [r[0] for r in db.execute("SELECT id FROM photos WHERE trashed IS NOT NULL")] == [keep]
    post(c, "/api/undo", {})
    star(c, [keep])
    assert "identical file to Trash" not in get(c, "/cleanup/copies").get_data(as_text=True)
    assert "error" in post(c, "/api/cleanup/trash", {"how": "same", "expect": 0}).get_json()


def test_files_that_changed_or_are_away_stay(lib):  # noqa: F811
    path, db, ids, f = lib
    C.find_copies(db, path)
    c = client_for(path)
    keep = C.copy_sets(db)[0][0]["id"]
    other = ids["a"] + ids["a2"] - keep
    p = Path(db.execute("SELECT path FROM photos WHERE id=?", (other,)).fetchone()[0])
    p.write_bytes(b"edited since")
    for b in ({"how": "same", "expect": 1}, {"sets": [[[keep], [other]]]}):
        assert "can’t be found" in post(c, "/api/cleanup/trash", b).get_json()["error"]
    r = post(c, "/api/cleanup/trash", {"sets": [[[keep], [other, ids["a3"]]]]}).get_json()
    assert r["lost"] == 1 and [x[0] for x in db.execute("SELECT id FROM photos WHERE trashed IS NOT NULL")] == [ids["a3"]]


def test_the_star_stays(tmp_path):
    """After a rescan, a moved folder (also when the new place was scanned already), a backup that's put back, and an update."""
    from conftest import make_library
    path = make_library(tmp_path)[0]
    db = whoto.open_db(path)
    old, new = str(tmp_path / "photos"), str(tmp_path / "moved")
    A.set_favourite(db, [1, 2], True)
    db.commit()
    shutil.copytree(old, new)
    # the new place was scanned as if it were new, and photo 3 got its star there
    db.executemany("INSERT INTO photos(path, mtime, size, favorite, favorited_at) SELECT REPLACE(path, ?, ?), mtime, size, id=3, '2024-01-01' FROM photos WHERE id<=3", [(old, new)])
    db.commit()
    shutil.rmtree(old)
    whoto.relocate(db, old, new)
    assert stars(db) == [1, 2, 3] and db.execute("SELECT COUNT(*) FROM photos").fetchone()[0] == 24
    b = whoto.make_backup(path, "test")
    A.set_favourite(db, [1, 2, 3], False)
    db.commit()
    db.close()
    con = whoto.open_db(b[0] if isinstance(b, tuple) else b)
    assert stars(con) == [1, 2, 3]
    con.close()


def test_an_older_library_gets_stars(library):
    from whoto import upgrade
    path = library[0]
    db = whoto.open_db(path)
    db.execute("DROP INDEX photos_favorite")
    db.execute("ALTER TABLE photos DROP COLUMN favorite")
    db.execute("ALTER TABLE photos DROP COLUMN favorited_at")
    db.execute("PRAGMA user_version=5")
    db.commit()
    db.close()
    db = whoto.open_db(path)
    assert upgrade.version_of(db) == upgrade.NOW and not stars(db) and [x["why"] for x in whoto.list_backups(path)] == ["upgrade"]
    assert "photos_favorite" in str([tuple(r) for r in db.execute("EXPLAIN QUERY PLAN SELECT id FROM photos WHERE favorite=1")])
    db.close()
