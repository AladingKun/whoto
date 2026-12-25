"""What kind of picture it is: a real photo, or a document, a receipt, a card, a screenshot … Worked out from the numbers
look.py has for each photo, by comparing them with a list of descriptions. It sees what a picture looks like and doesn't
read it. What you say yourself (table photo_kind) counts more."""

import re
from contextlib import closing

import numpy as np

from .look import get_look, look_db, look_vector, look_vectors

SAYS = {
    "document": ("a printed document", "a page of text", "a letter", "a form", "a contract", "a page of a book", "handwritten notes on paper",
                 "a certificate", "a scanned document"),
    "receipt": ("a receipt", "an invoice", "a till receipt"),
    "card": ("a passport", "an id card", "a driving licence", "a bank card", "a business card"),
    "screenshot": ("a screenshot", "a screenshot of a phone", "a screenshot of a chat", "text messages on a phone", "a chat conversation",
                   "a screenshot of a website", "a web page", "a screenshot of an app", "a screenshot of a computer", "a user interface"),
    "board": ("a whiteboard with writing", "words written on a whiteboard", "notes on a flip chart", "a diagram drawn by hand", "a whiteboard",
              "handwriting with a marker", "a presentation slide", "a slide with a title", "a slide with bullet points", "a powerpoint slide",
              "a qr code", "a barcode"),
    "meme": ("a meme with text", "a meme", "a greeting card with text", "a greeting card", "a good morning greeting", "a happy birthday card",
             "an advertising poster", "a flyer", "a cartoon picture with words")}
# what real photos show. Things with writing on them are here too: a shop sign or a menu in a restaurant is still a photo
PHOTO = ("a person", "a portrait", "a group of people", "a child", "a baby", "a selfie", "a family at a table", "a landscape", "a mountain", "a beach",
         "the sky", "a street", "a building", "a room", "a kitchen", "food on a plate", "a drink", "an animal", "a dog", "a cat", "a flower", "a tree",
         "a car", "a sign on a street", "a shop", "a toy", "furniture", "clothes", "a boat", "snow", "a night scene", "a crowd", "a sports game",
         "a wedding", "a painting", "a statue", "a museum", "a book shelf", "a computer on a desk", "a phone in a hand", "a blurry picture",
         "a dark picture", "a menu in a restaurant", "a product package", "a box", "a birthday cake", "a tv", "a map", "a texture", "a machine",
         "a black and white photo", "a person giving a talk", "a conference", "a stage")
KINDS = ("photo", *SAYS)  # a kind is kept as its place in this list
SURE = .02  # how much closer to one of SAYS than to any of PHOTO: less, and it counts as a photo
SHOT = re.compile(r"screen.?shot|screen.?cap|bildschirmfoto|capture d.?.cran|captura de (pantalla|tela)|截图|截圖|截屏|螢幕|スクリーンショット|스크린샷", re.I)


def _texts(con, models_dir):
    """The descriptions as numbers, kept next to the photos' numbers: the model is only needed the first time."""
    con.execute("CREATE TABLE IF NOT EXISTS says(s TEXT PRIMARY KEY, v BLOB)")
    want = [x for v in SAYS.values() for x in v] + list(PHOTO)
    have = dict(con.execute("SELECT s, v FROM says").fetchall())
    if any(x not in have for x in want):
        model = get_look(models_dir)
        have = {x: np.asarray(model.text(x), np.float32).tobytes() for x in want}
        con.execute("DELETE FROM says")
        con.executemany("INSERT OR REPLACE INTO says VALUES(?,?)", have.items())
        con.commit()
    return np.stack([np.frombuffer(have[x], np.float32) for x in want])


def judge(V, T):
    """The kind of each photo (a place in KINDS). V: the photos' numbers, T: those of _texts."""
    out, ends = np.zeros(len(V), np.int8), np.cumsum([0] + [len(v) for v in SAYS.values()])
    for i in range(0, len(V), 16384):
        S = V[i:i + 16384].astype(np.float32) @ T.T
        sure = S[:, :ends[-1]].max(1) - S[:, ends[-1]:].max(1) > SURE
        # which kind: the two descriptions that fit best, so one odd one doesn't decide
        best = np.stack([np.sort(S[:, a:b], 1)[:, -2:].mean(1) for a, b in zip(ends, ends[1:])], 1).argmax(1)
        out[i:i + 16384] = np.where(sure, best + 1, 0)
    return out


def _named_so(path):
    return bool(SHOT.search(re.split(r"[/\\]", path)[-1]))


_GUESS = {}


def guess_kinds(db, db_path, models_dir):
    """(photo ids, their kinds) of every photo looked at. Raises LookError without the model."""
    v = look_vectors(db, db_path)
    if _GUESS.get("of") is not v:
        with closing(look_db(db_path)) as con:
            T = _texts(con, models_dir) if len(v[0]) else None
        kinds = judge(v[1], T) if len(v[0]) else np.zeros(0, np.int8)
        for i, p in db.execute("SELECT id, path FROM photos WHERE missing_since IS NULL"):  # some say it in their name
            if _named_so(p):
                k = np.searchsorted(v[0], i)
                if k < len(kinds) and v[0][k] == i:
                    kinds[k] = KINDS.index("screenshot")
        _GUESS.update(of=v, v=(v[0], kinds))
    return _GUESS["v"]


def guess_kind(db, db_path, models_dir, photo):
    """The same for one photo, or None when it wasn't looked at."""
    v = look_vector(db, db_path, photo)
    if v is None:
        return None
    if _named_so(db.execute("SELECT path FROM photos WHERE id=?", (photo,)).fetchone()[0]):
        return "screenshot"
    with closing(look_db(db_path)) as con:
        return KINDS[judge(v[None], _texts(con, models_dir))[0]]


def said_kinds(db):
    """{photo id: the kind you said}"""
    return {i: k for i, k in db.execute("SELECT photo_id, kind FROM photo_kind") if k in KINDS}


def set_kind(db, ids, kind):
    """You say what these photos are (None: leave it to Whoto again). Returns what was there, for Undo."""
    was = []
    for i in dict.fromkeys(ids):
        if db.execute("SELECT 1 FROM photos WHERE id=?", (i,)).fetchone():
            old = db.execute("SELECT kind FROM photo_kind WHERE photo_id=?", (i,)).fetchone()
            if (old[0] if old else None) != kind:
                was.append([i, old[0] if old else None])
    put_kinds(db, [(i, kind) for i, _ in was])
    return was


def put_kinds(db, rows):
    for i, k in rows:
        if k is None:
            db.execute("DELETE FROM photo_kind WHERE photo_id=?", (i,))
        else:
            db.execute("INSERT OR REPLACE INTO photo_kind SELECT id, ? FROM photos WHERE id=?", (k, i))
