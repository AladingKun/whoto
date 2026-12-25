"""Searching by what a photo shows ("beach at sunset"), on this computer: SigLIP 2, a model trained on pictures and their
captions in many languages. Every photo becomes a row of numbers, and so does a text; the closer the two, the better the
photo fits. (Like the faces in models.py, but for the whole picture.)

The numbers are kept in library.look.db next to the library, not in it: they can be worked out again, so they don't
make the backups bigger."""

import sqlite3
import threading
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

import cv2
import numpy as np

from .images import open_rgb
from . import device
from .models import _session, pick_providers


MODEL = "siglip2-base-patch16-224"  # Apache 2.0
MODEL_URL = "https://huggingface.co/onnx-community/siglip2-base-patch16-224-ONNX/resolve/main/"
FILES = {"tokenizer": "tokenizer.json", "text": "onnx/text_model_quantized.onnx",
         "gpu": "onnx/vision_model_fp16.onnx", "cpu": "onnx/vision_model_quantized.onnx"}
DOWNLOAD_MB = {"gpu": 500, "cpu": 410}  # what's downloaded in all, with a graphics card and without
SIDE, WORDS = 224, 64  # the picture's size and the longest text, as the model was trained
BATCH = 32


class LookError(RuntimeError):
    """Something the user can do something about: shown as it is."""


def look_dir(models_dir):
    return Path(models_dir) / "search"


def _file(models_dir, what, progress=None):
    """A model file, downloaded the first time."""
    path = look_dir(models_dir) / Path(FILES[what]).name
    if path.exists():
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    nth = {"tokenizer": 1, "text": 2}.get(what, 3)
    part = path.with_name(path.name + ".part")

    def hook(n, bs, total):
        if progress and total > 0:
            progress(f"Downloading the search model (one time): part {nth} of 3, {min(100, n * bs * 100 // total)}%", min(n * bs, total), total)
    try:
        urllib.request.urlretrieve(MODEL_URL + FILES[what], part, hook)  # raises if it's cut off
    except OSError as e:
        part.unlink(missing_ok=True)
        raise LookError(f"Couldn't download the search model ({e}). Check the internet connection and try again.") from e
    part.replace(path)
    return path


def _tokenizer(path):
    try:
        from tokenizers import Tokenizer
        if not hasattr(Tokenizer, "encode"):  # 1.0 works differently
            raise ImportError("tokenizers 1.0 or newer")
    except ImportError as e:
        raise LookError("Searching by what's in a photo needs one more package. Stop Whoto, run pip install -r requirements.txt "
                        "in Whoto's Python environment, and start it again.") from e
    return Tokenizer.from_file(str(path))


def _unit(X):
    X = np.asarray(X, np.float32)
    return X / np.maximum(np.linalg.norm(X, axis=1, keepdims=True), 1e-9)


class Look:
    """The model: images() and text() give rows of numbers that can be compared."""

    def __init__(self, models_dir, provider="auto", progress=None):
        self.tok = _tokenizer(_file(models_dir, "tokenizer", progress))
        self._text = _session(_file(models_dir, "text", progress), ["CPUExecutionProvider"])  # one short text: no need for a GPU
        self.models_dir, self.lock, self._images, self.checked = models_dir, threading.Lock(), None, False
        self.provider, self.progress = provider, progress

    def _load_images(self, providers):
        what = "cpu" if providers[0] == "CPUExecutionProvider" else "gpu"
        self._images = _session(_file(self.models_dir, what, self.progress), providers)
        if what == "gpu" and self._images.get_providers()[0] == "CPUExecutionProvider":  # the GPU couldn't start
            self._images = _session(_file(self.models_dir, "cpu", self.progress), ["CPUExecutionProvider"])

    @staticmethod
    def _run(sess, x):
        """The model's one row of numbers per input (its "pooler_output")."""
        names = [o.name for o in sess.get_outputs()]
        pick = next((n for n in names if n in ("pooler_output", "image_embeds", "text_embeds")), None)
        i = sess.get_inputs()[0]
        x = x.astype({"tensor(float16)": np.float16, "tensor(int64)": np.int64, "tensor(int32)": np.int32}.get(i.type, np.float32))
        feed = {i.name: x}
        for extra in sess.get_inputs()[1:]:  # an attention mask, if this export has one: every place counts, as in training
            feed[extra.name] = np.ones_like(x)
        out = sess.run([pick] if pick else None, feed)
        out = next(o for o in out if o.ndim == 2)
        return _unit(out)

    @staticmethod
    def prepare(img):
        """A photo (RGB) as the model wants it: squeezed to a square, values from -1 to 1."""
        a = cv2.resize(np.asarray(img), (SIDE, SIDE), interpolation=cv2.INTER_AREA)
        return (a.astype(np.float32) / 127.5 - 1).transpose(2, 0, 1)

    def images(self, prepared):
        with self.lock:
            if self._images is None:
                self._load_images(pick_providers(self.provider))
                self._check()
            return self._run(self._images, np.stack(prepared))

    def text(self, s):
        s = " ".join(s.lower().split())
        if s.isascii():
            s = f"this is a photo of {s}."
        end, pad = self.tok.token_to_id("<eos>"), self.tok.token_to_id("<pad>")
        ids = self.tok.encode(s, add_special_tokens=False).ids[:WORDS - 1] + [1 if end is None else end]
        ids += [pad or 0] * (WORDS - len(ids))
        return self._run(self._text, np.array([ids]))[0]

    COLOURS = {"red": (220, 20, 20), "green": (20, 170, 40), "blue": (20, 50, 220), "yellow": (245, 220, 20)}

    def _check(self):
        """Does it work on this computer? Plain colours must match their names. Some graphics cards give nonsense
        without any error: then the processor is used."""
        T = np.stack([self.text(f"the colour {c}") for c in self.COLOURS])
        P = np.stack([self.prepare(np.full((64, 64, 3), rgb, np.uint8)) for rgb in self.COLOURS.values()])
        for again in (True, False):
            try:
                S = self._run(self._images, P) @ T.T
                S = S - S.mean(0)  # some words are close to every picture
                if np.isfinite(S).all() and (S.argmax(1) == np.arange(len(T))).sum() >= 3:
                    self.checked = True
                    return
                why = "it doesn't recognise plain colours"
            except Exception as e:
                why = f"{type(e).__name__}: {e}"
            if again and self._images.get_providers()[0] != "CPUExecutionProvider":
                print(f"The search model doesn't work on this graphics card ({why}): using the processor.", flush=True)
                self._images = _session(_file(self.models_dir, "cpu", self.progress), ["CPUExecutionProvider"])
            else:
                self._images = None
                raise LookError(f"The search model doesn't work on this computer ({why}).")


