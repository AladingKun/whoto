"""Searching by what a photo shows, with a tiny stand-in for the real model: it only knows colours, but it has the same
files, inputs and outputs (so nothing is downloaded)."""
import time
from pathlib import Path

import numpy as np
import pytest

import whoto
from conftest import _jpeg, client_for, get, post
from whoto import look

onnx = pytest.importorskip("onnx")
tokenizers = pytest.importorskip("tokenizers")
if not hasattr(tokenizers.Tokenizer, "encode"):
    pytest.skip("needs tokenizers below 1.0 (see requirements.txt)", allow_module_level=True)

WORDS = {"red": (1, -1, -1), "green": (-1, .4, -1), "blue": (-1, -.6, 1), "yellow": (1, .7, -1), "红色": (1, -1, -1)}


@pytest.fixture
def colour_model(tmp_path):
    """The model's files in a models folder: a picture is its average colour, a text the sum of its colour words."""
    from onnx import helper, numpy_helper, TensorProto as T
    d = tmp_path / "models" / "search"
    d.mkdir(parents=True)
    vocab = {"<pad>": 0, "<eos>": 1, "<unk>": 2, **{w: i + 3 for i, w in enumerate(WORDS)}}
    tok = tokenizers.Tokenizer(tokenizers.models.WordLevel(vocab, unk_token="<unk>"))
    tok.pre_tokenizer = tokenizers.pre_tokenizers.Whitespace()
    tok.save(str(d / "tokenizer.json"))

    def save(name, nodes, i, consts=()):
        g = helper.make_graph(nodes, "g", [i], [helper.make_tensor_value_info("last_hidden_state", T.FLOAT, None),
                                                helper.make_tensor_value_info("pooler_output", T.FLOAT, None)], list(consts))
        m = helper.make_model(g, opset_imports=[helper.make_opsetid("", 13)])
        m.ir_version = 8
        onnx.save(m, str(d / name))
    save("vision_model_quantized.onnx", [helper.make_node("Identity", ["pixel_values"], ["last_hidden_state"]),
                                         helper.make_node("ReduceMean", ["pixel_values"], ["pooler_output"], axes=[2, 3], keepdims=0)],
         helper.make_tensor_value_info("pixel_values", T.FLOAT, [None, 3, 224, 224]))
    table = np.zeros((len(vocab), 3), np.float32)
    table[3:] = list(WORDS.values())
    save("text_model_quantized.onnx", [helper.make_node("Gather", ["table", "input_ids"], ["last_hidden_state"]),
                                       helper.make_node("ReduceSum", ["last_hidden_state", "one"], ["pooler_output"], keepdims=0)],
         helper.make_tensor_value_info("input_ids", T.INT64, [None, 64]),
         [numpy_helper.from_array(table, "table"), numpy_helper.from_array(np.array([1], np.int64), "one")])
    look._LOOKS.clear()
    look._VECTORS.clear()
    yield str(tmp_path / "models")
    look._LOOKS.clear()
    look._VECTORS.clear()


@pytest.fixture
def colours(library, colour_model, monkeypatch):
    """The library's photos in clear colours: p0_* red, p1_* green, p2_* blue. -> (db path, models folder, {colour: ids})"""
    monkeypatch.setattr("whoto.look.pick_providers", lambda pref: ["CPUExecutionProvider"])
    db_path, _ = library
    db = whoto.open_db(db_path)
    ids = {"red": [], "green": [], "blue": []}
    for pid, path in db.execute("SELECT id, path FROM photos").fetchall():
        c = ("red", "green", "blue")[int(Path(path).name[1])]
        Path(path).write_bytes(_jpeg(look.Look.COLOURS[c]))
        ids[c].append(pid)
    db.close()
    return db_path, colour_model, ids


def index(db_path, models):
    db = whoto.open_db(db_path)
    try:
        return look.look_at_photos(db, db_path, models)
    finally:
        db.close()


def find(db_path, models, text, **kw):
    db = whoto.open_db(db_path)
    try:
        return [i for i, _ in look.look_for(db, db_path, models, text, **kw)]
    finally:
        db.close()


