"""Albums: lists of photos that never touch a file, what they protect, and that nothing loses them."""
import shutil

import pytest

import whoto
from conftest import client_for, get as load, post
from test_cleanup import lib  # noqa: F401  (a fixture)
from test_favourites import star
from whoto import albums as A
from whoto import copies as C
from whoto.backups import make_backup


def get(c, url):
    return load(c, url).get_data(as_text=True)


def do(c, what, **b):
    return post(c, f"/api/albums/{what}", b).get_json()


def new(c, name="Trip", **b):
    return do(c, "create", name=name, **b)["id"]


def inside(db, a):
    return [r[0] for r in db.execute("SELECT photo_id FROM album_photos WHERE album_id=? ORDER BY photo_id", (a,))]


@pytest.fixture
def opened(library):
    db = whoto.open_db(library[0])
    yield library[0], db, client_for(library[0])
    db.close()


def test_making_and_filling_one(opened):
    path, db, c = opened
    before = db.execute("SELECT id, path, size, mtime FROM photos ORDER BY id").fetchall()
    a = new(c, "  Family   <b>holidays</b> ", description="Our 旅行")
    assert db.execute("SELECT name, description FROM albums").fetchone()[:] == ("Family <b>holidays</b>", "Our 旅行")
    r = do(c, "add", albums=[a], ids=[1, 2, 2])
    assert r["n"] == 2 and r["label"] == "Added 2 photos to an album" and inside(db, a) == [1, 2]
    assert do(c, "add", albums=[a], ids=[1, 2])["n"] == 0, "a photo is in an album once"
    more = [new(c, f"Album {i}") for i in range(4)]
    assert do(c, "add", albums=[a, *more], ids=[1, 3])["label"] == "Added 2 photos to 5 albums"
    assert inside(db, a) == [1, 2, 3] and all(inside(db, x) == [1, 3] for x in more)
    post(c, "/api/undo", {})
    assert inside(db, a) == [1, 2] and inside(db, more[0]) == [], "Undo takes out only what was put in"
    assert do(c, f"{a}/remove", ids=[1, 3])["label"] == "Removed 1 photo from an album" and inside(db, a) == [2]
    assert [tuple(r) for r in db.execute("SELECT id, path, size, mtime FROM photos ORDER BY id")] == [tuple(r) for r in before]
    page = get(c, f"/album/{a}")
    assert "Family &lt;b&gt;holidays&lt;/b&gt;" in page and "<b>holidays" not in page and 'data-view="2"' in page and 'data-view="1"' not in page
    assert get(c, f"/photos?album={a}&as=calendar").count("‹ Albums") == 1 and "‹ Albums" in get(c, f"/photos?album={a}&as=map")
    assert "‹ Albums" not in get(c, "/photos") and c.get("/album/999").status_code == 302 and c.get(f"/photos?album={a}").status_code == 302


def test_what_it_refuses(opened):
    path, db, c = opened
    a = new(c)
    for b in ({"name": "  "}, {}, {"name": 5}, {"name": "x" * 121}):
        assert "error" in do(c, "create", **b) and "error" in do(c, f"{a}/rename", **b)
    for b in ({"albums": [a], "ids": []}, {"albums": [a], "ids": ["1"]}, {"albums": [99], "ids": [1]}, {"ids": [1]}, {"albums": [a], "ids": [True]}):
        assert "error" in do(c, "add", **b), b
    assert do(c, "add", albums=[a], ids=[1, 9999])["n"] == 1 and inside(db, a) == [1], "a photo that isn't there is left out"
    assert "error" in do(c, f"{a}/cover", photo=2) and "error" in do(c, "99/delete") and c.post(f"/api/albums/{a}/paint", json={}).status_code in (403, 404)