_LOOKS, _LOOKS_LOCK = {}, threading.Lock()


def get_look(models_dir, provider="auto", progress=None):
    """The model, loaded once."""
    with _LOOKS_LOCK:
        key = (str(models_dir), provider, device.mode())
        if key not in _LOOKS:
            _LOOKS[key] = Look(models_dir, provider, progress)
        return _LOOKS[key]


# ---- the photos' numbers -------------------------------------------------------------------------------------

def look_db(db_path):
    p = Path(db_path)
    f = p.with_name(p.stem + ".look.db")
    con = sqlite3.connect(str(f), timeout=60, check_same_thread=False)
    try:
        con.execute("PRAGMA schema_version").fetchone()
    except sqlite3.DatabaseError as e:
        if type(e) is not sqlite3.DatabaseError:  # only busy, or can't be opened now
            raise
        print("The search file is damaged: starting a new one.", flush=True)  # everything in it can be worked out again
        con.close()
        f.unlink()
        con = sqlite3.connect(str(f), timeout=60, check_same_thread=False)
    con.execute("CREATE TABLE IF NOT EXISTS look(photo_id INTEGER PRIMARY KEY, file TEXT NOT NULL, v BLOB)")  # v NULL: can't be read
    con.execute("CREATE INDEX IF NOT EXISTS look_file ON look(file)")  # which photos are done, without reading all the numbers
    con.execute("CREATE TABLE IF NOT EXISTS model(name TEXT)")
    if [r[0] for r in con.execute("SELECT name FROM model")] != [MODEL]:  # numbers of another model can't be compared
        con.execute("DELETE FROM look")
        con.execute("DROP TABLE IF EXISTS says")  # the descriptions of kinds.py
        con.execute("DELETE FROM model")
        con.execute("INSERT INTO model VALUES(?)", (MODEL,))
    con.commit()
    return con


def _which(path, size, mtime):
    return f"{path.replace(chr(92), '/').rsplit('/', 1)[-1]}|{size}|{int(mtime or 0)}"


def look_vector(db, db_path, photo):
    """One photo's numbers, or None. (Without reading those of all the others.)"""
    r = db.execute("SELECT path, size, mtime FROM photos WHERE id=?", (photo,)).fetchone()
    with closing(look_db(db_path)) as con:
        v = con.execute("SELECT file, v FROM look WHERE photo_id=?", (photo,)).fetchone()
    return np.frombuffer(v[1], np.float16) if r and v and v[1] and v[0] == _which(*r) else None


def _files(db):
    """{photo id: which file it is}: photo numbers are used again after photos go, and a file can change. (Only the file's
    name, so moving a library between Windows and WSL changes nothing.)"""
    return {r[0]: _which(*r[1:]) for r in db.execute("SELECT id, path, size, mtime FROM photos ORDER BY taken IS NULL, taken DESC, id DESC")}


def _missing(db):
    return {r[0] for r in db.execute("SELECT id FROM photos WHERE missing_since IS NOT NULL")}


def look_todo(db, db_path):
    """Photos not looked at yet, newest first."""
    files = _files(db)
    with closing(look_db(db_path)) as con:
        have = dict(con.execute("SELECT photo_id, file FROM look").fetchall())
    gone = _missing(db)
    return [i for i, f in files.items() if have.get(i) != f and i not in gone], files


