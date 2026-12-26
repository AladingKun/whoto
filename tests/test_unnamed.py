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


def guess(monkeypatch, kinds):
    """The pages with these guesses, whatever the photos say."""
    from whoto.web import shared
    monkeypatch.setattr(shared, "judge", lambda d, fd, person, named, days, cache=None: {
        i: {"score": i / 10, "kind": k, "like": None, "why": {"size": .1, "crowd": 2, "main": 0, "alone": 0, "with": [], "days": 1}} for i, k in kinds.items()})


KINDS = {1: "stranger", 2: "stranger", 3: "stranger", 4: "stranger", 5: "unsure", 6: "known", 7: "stranger", 8: "known"}


def test_tabs_and_numbers(groups, monkeypatch):
    path, _ = groups
    guess(monkeypatch, KINDS)
    c = client_for(path)
    assert shown(c, "/strangers") == [1, 2, 3, 4, 7]
    assert shown(c, "/strangers?tab=unsure") == [5]
    assert shown(c, "/strangers?tab=name") == [8, 6]
    assert shown(c, "/strangers?tab=all") == [1, 2, 3, 4, 5, 6, 7, 8]
    for q, want in (("pmin=2&pmax=5", [2, 3, 4]), ("pmin=3&pmax=3", [3]), ("dmin=1&dmax=1", [1, 3, 7]), ("pmin=5&dmax=4", [5, 6, 7]),
                    ("pmin=31", []), ("pmin=x&pmax=-3&dmin=", [1, 2, 3, 4, 5, 6, 7, 8]), ("sort=most", [8, 7, 6, 5, 4, 3, 2, 1]),
                    ("sort=few", [1, 2, 3, 4, 5, 6, 7, 8]), ("sort=new", [8, 7, 6, 5, 4, 3, 2, 1]), ("page=99", [1, 2, 3, 4, 5, 6, 7, 8])):
        assert shown(c, "/strangers?tab=all&" + q) == want, q
    assert shown(c, "/strangers?pmin=3&pmax=3") == [3]  # the numbers count inside the tab too, with no exceptions
    todo = get(c, "/todo").get_data(as_text=True)
    assert re.search(r'id="t-strangers">.*?class="tnum" data-n=5>5 groups<', todo) and re.search(r'id="t-name">.*?class="tnum" data-n=2>2 groups<', todo)


def test_keep_for_naming_and_later(groups, monkeypatch):
    path, _ = groups
    guess(monkeypatch, KINDS)
    c = client_for(path)
    assert post(c, "/api/persons/mark", {"ids": [2, 3], "mark": 1}).get_json()["label"] == "Kept 2 groups for naming"
    assert shown(c, "/strangers") == [1, 4, 7] and shown(c, "/strangers?tab=name") == [8, 6, 3, 2]
    post(c, "/api/persons/mark", {"ids": [1], "mark": 2})
    assert shown(c, "/strangers") == [4, 7] and shown(c, "/strangers?tab=unsure") == [5, 1]  # after the others
    ids = json.loads(re.search(r'id="gids">(.*?)</script>', get(c, "/strangers?tab=all").get_data(as_text=True))[1])
    assert ids == {"likely": [4, 7], "rest": [2, 3, 5, 6, 8, 1]}
    db = whoto.open_db(path)
    assert [tuple(r) for r in db.execute("SELECT id, mark, locked FROM persons WHERE mark>0 ORDER BY id")] == [(1, 2, 0), (2, 1, 1), (3, 1, 1)]
    db.close()
    post(c, "/api/undo", {})
    post(c, "/api/undo", {})
    assert shown(c, "/strangers") == [1, 2, 3, 4, 7]
    for bad in ({"ids": [1], "mark": 7}, {"ids": [], "mark": 1}, {"ids": [999], "mark": 1}):
        assert "error" in post(c, "/api/persons/mark", bad).get_json()
    # hidden and brought back: what you said about it too
    post(c, "/api/persons/mark", {"ids": [4], "mark": 1})
    post(c, "/api/persons/hide", {"ids": [4]})
    assert 4 not in shown(c, "/strangers?tab=all")
    post(c, "/api/undo", {})
    assert 4 in shown(c, "/strangers?tab=name")


