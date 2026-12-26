"""Same person?: only what was said is done; Unsure changes nothing. And the page a round is made of."""
import json
import re

import pytest

import whoto
from conftest import client_for, get, post


@pytest.fixture
def lib(library, monkeypatch):
    """One named person, and two groups that may be them."""
    path = library[0]
    db = whoto.open_db(path)
    ids = [r[0] for r in db.execute("SELECT id FROM persons ORDER BY id")]
    db.execute("UPDATE persons SET name='Anna', locked=1 WHERE id=?", (ids[0],))
    db.commit()
    db.close()
    monkeypatch.setattr("whoto.web.review.find_suggestions", lambda d, g: [(ids[1], ids[0], .6)] if ids[1] in g.pids else [])
    monkeypatch.setattr("whoto.grouping._Groups.candidates", lambda self, t, limit=40: [(i, s) for i, s in ((ids[1], .6), (ids[2], .45)) if i in self.pids and t == ids[0]])
    return path, ids, client_for(path)


def everything(path):
    db = whoto.open_db(path)
    try:
        return [[tuple(r) for r in db.execute(q)] for q in ("SELECT id, person_id FROM faces ORDER BY id", "SELECT id, name, locked FROM persons ORDER BY id", "SELECT a, b FROM not_same ORDER BY a, b")]
    finally:
        db.close()


def data(c, u="/suggest"):
    html = get(c, u).get_data(as_text=True)
    return json.loads(re.search(r'id="svd">(.*?)</script>', html)[1]), html


def test_what_was_said_is_done_and_nothing_else(lib):
    path, (a, b, c_), c = lib
    was = everything(path)
    assert "error" in post(c, "/api/suggest/batch", {"target": a, "yes": [], "no": []}).get_json() and everything(path) == was
    # one the same, the other left open
    j = post(c, "/api/suggest/batch", {"target": a, "yes": [b], "no": []}).get_json()
    faces, persons, apart = everything(path)
    assert j["ok"] and {p[0] for p in persons} == {a, c_} and apart == [] and next(p for p in persons if p[0] == c_) == next(p for p in was[1] if p[0] == c_)
    assert data(c)[0]["steps"][-1] == j["step"] and f'data-step="{j["step"]}"' in data(c)[1]
    post(c, "/api/undo", {})
    assert everything(path) == was
    # one different, the other left open
    post(c, "/api/suggest/batch", {"target": a, "yes": [], "no": [c_]})
    faces, persons, apart = everything(path)
    assert apart == [(min(a, c_), max(a, c_))] and faces == was[0]
    post(c, "/api/undo", {})
    assert everything(path) == was
    # someone who's gone since the page was opened
    assert "changed" in post(c, "/api/suggest/batch", {"target": a, "yes": [b, 9999], "no": []}).get_json()["error"] and everything(path) == was


def test_the_page(lib):
    path, (a, b, c_), c = lib
    was = everything(path)
    j, html = data(c)
    assert j["people"] == [a] and j["target"] == a and set(j["groups"]) == {str(b), str(c_)} and j["lib"]
    assert html.count('class="scd') == 2 and html.count('aria-pressed="true"') == 0 and "very likely" in html and "2010–2017" in html
    assert all(len(f) == 7 and f[2].startswith("20") for g in [j["refs"], *j["groups"].values()] for f in g)
    assert [f[2] for f in j["refs"]] == sorted(f[2] for f in j["refs"])
    j, html = data(c, "/suggest?for=9999")  # gone: the browser goes on with the next
    assert j["target"] is None and j["asked"] == 9999 and 'class="scd' not in html
    assert everything(path) == was, "looking changes nothing"
    k = get(c, "/api/todo/counts").get_json()
    assert k["ask"] == 1 and k["questions"] == 1 and len(k["faces"]["q"]) == 1
    assert "Pairs" in get(c, "/suggest?view=pairs").get_data(as_text=True)


def test_favourites_come_first(library, monkeypatch):
    db = whoto.open_db(library[0])
    ids = [r[0] for r in db.execute("SELECT id FROM persons ORDER BY id")]
    db.execute("UPDATE persons SET fav=1 WHERE id=?", (ids[2],))
    db.commit()
    db.close()
    monkeypatch.setattr("whoto.web.review.find_suggestions", lambda d, g: [(ids[1], ids[0], .6), (ids[1], ids[2], .5)])
    assert data(client_for(library[0]))[0]["people"] == [ids[2], ids[0]]


def test_no_questions(library, monkeypatch):
    monkeypatch.setattr("whoto.web.review.find_suggestions", lambda d, g: [])
    j, html = data(client_for(library[0]))
    assert j["people"] == [] and "No questions right now" in html