def look_at_photos(db, db_path, models_dir, progress=None, stop=None, workers=8):
    """Work out the numbers of every photo that has none yet. Can be stopped and carried on. Returns how many."""
    progress, stop = progress or (lambda *a: None), stop or (lambda: False)
    todo, files = look_todo(db, db_path)
    if not todo:
        return 0
    device.load(db)
    progress("Loading the search model …", 0, len(todo))
    model = get_look(models_dir, progress=progress)
    paths = dict(db.execute("SELECT id, path FROM photos").fetchall())

    def read(i):
        try:
            return Look.prepare(open_rgb(paths[i], 512)[0])
        except FileNotFoundError:
            return False  # the drive may be away: tried again next time
        except Exception:
            return None  # broken: not tried again until the file changes
    done = 0
    with closing(look_db(db_path)) as con, ThreadPoolExecutor(workers) as pool:
        # photos that are gone, or whose number now belongs to another photo
        con.executemany("DELETE FROM look WHERE photo_id=?", [(r[0],) for r in con.execute("SELECT photo_id, file FROM look").fetchall()
                                                              if files.get(r[0]) != r[1]])
        chunks = [todo[s:s + BATCH] for s in range(0, len(todo), BATCH)]
        ahead = [pool.map(read, c) for c in chunks[:2]]  # the next photos are read while the model works
        for n, c in enumerate(chunks):
            if stop():
                break
            got = list(ahead.pop(0))
            if n + 2 < len(chunks):
                ahead.append(pool.map(read, chunks[n + 2]))
            ok = [k for k, x in enumerate(got) if x is not None and x is not False]
            V = model.images([got[k] for k in ok]).astype(np.float16) if ok else []
            rows = [(c[k], files[c[k]], v.tobytes()) for k, v in zip(ok, V)] + [(i, files[i], None) for i, x in zip(c, got) if x is None]
            con.executemany("INSERT OR REPLACE INTO look VALUES(?,?,?)", rows)
            con.commit()
            done += len(c)
            progress(f"Looking at your photos: {done:,} of {len(todo):,}", done, len(todo))
    return done


def forget_looks(db_path, ids=None):
    """Photos that left the library (None: all of them, to look at them again)."""
    try:
        with closing(look_db(db_path)) as con:
            if ids is None:
                con.execute("DELETE FROM look")
            else:
                con.executemany("DELETE FROM look WHERE photo_id=?", [(i,) for i in ids])
            con.commit()
    except sqlite3.Error as e:  # not important: numbers of photos that aren't there are never used
        print(f"Couldn't clean up the search: {e}", flush=True)
        if ids is None:
            raise


_VECTORS, _VECTORS_LOCK = {}, threading.Lock()


def look_vectors(db, db_path):
    """(photo ids, their numbers) of every photo looked at, kept in memory. When only the library changes (photos go to Trash,
    or get another date), they aren't read again. The same pair comes back as long as nothing changed."""
    with _VECTORS_LOCK:
        f = Path(db_path).with_name(Path(db_path).stem + ".look.db")
        with closing(look_db(db_path)) as con:
            st = f.stat()
            key = (str(f), st.st_mtime_ns, st.st_size)
            if _VECTORS.get("file") != key:
                rows = con.execute("SELECT photo_id, file, v FROM look WHERE v IS NOT NULL ORDER BY photo_id").fetchall()
                V = np.frombuffer(b"".join(r[2] for r in rows), np.float16).reshape(len(rows), -1) if rows else np.zeros((0, 1), np.float16)
                _VECTORS.clear()
                _VECTORS.update(file=key, ids=np.array([r[0] for r in rows], np.int64), of=[r[1] for r in rows], V=V)
        now = (key, (db.execute("SELECT v FROM meta WHERE k='photos_version'").fetchone() or [0])[0],
               *db.execute("SELECT COUNT(*), IFNULL(MAX(id), 0) FROM photos").fetchone())
        if _VECTORS.get("now") != now:
            gone, files = _missing(db), _files(db)
            ok = np.array([files.get(i) == f and i not in gone for i, f in zip(_VECTORS["ids"].tolist(), _VECTORS["of"])], bool)
            if "v" not in _VECTORS or not np.array_equal(ok, _VECTORS["ok"]):
                _VECTORS.update(ok=ok, v=(_VECTORS["ids"], _VECTORS["V"]) if ok.all() else (_VECTORS["ids"][ok], _VECTORS["V"][ok]))
            _VECTORS["now"] = now
        return _VECTORS["v"]


def look_for(db, db_path, models_dir, text, among=None, limit=1000):
    """Photos that fit the text best, best first: [(photo id, score)]. among: only these photo ids."""
    ids, V = look_vectors(db, db_path)
    if among is not None:
        m = np.isin(ids, np.asarray(list(among), np.int64))
        ids, V = ids[m], V[m]
    if not len(ids):
        return []
    t = get_look(models_dir).text(text)
    s = np.concatenate([V[i:i + 16384].astype(np.float32) @ t for i in range(0, len(V), 16384)])
    o = np.argsort(-s, kind="stable")[:limit]
    return list(zip(ids[o].tolist(), s[o].tolist()))
