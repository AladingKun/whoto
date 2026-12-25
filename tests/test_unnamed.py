"""Unnamed people: likely strangers, groups to name, all; filtered by numbers; hide, "I know them", "later"."""
import json
import re

import pytest

import whoto
from conftest import client_for, get, post


@pytest.fixture
def groups(library):
    """Eight groups without a name: {group: (photos, days)}."""
    path = library[0]
    db = whoto.open_db(path)
    for t in ("faces", "photos", "persons"):
        db.execute(f"DELETE FROM {t}")
    want = {1: (1, 1), 2: (2, 2), 3: (3, 1), 4: (5, 5), 5: (10, 4), 6: (11, 4), 7: (15, 1), 8: (30, 20)}
    fid = 0
    for g, (n, days) in want.items():
        db.execute("INSERT INTO persons(id, name, locked) VALUES(?, NULL, 0)", (g,))
        for k in range(n):
            fid += 1
            day = k % days
            p = db.execute("INSERT INTO photos(path, mtime, size, width, height, taken, nfaces) VALUES(?,1,1,4,3,?,1)",
                           (f"/x/{g}_{k}.jpg", f"20{10 + g}-05-{day + 1:02d} 1{k % 9}:00:00")).lastrowid
            db.execute("INSERT INTO faces(id, photo_id, x1, y1, x2, y2, score, px, turn, person_id) VALUES(?,?,?,?,?,?,?,?,9,?)",
                       (fid, p, .3, .3, .31 + k / 100, .7, 0.9, 120, g))
            db.execute("INSERT INTO face_blobs(id, emb, thumb) VALUES(?,?,?)", (fid, bytes(1024), b"x"))
    db.commit()
    db.close()
    return path, client_for(path)


def shown(c, u):
    html = get(c, u).get_data(as_text=True)
    return [int(x) for x in re.findall(r'class="gcard scard" data-gid="(\d+)"', html)]


def test_tabs_and_numbers(groups):
    path, c = groups
    assert shown(c, "/strangers") == [1, 2, 3, 4, 5, 7]  # 10 photos or fewer, or one day only
    assert shown(c, "/strangers?tab=name") == [8, 6]
    assert shown(c, "/strangers?tab=all") == [1, 2, 3, 4, 5, 6, 7, 8]
    for q, want in (("pmin=2&pmax=5", [2, 3, 4]), ("pmin=3&pmax=3", [3]), ("dmin=1&dmax=1", [1, 3, 7]), ("pmin=5&dmax=4", [5, 6, 7]),
                    ("pmin=31", []), ("pmin=x&pmax=-3&dmin=", [1, 2, 3, 4, 5, 6, 7, 8]), ("sort=most", [8, 7, 6, 5, 4, 3, 2, 1]),
                    ("sort=new", [8, 7, 6, 5, 4, 3, 2, 1]), ("page=99", [1, 2, 3, 4, 5, 6, 7, 8])):
        assert shown(c, "/strangers?tab=all&" + q) == want, q
    assert shown(c, "/strangers?pmin=3&pmax=3") == [3]  # the numbers count inside the tab too, with no exceptions
    todo = get(c, "/todo").get_data(as_text=True)
    assert re.search(r'id="t-strangers">.*?class="tnum">6<', todo) and re.search(r'id="t-name">.*?class="tnum">2<', todo)


def test_keep_for_naming_and_later(groups):
    path, c = groups
    assert post(c, "/api/persons/mark", {"ids": [2, 3], "mark": 1}).get_json()["label"] == "Kept 2 groups for naming"
    assert shown(c, "/strangers") == [1, 4, 5, 7] and shown(c, "/strangers?tab=name") == [8, 6, 3, 2]
    post(c, "/api/persons/mark", {"ids": [1], "mark": 2})
    assert shown(c, "/strangers") == [4, 5, 7, 1]  # at the end
    ids = json.loads(re.search(r'id="gids">(.*?)</script>', get(c, "/strangers?tab=all").get_data(as_text=True))[1])
    assert ids == {"likely": [4, 5, 7], "rest": [2, 3, 6, 8, 1]}
    db = whoto.open_db(path)
    assert [tuple(r) for r in db.execute("SELECT id, mark, locked FROM persons WHERE mark>0 ORDER BY id")] == [(1, 2, 0), (2, 1, 1), (3, 1, 1)]
    db.close()
    post(c, "/api/undo", {})
    post(c, "/api/undo", {})
    assert shown(c, "/strangers") == [1, 2, 3, 4, 5, 7]
    for bad in ({"ids": [1], "mark": 7}, {"ids": [], "mark": 1}, {"ids": [999], "mark": 1}):
        assert "error" in post(c, "/api/persons/mark", bad).get_json()
    # deleted and brought back: what you said about it too
    post(c, "/api/persons/mark", {"ids": [4], "mark": 1})
    post(c, "/api/persons/hide", {"ids": [4]})
    assert 4 not in shown(c, "/strangers?tab=all")
    post(c, "/api/undo", {})
    assert 4 in shown(c, "/strangers?tab=name")


def test_the_preview(groups):
    path, c = groups
    j = get(c, "/api/group/7/photos").get_json()
    assert j["total"] == 15 and [round(p["box"][2], 2) for p in j["photos"]][:2] == [.45, .44]  # the largest face first
    near = get(c, f"/api/photo/{j['photos'][0]['id']}/near").get_json()
    assert len(near) == 9 and j["photos"][0]["id"] in near
    one = get(c, "/api/group/1/photos").get_json()["photos"][0]["id"]
    assert get(c, f"/api/photo/{one}/near").get_json() == [] and get(c, "/api/group/99/photos").get_json()["photos"] == []
