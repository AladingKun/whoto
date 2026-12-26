"""Shared test setup. Run all tests with:  python -m pytest

Every test uses made-up libraries in a temporary folder. WHOTO_HOME points there before whoto is imported,
so the real library, thumbnails, models and backups next to the whoto package are never touched.
"""
import io
import os
import sys
import tempfile
import threading
from pathlib import Path

import numpy as np
import pytest

HOME = Path(tempfile.mkdtemp(prefix="whoto-tests-"))
os.environ["WHOTO_HOME"] = str(HOME)
os.environ.setdefault("PYTHONUTF8", "1")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import whoto  # noqa: E402  (after WHOTO_HOME)

BASE = "http://127.0.0.1:8765"  # what the browser sends: Host and Origin of Whoto's own pages


def _jpeg(color, size=(200, 150)):
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, "JPEG")
    return buf.getvalue()


def make_library(folder, people=3, faces_each=8, seed=3):
    """A small library: `people` people, each `faces_each` photos with one face in a different year (2010…),
    face embeddings close to that person's own point, real little JPEGs on disk. Grouped, not named.
    Returns (db path, {person index: [face ids]})."""
    folder = Path(folder)
    (folder / "photos").mkdir(parents=True, exist_ok=True)
    db_path = folder / "library.db"
    db = whoto.open_db(db_path)
    rng = np.random.default_rng(seed)
    centers = rng.normal(size=(people, 512))
    centers /= np.linalg.norm(centers, axis=1, keepdims=True)
    thumb = _jpeg((128, 100, 90), (64, 64))
    faces, fid = {}, 0
    for p in range(people):
        for k in range(faces_each):
            fid += 1
            path = folder / "photos" / f"p{p}_{k}.jpg"
            path.write_bytes(_jpeg((40 * p % 255, 90, 120)))
            cur = db.execute("INSERT INTO photos(path, mtime, size, width, height, taken, nfaces) VALUES(?,?,?,?,?,?,1)",
                             (str(path), 1.0, path.stat().st_size, 200, 150, f"{2010 + k}-06-{1 + p:02d} 12:00:00"))
            e = centers[p] + rng.normal(scale=0.025, size=512)
            e /= np.linalg.norm(e)
            db.execute("INSERT INTO faces(id, photo_id, x1, y1, x2, y2, score, px, turn) VALUES(?,?,?,?,?,?,?,?,9)",
                       (fid, cur.lastrowid, .3, .3, .6, .7, 0.9, 120))
            db.execute("INSERT INTO face_blobs(id, emb, thumb) VALUES(?,?,?)", (fid, e.astype(np.float16).tobytes(), thumb))
            faces.setdefault(p, []).append(fid)
    db.commit()
    whoto.recluster(db)
    db.close()
    return db_path, faces


def person_of(db_path, face_id):
    db = whoto.open_db(db_path)
    try:
        return db.execute("SELECT person_id FROM faces WHERE id=?", (face_id,)).fetchone()[0]
    finally:
        db.close()


@pytest.fixture
def library(tmp_path):
    """A grouped library of 3 people (unnamed)."""
    return make_library(tmp_path)


@pytest.fixture
def family_library(tmp_path):
    """A library of 6 named people, A..F (their person ids in `ids`), no relations yet."""
    db_path, faces = make_library(tmp_path, people=6, faces_each=4)
    db = whoto.open_db(db_path)
    ids = {}
    for p, letter in enumerate("ABCDEF"):
        pid = db.execute("SELECT person_id FROM faces WHERE id=?", (faces[p][0],)).fetchone()[0]
        db.execute("UPDATE persons SET name=?, locked=1 WHERE id=?", (f"Person {letter}", pid))
        ids[letter] = pid
    db.commit()
    db.close()
    return db_path, ids


def pytest_sessionfinish(session, exitstatus):
    """The temporary Whoto folder goes when the tests are done (pytest cleans up tmp_path itself)."""
    import shutil
    shutil.rmtree(HOME, ignore_errors=True)


def client_for(db_path):
    app = whoto.create_app(str(db_path))
    app.config["TESTING"] = True
    return app.test_client()


def settled_app(db_path, monkeypatch):
    """The app, after what it reads by itself at the start (where photos were taken) is finished:
    for tests that look at that, or at what's running. The map's files aren't downloaded."""
    monkeypatch.setattr("whoto.web.shared.ensure_map_files", lambda folder: None)
    before = set(threading.enumerate())
    app = whoto.create_app(str(db_path))
    for name in ("places_at_start", "run_places"):  # the first starts the second
        for t in set(threading.enumerate()) - before:
            if name in t.name:
                t.join(30)
                assert not t.is_alive(), f"{name} didn't finish"
    return app


def post(client, url, body=None, **headers):
    """A POST as Whoto's own page sends it."""
    h = {"Origin": BASE, **headers}
    return client.post(url, json=body or {}, headers=h, base_url=BASE)


def get(client, url, **headers):
    return client.get(url, headers=headers, base_url=BASE)