def test_what_makes_a_stranger(tmp_path):
    """A small face in crowds of unnamed people; a large one with people who have a name; one that looks like someone named."""
    import numpy as np
    from whoto.db import face_data
    from whoto.grouping import face_state
    from whoto.strangers import judge
    db = whoto.open_db(tmp_path / "l.db")
    rng = np.random.default_rng(1)
    unit = lambda v: v / np.linalg.norm(v)
    face = {i: unit(rng.normal(size=512)) for i in range(1, 40)}
    face[31] = unit(face[1] + unit(rng.normal(size=512)))  # close to person 1
    for i in range(1, 40):
        db.execute("INSERT INTO persons(id, name) VALUES(?,?)", (i, f"N{i}" if i <= 12 else None))
    ph = 0

    def photo(who, size, day):
        nonlocal ph
        ph += 1
        db.execute("INSERT INTO photos(id, path, mtime, size, taken) VALUES(?,?,1,1,?)", (ph, f"/x/{ph}.jpg", f"2020-01-{day:02d} 10:00:00"))
        for w in who:
            s = size.get(w, .05)
            f = db.execute("INSERT INTO faces(photo_id, x1, y1, x2, y2, score, px, person_id) VALUES(?,.1,.1,?,?,.9,100,?)", (ph, .1 + s, .1 + s, w)).lastrowid
            db.execute("INSERT INTO face_blobs(id, emb) VALUES(?,?)", (f, unit(face[w] + .01 * rng.normal(size=512)).astype(np.float16).tobytes()))
        return ph
    for k in range(4):
        last = photo([20, 21, 22, 23, 24, 25, 26, 27, 28, 29], {20: .04}, 1)
        photo([30, 1, 2, 3], {30: .3}, 2)
        photo([31, 21, 22, 23, 24, 25], {31: .04}, 3)
        photo([32], {32: .3}, 4 + k)
    db.commit()

    def j(cache=None, names=range(1, 13)):
        fd = face_data(db)
        days = {r[0]: r[1] for r in db.execute("SELECT f.person_id, COUNT(DISTINCT substr(p.taken, 1, 10)) FROM faces f JOIN photos p ON p.id=f.photo_id GROUP BY 1")}
        return judge(db, fd, face_state(db, fd["ids"])[0], set(names), days, cache)
    cache = {}
    J = j(cache)
    assert 1 not in J and set(J) == {20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31, 32}
    assert J[20]["kind"] == "stranger" and J[30]["kind"] == "known" and J[32]["kind"] == "known"
    assert J[30]["why"]["main"] == 4 and set(J[30]["why"]["with"]) == {1, 2, 3} and J[32]["why"]["alone"] == 4 and J[20]["why"]["crowd"] == 10
    assert J[31]["like"] == 1 and J[31]["kind"] == "known"  # never among the strangers
    assert J == j(cache) == j({})
    db.execute("INSERT INTO not_same VALUES(1, 31)")
    assert j(cache)[31]["like"] is None and j(cache)[31]["kind"] == "stranger"  # you said no
    # deleted faces were in the photo too
    db.executemany("INSERT INTO removed_faces(id, photo_id, emb) VALUES(?,?,?)", [(900 + i, last, b"") for i in range(8)])
    assert j({})[20]["why"]["crowd"] == 12 and j({}, names=())[20]["like"] is None and j({}, names=[1])[32]["kind"] == "known"
    db.close()


def test_the_preview(groups):
    path, c = groups
    j = get(c, "/api/group/7/photos").get_json()
    assert j["total"] == 15 and [round(p["box"][2], 2) for p in j["photos"]][:2] == [.45, .44]  # the largest face first
    near = get(c, f"/api/photo/{j['photos'][0]['id']}/near").get_json()
    assert len(near) == 9 and j["photos"][0]["id"] in near
    one = get(c, "/api/group/1/photos").get_json()["photos"][0]["id"]
    assert get(c, f"/api/photo/{one}/near").get_json() == [] and get(c, "/api/group/99/photos").get_json()["photos"] == []