def test_change_it_and_undo(opened):
    path, db, c = opened
    a = new(c, "Trip", ids=[1, 2, 3])
    do(c, f"{a}/rename", name="Tour", description="x")
    do(c, f"{a}/pin", pinned=True)
    assert 'class="sub pinned"' in get(c, "/") and "Pinned" in get(c, "/albums")
    do(c, f"{a}/cover", photo=3)
    assert A.summary(db)[a]["cover"] == 3
    r = do(c, f"{a}/remove", ids=[3])
    assert A.summary(db)[a]["cover"] in (1, 2), "its cover went, so another photo is shown"
    post(c, "/api/undo", {})
    assert A.summary(db)[a]["cover"] == 3 and inside(db, a) == [1, 2, 3]
    row = A.row(db, a)
    assert do(c, f"{a}/delete")["label"] == "Deleted an album" and db.execute("SELECT COUNT(*) FROM photos").fetchone()[0] >= 3
    assert not db.execute("SELECT 1 FROM albums").fetchone() and not db.execute("SELECT 1 FROM album_photos").fetchone()
    post(c, "/api/undo", {})
    assert A.row(db, a) == row and inside(db, a) == [1, 2, 3]
    for _ in range(4):
        post(c, "/api/undo", {})
    assert not db.execute("SELECT 1 FROM albums").fetchone(), "all the way back"


def test_trash_asks_and_brings_it_back(opened):
    path, db, c = opened
    a = new(c, "Wedding", ids=[1, 2])
    do(c, f"{a}/cover", photo=1)
    ask = post(c, "/api/trash/add", {"ids": [1]}).get_json()["ask"]
    assert ask["albums"] == ["Wedding"] and ask["inalbums"] == 1 and ask["favs"] == 0
    assert "ask" not in post(c, "/api/trash/add", {"ids": [3]}).get_json()
    post(c, "/api/trash/add", {"ids": [1], "sure": True})
    s = A.summary(db)[a]
    assert s["n"] == 1 and s["cover"] == 2 and inside(db, a) == [1, 2] and 'data-view="1"' not in get(c, f"/album/{a}")
    post(c, "/api/trash/restore", {"ids": [1]})
    s = A.summary(db)[a]
    assert s["n"] == 2 and s["cover"] == 1
    db.execute("DELETE FROM photos WHERE id=1")  # as when it's deleted for good
    db.commit()
    assert inside(db, a) == [2] and A.summary(db)[a]["cover"] == 2 and A.row(db, a)[3] is None


def test_the_cover_nobody_chose(opened):
    path, db, c = opened
    a = new(c, ids=[1, 2, 3])
    first = A.summary(db)[a]["cover"]
    other = next(i for i in (1, 2, 3) if i != first)
    star(c, [other])
    assert A.summary(db)[a]["cover"] == other, "a favourite comes first"
    assert A.summary(db).get(new(c, "Empty")) is None and "This album is empty" in get(c, "/album/2") and "No picture" not in get(c, "/albums")


def test_a_photo_that_is_moved_or_two_entries_become_one(opened):
    path, db, c = opened
    a, b = new(c, "A", ids=[1]), new(c, "B", ids=[1, 2])
    do(c, f"{a}/cover", photo=1)
    A.hand_over(db, [(1, 2)])
    db.execute("DELETE FROM photos WHERE id=1")
    db.commit()
    assert inside(db, a) == [2] and inside(db, b) == [2] and A.row(db, a)[3] == 2


def test_clean_up_never_takes_one(lib):  # noqa: F811
    path, db, ids, f = lib
    C.find_copies(db, path)
    c = client_for(path)
    keep = C.copy_sets(db)[0][0]["id"]
    other = ids["a"] + ids["a2"] - keep
    a = new(c, "Mine", ids=[ids["a3"]])
    page = get(c, "/cleanup/copies")
    assert page.count('class="clc out"') == 1 and "In an album</span>" in page and "<b>1</b> photo you may not need" in get(c, "/cleanup")
    assert post(c, "/api/cleanup/trash", {"sets": [[[keep], [other, ids["a3"]]]]}).get_json()["ask"]["albums"] == ["Mine"]
    do(c, "add", albums=[a], ids=[other])
    assert C.copy_sets(db, A.protected(db))[0][0]["id"] == other, "of identical files, the one in the album stays"
    do(c, f"{a}/remove", ids=[other, ids["a3"]])
    assert "In an album</span>" not in get(c, "/cleanup/copies"), "out of the album: Clean up suggests as before"