def test_the_best_photos_come_first(colours):
    db_path, models, ids = colours
    assert index(db_path, models) == 24
    for c in ids:
        assert sorted(find(db_path, models, f"something {c}")[:8]) == ids[c]
    assert sorted(find(db_path, models, "红色")[:8]) == ids["red"]
    assert find(db_path, models, "red", among=ids["blue"][:2] + ids["red"][:1])[0] == ids["red"][0]
    assert index(db_path, models) == 0, "nothing new to look at"


def test_only_new_and_changed_photos_are_looked_at_again(colours):
    db_path, models, ids = colours
    index(db_path, models)
    db = whoto.open_db(db_path)
    a, b = ids["red"][:2]
    path = db.execute("SELECT path FROM photos WHERE id=?", (a,)).fetchone()[0]
    Path(path).write_bytes(_jpeg(look.Look.COLOURS["blue"]))
    db.execute("UPDATE photos SET size=size+1 WHERE id=?", (a,))  # as a scan does when a file changed
    db.execute("DELETE FROM photos WHERE id=?", (b,))
    db.commit()
    db.close()
    assert a not in find(db_path, models, "red"), "its old numbers aren't used"
    assert index(db_path, models) == 1
    assert a in find(db_path, models, "blue")[:9]
    assert b not in find(db_path, models, "red")


def test_broken_and_missing_photos(colours):
    db_path, models, ids = colours
    db = whoto.open_db(db_path)
    p = {i: Path(db.execute("SELECT path FROM photos WHERE id=?", (i,)).fetchone()[0]) for i in ids["red"][:2]}
    a, b = p
    p[a].write_bytes(b"not a photo")
    p[b].unlink()
    index(db_path, models)
    assert look.look_todo(db, db_path)[0] == [b], "the missing one is tried again, the broken one isn't"
    db.close()


def test_a_model_that_gives_nonsense_is_refused(colours, monkeypatch):
    db_path, models, _ = colours
    monkeypatch.setattr(look.Look, "prepare", staticmethod(lambda img: np.zeros((3, 224, 224), np.float32) + .1))
    with pytest.raises(look.LookError, match="doesn't work on this computer"):
        index(db_path, models)


def test_the_search_page(colours, monkeypatch):
    db_path, models, ids = colours
    db = whoto.open_db(db_path)
    pid = db.execute("SELECT person_id FROM faces WHERE photo_id=?", (ids["red"][0],)).fetchone()[0]
    db.execute("UPDATE persons SET name='Anna', locked=1 WHERE id=?", (pid,))
    db.commit()
    db.close()
    app = whoto.create_app(str(db_path), models)
    c = app.test_client()
    shown = lambda q: [int(x) for x in __import__("re").findall(r'data-view="(\d+)"', c.get("/search?q=" + q, base_url="http://127.0.0.1:8765", follow_redirects=True).get_data(as_text=True))]
    assert sorted(shown("Anna")) == ids["red"]
    assert len(shown("photos+of+Anna+in+2012")) == 1 and len(shown("2012")) == 3 and not shown("Anna+1999")
    assert len(shown("Anna+2011-2013")) == 3
    html = get(c, "/photos?show=red").get_data(as_text=True)
    assert "lookStart" in html and not shown("red"), "not on yet: offers to turn it on"
    assert post(c, "/api/look/start").get_json()["ok"]
    for _ in range(200):
        s = get(c, "/api/look/status").get_json()
        if s["state"] != "running":
            break
        time.sleep(0.05)
    assert s["state"] == "done", s
    assert sorted(shown("something+red")[:8]) == ids["red"]
    assert set(shown("Anna+blue")) == set(ids["red"]), "the name has to fit; the rest only orders them"
    assert "Ready." in get(c, "/settings").get_data(as_text=True)


def test_search_text_is_shown_as_text(library):
    c = client_for(library[0])
    html = get(c, "/photos?show=%3Cscript%3Ealert(1)%3C/script%3E%22x").get_data(as_text=True)
    assert "<script>alert(1)" not in html and '>"x' not in html.split("<main>")[1].split("</main>")[0]
