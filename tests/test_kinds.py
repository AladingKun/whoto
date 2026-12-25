"""What kind of picture each photo is: with the stand-in model of test_look.py, where red is a document, blue a receipt."""
import json

import numpy as np
import pytest

import whoto
from conftest import client_for, get, post
from whoto import kinds, look
from test_look import colour_model, colours, index  # noqa: F401 (fixtures)


@pytest.fixture
def said(monkeypatch):
    monkeypatch.setattr(kinds, "SAYS", {k: ("red",) if k == "document" else ("blue",) if k == "receipt" else ("yellow",) for k in kinds.SAYS})
    monkeypatch.setattr(kinds, "PHOTO", ("green",))
    kinds._GUESS.clear()
    yield
    kinds._GUESS.clear()


def ready(colours):  # noqa: F811
    db_path, models, ids = colours
    index(db_path, models)
    db = whoto.open_db(db_path)
    db.execute("INSERT OR REPLACE INTO meta VALUES('look', 'on')")
    db.commit()
    return db_path, models, ids, db


def client(db_path, models):
    app = whoto.create_app(db_path, models)
    app.testing = True
    return app.test_client()


def shown(c, q):
    import re
    return sorted(int(x) for x in re.findall(r'<a href="/photo/\d+" data-view="(\d+)"', get(c, "/photos?" + q).get_data(as_text=True)))


def test_guesses(colours, said):  # noqa: F811
    db_path, models, ids, db = ready(colours)
    a, k = kinds.guess_kinds(db, db_path, models)
    of = {i: kinds.KINDS[x] for i, x in zip(a.tolist(), k.tolist())}
    assert all(of[i] == "document" for i in ids["red"]) and all(of[i] == "receipt" for i in ids["blue"]) and all(of[i] == "photo" for i in ids["green"])
    assert [kinds.guess_kind(db, db_path, models, ids[c][0]) for c in ("red", "blue", "green")] == ["document", "receipt", "photo"]
    assert kinds.guess_kind(db, db_path, models, 9999) is None
    # the descriptions are kept: the model isn't needed again
    look._LOOKS.clear()
    for f in look.look_dir(models).iterdir():
        f.unlink()
    kinds._GUESS.clear()
    assert kinds.guess_kinds(db, db_path, models)[1].tolist() == k.tolist()
    db.close()


def test_not_sure_is_a_photo():
    says, photo = sum(map(len, kinds.SAYS.values())), len(kinds.PHOTO)
    T = np.eye(says + photo, dtype=np.float32)
    v = np.zeros((3, says + photo), np.float32)
    v[:, 0], v[:, says] = .5, (.5 - kinds.SURE * 2, .5 - kinds.SURE / 2, .6)
    assert kinds.judge(v, T).tolist() == [1, 0, 0]


@pytest.mark.parametrize("name, yes", [("Screenshot_2021.jpg", 1), ("Screen Shot 1.png", 1), ("微信截图_1.png", 1), ("IMG_1.jpg", 0), ("screen.jpg", 0)])
def test_screenshots_by_name(name, yes):
    assert kinds._named_so("D:\\My screenshots\\" + name) == bool(yes) and kinds._named_so("/a/" + name) == bool(yes)


def test_filter_and_correcting(colours, said):  # noqa: F811
    db_path, models, ids, db = ready(colours)
    c = client(db_path, models)
    assert shown(c, "kind=document") == ids["red"] and shown(c, "kind=receipt") == ids["blue"] and shown(c, "kind=photo") == ids["green"]
    assert len(shown(c, "kind=nonsense")) == 24
    j = get(c, "/api/photos/facets?kind=document").get_json()
    assert j["now"] == {"kind": "document"} and j["total"] == 8 and j["caption"] == {"yes": 0, "no": 8}
    a, b = ids["red"][:2]
    assert get(c, f"/api/kind?id={a}").get_json()["said"] is False
    r = post(c, "/api/kind", {"ids": [a, b, 9999], "kind": "photo"}).get_json()
    assert r["label"] == "Changed the kind of 2 photos"
    assert shown(c, "kind=photo") == sorted(ids["green"] + [a, b]) and a not in shown(c, "kind=document")
    assert get(c, f"/api/kind?id={a}").get_json()["said"] is True
    assert "error" in post(c, "/api/kind", {"ids": [a], "kind": "photo"}).get_json() and "error" in post(c, "/api/kind", {"ids": [a], "kind": "x"}).get_json()
    post(c, "/api/kind", {"ids": [a], "kind": None})
    assert a in shown(c, "kind=document")
    post(c, "/api/undo", {})
    assert a in shown(c, "kind=photo")
    post(c, "/api/undo", {})
    assert shown(c, "kind=document") == ids["red"] and not db.execute("SELECT 1 FROM photo_kind").fetchone()
    db.close()


def test_without_the_search_model(family_library):
    """Off: everything is a photo, except what you say."""
    path, _ = family_library
    c = client_for(path)
    assert shown(c, "kind=photo") == shown(c, "") and not shown(c, "kind=document")
    i = shown(c, "")[0]
    post(c, "/api/kind", {"ids": [i], "kind": "card"})
    assert shown(c, "kind=card") == [i] and i not in shown(c, "kind=photo")
    db = whoto.open_db(path)
    assert json.loads(db.execute("SELECT data FROM undo ORDER BY id DESC").fetchone()[0])["kinds"] == [[i, None]]
    db.execute("DELETE FROM photos WHERE id=?", (i,))
    db.commit()
    assert not db.execute("SELECT 1 FROM photo_kind").fetchone(), "it goes with the photo"
    db.close()


def test_filters_doesnt_work_out_kinds(colours, said, monkeypatch):  # noqa: F811
    """Opening Filters is quick: it doesn't read the numbers of every photo."""
    db_path, models, _, db = ready(colours)
    db.close()
    c = client(db_path, models)
    monkeypatch.setattr("whoto.web.kind.guess_kinds", lambda *a: pytest.fail("not needed"))
    assert get(c, "/api/photos/facets").get_json()["total"] == 24 and "data-view" in get(c, "/photos").get_data(as_text=True)