def kept(db, a):
    return A.parts_of(A.row(db, a)[8])


def test_a_smart_album(opened):
    path, db, c = opened
    r = do(c, "conditions", conditions=[["when", "2012"]])
    n = r["n"]
    assert n and "2012" in r["words"][0]
    a = new(c, "2012", conditions=[["when", "2012"], ["as", "grid"]])
    assert kept(db, a) == [("when", "2012")] and not inside(db, a)
    seen = lambda: next(x["n"] for x in c.get("/api/albums").get_json() if x["id"] == a)
    assert seen() == n and "Smart album" in get(c, f"/album/{a}") and f'{n} photo' in get(c, "/albums")
    ids = c.get(f"/api/albums/{a}/photos").get_json()
    assert "ask" not in post(c, "/api/trash/add", {"ids": [ids[0]]}).get_json(), "a smart album protects nothing"
    assert seen() == n - 1
    post(c, "/api/undo", {})
    # its cover, its filter on top, and turning it into a regular album
    assert do(c, f"{a}/cover", photo=ids[-1])["ok"] and next(x["cover"] for x in c.get("/api/albums").get_json()) == ids[-1]
    assert "error" in do(c, "add", albums=[a], ids=[1]) and do(c, f"{a}/conditions", conditions=[["favorite", "1"]])["ok"] and seen() == 0
    star(c, [1, 3])
    assert seen() == 2 and "No photos fit all" in get(c, f"/album/{a}?when=2012-06-01&caption=yes")
    assert do(c, f"{a}/regular")["ok"] and inside(db, a) == [1, 3] and A.row(db, a)[7] == "manual"
    post(c, "/api/undo", {})
    assert A.row(db, a)[7] == "smart" and not inside(db, a) and kept(db, a) == [("favorite", "1")]


def test_what_a_smart_album_refuses(opened):
    path, db, c = opened
    group = db.execute("INSERT INTO persons(name) VALUES(NULL)").lastrowid
    db.commit()
    for bad in ([], None, "when=2012", [["when"]], [["when", 5]], [["show", "beach"], ["when", "2012"]], [["nothing", "1"]], [["who", str(group)]], [["when", "x' OR 1=1"]]):
        assert "error" in do(c, "create", name="x", conditions=bad), bad
    assert not db.execute("SELECT 1 FROM albums").fetchone()
    db.execute("INSERT INTO albums(name, created_at, updated_at, kind, filter_json) VALUES('later', '', '', 'smart', '{\"version\": 2}')")
    db.commit()
    assert "isn’t in the library any more" in get(c, "/album/1") and c.get("/api/albums").get_json()[0]["n"] == 0


def test_a_smart_album_follows_its_people(opened):
    path, db, c = opened
    people = [r[0] for r in db.execute("SELECT person_id FROM faces WHERE person_id IS NOT NULL GROUP BY person_id ORDER BY COUNT(DISTINCT photo_id) DESC LIMIT 2")]
    for p, name in zip(people, ("Anna", "Ben")):
        post(c, f"/api/person/{p}/rename", {"name": name})
    anna, ben = people
    a = new(c, "Anna", conditions=[["who", str(anna)]])
    n = lambda: next(x["n"] for x in c.get("/api/albums").get_json() if x["id"] == a)
    before = n()
    assert before and kept(db, a) == [("who", str(anna))]
    post(c, f"/api/person/{anna}/rename", {"name": "Annabel"})
    assert n() == before and "Annabel" in get(c, f"/album/{a}"), "a new name changes nothing"
    r = post(c, f"/api/person/{anna}/merge", {"into": ben, "name": "Ben"}).get_json()
    assert not db.execute("SELECT 1 FROM persons WHERE id=?", (anna,)).fetchone(), r
    assert kept(db, a) == [("who", str(ben))] and n() >= before
    post(c, "/api/undo", {})
    assert kept(db, a) == [("who", str(anna))] and n() == before
    db.execute("UPDATE faces SET person_id=NULL WHERE person_id=?", (anna,))
    db.execute("DELETE FROM persons WHERE id=?", (anna,))
    db.commit()
    assert n() == 0 and "isn’t in the library any more" in get(c, f"/album/{a}"), "not every photo"


