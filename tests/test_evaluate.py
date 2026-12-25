"""python -m whoto evaluate: takes names away from confirmed faces and counts how many come back, without ever
changing the library or putting names in the results."""
import hashlib
import json
import sqlite3
import sys

import numpy as np
import pytest

import whoto
from conftest import make_library
from whoto.evaluate import _bcubed


@pytest.fixture
def confirmed(tmp_path):
    """4 named people with 12 confirmed faces each, one a year."""
    db_path, faces = make_library(tmp_path, people=4, faces_each=12)
    db = whoto.open_db(db_path)
    for p, name in enumerate(("Anna", "Ben", "Cara", "Dan")):
        pid = db.execute("SELECT person_id FROM faces WHERE id=?", (faces[p][0],)).fetchone()[0]
        db.execute("UPDATE persons SET name=?, locked=1 WHERE id=?", (name, pid))
    db.execute("UPDATE faces SET pinned=1")
    db.commit()
    db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    db.close()
    return db_path


def test_people_who_look_different_are_told_apart(confirmed):
    r = whoto.evaluate(confirmed, trials=2)
    assert set(r["tests"]) == {"random", "day", "year", "unknown", "fresh", "effort"}
    for t in ("random", "day", "year"):
        x = r["tests"][t]
        assert x["faces"] == 2 * 4 and x["right"] == x["faces"], (t, x)  # 1 of 12 faces, 4 people, 2 runs
        assert x["right_per_person"] == 1
    assert r["tests"]["unknown"]["wrong"] == 0
    fresh = r["tests"]["fresh"]
    assert fresh["f1"] == 1 and fresh["biggest_group_share"] == 1 and fresh["groups_per_person"] == {"median": 1, "most": 1}


def test_effort_counts_the_answers(confirmed):
    r = whoto.evaluate(confirmed, tests=["effort"])["tests"]["effort"]["answers"]
    assert r == [], "4 people: done before the first count"


def test_effort_names_the_biggest_first(tmp_path, monkeypatch):
    monkeypatch.setattr(sys.modules["whoto.evaluate"], "ANSWERS", (1, 2, 3, 4))  # (whoto.evaluate itself is the function)
    db_path, faces = make_library(tmp_path, people=4, faces_each=12)
    db = whoto.open_db(db_path)
    for p in range(3):  # the 4th is a stranger: nobody confirmed a face
        pid = db.execute("SELECT person_id FROM faces WHERE id=?", (faces[p][0],)).fetchone()[0]
        db.execute("UPDATE persons SET name=?, locked=1 WHERE id=?", (f"P{p}", pid))
        db.execute("UPDATE faces SET pinned=1 WHERE person_id=?", (pid,))
    db.commit()
    db.close()
    r = whoto.evaluate(db_path, tests=["effort"])["tests"]["effort"]["answers"]
    assert [x[0] for x in r] == [1, 2, 3, 4] and r[-1][1] == 1 and r[-1][3] == 1


def test_mixups_are_counted(confirmed):
    """Ben's faces are made to look like Anna's: forgotten, he is taken for her."""
    db = whoto.open_db(confirmed)
    ids = {n: [r[0] for r in db.execute("SELECT f.id FROM faces f JOIN persons p ON p.id=f.person_id WHERE p.name=? ORDER BY f.id", (n,))]
           for n in ("Anna", "Ben")}
    for a, b in zip(ids["Anna"], ids["Ben"]):
        db.execute("UPDATE face_blobs SET emb=(SELECT emb FROM face_blobs WHERE id=?) WHERE id=?", (a, b))
    whoto.bump_faces_version(db)
    db.commit()
    db.close()
    r = whoto.evaluate(confirmed, tests=["unknown"], trials=4)["tests"]["unknown"]
    assert r["faces"] == 4 * 12, "everyone is forgotten once"
    assert r["wrong"] == 2 * 12, "Ben is taken for Anna, and Anna for Ben"
    assert r["mixups"]


def test_the_library_is_not_changed_and_nothing_is_left_behind(confirmed, tmp_path, monkeypatch):
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path / "t"))
    (tmp_path / "t").mkdir()
    was = hashlib.sha256(confirmed.read_bytes()).hexdigest()
    whoto.evaluate(confirmed, trials=1)
    assert hashlib.sha256(confirmed.read_bytes()).hexdigest() == was
    assert not list((tmp_path / "t").iterdir())


def test_same_seed_same_result_and_no_names(confirmed, tmp_path, monkeypatch, capsys):
    out = tmp_path / "r.json"
    monkeypatch.setattr("sys.argv", ["whoto", "--db", str(confirmed), "evaluate", "--trials", "1", "--json", str(out)])
    whoto.main()
    first, text = out.read_text(), capsys.readouterr().out
    whoto.main()
    assert out.read_text() == first
    assert json.loads(first)["people"] == 4
    assert "right" in text and not any(n in text + first for n in ("Anna", "Ben", "Cara", "Dan", "photos"))


def test_too_few_confirmed_faces_says_so(library):
    with pytest.raises(SystemExit, match="Confirm more faces"):
        whoto.evaluate(library[0])
    con = sqlite3.connect(str(library[0]))
    assert con.execute("SELECT COUNT(*) FROM faces").fetchone()[0] == 24
    con.close()


def test_bcubed():
    t = np.array([1, 1, 1, 1, 2, 2])
    assert _bcubed(t, t) == (1, 1)
    assert _bcubed(t, np.array([7, 7, 7, 7, 7, 7])) == pytest.approx((20 / 36, 1))
    assert _bcubed(t, np.full(6, -1)) == pytest.approx((1, (4 * .25 + 2 * .5) / 6))  # in no group: each alone