@pytest.mark.parametrize("how", ["broken up", "updated"])
def test_a_smart_album_never_becomes_someone_else(opened, how):
    """The number of a person who left is given to the next one."""
    path, db, c = opened
    anna = db.execute("SELECT MAX(id) FROM persons").fetchone()[0]
    post(c, f"/api/person/{anna}/rename", {"name": "Anna"})
    a = new(c, "Anna", conditions=[["who", str(anna)]])
    n = lambda: next(x["n"] for x in c.get("/api/albums").get_json() if x["id"] == a)
    before = n()
    assert before
    if how == "broken up":
        post(c, f"/api/person/{anna}/dissolve")
        assert n() == 0
        post(c, "/api/undo", {})
        assert n() == before and kept(db, a) == [("who", str(anna))]
        post(c, f"/api/person/{anna}/dissolve")
    else:  # an update of the groups takes away a group that nobody named or confirmed
        db.execute("UPDATE persons SET name=NULL, locked=0 WHERE id=?", (anna,))
        db.execute("DELETE FROM faces WHERE person_id=?", (anna,))
        db.commit()
        whoto.recluster(db)
    face = db.execute("SELECT id FROM faces LIMIT 1").fetchone()[0]
    post(c, "/api/faces/assign", {"ids": [face], "name": "Ben"})
    assert db.execute("SELECT id FROM persons WHERE name='Ben'").fetchone()[0] == anna, "the number is used again"
    assert n() == 0 and "isn’t in the library any more" in get(c, f"/album/{a}")


def test_the_menu_says_which_albums_take_photos(opened):
    """Photos can be dragged onto a pinned album, but not onto a smart one."""
    path, db, c = opened
    a, b = new(c, "Trip", pinned=True), new(c, "Then", pinned=True, conditions=[["when", "2012"]])
    new(c, "Not pinned")
    menu = get(c, "/photos").split('<aside class="side">')[-1].split("</nav>")[0]
    assert f'data-album="{a}" data-kind="manual"' in menu and f'data-album="{b}" data-kind="smart"' in menu and menu.count("data-kind=") == 2
    assert "error" in do(c, "add", albums=[b], ids=[1]) and do(c, "add", albums=[a], ids=[1, 2])["n"] == 2 and inside(db, a) == [1, 2]


def test_backup_and_search(opened, tmp_path):
    path, db, c = opened
    a = new(c, "Kyoto trip", ids=[1])
    found = c.get("/api/search?q=kyoto").get_json()
    assert {"kind": "album", "label": "Kyoto trip", "n": 1, "url": f"/album/{a}"} in found
    db.commit()
    shutil.copy(make_backup(path, "test"), tmp_path / "b.db")
    d = whoto.open_db(tmp_path / "b.db")
    assert inside(d, a) == [1]
    d.close()


def test_facets_and_sort(opened):
    path, db, c = opened
    a = new(c, ids=[1, 2])
    assert c.get(f"/api/photos/facets?album={a}").get_json()["total"] == 2
    page = get(c, f"/album/{a}?sort=added")
    assert "Recently added" in page and page.index('data-view="2"') < page.index('data-view="1"')
    assert c.get(f"/api/albums/{a}/photos").get_json() and c.get("/api/photo/1").get_json()["albums"] == [[a, "Trip"]]
    assert post(c, "/api/photos/marks", {"ids": [1, 2, 3]}).get_json()["albums"] == {str(a): 2}
