#!/usr/bin/env python3
"""
Whoto - group your photo library by the people in it. Runs 100% offline.

  python whoto.py scan  "D:/Photos"      # find faces, then group them
  python whoto.py serve                  # open the web UI to name/fix people
  python whoto.py export "D:/People"     # one folder per named person

Pipeline: SCRFD face detector -> ArcFace embeddings (InsightFace buffalo_l
models, run with onnxruntime) -> Chinese-whispers clustering on a k-NN graph.
Everything is stored in one SQLite file, so scans are incremental and your
names/corrections survive re-scans.
"""
import argparse
import base64
import csv
import hashlib
import io
import json
import math
import os
import random
import re
import threading
import shutil
import sqlite3
import sys
import time
import urllib.request
import zipfile
from collections import deque
from contextlib import closing
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import cv2
import numpy as np
import onnxruntime as ort
from PIL import Image, ImageOps

# Big panoramas and scans (100-400 megapixels) are real photos, not "decompression bombs": Pillow's default
# refuses images over 179 MP, so their faces were never found. Every photo is shrunk to MAX_SIDE when read
# (JPEGs are even decoded small), so allow up to 400 MP, and without the warning for each one.
Image.MAX_IMAGE_PIXELS = 200_000_000  # Pillow refuses twice this
import warnings  # noqa: E402

warnings.simplefilter("ignore", Image.DecompressionBombWarning)

try:
    import pillow_heif  # iPhone .HEIC support

    pillow_heif.register_heif_opener()
except Exception:  # pragma: no cover
    pillow_heif = None

# data (library.db, models/, cache/) lives next to this file, so the folder can be moved as a whole
APP_DIR = Path(os.environ.get("WHOTO_HOME") or os.environ.get("FACESORT_HOME") or Path(__file__).resolve().parent)
MODEL_URL = "https://github.com/deepinsight/insightface/releases/download/v0.7/buffalo_l.zip"
EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff", ".heic", ".heif"}
MAX_SIDE = 2048          # images are decoded at most this big (plenty for faces)
MIN_FACE_PX = 20         # ignore detections smaller than this (in decoded pixels)
DEFAULTS = {"threshold": 0.50, "min_faces": 3, "min_score": 0.65, "min_px": 40}

# ----------------------------------------------------------------------------
# Models
# ----------------------------------------------------------------------------

MODEL_PROGRESS = None  # set during a scan from the web UI: called with the download's percent, shown on the page


def ensure_models(model_dir: Path):
    det, rec = model_dir / "det_10g.onnx", model_dir / "w600k_r50.onnx"
    if det.exists() and rec.exists():
        return det, rec
    model_dir.mkdir(parents=True, exist_ok=True)
    zpath = model_dir / "buffalo_l.zip.part"
    print(f"Downloading face models (~280 MB, one time) to {model_dir} ...")
    last = [-1]

    def hook(n, bs, total):
        if total > 0:
            pct = min(100, n * bs * 100 // total)
            print(f"\r  {pct:3d}%", end="", flush=True)
            if MODEL_PROGRESS and pct != last[0]:
                last[0] = pct
                MODEL_PROGRESS(pct)

    urllib.request.urlretrieve(MODEL_URL, zpath, hook)
    print()
    with zipfile.ZipFile(zpath) as z:
        for name in z.namelist():
            base = os.path.basename(name)
            if base in (det.name, rec.name):
                with z.open(name) as src, open(model_dir / base, "wb") as dst:
                    shutil.copyfileobj(src, dst)
    zpath.unlink()
    return det, rec


def pick_providers(pref: str):
    avail = ort.get_available_providers()
    wanted = {
        "auto": ["CUDAExecutionProvider", "DmlExecutionProvider", "CPUExecutionProvider"],
        "cuda": ["CUDAExecutionProvider", "CPUExecutionProvider"],
        "directml": ["DmlExecutionProvider", "CPUExecutionProvider"],
        "coreml": ["CoreMLExecutionProvider", "CPUExecutionProvider"],
        "cpu": ["CPUExecutionProvider"],
    }[pref]
    chosen = [p for p in wanted if p in avail] or ["CPUExecutionProvider"]
    if "CUDAExecutionProvider" in chosen and hasattr(ort, "preload_dlls"):
        try:  # load CUDA/cuDNN from the nvidia-* pip packages, if installed
            ort.preload_dlls()
        except Exception:
            pass
    return chosen


def _session(path, providers, threads=0):
    so = ort.SessionOptions()
    so.log_severity_level = 3
    so.intra_op_num_threads = threads  # 0 = all cores
    return ort.InferenceSession(str(path), so, providers=providers)


class _Gate:
    """Lets only a few threads run the model at once. On a GPU every thread that runs
    the model at the same time needs its own working memory; 3-4 already keep it busy."""

    def __init__(self, sess, slots):
        import threading
        self.sem = threading.BoundedSemaphore(slots) if slots else None
        self.sess = sess

    def run(self, *a):
        if self.sem is None:
            return self.sess.run(*a)
        with self.sem:
            return self.sess.run(*a)


class Detector:
    """SCRFD-10G (det_10g.onnx) with 5-point landmarks."""

    def __init__(self, path, providers, size=640, thresh=0.5, nms=0.4, threads=0, gpu_slots=4):
        self.sess = _session(path, providers, threads)
        self.inp = self.sess.get_inputs()[0].name
        self.gate = _Gate(self.sess, gpu_slots if self.sess.get_providers()[0] != "CPUExecutionProvider" else 0)
        self.size = int(size) // 32 * 32
        self.thresh, self.nms = thresh, nms
        self._centers = {}

    def _anchor_centers(self, stride):
        if stride not in self._centers:
            f = self.size // stride
            c = np.stack(np.mgrid[:f, :f][::-1], axis=-1).astype(np.float32).reshape(-1, 2) * stride
            self._centers[stride] = np.repeat(c, 2, axis=0)  # 2 anchors per location
        return self._centers[stride]

    def detect(self, img):
        S = self.size
        h, w = img.shape[:2]
        scale = min(S / h, S / w)
        nh, nw = max(1, int(round(h * scale))), max(1, int(round(w * scale)))
        canvas = np.zeros((S, S, 3), np.uint8)
        canvas[:nh, :nw] = cv2.resize(img, (nw, nh), interpolation=cv2.INTER_AREA if scale < 1 else cv2.INTER_LINEAR)
        blob = cv2.dnn.blobFromImage(canvas, 1 / 128.0, (S, S), (127.5, 127.5, 127.5), swapRB=True)
        outs = self.gate.run(None, {self.inp: blob})
        if outs[0].ndim == 3:
            outs = [o[0] for o in outs]
        all_s, all_b, all_k = [], [], []
        for i, stride in enumerate((8, 16, 32)):
            sc = outs[i].reshape(-1)
            pos = np.where(sc >= self.thresh)[0]
            if not len(pos):
                continue
            c = self._anchor_centers(stride)[pos]
            b = outs[i + 3][pos] * stride
            k = outs[i + 6][pos] * stride
            all_b.append(np.stack([c[:, 0] - b[:, 0], c[:, 1] - b[:, 1], c[:, 0] + b[:, 2], c[:, 1] + b[:, 3]], 1))
            kp = np.empty((len(pos), 5, 2), np.float32)
            kp[:, :, 0] = c[:, :1] + k[:, 0::2]
            kp[:, :, 1] = c[:, 1:2] + k[:, 1::2]
            all_k.append(kp)
            all_s.append(sc[pos])
        if not all_s:
            return np.zeros((0, 4)), np.zeros((0, 5, 2)), np.zeros(0)
        s = np.concatenate(all_s)
        b = np.concatenate(all_b) / scale
        k = np.concatenate(all_k) / scale
        keep = _nms(b, s, self.nms)
        return b[keep], k[keep], s[keep]

    # A face that fills most of the photo (a close-up, often with the chin or forehead cut off) is bigger than
    # anything the detector learned: measured on crops of confirmed faces, a face filling 75% of the photo was
    # found 13% of the time, at 95% or cut off never. Shrunk with a black border around it, it's an ordinary
    # face again (found 100%). So every photo gets a second, small look like that: about a quarter of the work.
    CLOSE_SIZE, CLOSE_PAD = 320, 0.25

    def detect_all(self, img):
        """detect(), plus the close-up look. Boxes are kept inside the photo."""
        return self.add_close(img, *self.detect(img))

    def add_close(self, img, b, k, s):
        """Add what the close-up look finds (faces not found already), and keep boxes inside the photo."""
        small = self.__dict__.get("_small")
        if small is None:
            import copy
            small = copy.copy(self)
            small.size, small._centers, small._small = self.CLOSE_SIZE, {}, None
            self._small = small
        h, w = img.shape[:2]
        p = int(max(h, w) * self.CLOSE_PAD)
        cb, ck, cs = small.detect(cv2.copyMakeBorder(img, p, p, p, p, cv2.BORDER_CONSTANT, value=(0, 0, 0)))
        new = [i for i in range(len(cs)) if all(_iou(cb[i] - p, x) < 0.3 for x in b)]  # only faces the first look missed
        if new:
            b, k, s = np.concatenate([b, cb[new] - p]), np.concatenate([k, ck[new] - p]), np.concatenate([s, cs[new]])
        if len(b):
            b = np.stack([np.clip(b[:, 0], 0, w), np.clip(b[:, 1], 0, h), np.clip(b[:, 2], 0, w), np.clip(b[:, 3], 0, h)], 1)
        return b, k, s


def _nms(boxes, scores, thr):
    x1, y1, x2, y2 = boxes.T
    areas = (x2 - x1) * (y2 - y1)
    order = scores.argsort()[::-1]
    keep = []
    while order.size:
        i = order[0]
        keep.append(i)
        xx1 = np.maximum(x1[i], x1[order[1:]]); yy1 = np.maximum(y1[i], y1[order[1:]])
        xx2 = np.minimum(x2[i], x2[order[1:]]); yy2 = np.minimum(y2[i], y2[order[1:]])
        inter = np.maximum(0, xx2 - xx1) * np.maximum(0, yy2 - yy1)
        iou = inter / (areas[i] + areas[order[1:]] - inter + 1e-9)
        order = order[1:][iou <= thr]
    return np.array(keep, dtype=int)


ARCFACE_DST = np.array([[38.2946, 51.6963], [73.5318, 51.5014], [56.0252, 71.7366],
                        [41.5493, 92.3655], [70.7299, 92.2041]], np.float32)


def _similarity_transform(src, dst):
    """Least-squares similarity transform (Umeyama), src->dst, returns 2x3."""
    mu_s, mu_d = src.mean(0), dst.mean(0)
    sc, dc = src - mu_s, dst - mu_d
    A = dc.T @ sc / len(src)
    U, S, Vt = np.linalg.svd(A)
    d = np.array([1.0, -1.0 if np.linalg.det(A) < 0 else 1.0])
    R = U @ np.diag(d) @ Vt
    scale = (S * d).sum() / ((sc ** 2).sum() / len(src))
    t = mu_d - scale * R @ mu_s
    return np.hstack([scale * R, t[:, None]]).astype(np.float32)


class Embedder:
    """ArcFace R50 trained on WebFace600K (w600k_r50.onnx) -> 512-d unit vectors."""

    def __init__(self, path, providers, threads=0, gpu_slots=4):
        self.sess = _session(path, providers, threads)
        self.inp = self.sess.get_inputs()[0].name
        self.gate = _Gate(self.sess, gpu_slots if self.sess.get_providers()[0] != "CPUExecutionProvider" else 0)

    @staticmethod
    def align(img, kps):
        M = _similarity_transform(kps.astype(np.float32), ARCFACE_DST)
        return cv2.warpAffine(img, M, (112, 112), borderValue=0)

    def embed(self, crops):
        if not crops:
            return np.zeros((0, 512), np.float32)
        out = []
        for i in range(0, len(crops), 32):
            blob = cv2.dnn.blobFromImages(crops[i:i + 32], 1 / 127.5, (112, 112), (127.5,) * 3, swapRB=True)
            out.append(self.gate.run(None, {self.inp: blob})[0])
        e = np.concatenate(out).astype(np.float32)
        return e / np.linalg.norm(e, axis=1, keepdims=True)


# ----------------------------------------------------------------------------
# Images
# ----------------------------------------------------------------------------

def open_rgb(path, max_side=MAX_SIDE):
    im = Image.open(path)
    try:
        im.draft("RGB", (max_side, max_side))  # fast JPEG downscale while decoding
    except Exception:
        pass
    taken = None
    try:
        exif = im.getexif()
        raw = exif.get_ifd(0x8769).get(36867) or exif.get(306)
        if raw:
            taken = str(raw).strip().replace(":", "-", 2)[:19]
    except Exception:
        pass
    im = ImageOps.exif_transpose(im)
    if im.mode != "RGB":
        im = im.convert("RGB")
    if max(im.size) > max_side:
        im.thumbnail((max_side, max_side), Image.BILINEAR)
    return im, taken


def load_for_scan(path):
    try:
        im, taken = open_rgb(path)
        return np.asarray(im)[:, :, ::-1].copy(), taken, None
    except Exception as e:  # corrupt / unsupported file
        return None, None, f"{type(e).__name__}: {e}"


SCAN_DECODE = 1400  # scans decode a JPEG at half (or less) of its size while that's still at least this big
_ROTATE = {2: lambda a: cv2.flip(a, 1), 3: lambda a: cv2.rotate(a, cv2.ROTATE_180), 4: lambda a: cv2.flip(a, 0),
           5: lambda a: cv2.transpose(a), 6: lambda a: cv2.rotate(a, cv2.ROTATE_90_CLOCKWISE),
           7: lambda a: cv2.flip(cv2.transpose(a), -1), 8: lambda a: cv2.rotate(a, cv2.ROTATE_90_COUNTERCLOCKWISE)}


def _usual_size(w, h, max_side=MAX_SIDE):
    """The size load_for_scan() gives a w x h photo (Pillow's thumbnail rounding)."""
    if max(w, h) <= max_side:
        return w, h
    aspect = w / h
    if aspect >= 1:
        n = max_side / aspect
        y = max(min(math.floor(n), math.ceil(n), key=lambda v: abs(aspect - max_side / v) if v else 9e9), 1)
        return max_side, y
    n = max_side * aspect
    x = max(min(math.floor(n), math.ceil(n), key=lambda v: abs(aspect - v / max_side)), 1)
    return x, max_side


def load_for_scan_fast(path):
    """Like load_for_scan(), for scans: a big JPEG is decoded at half size or less (still at least
    SCAN_DECODE pixels: plenty to find and read faces), which skips the slow shrinking after decoding.
    Also returns (height, width) as load_for_scan() would give them, so stored sizes stay the same.
    (On 600 photos a scan went from 61 to 76 photos/s; face readings matched the usual ones at 0.999.)"""
    try:
        im = Image.open(path)
        full = im.size
        try:
            im.draft("RGB", (SCAN_DECODE, SCAN_DECODE))
        except Exception:
            pass
        taken, orient = None, 1
        try:
            exif = im.getexif()
            orient = exif.get(0x0112, 1) or 1
            raw = exif.get_ifd(0x8769).get(36867) or exif.get(306)
            if raw:
                taken = str(raw).strip().replace(":", "-", 2)[:19]
        except Exception:
            pass
        if im.mode != "RGB":
            im = im.convert("RGB")
        a = np.asarray(im)
        h, w = a.shape[:2]
        if max(h, w) > MAX_SIDE:
            k = MAX_SIDE / max(h, w)
            a = cv2.resize(a, (max(1, round(w * k)), max(1, round(h * k))), interpolation=cv2.INTER_AREA)
        a = cv2.cvtColor(a, cv2.COLOR_RGB2BGR)
        if orient in _ROTATE:
            a = _ROTATE[orient](a)
            if orient >= 5:
                full = full[::-1]
        uw, uh = _usual_size(*full)
        return np.ascontiguousarray(a), taken, None, (uh, uw)
    except Exception as e:  # corrupt / unsupported file
        return None, None, f"{type(e).__name__}: {e}", None


def face_turn(kps):
    """How far a face is turned, from its eyes, nose and mouth: 1 looking straight at the camera,
    0 the nose on the line of one cheek (side-on), below 0 a full profile."""
    le, re, no, lm, rm = np.asarray(kps, np.float32)
    a, b = sorted([no[0] - (le[0] + lm[0]) / 2, (re[0] + rm[0]) / 2 - no[0]])
    return float(a / b) if b > 0 else -1.0


def fill_turns(db, models_dir=None, log=None):
    """Faces from older versions don't know how turned they are: work it out from their face picture
    (one time, about 12 minutes for 180,000 faces)."""
    todo = [r[0] for r in db.execute("SELECT id FROM faces WHERE turn IS NULL")]
    if not todo:
        return 0
    import copy
    from concurrent.futures import ThreadPoolExecutor
    det, _ = load_models(models_dir or APP_DIR / "models")
    small = copy.copy(det)
    small.size, small._centers = 160, {}

    def one(th):
        img = cv2.imdecode(np.frombuffer(th, np.uint8), cv2.IMREAD_COLOR) if th else None
        if img is None:
            return 9.0
        b, k, _ = small.detect(img)
        if not len(b):
            return 9.0
        c = np.array(img.shape[1::-1], np.float32) / 2  # the face is in the middle of its picture
        return face_turn(k[int(np.argmin([np.linalg.norm((x[:2] + x[2:4]) / 2 - c) for x in b]))])

    t0, done = time.time(), 0
    with ThreadPoolExecutor(4) as pool:
        for i in range(0, len(todo), 2000):
            part = todo[i:i + 2000]
            th = dict(db.execute(f"SELECT id, thumb FROM face_blobs WHERE id IN ({','.join('?' * len(part))})", part).fetchall())
            out = list(pool.map(one, [th.get(f) for f in part]))
            db.executemany("UPDATE faces SET turn=? WHERE id=?", list(zip(out, part)))
            db.commit()
            done += len(part)
            msg = f"Checking which faces are side-on (one time): {done:,}/{len(todo):,}"
            if log:
                log.tick(msg, every=0)
            elif sys.stdout.isatty():
                print(f"\r  {msg}", end="", flush=True)
    if log:
        log.step(f"Checked {len(todo):,} faces for side-on views in {time.time() - t0:.0f}s")
    return len(todo)


def face_thumb(img, box, out=128):
    x1, y1, x2, y2 = box
    cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
    side = max(x2 - x1, y2 - y1) * 1.5
    s = out / side
    M = np.float32([[s, 0, out / 2 - cx * s], [0, s, out / 2 - cy * s]])
    crop = cv2.warpAffine(img, M, (out, out), flags=cv2.INTER_AREA, borderMode=cv2.BORDER_REPLICATE)
    return cv2.imencode(".jpg", crop, [cv2.IMWRITE_JPEG_QUALITY, 82])[1].tobytes()


def _scan_dir(d):
    subs, found = [], []
    try:
        with os.scandir(d) as it:
            ents = list(it)
            if any(e.name in EXPORT_MARKS for e in ents):  # a Whoto export: copies of photos already scanned
                return [], []
            for e in ents:
                try:
                    if e.is_dir(follow_symlinks=False):
                        if not e.name.startswith(".") and e.name != "@eaDir":
                            subs.append(e.path)
                    elif os.path.splitext(e.name)[1].lower() in EXTS and not e.name.startswith("._"):
                        found.append(e.path)
                except OSError:
                    pass
    except OSError:
        pass
    return subs, found


def _stat_many(paths):
    out = []
    for p in paths:
        try:
            st = os.stat(p)
            out.append((p, st.st_mtime, st.st_size))
        except OSError:
            pass
    return out


def list_images(roots, workers=32):
    """All images under `roots` as [(path, mtime, size)], sorted by path.

    Folders are read and files checked by many threads at once: on network drives
    and on Windows drives seen from WSL each call is slow, but they run well in parallel."""
    from concurrent.futures import FIRST_COMPLETED, wait
    out, ndirs = [], 0
    with ThreadPoolExecutor(workers) as pool:
        pending = {pool.submit(_scan_dir, r): "dir" for r in roots}
        while pending:
            finished, _ = wait(pending, return_when=FIRST_COMPLETED)
            for f in finished:
                kind = pending.pop(f)
                if kind == "dir":
                    ndirs += 1
                    subs, found = f.result()
                    for s in subs:
                        pending[pool.submit(_scan_dir, s)] = "dir"
                    for i in range(0, len(found), 200):
                        pending[pool.submit(_stat_many, found[i:i + 200])] = "stat"
                else:
                    out += f.result()
            print(f"\r  {ndirs:,} folders, {len(out):,} photos ", end="", flush=True)
    print()
    out.sort()
    return out


# ----------------------------------------------------------------------------
# Database
# ----------------------------------------------------------------------------

FACES_DDL = """CREATE TABLE IF NOT EXISTS faces(
  id INTEGER PRIMARY KEY,
  photo_id INTEGER NOT NULL REFERENCES photos(id) ON DELETE CASCADE,
  x1 REAL, y1 REAL, x2 REAL, y2 REAL,      -- box as fractions of photo width/height
  score REAL, px INTEGER,
  person_id INTEGER REFERENCES persons(id) ON DELETE SET NULL,
  pinned INTEGER DEFAULT 0,                -- confirmed: the user put this face here or confirmed it
  not_person INTEGER,                      -- user removed it from this person
  auto INTEGER DEFAULT 0,                  -- Whoto added it to a named person on its own (never trusted)
  turn REAL,                               -- how far the face is turned: 1 straight, below SIDE_TURN side-on (9: not known)
  ignored INTEGER DEFAULT 0);              -- no longer used (was "not important")"""
FACES_COLS = "id, photo_id, x1, y1, x2, y2, score, px, person_id, pinned, not_person, auto"
FACES_COLS_ALL = FACES_COLS + ", turn, ignored"  # what Undo saves of a deleted face (older undo steps: FACES_COLS)
# a face's blobs go when the face goes (also when its photo is deleted)
BLOBS_TRIGGER = ("CREATE TRIGGER IF NOT EXISTS faces_del AFTER DELETE ON faces "
                 "BEGIN DELETE FROM face_blobs WHERE id=old.id; END")

SCHEMA = """
CREATE TABLE IF NOT EXISTS photos(
  id INTEGER PRIMARY KEY, path TEXT UNIQUE NOT NULL, mtime REAL, size INTEGER,
  width INTEGER, height INTEGER, taken TEXT, nfaces INTEGER DEFAULT 0, error TEXT);
CREATE TABLE IF NOT EXISTS persons(
  id INTEGER PRIMARY KEY, name TEXT, locked INTEGER DEFAULT 0, hidden INTEGER DEFAULT 0);
""" + FACES_DDL + """
CREATE INDEX IF NOT EXISTS faces_person ON faces(person_id);
CREATE INDEX IF NOT EXISTS faces_photo ON faces(photo_id);
CREATE INDEX IF NOT EXISTS faces_notp ON faces(not_person) WHERE not_person IS NOT NULL;
-- the big, never-changing data of each face, kept apart so that changing a face's group
-- rewrites a small row instead of its thumbnail too
CREATE TABLE IF NOT EXISTS face_blobs(
  id INTEGER PRIMARY KEY,                  -- = faces.id
  emb BLOB NOT NULL,                       -- 512 float16 numbers (ArcFace)
  thumb BLOB);                             -- small JPEG of the face
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS undo(           -- what the user's last actions changed, to undo them
  id INTEGER PRIMARY KEY, time TEXT, label TEXT, data TEXT);
CREATE TABLE IF NOT EXISTS removed_faces(  -- faces the user deleted: not found again when the photo is rescanned
  id INTEGER PRIMARY KEY, photo_id INTEGER NOT NULL REFERENCES photos(id) ON DELETE CASCADE, emb BLOB NOT NULL);
CREATE INDEX IF NOT EXISTS removed_faces_photo ON removed_faces(photo_id);
CREATE TABLE IF NOT EXISTS photo_sig(       -- a tiny fingerprint of the whole photo, to tell copies from similar shots
  photo_id INTEGER PRIMARY KEY REFERENCES photos(id) ON DELETE CASCADE, sig BLOB);
CREATE TABLE IF NOT EXISTS left_out(       -- copies of photos the user left out: scans skip them
  path TEXT PRIMARY KEY, kept TEXT, time TEXT);
CREATE TABLE IF NOT EXISTS not_copies(     -- user said these two photos aren't copies (a < b)
  a INTEGER NOT NULL REFERENCES photos(id) ON DELETE CASCADE,
  b INTEGER NOT NULL REFERENCES photos(id) ON DELETE CASCADE, PRIMARY KEY(a, b));
CREATE TABLE IF NOT EXISTS photo_gps(       -- where the photo was taken (lat NULL: it has no location)
  photo_id INTEGER PRIMARY KEY REFERENCES photos(id) ON DELETE CASCADE, lat REAL, lon REAL, place TEXT);
CREATE INDEX IF NOT EXISTS photos_taken ON photos(taken);
CREATE INDEX IF NOT EXISTS photo_gps_lat ON photo_gps(lat) WHERE lat IS NOT NULL;
CREATE TABLE IF NOT EXISTS relations(      -- family: a is the parent / grandparent / aunt or uncle of b;
  a INTEGER NOT NULL REFERENCES persons(id) ON DELETE CASCADE,   -- for the others (spouse, sibling, cousin …) a < b
  b INTEGER NOT NULL REFERENCES persons(id) ON DELETE CASCADE,
  base TEXT NOT NULL, PRIMARY KEY(a, b, base));
CREATE TABLE IF NOT EXISTS relation_no(    -- a suggested relation the user said No to (not asked again)
  a INTEGER NOT NULL REFERENCES persons(id) ON DELETE CASCADE,
  b INTEGER NOT NULL REFERENCES persons(id) ON DELETE CASCADE,
  base TEXT NOT NULL, PRIMARY KEY(a, b, base));
CREATE TABLE IF NOT EXISTS not_same(       -- user answered "different people" (a < b)
  a INTEGER NOT NULL REFERENCES persons(id) ON DELETE CASCADE,
  b INTEGER NOT NULL REFERENCES persons(id) ON DELETE CASCADE,
  PRIMARY KEY(a, b));
"""


def open_db(path):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(str(path), timeout=60, check_same_thread=False)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA synchronous=NORMAL")
    db.executescript(SCHEMA)
    cols = {r["name"] for r in db.execute("PRAGMA table_info(faces)")}
    if "auto" not in cols:  # library from an older version
        db.execute("ALTER TABLE faces ADD COLUMN auto INTEGER DEFAULT 0")
        db.commit()
    if "turn" not in cols and "emb" not in cols:  # filled in from the face pictures at the next update
        db.execute("ALTER TABLE faces ADD COLUMN turn REAL")
        db.commit()
    if "ignored" not in cols and "emb" not in cols:
        db.execute("ALTER TABLE faces ADD COLUMN ignored INTEGER DEFAULT 0")
        db.commit()
    if "emb" not in cols:  # small indexes: pages ask "which faces are side-on / not important" often
        db.execute("CREATE INDEX IF NOT EXISTS faces_ignored ON faces(id) WHERE ignored=1")
        db.execute(f"CREATE INDEX IF NOT EXISTS faces_side ON faces(id) WHERE turn<{SIDE_TURN}")
        db.commit()
    if "cover" not in {r["name"] for r in db.execute("PRAGMA table_info(persons)")}:
        db.execute("ALTER TABLE persons ADD COLUMN cover INTEGER")  # face picked as the group's picture
        db.commit()
    if "fav" not in {r["name"] for r in db.execute("PRAGMA table_info(persons)")}:
        db.execute("ALTER TABLE persons ADD COLUMN fav INTEGER DEFAULT 0")  # ★ favourite: first on the People page
    for t in ("relations", "relation_no"):  # friends, classmates and colleagues are no longer kept
        if db.execute("SELECT 1 FROM sqlite_master WHERE name=?", (t,)).fetchone():
            db.execute(f"DELETE FROM {t} WHERE base IN ('friend', 'classmate', 'colleague')")
    if "sex" not in {r["name"] for r in db.execute("PRAGMA table_info(persons)")}:
        db.execute("ALTER TABLE persons ADD COLUMN sex TEXT")  # 'm' / 'f', known from relations (father, sister …)
        db.commit()
    if "emb" in cols:  # older versions kept the blobs in the faces table: move them out
        _move_blobs(db)
    db.execute(BLOBS_TRIGGER)
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='faces_state3'").fetchone():
        print("Updating the library (one time, can take a minute) ...", flush=True)
        # lets "which face is in which group" be read without reading every thumbnail
        db.execute("DROP INDEX IF EXISTS faces_state")
        db.execute("DROP INDEX IF EXISTS faces_state2")
        db.execute("CREATE INDEX faces_state3 ON faces(person_id, pinned, auto, not_person)")
    # a random id per library, so cached images of one library are never shown for another
    db.execute("INSERT OR IGNORE INTO meta VALUES('library_id', ?)", (os.urandom(8).hex(),))
    db.commit()
    return db


def connect_db(path):
    """A connection to a library that open_db() has already set up: skips the setup checks,
    which cost a write on every open."""
    db = sqlite3.connect(str(path), timeout=60, check_same_thread=False)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("PRAGMA synchronous=NORMAL")
    return db


def _move_blobs(db):
    n = db.execute("SELECT COUNT(*) FROM faces").fetchone()[0]
    print(f"Updating the library (one time, a few minutes for {n:,} faces): storing face data "
          "separately so re-grouping saves faster ...", flush=True)
    t0 = time.time()
    db.commit()
    db.execute("PRAGMA foreign_keys=OFF")  # dropping the old table must not touch other tables
    try:
        db.execute("BEGIN")
        db.execute("DELETE FROM face_blobs")
        db.execute("INSERT INTO face_blobs(id, emb, thumb) SELECT id, emb, thumb FROM faces")
        db.execute("DROP TABLE IF EXISTS faces_new")
        db.execute(FACES_DDL.replace("IF NOT EXISTS faces(", "faces_new(", 1))
        db.execute(f"INSERT INTO faces_new({FACES_COLS}) SELECT {FACES_COLS} FROM faces")
        db.execute("DROP TABLE faces")  # its indexes go with it; recreated below
        db.execute("ALTER TABLE faces_new RENAME TO faces")
        db.commit()
    except BaseException:
        db.rollback()
        raise
    finally:
        db.execute("PRAGMA foreign_keys=ON")
    db.executescript(SCHEMA)
    db.execute("CREATE INDEX IF NOT EXISTS faces_state3 ON faces(person_id, pinned, auto, not_person)")
    db.commit()
    print(f"  moved in {time.time() - t0:.0f}s; compacting the library file ...", flush=True)
    db.execute("VACUUM")
    print(f"  done in {time.time() - t0:.0f}s", flush=True)


def add_faces(db, rows):
    """Insert faces. rows: (photo_id, x1, y1, x2, y2, score, px, emb bytes, thumb bytes,
    person_id, pinned, not_person, auto[, turn[, ignored]]). Returns the new face ids."""
    out = []
    for r in rows:
        fid = db.execute("INSERT INTO faces(photo_id,x1,y1,x2,y2,score,px,person_id,pinned,not_person,auto,turn,ignored) "
                         "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)", r[:7] + tuple(r[9:13]) + (r[13] if len(r) > 13 else None,
                                                                   r[14] if len(r) > 14 else 0)).lastrowid
        db.execute("INSERT OR REPLACE INTO face_blobs(id, emb, thumb) VALUES(?,?,?)", (fid, r[7], r[8]))
        out.append(fid)
    return out


def bump_faces_version(db, photos=False):
    """Call before adding or deleting faces: tells face_data() its cache is out of date.
    photos=True: photos are added, changed or removed too."""
    for k in ("faces_version",) + (("photos_version",) if photos else ()):
        db.execute("INSERT INTO meta VALUES(?, '1') ON CONFLICT(k) DO UPDATE SET v=CAST(v AS INTEGER)+1", (k,))


_FACE_CACHE = {}


def face_data(db):
    """Embeddings and fixed facts of every face, as numpy arrays sorted by face id:
    {ids, photo, score, px, E}. Kept in memory and in a file next to the library, because
    reading them from the database means reading every thumbnail too (slow, especially in WSL)."""
    import threading
    dbfile = Path(db.execute("PRAGMA database_list").fetchone()[2])
    key = _face_key(db)
    lock = _FACE_CACHE.setdefault(("lock", dbfile), threading.Lock())
    with lock:
        hit = _FACE_CACHE.get(dbfile)
        if hit and np.array_equal(hit[0], key):
            return hit[1]
        cfile = dbfile.with_name(dbfile.stem + ".faces.npz")
        # The file is only there to make the next start quick, so it's written again only when
        # bringing it up to date would mean reading many faces.
        pk = ("pending", dbfile)  # faces read since the file was written
        data = None
        if hit:  # in memory but out of date (faces deleted or added): read only what's new
            o = hit[1]
            data, nnew = _face_data_update(db, {"ids": o["ids"], "photo": o["photo"], "score": o["score"], "px": o["px"], "emb": o["E"]})
            _FACE_CACHE[pk] = _FACE_CACHE.get(pk, 0) + nnew
        if data is None:
            try:
                with np.load(cfile) as z:
                    old = {k: z[k] for k in ("ids", "photo", "score", "px", "emb")}
                    same = np.array_equal(z["key"], key)
                data, nnew = (old, 0) if same else _face_data_update(db, old)
                _FACE_CACHE[pk] = nnew
            except Exception:
                pass
        if data is None:
            rows = db.execute("SELECT f.id, f.photo_id, f.score, f.px, b.emb FROM faces f "
                              "JOIN face_blobs b ON b.id=f.id ORDER BY f.id").fetchall()
            data = {"ids": np.array([r[0] for r in rows], np.int64),
                    "photo": np.array([r[1] for r in rows], np.int64),
                    "score": np.array([r[2] for r in rows], np.float32),
                    "px": np.array([r[3] for r in rows], np.int32),
                    "emb": np.frombuffer(b"".join(r[4] for r in rows), np.float16).reshape(-1, 512)}
            _FACE_CACHE[pk] = 10 ** 9
        E = data["emb"] if data["emb"].dtype == np.float32 else data["emb"].astype(np.float32)
        E /= np.maximum(np.linalg.norm(E, axis=1, keepdims=True), 1e-9)
        out = {"ids": data["ids"], "photo": data["photo"], "score": data["score"], "px": data["px"], "E": E}
        _FACE_CACHE[dbfile] = (key, out)
        if _FACE_CACHE.get(pk, 0) > 2000:  # written in the background
            _FACE_CACHE[pk] = 0
            threading.Thread(target=_save_face_data, args=(cfile, key, out)).start()
        return out


def _face_key(db):
    ver = db.execute("SELECT v FROM meta WHERE k='faces_version'").fetchone()
    return np.array([int(ver[0]) if ver else 0,
                     db.execute("SELECT COUNT(*) FROM faces").fetchone()[0],
                     db.execute("SELECT IFNULL(MAX(id), 0) FROM faces").fetchone()[0]], np.int64)


def face_data_dropped(db, before, ids):
    """Faces `ids` were just deleted (and committed), and face_data was up to date with key
    `before` until then: update the copy in memory instead of reading the faces again."""
    import threading
    dbfile = Path(db.execute("PRAGMA database_list").fetchone()[2])
    with _FACE_CACHE.setdefault(("lock", dbfile), threading.Lock()):
        hit = _FACE_CACHE.get(dbfile)
        if not hit or not np.array_equal(hit[0], before):
            return
        keep = ~np.isin(hit[1]["ids"], np.asarray(list(ids), np.int64))
        out = {k: v[keep] for k, v in hit[1].items()}
        key = _face_key(db)
        if len(out["ids"]) == key[1] and (out["ids"][-1] if len(out["ids"]) else 0) == key[2]:
            _FACE_CACHE[dbfile] = (key, out)


def _save_face_data(cfile, key, out):
    try:
        tmp = cfile.with_name(f"{cfile.name}.{os.getpid()}.{time.time_ns()}.tmp")
        with open(tmp, "wb") as f:
            np.savez(f, key=key, ids=out["ids"], photo=out["photo"], score=out["score"], px=out["px"],
                     emb=out["E"].astype(np.float16))
        os.replace(tmp, cfile)
    except OSError:
        pass


def _face_data_update(db, old):
    """Bring a saved copy of face_data up to date by reading only the faces that are new
    (deleting faces, or a scan adding some, shouldn't mean reading all of them again).
    A face counts as the same if its number, photo and detection score are the same."""
    cur = db.cursor()
    cur.row_factory = None
    now = np.array(cur.execute("SELECT id, photo_id, score FROM faces ORDER BY id").fetchall(), np.float64).reshape(-1, 3)
    ids = now[:, 0].astype(np.int64)
    pos = np.clip(np.searchsorted(old["ids"], ids), 0, max(len(old["ids"]) - 1, 0))
    same = np.zeros(len(ids), bool)
    if len(old["ids"]):
        same = ((old["ids"][pos] == ids) & (old["photo"][pos] == now[:, 1].astype(np.int64))
                & (old["score"][pos] == now[:, 2].astype(np.float32)))
    new = ids[~same]
    if len(new) > max(20000, len(ids) // 2):  # mostly new: reading everything is just as quick
        return None, 0
    rows = {}
    for s in range(0, len(new), 500):
        ch = new[s:s + 500].tolist()
        for r in cur.execute(f"SELECT f.id, f.photo_id, f.score, f.px, b.emb FROM faces f JOIN face_blobs b ON b.id=f.id "
                             f"WHERE f.id IN ({','.join('?' * len(ch))})", ch):
            rows[r[0]] = r
    if len(rows) != len(new):  # changed while reading
        return None, 0
    keep = pos[same]
    out = {k: np.empty((len(ids),) + old[k].shape[1:], old[k].dtype) for k in ("ids", "photo", "score", "px", "emb")}
    for k in out:
        out[k][same] = old[k][keep]
    out["ids"][~same] = new
    if len(new):
        nr = [rows[i] for i in new.tolist()]
        out["photo"][~same] = [r[1] for r in nr]
        out["score"][~same] = [r[2] for r in nr]
        out["px"][~same] = [r[3] for r in nr]
        out["emb"][~same] = np.frombuffer(b"".join(r[4] for r in nr), np.float16).reshape(-1, 512)
    return out, len(new)


def face_state(db, ids, with_auto=False):
    """Who each face belongs to right now, aligned with `ids`: person, confirmed (0/1), not_person
    (-1 = none), and with_auto: also whether Whoto added it to its person on its own.
    Read from a small index, so it's fast."""
    cur = db.cursor()
    cur.row_factory = None  # plain tuples: much faster to turn into an array
    rows = np.array(cur.execute("SELECT id, IFNULL(person_id,-1), IFNULL(pinned,0), IFNULL(not_person,-1), IFNULL(auto,0) "
                                "FROM faces INDEXED BY faces_state3").fetchall(), np.int64).reshape(-1, 5)
    pos = np.searchsorted(ids, rows[:, 0])
    ok = (pos < len(ids))
    ok[ok] &= ids[pos[ok]] == rows[ok, 0]
    out = []
    for col, fill in ((1, -1), (2, 0), (3, -1), (4, 0)):
        a_ = np.full(len(ids), fill, np.int64)
        a_[pos[ok]] = rows[ok, col]
        out.append(a_)
    return tuple(out) if with_auto else tuple(out[:3])


def get_settings(db):
    s = dict(DEFAULTS)
    row = db.execute("SELECT v FROM meta WHERE k='cluster'").fetchone()
    if row:
        s.update(json.loads(row["v"]))
    return s


def emb_matrix(blobs):
    E = np.frombuffer(b"".join(blobs), dtype=np.float16).reshape(-1, 512).astype(np.float32)
    return E / np.linalg.norm(E, axis=1, keepdims=True)


def person_by_name(db, name, create=True):
    name = name.strip()
    row = db.execute("SELECT id FROM persons WHERE name=? COLLATE NOCASE", (name,)).fetchone()
    if row:
        return row["id"]
    if not create:
        return None
    return db.execute("INSERT INTO persons(name, locked) VALUES(?,1)", (name,)).lastrowid


# ----------------------------------------------------------------------------
# Scan
# ----------------------------------------------------------------------------

def local_path(p):
    """A folder as typed by the user -> a path this program can open. In WSL, 'D:\\Photos' is /mnt/d/Photos."""
    p = p.strip().strip('"').strip()
    m = re.match(r"^([A-Za-z]):[\\/]*(.*)$", p)
    if m and os.sep == "/":
        p = f"/mnt/{m.group(1).lower()}/" + m.group(2).replace("\\", "/")
    return os.path.abspath(os.path.expanduser(p))


def here_path(p):
    """A path in this system's form: /mnt/d/a/b (WSL) is D:\\a\\b on Windows, and the other way round."""
    if os.name == "nt":
        m = re.match(r"^/mnt/([a-zA-Z])(/.*)?$", p)
        return f"{m.group(1).upper()}:" + (m.group(2) or "/").replace("/", "\\") if m else p
    m = re.match(r"^([A-Za-z]):[\\/](.*)$", p)
    return f"/mnt/{m.group(1).lower()}/" + m.group(2).replace("\\", "/") if m else p


def wsl_form(p):
    """The same path, always in the WSL form (/mnt/d/…): names in the thumbnail cache don't depend on the system."""
    m = re.match(r"^([A-Za-z]):[\\/](.*)$", p)
    return f"/mnt/{m.group(1).lower()}/" + m.group(2).replace("\\", "/") if m else p


def paths_here(db_path, backup=True):
    """A library used on the other system (WSL / Windows): its photo paths, folders and left-out copies are
    converted to this system's form (a backup first). Nothing happens when they're already right."""
    if not Path(db_path).exists():
        return
    con = sqlite3.connect(str(db_path), timeout=60)
    try:
        some = [r[0] for r in con.execute("SELECT path FROM photos LIMIT 200")]
        fo = con.execute("SELECT v FROM meta WHERE k='folders'").fetchone()
        folders = json.loads(fo[0]) if fo else {}
        if all(here_path(p) == p for p in some + list(folders)):
            return
        con.close()
        con = None
        print("This library was used on another system (WSL / Windows): updating its photo paths (a backup first) …", flush=True)
        if backup:
            make_backup(db_path, "paths")
        con = sqlite3.connect(str(db_path), timeout=60)
        rows = con.execute("SELECT id, path FROM photos").fetchall()
        con.executemany("UPDATE photos SET path=? WHERE id=?", [(here_path(p), i) for i, p in rows if here_path(p) != p])
        lo = con.execute("SELECT path, kept, time FROM left_out").fetchall()
        con.execute("DELETE FROM left_out")
        con.executemany("INSERT OR REPLACE INTO left_out(path, kept, time) VALUES(?, ?, ?)",
                        [(here_path(p), here_path(k) if k else k, t) for p, k, t in lo])
        if folders:
            con.execute("UPDATE meta SET v=? WHERE k='folders'", (json.dumps({here_path(k): v for k, v in folders.items()}),))

        def conv(x):  # paths inside saved undo steps
            if isinstance(x, str):
                return here_path(x)
            if isinstance(x, list):
                return [conv(y) for y in x]
            if isinstance(x, dict):
                return {k: conv(v) for k, v in x.items()}
            return x
        for uid, data in con.execute("SELECT id, data FROM undo").fetchall():
            try:
                con.execute("UPDATE undo SET data=? WHERE id=?", (json.dumps(conv(json.loads(data))), uid))
            except ValueError:
                pass
        con.commit()
        print(f"Updated {len(rows):,} photo paths.", flush=True)
    finally:
        if con:
            con.close()


def shown_path(p):
    """How to show a path to the user: /mnt/d/Photos (WSL) is D:\\Photos."""
    m = re.match(r"^/mnt/([a-z])(/.*)?$", p)
    return f"{m.group(1).upper()}:" + (m.group(2) or "/").replace("/", "\\") if m else p


def scan_roots(db):
    """The folders this library scans: {path: {"scanned": time or None}}. Older libraries didn't
    record them, so the first time they're worked out from the photos (their common folder)."""
    r = db.execute("SELECT v FROM meta WHERE k='folders'").fetchone()
    if r:
        return json.loads(r[0])
    paths = [x[0] for x in db.execute("SELECT path FROM photos")]
    roots = {}
    if paths:
        try:
            roots = {os.path.dirname(os.path.commonpath(paths)) if len(paths) == 1 else os.path.commonpath(paths): {"scanned": None}}
        except ValueError:  # different drives
            roots = {os.path.dirname(p): {"scanned": None} for p in paths[:1]}
    return roots


def save_roots(db, roots):
    db.execute("INSERT INTO meta VALUES('folders', ?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (json.dumps(roots),))


def add_roots(db, new):
    """Remember scanned folders: a folder inside one already listed isn't listed again, and a folder
    holding listed ones takes their place."""
    roots = scan_roots(db)
    now = time.strftime("%Y-%m-%d %H:%M")
    for r in new:
        inside = [k for k in roots if r == k or r.startswith(os.path.join(k, ""))]
        if inside:
            if r == inside[0]:
                roots[r]["scanned"] = now
            continue
        for k in [k for k in roots if k.startswith(os.path.join(r, ""))]:
            del roots[k]
        roots[r] = {"scanned": now}
    save_roots(db, roots)
    db.commit()


_MODELS = {}

# The face finder scans use. Standard: SCRFD-10G (comes with the face models). Accurate: SCRFD-34G with face
# points (a community build hosted by the Immich photo app; InsightFace's own 34G has no face points), downloaded
# on first use. On 597 of this library's photos 34G found 6% more faces (sideways and upside-down ones in turned
# photos, small ones in the background, a few non-faces), 10G found 32 that 34G didn't, and both found 99.7% of
# the confirmed faces with equally good readings. 34G takes 4 times the work.
FINDERS = {"standard": ("Standard", "SCRFD-10G. The fastest."),
           "accurate": ("Accurate", "SCRFD-34G: finds more faces in turned photos and small ones in the background. "
                                    "About half as fast. Downloads 39 MB once.")}
FINDER_34G = ("scrfd_34g_gnkps.onnx", "https://huggingface.co/immich-app/scrfd_34g_gnkps/resolve/main/detection/model.onnx",
              39424525)


def get_finder(db):
    r = db.execute("SELECT v FROM meta WHERE k='finder'").fetchone()
    if r and r[0] == "both":  # an option there used to be: every face either finder found
        return "accurate"
    return r[0] if r and r[0] in FINDERS else "standard"


def _ensure_34g(models_dir):
    name, url, size = FINDER_34G
    path = Path(models_dir) / name
    if path.exists() and path.stat().st_size == size:
        return path
    part = path.with_name(name + ".part")
    print(f"Downloading the accurate face finder (39 MB, one time) to {models_dir} ...", flush=True)
    urllib.request.urlretrieve(url, part)
    if part.stat().st_size != size:
        part.unlink()
        raise RuntimeError("the accurate face finder didn't download completely; try again")
    part.replace(path)
    return path


class Finder:
    """A scan's face finder when it isn't the standard one: SCRFD-34G's look, plus the standard close-up look. (34G only takes 640-pixel images, so
    the close-up look and Find more faces always use the standard finder.)"""

    def __init__(self, std, big):
        self.std, self.big = std, big
        self.sess = std.sess

    def detect_all(self, img):
        b, k, s = self.big.detect(img)
        return self.std.add_close(img, b, k, s)


def scan_models(models_dir, finder="standard", provider="auto"):
    """(face finder, face reader) for a scan."""
    det, rec = load_models(models_dir, provider, cpu_threads=1)
    if finder == "both":
        finder = "accurate"
    if finder != "accurate":
        return det, rec
    key = (str(models_dir), "34g", provider)
    if key not in _MODELS:
        _MODELS[key] = Detector(str(_ensure_34g(models_dir)), pick_providers(provider))
    return Finder(det, _MODELS[key]), rec


def drop_face_cache(db):
    """After faces changed in place (a full rescan): the face cache is read again from the library."""
    dbfile = Path(db.execute("PRAGMA database_list").fetchone()[2])
    _FACE_CACHE.pop(dbfile, None)
    dbfile.with_name(dbfile.stem + ".faces.npz").unlink(missing_ok=True)


def load_models(models_dir, provider="auto", cpu_threads=0):
    """Detector and embedder, loaded once per process (the web UI scans and checks single photos)."""
    key = (str(models_dir), provider, cpu_threads)
    if key not in _MODELS:
        providers = pick_providers(provider)
        det_path, rec_path = ensure_models(Path(models_dir))
        det = Detector(det_path, providers)
        rec = Embedder(rec_path, providers)
        if det.sess.get_providers()[0] == "CPUExecutionProvider" and cpu_threads:
            det = Detector(det_path, ["CPUExecutionProvider"], threads=cpu_threads)
            rec = Embedder(rec_path, ["CPUExecutionProvider"], threads=cpu_threads)
        _MODELS[key] = (det, rec)
    return _MODELS[key]


def scan_folders(db, roots, models_dir, workers=None, det_size=640, provider="auto", progress=None, stop=None,
                 full=False, finder=None):
    """Find new or changed photos under `roots` and the faces in them (the scan without grouping).
    full: read every photo again, also ones scanned before (see _rescan_photo). finder: the face finder
    (default: the one chosen for this library).
    progress(text, done, total): called now and then. stop(): True to stop early (progress is kept).
    Returns (photos found, photos scanned, faces found, photos removed)."""
    import threading
    progress = progress or (lambda *a: None)
    stop = stop or (lambda: False)
    workers = workers or min(32, os.cpu_count() or 4)
    progress("Listing photos …", 0, 0)
    files = skip_left_out(db, list_images(roots, workers))
    known = {r["path"]: (r["mtime"], r["size"], r["id"]) for r in db.execute("SELECT id, path, mtime, size FROM photos")}
    seen = {p for p, _, _ in files}
    gone = [pid for p, (_, _, pid) in known.items()
            if p not in seen and any(p.startswith(os.path.join(r, "")) for r in roots)]
    if gone:  # deleted from disk (only inside the scanned folders)
        bump_faces_version(db, photos=True)
        db.executemany("DELETE FROM photos WHERE id=?", [(g,) for g in gone])
        db.commit()
    todo = [(p, m, s) for p, m, s in files
            if full or (k := known.get(p)) is None or abs(k[0] - m) > 1e-3 or k[1] != s]
    finder = finder or get_finder(db)
    what = "Full rescan" if full else "Scanning photos"
    nfaces = 0
    if todo:
        progress(f"Loading the face models …", 0, len(todo))
        global MODEL_PROGRESS  # the first scan downloads them (~280 MB): show how far it got
        MODEL_PROGRESS = lambda pct: progress(f"Downloading the face models (one time, about 280 MB): {pct}%", pct, 100)
        try:
            det, rec = scan_models(models_dir, finder, provider)
        finally:
            MODEL_PROGRESS = None
        progress(f"{what} …", 0, len(todo))
        if det_size != 640 and isinstance(det, Detector):
            import copy
            det = copy.copy(det)
            det.size, det._centers = int(det_size) // 32 * 32, {}
        bump_faces_version(db, photos=True)
        done = 0
        with ThreadPoolExecutor(workers) as pool:
            queue, it = deque(), iter(todo)
            for item in it:
                queue.append((item, pool.submit(analyze_photo, det, rec, item[0])))
                if len(queue) >= workers * 2:
                    break
            while queue:
                (path, mtime, size), fut = queue.popleft()
                if stop():
                    for _, f in queue:
                        f.cancel()
                    break
                nxt = next(it, None)
                if nxt:
                    queue.append((nxt, pool.submit(analyze_photo, det, rec, nxt[0])))
                k = known.get(path) if full else None
                if k:
                    nfaces += _rescan_photo(db, k[2], mtime, size, fut.result(), abs(k[0] - mtime) > 1e-3 or k[1] != size)
                else:
                    nfaces += _process_photo(db, path, mtime, size, fut.result())
                done += 1
                if done % 25 == 0 or not queue:
                    db.commit()
                    progress(f"{what}: {done:,} of {len(todo):,} · {nfaces:,} {'new ' if full else ''}faces", done, len(todo))
        db.commit()
        if full:
            drop_face_cache(db)
        todo = todo[:done]
    if not stop():
        add_roots(db, roots)
    return len(files), len(todo), nfaces, len(gone)


def cmd_scan(args):
    db = open_db(args.db)
    roots = [os.path.abspath(r) for r in args.folders]
    for r in roots:
        if not os.path.isdir(r):
            sys.exit(f"Not a folder: {r}")
    add_roots_later = roots

    workers = args.workers or min(32, os.cpu_count() or 4)
    print(f"Listing photos ({workers} threads) ...", flush=True)
    t0 = time.time()
    files = skip_left_out(db, list_images(roots, workers))
    known = {r["path"]: (r["mtime"], r["size"], r["id"]) for r in db.execute("SELECT id, path, mtime, size FROM photos")}

    # forget photos that were deleted from disk (only inside the scanned folders)
    seen = {p for p, _, _ in files}
    gone = [pid for p, (_, _, pid) in known.items()
            if p not in seen and any(p.startswith(os.path.join(r, "")) for r in roots)]
    if gone:
        bump_faces_version(db, photos=True)
        db.executemany("DELETE FROM photos WHERE id=?", [(g,) for g in gone])
        db.commit()
        print(f"Removed {len(gone)} photos that no longer exist.")

    todo = []
    for p, mtime, size in files:
        k = known.get(p)
        if k is None or abs(k[0] - mtime) > 1e-3 or k[1] != size:
            todo.append((p, mtime, size))
    print(f"{len(files):,} photos found in {time.time() - t0:.0f}s, {len(todo):,} new or changed.")

    if todo:
        providers = pick_providers(args.provider)
        det_path, rec_path = ensure_models(Path(args.models))
        det = Detector(det_path, providers, size=args.det_size)
        rec = Embedder(rec_path, providers)
        used = det.sess.get_providers()[0]  # what onnxruntime really loaded, not what we asked for
        if used == "CPUExecutionProvider":
            # many photos at once, one core each, beats one photo at a time on all cores
            det = Detector(det_path, ["CPUExecutionProvider"], size=args.det_size, threads=1)
            rec = Embedder(rec_path, ["CPUExecutionProvider"], threads=1)
        print(f"Running on: {used.replace('ExecutionProvider', '')}, {workers} threads")
        if used != providers[0]:
            print(f"  ({providers[0].replace('ExecutionProvider', '')} could not start, so this scan uses the CPU. "
                  "See the GPU notes in README.md.)")

        t0 = time.time()
        nfaces_total = 0
        bump_faces_version(db, photos=True)
        # every thread does a whole photo (read, decode, detect, embed, thumbnails);
        # this thread only writes results to the database, in order
        with ThreadPoolExecutor(workers) as pool:
            queue = deque()
            it = iter(todo)
            for item in it:  # prime the queue
                queue.append((item, pool.submit(analyze_photo, det, rec, item[0])))
                if len(queue) >= workers * 2:
                    break
            done = 0
            while queue:
                (path, mtime, size), fut = queue.popleft()
                nxt = next(it, None)
                if nxt:
                    queue.append((nxt, pool.submit(analyze_photo, det, rec, nxt[0])))
                nfaces_total += _process_photo(db, path, mtime, size, fut.result())
                done += 1
                if done % 25 == 0 or not queue:
                    db.commit()
                    el = time.time() - t0
                    rate = done / el
                    eta = (len(todo) - done) / rate if rate else 0
                    print(f"\r  {done:,}/{len(todo):,} photos  {nfaces_total:,} faces  "
                          f"{rate:.1f} photos/s  ETA {eta / 60:.0f} min   ", end="", flush=True)
        db.commit()
        print(f"\nScan done in {(time.time() - t0) / 60:.1f} min.")
    add_roots(db, add_roots_later)  # shown on the Folders page

    if not args.no_cluster:
        recluster(db, verbose=True)


def _rescan_photo(db, pid, mtime, size, result, changed):
    """A full rescan of a photo scanned before. Each face found is matched with the face already in that spot:
    a face of a named (or merged, hidden) person or one you confirmed is kept exactly as it is, also if the finder
    doesn't find it this time; another face keeps its group and gets the new finder's box and reading. Faces you
    deleted from the photo can come back (they're no longer remembered as deleted). Faces not found again that
    nobody named or confirmed go. Returns how many faces are new."""
    h, w, taken, err, boxes, scores, embs, thumbs = result
    if not h:  # can't be read now: leave it as it was
        return 0
    old = db.execute("""SELECT f.id, f.x1, f.y1, f.x2, f.y2, f.pinned, IFNULL(p.locked, 0) FROM faces f
                        LEFT JOIN persons p ON p.id=f.person_id WHERE f.photo_id=?""", (pid,)).fetchall()
    old = [tuple(o) for o in old]
    nb = [b / [w, h, w, h] for b in boxes]
    pairs = sorted(((_iou(nb[i], np.array(o[1:5])), i, j) for i in range(len(nb)) for j, o in enumerate(old)), reverse=True)
    used_n, used_o, match = set(), set(), {}
    for v, i, j in pairs:
        if v < 0.3:
            break
        if i not in used_n and j not in used_o:
            used_n.add(i); used_o.add(j); match[i] = j
    keep = lambda o: o[5] or o[6]  # confirmed, or in a named / merged / hidden person
    for i, j in match.items():
        o = old[j]
        if keep(o):
            continue
        b = boxes[i]
        db.execute("UPDATE faces SET x1=?, y1=?, x2=?, y2=?, score=?, px=?, turn=? WHERE id=?",
                   (*[float(x) for x in nb[i]], float(scores[i]), int(min(b[2] - b[0], b[3] - b[1])), thumbs[i][1], o[0]))
        db.execute("UPDATE face_blobs SET emb=?, thumb=? WHERE id=?", (embs[i].astype(np.float16).tobytes(), thumbs[i][0], o[0]))
    gone = [(o[0],) for j, o in enumerate(old) if j not in used_o and not keep(o)]
    db.executemany("DELETE FROM faces WHERE id=?", gone)
    rows = [(pid, *[float(x) for x in nb[i]], float(scores[i]), int(min(boxes[i][2] - boxes[i][0], boxes[i][3] - boxes[i][1])),
             embs[i].astype(np.float16).tobytes(), thumbs[i][0], None, 0, None, 0, thumbs[i][1]) for i in range(len(nb)) if i not in used_n]
    add_faces(db, rows)
    db.execute("DELETE FROM removed_faces WHERE photo_id=?", (pid,))
    db.execute("UPDATE photos SET mtime=?, size=?, width=?, height=?, taken=COALESCE(?, taken), error=NULL, "
               "nfaces=(SELECT COUNT(*) FROM faces WHERE photo_id=?) WHERE id=?", (mtime, size, w, h, taken, pid, pid))
    if changed:  # the file itself changed
        db.execute("DELETE FROM photo_sig WHERE photo_id=?", (pid,))
        db.execute("DELETE FROM photo_gps WHERE photo_id=?", (pid,))
    return len(rows)


def analyze_photo(det, rec, path):
    """Everything about one photo that doesn't touch the database. Safe to run in many threads."""
    img, taken, err, usual = load_for_scan_fast(path)
    if img is None:
        return 0, 0, taken, err, np.zeros((0, 4)), np.zeros(0), np.zeros((0, 512), np.float32), []
    # unreadable files are recorded above; anything failing below (e.g. the GPU) stops the
    # scan instead, so those photos are tried again next time rather than marked as bad
    h, w = usual
    k = w / img.shape[1]  # boxes and sizes are kept at the usual scale (a smaller decode doesn't shrink faces)
    boxes, kps, scores = det.detect_all(img)
    sizes = np.minimum(boxes[:, 2] - boxes[:, 0], boxes[:, 3] - boxes[:, 1]) * k if len(boxes) else np.zeros(0)
    ok = sizes >= MIN_FACE_PX
    boxes, kps, scores = boxes[ok], kps[ok], scores[ok]
    embs = rec.embed([Embedder.align(img, kp) for kp in kps]) if len(kps) else np.zeros((0, 512), np.float32)
    thumbs = [(face_thumb(img, b), face_turn(kp)) for b, kp in zip(boxes, kps)]
    return h, w, taken, err, boxes * k, scores, embs, thumbs


def _iou(a, b):
    """Overlap of two boxes (x1, y1, x2, y2): 0 = apart, 1 = the same."""
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    return inter / ((a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter + 1e-9)


def _photo_pixels(db, phid):
    r = db.execute("SELECT path FROM photos WHERE id=?", (phid,)).fetchone()
    if not r:
        return None, "This photo isn't in the library any more."
    img, _, err = load_for_scan(r[0])
    return (img, None) if img is not None else (None, "Can't open this photo (moved or deleted?).")


def _face_row(phid, img, box, kps, score, emb):
    h, w = img.shape[:2]
    return (phid, float(box[0] / w), float(box[1] / h), float(box[2] / w), float(box[3] / h), float(score),
            int(min(box[2] - box[0], box[3] - box[1])), emb.astype(np.float16).tobytes(), face_thumb(img, box))


def find_more_faces(db, phid, models_dir, det_size=1280):
    """Look at one photo again, more closely than a scan does (finds smaller faces). Faces already
    there are kept as they are (names, ids). You asked for it on this photo, so faces you deleted from it
    come back too (they're no longer remembered as deleted). Returns (new face ids, how many came back, error)."""
    import copy
    img, err = _photo_pixels(db, phid)
    if err:
        return [], 0, err
    det, rec = load_models(models_dir)
    big = copy.copy(det)
    big.size, big._centers = det_size // 32 * 32, {}
    boxes, kps, scores = big.detect_all(img)
    h, w = img.shape[:2]
    have = [(r[0] * w, r[1] * h, r[2] * w, r[3] * h) for r in db.execute("SELECT x1, y1, x2, y2 FROM faces WHERE photo_id=?", (phid,))]
    keep = [i for i, b in enumerate(boxes)
            if min(b[2] - b[0], b[3] - b[1]) >= MIN_FACE_PX and all(_iou(b, o) < 0.3 for o in have)]
    if not keep:
        return [], 0, None
    embs = rec.embed([Embedder.align(img, kps[i]) for i in keep])
    back = 0
    gone = db.execute("SELECT id, emb FROM removed_faces WHERE photo_id=?", (phid,)).fetchall()
    if gone:
        S = embs @ emb_matrix([g[1] for g in gone]).T
        hit = S.max(0) > 0.8  # deleted faces found again
        db.executemany("DELETE FROM removed_faces WHERE id=?", [(g[0],) for g, x in zip(gone, hit) if x])
        back = int((S.max(1) > 0.8).sum())
    rows = [_face_row(phid, img, boxes[i], kps[i], scores[i], e) + (None, 0, None, 0, face_turn(kps[i])) for i, e in zip(keep, embs)]
    bump_faces_version(db)
    ids = add_faces(db, rows)
    db.execute("UPDATE photos SET nfaces=(SELECT COUNT(*) FROM faces WHERE photo_id=?) WHERE id=?", (phid, phid))
    return ids, back, None


def add_face_by_hand(db, phid, box, models_dir, person=None):
    """A face Whoto missed: `box` (x1, y1, x2, y2, as fractions of the photo) drawn by the user.
    The detector looks closely at that spot for the eyes, nose and mouth it needs; if it still can't
    see a face there, they're guessed from the box. Returns (face id, error)."""
    import copy
    img, err = _photo_pixels(db, phid)
    if err:
        return None, err
    h, w = img.shape[:2]
    b = np.array([box[0] * w, box[1] * h, box[2] * w, box[3] * h], np.float32)
    bw, bh = b[2] - b[0], b[3] - b[1]
    if min(bw, bh) < 8:
        return None, "That box is too small. Drag a box around the whole face."
    for r in db.execute("SELECT x1, y1, x2, y2 FROM faces WHERE photo_id=?", (phid,)):
        if _iou(b, (r[0] * w, r[1] * h, r[2] * w, r[3] * h)) > 0.5:
            return None, "There's already a face there. Right-click it to name it."
    # look closely at the area around the box
    cx, cy, side = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2, max(bw, bh) * 2.2
    x0, y0 = int(max(0, cx - side / 2)), int(max(0, cy - side / 2))
    x1, y1 = int(min(w, cx + side / 2)), int(min(h, cy + side / 2))
    det, rec = load_models(models_dir)
    near = copy.copy(det)
    near.thresh, near._centers = 0.25, {}
    boxes, kps, scores = near.detect(np.ascontiguousarray(img[y0:y1, x0:x1]))
    best, score, kp = None, 0.0, None
    for bb, kk, ss in zip(boxes, kps, scores):
        g = bb + np.array([x0, y0, x0, y0], np.float32)
        if _iou(g, b) > 0.3 and (best is None or ss > score):
            best, score, kp = g, float(ss), kk + np.array([x0, y0], np.float32)
    if best is None:  # no face seen: place the eyes, nose and mouth where they usually are in such a box
        kp = np.stack([b[0] + ARCFACE_DST[:, 0] / 112 * bw, b[1] + ARCFACE_DST[:, 1] / 112 * bh], 1)
        best, score = b, 0.5
    emb = rec.embed([Embedder.align(img, kp)])[0]
    row = _face_row(phid, img, best, kp, score, emb) + ((person, 1) if person else (None, 0)) + (None, 0, face_turn(kp))
    bump_faces_version(db)
    fid = add_faces(db, [row])[0]
    db.execute("UPDATE photos SET nfaces=(SELECT COUNT(*) FROM faces WHERE photo_id=?) WHERE id=?", (phid, phid))
    return fid, None


def _process_photo(db, path, mtime, size, result):
    h, w, taken, err, boxes, scores, embs, thumbs = result
    old = db.execute("SELECT id FROM photos WHERE path=?", (path,)).fetchone()
    if taken is None:
        taken = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(mtime))

    if old:
        pid = old["id"]
        # keep the user's labels if the file was only edited/re-saved
        prev = db.execute("SELECT b.emb, f.person_id, f.pinned, f.not_person, f.auto, f.ignored FROM faces f "
                          "JOIN face_blobs b ON b.id=f.id WHERE f.photo_id=?", (pid,)).fetchall()
        db.execute("UPDATE photos SET mtime=?, size=?, width=?, height=?, taken=?, nfaces=?, error=? WHERE id=?",
                   (mtime, size, w, h, taken, len(boxes), err, pid))
        db.execute("DELETE FROM faces WHERE photo_id=?", (pid,))
        db.execute("DELETE FROM photo_sig WHERE photo_id=?", (pid,))  # the photo changed
        db.execute("DELETE FROM photo_gps WHERE photo_id=?", (pid,))
    else:
        prev = []
        pid = db.execute("INSERT INTO photos(path, mtime, size, width, height, taken, nfaces, error) VALUES(?,?,?,?,?,?,?,?)",
                         (path, mtime, size, w, h, taken, len(boxes), err)).lastrowid

    carry = [None] * len(boxes)
    if prev and len(boxes):
        P = emb_matrix([r["emb"] for r in prev])
        sims = embs @ P.T
        for i in range(len(boxes)):
            j = int(sims[i].argmax())
            if sims[i, j] > 0.8:
                carry[i] = prev[j]
    # faces the user deleted from this photo stay deleted
    gone = [r[0] for r in db.execute("SELECT emb FROM removed_faces WHERE photo_id=?", (pid,))] if old else []
    skip = (embs @ emb_matrix(gone).T).max(1) > 0.8 if gone and len(boxes) else np.zeros(len(boxes), bool)

    rows = []
    for i, (b, s) in enumerate(zip(boxes, scores)):
        if skip[i]:
            continue
        c = carry[i]
        rows.append((pid, float(b[0] / w), float(b[1] / h), float(b[2] / w), float(b[3] / h), float(s),
                     int(min(b[2] - b[0], b[3] - b[1])), embs[i].astype(np.float16).tobytes(), thumbs[i][0],
                     c["person_id"] if c else None, c["pinned"] if c else 0, c["not_person"] if c else None,
                     c["auto"] if c else 0, thumbs[i][1], c["ignored"] if c else 0))
    add_faces(db, rows)
    if len(rows) != len(boxes):
        db.execute("UPDATE photos SET nfaces=? WHERE id=?", (len(rows), pid))
    return len(rows)


# ----------------------------------------------------------------------------
# Clustering
# ----------------------------------------------------------------------------

class _Log:
    """Step-by-step progress for long jobs: '[ 12s] message', with in-place counters."""

    def __init__(self, on, report=None):
        self.on, self.t0, self._last, self.report = on, time.time(), 0.0, report  # report(msg): shown on the page

    def step(self, msg):
        if self.on:
            print(f"\r  [{time.time() - self.t0:5.0f}s] {msg}" + " " * 10, flush=True)
        if self.report:
            self.report(msg)

    def tick(self, msg, every=0.5):
        now = time.time()
        if (self.on or self.report) and now - self._last >= every:
            self._last = now
            if self.on:
                print(f"\r  [{now - self.t0:5.0f}s] {msg}" + " " * 10, end="", flush=True)
            if self.report:
                self.report(msg)


def _knn_gpu(E, k, log=None, rows=2048, D=None, msg="Finding each face's closest look-alikes"):
    """knn on a GPU: a tiny MatMul + TopK model run with onnxruntime, on NVIDIA (CUDA) or any GPU on Windows
    (DirectML, the Store build).
    With D: the k rows of D most similar to each row of E (instead of E against itself).
    Returns None when there is no usable GPU (or the `onnx` package is missing)."""
    try:
        import onnx
        from onnx import TensorProto, helper
    except ImportError:
        return None
    prov = pick_providers("auto")[0]
    if prov not in ("CUDAExecutionProvider", "DmlExecutionProvider"):
        return None
    n = len(E)
    kk = min(k + 1, len(D) if D is not None else n)
    k = min(k, kk)
    g = helper.make_graph(
        [helper.make_node("MatMul", ["Q", "Et"], ["S"]),
         helper.make_node("Constant", [], ["K"], value=helper.make_tensor("k", TensorProto.INT64, [1], [kk])),
         helper.make_node("TopK", ["S", "K"], ["V", "I"], axis=-1, largest=1, sorted=1)],
        "knn",
        [helper.make_tensor_value_info("Q", TensorProto.FLOAT, ["m", 512]),
         helper.make_tensor_value_info("Et", TensorProto.FLOAT, [512, "n"])],
        [helper.make_tensor_value_info("V", TensorProto.FLOAT, ["m", kk]),
         helper.make_tensor_value_info("I", TensorProto.INT64, ["m", kk])])
    model = helper.make_model(g, opset_imports=[helper.make_opsetid("", 17)], ir_version=8)
    try:
        so = ort.SessionOptions()
        so.log_severity_level = 3
        if prov == "DmlExecutionProvider":  # DirectML needs these two
            so.enable_mem_pattern = False
            so.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
            providers = ["DmlExecutionProvider", "CPUExecutionProvider"]
        else:  # use_tf32=0: full float32 maths, so results match the CPU
            providers = [("CUDAExecutionProvider", {"use_tf32": 0}), "CPUExecutionProvider"]
        sess = ort.InferenceSession(model.SerializeToString(), so, providers=providers)
        if sess.get_providers()[0] != prov:
            return None
        Et = ort.OrtValue.ortvalue_from_numpy(np.ascontiguousarray((E if D is None else D).T),
                                              "dml" if prov == "DmlExecutionProvider" else "cuda", 0)  # stays on the GPU
        idx = np.empty((n, k), np.int64)
        sim = np.empty((n, k), np.float32)
        for s in range(0, n, rows):
            if log:
                log.tick(f"{msg} (GPU): {s / n:.0%}")
            b = sess.io_binding()
            b.bind_cpu_input("Q", np.ascontiguousarray(E[s:s + rows]))
            b.bind_ortvalue_input("Et", Et)
            b.bind_output("V")
            b.bind_output("I")
            sess.run_with_iobinding(b)
            V, I = b.copy_outputs_to_cpu()
            if D is None:
                V[I == np.arange(s, s + len(V))[:, None]] = -3  # drop each face itself
            o = np.argsort(-V, axis=1, kind="stable")[:, :k]
            idx[s:s + rows] = np.take_along_axis(I, o, 1)
            sim[s:s + rows] = np.take_along_axis(V, o, 1)
        return idx, sim
    except Exception as e:  # out of GPU memory, driver trouble...: the CPU still works
        if log:
            log.step(f"GPU search failed ({type(e).__name__}), using the CPU")
        return None


def knn(E, k, log=None, min_sim=None):
    """Each row's k most similar rows. With `min_sim`, neighbours below it are left out
    (sim -2), which is much faster: only the few close matches per face get sorted."""
    n = len(E)
    k = min(k, n - 1)
    if n >= 5000:
        res = _knn_gpu(E, k, log)
        if res is not None:
            idx, sim = res
            if min_sim is not None:
                sim[sim < min_sim] = -2
            return idx, sim
    idx = np.zeros((n, k), np.int64)
    sim = np.full((n, k), -2, np.float32)
    chunk = max(64, min(2048, 20_000_000 // max(n, 1)))  # 4 at once: ~1.3 GB at most, fine on an 8 GB PC

    def work(s):
        S = E[s:s + chunk] @ E.T
        r = np.arange(S.shape[0])
        S[r, s + r] = -2  # not your own neighbour
        if min_sim is None:
            part = np.argpartition(-S, k - 1, axis=1)[:, :k]
            idx[s:s + chunk] = part
            sim[s:s + chunk] = np.take_along_axis(S, part, 1)
            return
        rows, cols = np.nonzero(S >= min_sim)
        v = S[rows, cols]
        o = np.lexsort((-v, rows))  # by row, most similar first
        rows, cols, v = rows[o], cols[o], v[o]
        rank = np.arange(len(rows)) - np.searchsorted(rows, rows, side="left")
        m = rank < k
        idx[s + rows[m], rank[m]] = cols[m]
        sim[s + rows[m], rank[m]] = v[m]

    starts = list(range(0, n, chunk))
    with ThreadPoolExecutor(4) as pool:  # numpy releases the GIL; the matrix maths is multi-threaded too
        for i, _ in enumerate(pool.map(work, starts)):
            if log:
                log.tick(f"Finding each face's closest look-alikes: {(i + 1) / len(starts):.0%}")
    return idx, sim


def chinese_whispers(n, idx, sim, threshold, iters=30, seed=7, log=None, keys=None):
    """keys: a stable id per face (face ids). The visiting order and starting labels come from
    them, so a few added or removed faces don't reshuffle every other group."""
    keys = np.arange(n, dtype=np.int64) if keys is None else np.asarray(keys, np.int64)
    nbrs = [dict() for _ in range(n)]
    ii, jj = np.nonzero(sim >= threshold)
    for i, j in zip(ii.tolist(), jj.tolist()):
        t = int(idx[i, j]); w = float(sim[i, j])
        nbrs[i][t] = w
        nbrs[t][i] = w
    nb = [(list(d.keys()), list(d.values())) for d in nbrs]
    labels = keys.tolist()
    order = np.array([i for i in range(n) if nb[i][0]], np.int64)
    for it in range(iters):
        # a fixed pseudo-random order per face id and round
        h = (keys[order] * 2654435761 + (it + seed) * 40503) % 4294967291
        order = order[np.argsort(h, kind="stable")]
        changed = 0
        for i in order.tolist():
            acc = {}
            for j, w in zip(*nb[i]):
                l = labels[j]
                acc[l] = acc.get(l, 0.0) + w
            best = max(acc, key=acc.get)
            if best != labels[i]:
                labels[i] = best
                changed += 1
        if log:
            log.step(f"Splitting into people, round {it + 1}: {changed:,} faces moved")
        if changed == 0:
            break
    return np.array(labels)


def _topk(Q, D, k, log=None, msg="Matching faces"):
    """For each row of Q, the k most similar rows of D, best first (GPU if possible)."""
    k = min(k, len(D))
    res = _knn_gpu(Q, k, log, D=D, msg=msg) if len(Q) * len(D) >= 3e7 else None
    if res is not None:
        return res
    top_i = np.empty((len(Q), k), np.int64)
    top_s = np.empty((len(Q), k), np.float32)
    rows = max(64, min(2048, 20_000_000 // max(len(D), 1)))  # ~80 MB of scores at a time (2048 rows: ~1.7 GB in all)
    for s in range(0, len(Q), rows):
        if log:
            log.tick(f"{msg}: {s / len(Q):.0%}")
        S = Q[s:s + rows] @ D.T
        part = np.argpartition(-S, k - 1, axis=1)[:, :k] if k < S.shape[1] else np.tile(np.arange(k), (len(S), 1))
        ps = np.take_along_axis(S, part, 1)
        o = np.argsort(-ps, axis=1, kind="stable")
        top_i[s:s + rows], top_s[s:s + rows] = np.take_along_axis(part, o, 1), np.take_along_axis(ps, o, 1)
    return top_i, top_s


UNSURE_MARGIN = 0.08  # a face in a named person fitting it this much below the join bar is "unsure"
MOVE_MARGIN = 0.05    # a face moves to another named person only if it fits that one this much better
# A person can be in one photo more than once (a mirror, a photo of a photo, a screen). When Whoto sorts
# on its own, a second face of someone in a photo they're already in must look like that other face too
# (and clearly: this margin above the usual bar). Otherwise it's usually someone else, or the back of a head
# that happens to resemble a blurry face of theirs. Faces you put there yourself always stay.
SAME_PHOTO_MARGIN = 0.08
# Faces the detector is unsure of (score below LOW_QUALITY: backs of heads, side views, dark or blurred) look
# alike to the face model whoever they are. On 36,573 confirmed faces they were 5% of the faces and 75% of
# the mix-ups. So they don't recognise other faces, unless a person has nothing clearer. They can still join
# a person themselves, and yours stay where you put them. (A test that forgot 15% of the confirmed faces and
# re-grouped: faces put with the wrong person 13 -> 0; a stricter bar for them to join didn't help further.)
LOW_QUALITY = 0.75
# Side-on faces (turn below SIDE_TURN) are 10% of confirmed faces, 20% of those Whoto added itself and 40%
# of Unsorted. They are shown last and never picked as a group's picture, but grouping treats them like any
# face: a test that forgot 15% of the confirmed faces and re-grouped found no side face put with the wrong
# person; not using them to recognise others left 6.5% of side faces unplaced instead of 2.6%, for nothing.
SIDE_TURN = 0.2


# Children grow up: a face matches the same person's faces from nearby years better than their faces from
# long ago (on confirmed faces: 0.70 for photos close in time, 0.46 years apart). A face that misses the
# usual bar may join a person whose confirmed faces from within NEAR_YEARS match it at NEAR_BAR (2 closest),
# if no other named person comes within NEAR_MARGIN of that. (A test that forgot one whole year of each
# person's confirmed faces: 6 of the 81 faces the usual rule couldn't place were placed, none wrongly. On this
# library it adds about 110 faces; comparing with all trusted faces and a bar of 0.4 added 700, too many
# of them doubtful by eye.)
NEAR_YEARS, NEAR_BAR, NEAR_MARGIN = 2.0, 0.45, 0.1


def _face_years(db, photo):
    """When each face's photo was taken, in years (nan if not known)."""
    t = {}
    for pid, s in db.execute("SELECT id, taken FROM photos WHERE taken IS NOT NULL"):
        try:
            t[pid] = int(s[:4]) + (int(s[5:7]) - 1) / 12 + (int(s[8:10]) - 1) / 365
        except (ValueError, TypeError):
            pass
    return np.array([t.get(p, np.nan) for p in photo.tolist()], np.float64)


def _near_time_match(E, faces, aidx, Lp, years, notp, thr, log=None, chunk=512):
    """For `faces` (indexes): the named person whose trusted faces (aidx, person Lp) from around the same time
    match best. Returns (hit mask, person, score) for the hits."""
    bar = thr - (0.5 - NEAR_BAR)  # NEAR_BAR is for the usual bar of 0.5
    hit = np.zeros(len(faces), bool)
    hp = np.full(len(faces), -1, np.int64)
    hs = np.zeros(len(faces), np.float32)
    if not len(faces) or not len(aidx):
        return hit, hp[hit], hs[hit]
    # Trusted faces sorted by person, then date: a person is one run of columns (so the steps below are whole-
    # matrix operations, np.*.reduceat, not a loop over the people), and within it their faces from around a
    # date are one stretch. Faces are done in date order, so a chunk spans a short time and only the trusted
    # faces within NEAR_YEARS of it need the near-in-time part. A face with no date never matches: skipped.
    TA0 = years[aidx]
    o = np.lexsort((TA0, Lp))  # nan dates last within each person
    aidx, Lp, TA = aidx[o], Lp[o], TA0[o]
    people, starts = np.unique(Lp, return_index=True)
    ends = np.append(starts[1:], len(Lp))
    key = np.searchsorted(people, Lp) * 10000.0 + np.where(np.isnan(TA), 9999.0, TA)  # sorted
    EA_T = np.ascontiguousarray(E[aidx].T)  # once, not per chunk
    apos = {int(a): i for i, a in enumerate(aidx.tolist())}  # a face's own column (it never matches itself)
    ty_all = years[faces]
    todo = np.nonzero(~np.isnan(ty_all))[0]
    todo = todo[np.argsort(ty_all[todo], kind="stable")]
    rank = np.arange(len(people)) * 10000.0
    for c0 in range(0, len(todo), chunk):
        if log:
            log.tick(f"Matching faces to the same person's faces from around the same time: {c0:,}/{len(todo):,}")
        rows = todo[c0:c0 + chunk]
        f, ty, n = faces[rows], ty_all[rows], len(rows)
        S = E[f] @ EA_T
        own = [(r, apos[int(x)]) for r, x in enumerate(f.tolist()) if int(x) in apos]
        if own:
            rr, cc = zip(*own)
            S[list(rr), list(cc)] = -2
        best_any = np.maximum.reduceat(S, starts, axis=1)
        # each person's trusted faces dated within NEAR_YEARS of this chunk: one stretch of columns per person
        lo = np.searchsorted(key, rank + (ty[0] - NEAR_YEARS), "left")
        hi = np.searchsorted(key, rank + (ty[-1] + NEAR_YEARS), "right")
        lo, hi = np.clip(lo, starts, ends), np.clip(hi, starts, ends)
        seg = hi - lo
        has = np.nonzero(seg)[0]
        best_near = np.full((n, len(people)), np.float32(-2) - np.float32(0.05), np.float32)  # nothing near
        if len(has):
            cols = np.repeat(lo[has] - np.cumsum(np.r_[0, seg[has][:-1]]), seg[has]) + np.arange(seg[has].sum())
            st = np.r_[0, np.cumsum(seg[has])[:-1]]
            close = np.abs(ty[:, None] - TA[cols][None, :]) <= NEAR_YEARS
            sn = np.where(close, S[:, cols], np.float32(-2))
            # the two best near-in-time scores per person (as np.partition would give them, ties included)
            top1 = np.maximum.reduceat(sn, st, axis=1)
            is1 = sn == np.repeat(top1, seg[has], axis=1)
            n1 = np.add.reduceat(is1, st, axis=1)
            top2 = np.where(n1 >= 2, top1, np.maximum.reduceat(np.where(is1, np.float32(-2), sn), st, axis=1))
            best_near[:, has] = np.where(top2 > -2, (top1 + top2) / 2, top1 - np.float32(0.05))
        rej = notp[f][:, None] == people[None, :]  # never a person the user took this face out of
        best_near[rej] = -2
        j = best_near.argmax(1)
        v = best_near[np.arange(n), j]
        other = best_any.copy()
        other[np.arange(n), j] = -2
        ok = (v >= bar) & (v >= other.max(1) + NEAR_MARGIN)
        hit[rows], hp[rows], hs[rows] = ok, people[j], v
    return hit, hp[hit], hs[hit]


def side_faces(db, ids):
    """Which of these faces (ids, in order) are side-on."""
    s = np.array([r[0] for r in db.execute(f"SELECT id FROM faces WHERE turn<{SIDE_TURN}")], np.int64)
    return np.isin(ids, s)


def person_fit(E, person, conf, auto, thr, log=None):
    """How well each face fits the person it's in (faces of named/locked people).

    E: embeddings, person: person id of each face, conf: confirmed by the user, auto: added by
    Whoto on its own. Returns (core, fit):
      core: the faces trusted to recognise the person: the confirmed ones plus faces that came
            with the group (when it was named or merged) and agree strongly with the rest of it.
            Faces Whoto added itself are never trusted, so a wrong one can't pull in more.
      fit:  mean similarity to the person's 2 closest core faces (not counting itself).
    Faces of people with 1-2 faces always fit (there's nothing to compare)."""
    n = len(E)
    if not n:
        return np.zeros(0, bool), np.zeros(0, np.float32)
    up, inv, cnt = np.unique(person, return_inverse=True, return_counts=True)
    size = cnt[inv]
    elig = (conf > 0) | (auto == 0)  # may be trusted
    # each face's 16 closest trusted-candidate faces within its own person, so one person's
    # changes don't shift another's
    K = 17
    ti = np.tile(np.arange(n)[:, None], (1, K))  # unused slots point at the face itself (ignored)
    ts = np.full((n, K), -2, np.float32)
    nel = np.zeros(n, np.int64)
    byp = np.argsort(inv, kind="stable")
    for g, mem in enumerate(np.split(byp, np.cumsum(cnt)[:-1])):
        if log:
            log.tick(f"Checking the faces of named people: {g + 1}/{len(up)}")
        el = mem[elig[mem]]
        if not len(el):
            el = mem
        nel[mem] = len(el)
        k = min(K, len(el))
        i_, s_ = _topk(E[mem], E[el], k)
        ti[mem, :k], ts[mem, :k] = el[i_], s_
    selfm = ti == np.arange(n)[:, None]
    same = ~selfm & (ts > -2)
    # support: mean similarity to its 5 closest (trusted-candidate) faces of the same person
    ss = -np.sort(-np.where(same, ts, 0), axis=1)
    m = np.clip(nel - elig, 1, 5)
    support = np.take_along_axis(np.cumsum(ss, axis=1), (m - 1)[:, None], 1)[:, 0] / m
    # Only local agreement counts, not likeness to the person's "average" face: a person can have
    # several looks (as a child and as an adult, after a merge) and each look supports itself.
    # A stray face of someone else has few close look-alikes in the group, so it isn't trusted.
    core = (conf > 0) | (elig & ((size <= 2) | (support >= thr)))
    # every person keeps at least its 3 best-supported faces as core
    ncore = np.bincount(inv, weights=core.astype(float), minlength=len(up))
    for g in np.nonzero(ncore < np.minimum(cnt, 3))[0]:
        mem = np.nonzero(inv == g)[0]
        pool = mem[elig[mem]] if elig[mem].any() else mem
        core[pool[np.argsort(-support[pool])[:3]]] = True
    cs = -np.sort(-np.where(same & core[ti], ts, -2), axis=1)[:, :2]
    if cs.shape[1] < 2:
        cs = np.concatenate([cs, np.full((n, 2 - cs.shape[1]), -2, cs.dtype)], 1)
    fit = np.where(cs[:, 1] > -2, cs.mean(1), np.where(cs[:, 0] > -2, cs[:, 0] - 0.05, -1)).astype(np.float32)
    fit[size <= 2] = 1.0
    return core, fit


def merge_strays(db, srcs, dst):
    """Before merging groups srcs into person dst: mark the faces of each src that neither agree
    with the rest of that src nor look like dst as added by Whoto (auto=1), so they must
    qualify again at the next re-group instead of being trusted. A coherent group keeps its faces
    even if it looks different from dst (the same person at another age); only its strays drop
    out. Returns how many faces were marked."""
    thr = get_settings(db)["threshold"]
    fd = face_data(db)
    if not len(fd["ids"]):
        return 0
    person, conf, _, auto = face_state(db, fd["ids"], with_auto=True)
    E = fd["E"]
    di = np.nonzero(person == dst)[0]
    D = None
    stray = []
    for src in srcs:
        si = np.nonzero(person == src)[0]
        cand = si[(conf[si] == 0) & (auto[si] == 0)]
        if not len(cand) or src == dst:
            continue
        core_s, _ = person_fit(E[si], person[si], conf[si], auto[si], thr)
        ok = np.isin(cand, si[core_s])
        if len(di) and not ok.all():
            if D is None:  # dst's trusted faces, worked out once
                core_d, _ = person_fit(E[di], person[di], conf[di], auto[di], thr)
                D = E[di[core_d]]
            rest = np.nonzero(~ok)[0]
            if len(D):
                k = min(2, len(D))
                _, s = _topk(E[cand[rest]], D, k)
                ok[rest] = s[:, :k].mean(1) >= thr
        stray += [(int(fd["ids"][i]),) for i in cand[~ok]]
    db.executemany("UPDATE faces SET auto=1 WHERE id=?", stray)
    return len(stray)


def recluster(db, threshold=None, min_faces=None, verbose=False, progress=None):
    """Re-group every face that the user hasn't confirmed.

    1. Named / merged / hidden people (locked) keep their identity, but only faces the user
       confirmed are fixed. Each person's trusted core (confirmed faces + faces that came with
       the group and agree strongly with the rest) is used to recognise them.
    2. Every other face is matched against those cores and joins a person it is close to.
       Faces Whoto added on its own must qualify again every time. A face that came with
       a named group only leaves for a better place: another named person it clearly fits
       better, or (step 3) a group that is mostly other people's faces, if it doesn't fit its
       person well. Unsure faces with nowhere better to go stay (Review faces marks them).
    3. What's left is clustered; clusters with >= min_faces become new (unnamed) people.
    """
    st = get_settings(db)
    if threshold is not None:
        st["threshold"] = threshold
    if min_faces is not None:
        st["min_faces"] = min_faces
    db.execute("INSERT OR REPLACE INTO meta VALUES('cluster', ?)", (json.dumps(st),))
    t0 = time.time()
    log = _Log(verbose, progress)  # progress(msg): each step, shown on the web page
    if verbose:
        print("Grouping faces ...", flush=True)

    locked = {r["id"] for r in db.execute("SELECT id FROM persons WHERE locked=1")}
    log.step("Loading faces ...")
    fd = face_data(db)
    ids, E, photo = fd["ids"], fd["E"], fd["photo"]
    if not len(ids):
        db.commit()
        return
    old, conf, notp, auto = face_state(db, ids, with_auto=True)
    log.step(f"Loaded {len(ids):,} faces")
    good = (fd["score"] >= st["min_score"]) & (fd["px"] >= st["min_px"])
    thr = st["threshold"]

    in_locked = np.isin(old, list(locked)) if locked else np.zeros(len(ids), bool)
    fixed = in_locked & (conf > 0)          # confirmed by the user: never moves
    was = np.where(in_locked, old, -1)      # the named person a face is in now
    cur = np.where(in_locked & (auto == 0), old, -1)  # ... if it came with the group (added ones re-qualify)
    fit = np.full(len(ids), -1.0, np.float32)
    is_anchor = np.zeros(len(ids), bool)
    mem = np.nonzero(in_locked)[0]
    if len(mem):
        core, f = person_fit(E[mem], old[mem], conf[mem], auto[mem], thr, log)
        is_anchor[mem], fit[mem] = core, f
        log.step(f"{len(locked):,} named people: {int(fixed.sum()):,} confirmed faces, "
                 f"{int(core.sum()):,} trusted faces used to recognise them, {len(mem) - int(core.sum()):,} to check again")
    try:
        if fill_turns(db, log=log):
            db.commit()
    except Exception as e:  # e.g. no models here: side-on faces are then treated like the rest
        log.step(f"Couldn't check faces for side-on views ({e})")
    lowq = fd["score"] < LOW_QUALITY
    if is_anchor.any() and lowq.any():
        clear = np.unique(old[is_anchor & ~lowq])
        weak = is_anchor & lowq & np.isin(old, clear)  # unsure faces of people who have clearer ones
        is_anchor &= ~weak
        log.step(f"{int(weak.sum()):,} unclear faces (back of the head, turned away, blurred) not used to recognise others")
    pers = np.where(is_anchor, old, -1)

    # step 2: match every unconfirmed face against the trusted faces (never a person the user rejected).
    cand = np.where(~fixed)[0]
    proposals = []  # (score, face index, person)
    pcount = {}
    if is_anchor.any() and len(cand):
        aidx = np.nonzero(is_anchor)[0]
        L, Lp = E[aidx], pers[aidx]
        up, uc = np.unique(Lp, return_counts=True)
        pcount = dict(zip(up.tolist(), uc.tolist()))
        apos = np.full(len(ids), -1, np.int64)
        apos[aidx] = np.arange(len(aidx))
        # each face's 9 closest trusted faces: room to drop itself and a person the user rejected
        K = min(9, len(L))
        top_i, top_s = _topk(E[cand], L, K, log, f"Matching {len(cand):,} faces to {len(pcount):,} named people")
        top_p = Lp[top_i]
        top_s = np.where((top_p == notp[cand][:, None]) | (top_i == apos[cand][:, None]), -1, top_s)
        o = np.argsort(-top_s, axis=1, kind="stable")
        top_p, top_s = np.take_along_axis(top_p, o, 1), np.take_along_axis(top_s, o, 1)
        p0, s0 = top_p[:, 0], top_s[:, 0]
        accept = s0 >= thr
        if K >= 2:
            # a face needs to be close to at least 2 faces of the person (or 1 if the person only has 1)
            weak = (top_p[:, 1] != p0) | (top_s[:, 1] < thr - 0.05)
            many = np.array([pcount.get(int(p), 0) > 1 for p in p0.tolist()])
            accept &= ~(weak & many & (s0 < thr + 0.1))
        # growing up: a face that didn't reach the bar may still match the person's faces from around the
        # same time (NEAR_YEARS) at a lower bar, if it is clearly closer to them than to anyone else
        near = np.nonzero(~accept & (cur[cand] < 0) & good[cand])[0]
        na = aidx[conf[aidx] > 0]  # only faces you confirmed: a looser bar needs the surest faces to compare with
        if len(near) and len(na):
            hit, hp, hs = _near_time_match(E, cand[near], na, pers[na], _face_years(db, photo), notp, thr, log)
            accept[near[hit]], p0[near[hit]], s0[near[hit]] = True, hp, hs
            if hit.any():
                log.step(f"{int(hit.sum()):,} more faces matched to the same person's faces from around the same time")
        c_cur, c_fit = cur[cand], fit[cand]
        moves = accept & (c_cur >= 0) & (p0 != c_cur) & (s0 >= c_fit + MOVE_MARGIN)
        keep_here = (c_cur >= 0) & ~moves & (c_fit >= thr - UNSURE_MARGIN)
        unsure = (c_cur >= 0) & ~moves & ~keep_here  # decided after step 3
        join = ((c_cur < 0) & accept) | moves
        proposals = (list(zip(c_fit[keep_here].tolist(), cand[keep_here].tolist(), c_cur[keep_here].tolist()))
                     + list(zip(s0[join].tolist(), cand[join].tolist(), p0[join].tolist())))
        unsure_faces = cand[unsure]
    else:
        unsure_faces = np.zeros(0, np.int64)
    # A person can be in a photo more than once. Faces you put in a person (confirmed, or that came with
    # the group when you named or merged it) always stay. Faces Whoto adds on its own: a second one
    # in a photo that person is already in must match clearly (SAME_PHOTO_MARGIN), not just a look-alike.
    taken = {}  # (photo, person) -> the faces of that person in that photo
    for fi in np.nonzero(fixed)[0].tolist():
        taken.setdefault((int(photo[fi]), int(old[fi])), []).append(fi)
    assigned, same_photo = {}, 0
    for sc, fi, p in sorted(proposals, reverse=True):
        if cur[fi] == p:  # stays where it is: no check
            taken.setdefault((int(photo[fi]), p), []).append(fi)
            assigned[fi] = p
    for sc, fi, p in sorted(proposals, reverse=True):
        if cur[fi] == p:
            continue
        key = (int(photo[fi]), p)
        if key in taken and float((E[taken[key]] @ E[fi]).max()) < thr + SAME_PHOTO_MARGIN:
            same_photo += 1  # that person is already in this photo and this face doesn't look like them there
            continue
        taken.setdefault(key, []).append(fi)
        assigned[fi] = p
    if locked:
        log.step(f"{len(unsure_faces):,} faces fit their named person poorly: they move only if they "
                 "turn out to belong to another group"
                 + (f"; {same_photo:,} look-alikes not added: that person is already in the photo" if same_photo else ""))

    # step 3: cluster the rest (with the unsure faces of named people, to see where they belong)
    unsure_set = set(unsure_faces.tolist())
    rest = np.array([i for i in cand if i not in assigned and (good[i] or i in unsure_set)], dtype=int)
    go_home = set(unsure_set)  # unsure faces stay with their person unless they find a group below
    new_clusters = []
    if len(rest) >= 2:
        log.step(f"Grouping the other {len(rest):,} clear faces "
                 f"({len(cand) - len(assigned) - len(rest):,} small/blurry ones are left ungrouped)")
        idx, sim = knn(E[rest], 20, log, min_sim=thr)  # weaker links are ignored by the grouping anyway
        pr = photo[rest]
        # two faces in one photo: linked only if clearly the same person (a mirror, a collage)
        sim[(pr[idx] == pr[:, None]) & (sim < thr + SAME_PHOTO_MARGIN)] = -2
        log.step("Found each face's closest look-alikes")
        labels = chinese_whispers(len(rest), idx, sim, thr, log=log, keys=ids[rest])
        # a group can still collect two faces from one photo through others: a second face stays only
        # if it clearly looks like the group's other face in that photo (a mirror, a photo of a photo)
        strong = (sim >= thr) & (labels[idx] == labels[:, None])
        gfit = np.where(strong, sim, 0).sum(1)
        twin = np.where(strong & (pr[idx] == pr[:, None]), sim, -2).max(1)  # links to same-photo faces are all clear ones
        o = np.lexsort((-gfit, pr, labels))
        dup = np.zeros(len(rest), bool)
        dup[o[1:]] = (labels[o[1:]] == labels[o[:-1]]) & (pr[o[1:]] == pr[o[:-1]]) & (twin[o[1:]] < thr)
        if dup.any():
            labels = np.where(dup, -1 - np.arange(len(rest)), labels)  # each removed face alone
            log.step(f"{int(dup.sum()):,} look-alikes left out of a group that already had that person in the same photo")
        # an unsure face of a named person moves to the group it landed in only if that group is
        # mostly other people's faces (at least min_faces of them); otherwise it goes back home
        home = np.where(np.isin(rest, unsure_faces), cur[rest], -1)
        if len(unsure_faces):
            lab_home = {}
            for lab, h in zip(labels.tolist(), home.tolist()):
                if h >= 0:
                    lab_home[(lab, h)] = lab_home.get((lab, h), 0) + 1
            usz = dict(zip(*[a.tolist() for a in np.unique(labels, return_counts=True)]))
            back = np.zeros(len(rest), bool)
            for r in np.nonzero(home >= 0)[0].tolist():
                lab, h = int(labels[r]), int(home[r])
                others = usz[lab] - lab_home[(lab, h)]
                if others >= st["min_faces"] and others > lab_home[(lab, h)]:
                    go_home.discard(int(rest[r]))
                else:
                    back[r] = True
            labels = np.where(back, -1 - np.arange(len(rest)), labels)
        uniq, counts = np.unique(labels, return_counts=True)
        for lab, cnt in zip(uniq, counts):
            if cnt >= st["min_faces"]:
                new_clusters.append(rest[labels == lab])
        log.step(f"{len(new_clusters):,} groups with at least {st['min_faces']} faces")

    # write results. Each face row also holds its thumbnail, so rewriting a row is costly:
    # keep the ids of unnamed groups that came back mostly the same, and only write the
    # faces whose group really changed (usually a small fraction).
    for fi in go_home:  # back home (it came with the group, so it may share a photo with another face there)
        assigned[fi] = int(cur[fi])
    new = np.where(fixed, old, -1)
    new_auto = np.zeros(len(ids), np.int64)
    for fi, p in assigned.items():
        new[fi] = p
        new_auto[fi] = 0 if cur[fi] == p else 1  # added by Whoto (not with the group, not confirmed)
    unlocked_old = {r["id"] for r in db.execute("SELECT id FROM persons WHERE locked=0")}
    new_clusters.sort(key=len, reverse=True)
    pairs = []  # (faces in common, cluster index, old group id)
    for ci, members in enumerate(new_clusters):
        vals, cnts = np.unique(old[members], return_counts=True)
        pairs += [(int(c), ci, int(v)) for v, c in zip(vals, cnts) if int(v) in unlocked_old]
    keep, used = {}, set()
    for cnt, ci, pid in sorted(pairs, reverse=True):
        if ci not in keep and pid not in used:
            keep[ci] = pid
            used.add(pid)

    log.step("Saving groups to the database ...")
    db.set_progress_handler(lambda: log.tick("Saving groups to the database ...", every=2) or 0, 100_000)
    try:
        for ci, members in enumerate(new_clusters):
            pid = keep.get(ci) or db.execute("INSERT INTO persons(name, locked) VALUES(NULL, 0)").lastrowid
            new[members] = pid
        moved_out, moved_in = {}, {}
        for fi in np.nonzero((was >= 0) & (new != was))[0].tolist():
            moved_out[int(was[fi])] = moved_out.get(int(was[fi]), 0) + 1
        for fi in np.nonzero(np.isin(new, list(locked)) & (new != was))[0].tolist():
            moved_in[int(new[fi])] = moved_in.get(int(new[fi]), 0) + 1
        if locked:
            log.step(f"Named people: {sum(moved_in.values()):,} faces joined, {sum(moved_out.values()):,} left "
                     "(fit someone else better, or no longer close enough)")
        new_auto[fixed] = 0
        changed = np.nonzero((new != old) | (new_auto != auto))[0]
        log.step(f"{len(changed):,} of {len(ids):,} faces changed group; writing only those")
        db.executemany("UPDATE faces SET person_id=?, auto=? WHERE id=?",
                       [(int(new[i]) if new[i] >= 0 else None, int(new_auto[i]), int(ids[i])) for i in changed])
        # shown on each person's page until the next re-group
        db.execute("INSERT OR REPLACE INTO meta VALUES('last_regroup', ?)",
                   (json.dumps({"time": time.strftime("%Y-%m-%d %H:%M"),
                                "out": {str(k): v for k, v in moved_out.items()},
                                "in": {str(k): v for k, v in moved_in.items()}}),))
        gone = [(p,) for p in unlocked_old - used]
        db.executemany("DELETE FROM persons WHERE id=?", gone)
        db.execute("DELETE FROM undo")  # faces moved: earlier actions can't be undone cleanly any more
        log.step("Writing changes to disk ...")
        db.commit()
    finally:
        db.set_progress_handler(None, 0)
    log.step("Saved")
    if verbose:
        print(f"Grouped {len(ids):,} faces in {time.time() - t0:.0f}s: "
              f"{len(new_clusters)} unnamed groups, {sum(1 for p in assigned.values() if p in locked):,} faces "
              f"in {len(locked)} named people.")
        log.step("Looking for 'Same person?' questions ...")
        nq = len(find_suggestions(db))
        if nq:
            print(f"{nq} 'Same person?' question{'s' if nq != 1 else ''} waiting: run 'serve' and open the Same person? tab.")


def person_samples(fd, person, conf, pids, per=60, ids=None):
    """The clearest `per` faces of each person in `pids` (confirmed ones first), as
    {person_id: normalised embeddings}. ids: a dict to fill with {person_id: their face ids}."""
    want = np.isin(person, list(pids))
    sel = np.nonzero(want)[0]
    quality = fd["score"][sel] * np.minimum(fd["px"][sel], 160)
    o = np.lexsort((-quality, -conf[sel], person[sel]))  # by person, confirmed first, clearest first
    sel, ps = sel[o], person[sel[o]]
    starts = np.searchsorted(ps, ps, side="left")
    sel, ps = sel[np.arange(len(sel)) - starts < per], ps[np.arange(len(ps)) - starts < per]
    out = {}
    bounds = np.flatnonzero(np.diff(ps)) + 1
    for chunk in np.split(np.arange(len(sel)), bounds):
        if len(chunk):
            out[int(ps[chunk[0]])] = fd["E"][sel[chunk]]
            if ids is not None:
                ids[int(ps[chunk[0]])] = fd["ids"][sel[chunk]]
    return out


def group_similarity(A, B):
    """How alike two groups of faces are: for each face, its best match in the other group;
    the median of those, averaged both ways. Robust to a few odd faces in either group."""
    S = A @ B.T
    return 0.5 * (float(np.median(S.max(1))) + float(np.median(S.max(0))))


_SIM_CACHE = {}  # (sample faces of a, sample faces of b) -> group_similarity: most groups don't change between answers


class _Groups:
    """What the Same person? questions need about every visible group: names, sizes, sample
    faces, photos, and an average face per group. state: face_state(db, ids) if already read."""

    def __init__(self, db, state=None):
        self.thr = get_settings(db)["threshold"]
        self.info = {r["id"]: r for r in db.execute(
            "SELECT p.id, p.name, COUNT(f.id) n FROM persons p JOIN faces f ON f.person_id=p.id "
            "WHERE p.hidden=0 GROUP BY p.id")}
        self.pids = []
        if len(self.info) < 2:
            return
        fd = face_data(db)
        person, conf = (state or face_state(db, fd["ids"]))[:2]
        sids = {}
        self.samples = person_samples(fd, person, conf, self.info, ids=sids)
        self.sig = {p: hash(v.tobytes()) for p, v in sids.items()}
        self.pids = [p for p in self.info if p in self.samples]
        if len(self.pids) < 2:
            self.pids = []
            return
        self.photos = {}
        m = np.nonzero(np.isin(person, self.pids))[0]
        o = m[np.argsort(person[m], kind="stable")]
        ps, phs = person[o], fd["photo"][o]
        bounds = np.flatnonzero(np.diff(ps)) + 1
        for a, b in zip(np.r_[0, bounds].tolist(), np.r_[bounds, len(ps)].tolist()):
            if b > a:
                self.photos[int(ps[a])] = set(phs[a:b].tolist())
        C = np.stack([self.samples[p].mean(0) for p in self.pids])
        self.C = C / np.linalg.norm(C, axis=1, keepdims=True)
        self.pos = {p: i for i, p in enumerate(self.pids)}
        self.rejected = {(r["a"], r["b"]) for r in db.execute("SELECT a, b FROM not_same")}

    def score(self, a, b, cs):
        """How likely a and b are one person, or None if they shouldn't be asked about."""
        info = self.info
        key = (min(a, b), max(a, b))
        named = bool(info[a]["name"]) + bool(info[b]["name"])
        if a == b or cs < 0.25 or key in self.rejected or named == 2:
            return None
        shared = len(self.photos[a] & self.photos[b])
        if shared >= 3 and shared >= 0.2 * min(len(self.photos[a]), len(self.photos[b])):
            return None  # often seen side by side: two different people (once or twice can be a mirror or collage)
        ck = (self.sig[a], self.sig[b]) if a < b else (self.sig[b], self.sig[a])
        s = _SIM_CACHE.get(ck)
        if s is None:
            if len(_SIM_CACHE) > 500_000:
                _SIM_CACHE.clear()
            s = _SIM_CACHE[ck] = group_similarity(self.samples[a], self.samples[b])
        return s if s >= self.thr - (0.15 if named else 0.10) else None  # two unnamed: only fairly likely

    def candidates(self, target, limit=40):
        """Unnamed groups that may be the same person as `target`, likeliest first: [(pid, score)]."""
        if target not in self.pos:
            return []
        cs = self.C @ self.C[self.pos[target]]
        out = []
        for j in np.argsort(-cs)[:limit * 3].tolist():
            b = self.pids[j]
            if b == target or self.info[b]["name"]:
                continue
            s = self.score(target, b, float(cs[j]))
            if s is not None:
                out.append((b, s))
        out.sort(key=lambda t: -t[1])
        return out[:limit]


def find_suggestions(db, groups=None):
    """Pairs of groups that might be one person. Each group appears once.

    Never pairs two named people, a hidden person, a pair the user already said are
    different, or two groups that appear together in photos (then they're two people).
    Order: questions about named people first, then the likeliest, then the ones that
    would move the most faces. Returns [(a, b, score)]; b is the named one if any."""
    g = groups or _Groups(db)
    if not g.pids:
        return []
    thr, info, pids = g.thr, g.info, g.pids
    idx, csim = knn(g.C, 8)  # only look closely at each group's 8 nearest groups
    scored = {}
    for i, a in enumerate(pids):
        for j, cs in zip(idx[i].tolist(), csim[i].tolist()):
            b = pids[j]
            key = (min(a, b), max(a, b))
            if key in scored:
                continue
            s = g.score(a, b, cs)
            if s is not None:
                scored[key] = s
    pairs, used = [], set()
    for (a, b), s in sorted(scored.items(), key=lambda kv: -kv[1]):  # each group: its best match
        if a in used or b in used:
            continue
        used.update((a, b))
        # b is the "target": the named group, else the bigger one
        if info[a]["name"] or (not info[b]["name"] and info[a]["n"] > info[b]["n"]):
            a, b = b, a
        pairs.append((a, b, s))
    pairs.sort(key=lambda t: (not info[t[1]]["name"], t[2] < thr, -info[t[0]]["n"], -t[2]))
    return pairs


def maybe_faces(db, pid, limit=60, margin=0.12):
    """Faces that look a bit like person `pid` but weren't close enough to join on their own,
    closest first: [(face id, photo id)]. Skips faces confirmed as someone else and faces the
    user said aren't this person. (A face in a photo this person is already in can still be them:
    a mirror, a collage.)"""
    st = get_settings(db)
    thr = st["threshold"]
    fd = face_data(db)
    ids, E, photo = fd["ids"], fd["E"], fd["photo"]
    person, conf, notp, auto = face_state(db, ids, with_auto=True)
    mine = person == pid
    mi = np.nonzero(mine)[0]
    if not len(mi):
        return []
    core, _ = person_fit(E[mi], person[mi], conf[mi], auto[mi], thr)
    anchors = mi[core]
    quality = fd["score"] * np.minimum(fd["px"], 160)
    anchors = anchors[np.argsort(-quality[anchors])[:300]]
    locked = [r[0] for r in db.execute("SELECT id FROM persons WHERE locked=1")]
    confirmed_elsewhere = np.isin(person, locked) & (conf > 0) & ~mine
    good = (fd["score"] >= st["min_score"]) & (fd["px"] >= st["min_px"])
    cand = np.nonzero(good & ~mine & ~confirmed_elsewhere & (notp != pid))[0]
    A = E[anchors]
    k = min(2, len(anchors))
    scores = np.empty(len(cand), np.float32)
    for s in range(0, len(cand), 8192):
        S = E[cand[s:s + 8192]] @ A.T
        scores[s:s + 8192] = (-np.partition(-S, k - 1, axis=1)[:, :k]).mean(1)  # mean of its 2 best matches
    keep = scores >= thr - margin
    cand, scores = cand[keep], scores[keep]
    o = np.argsort(-scores)[:limit]
    return [(int(ids[i]), int(photo[i])) for i in cand[o]]


def cmd_cluster(args):
    db = open_db(args.db)
    recluster(db, args.threshold, args.min_faces, verbose=True)


def cmd_reset(args):
    db = open_db(args.db)
    n = db.execute("SELECT COUNT(*) FROM persons WHERE name IS NOT NULL").fetchone()[0]
    if not args.yes:
        print(f"This removes every group, all {n} names, every confirmed face and all your answers "
              "(photos and faces are kept). Run again with --yes to do it.")
        return
    print("Backing up the library ...", flush=True)
    bak = make_backup(args.db, "reset")
    db.execute("UPDATE faces SET person_id=NULL, pinned=0, auto=0, not_person=NULL "
               "WHERE person_id IS NOT NULL OR pinned OR auto OR not_person IS NOT NULL")
    db.execute("DELETE FROM not_same")
    db.execute("DELETE FROM persons")
    db.execute("DELETE FROM meta WHERE k='last_regroup'")
    db.commit()
    print(f"Removed all groups and {n} names. To undo: python whoto.py backup --restore \"{bak.name}\" --yes")
    if not args.no_cluster:
        recluster(db, verbose=True)


# ----------------------------------------------------------------------------
# Backups: a copy of the library before risky steps, kept in backups/ next to it
# ----------------------------------------------------------------------------

BACKUPS_KEEP = 2  # automatic backups kept (ones made by hand are never deleted automatically)
BACKUP_WHY = {"daily": "Daily backup", "weekly": "Weekly backup", "folder": "Before taking a folder out", "copies": "Before leaving out copies",
              "delete": "Before deleting faces of groups", "update": "Before updating groups", "hand": "Made by hand",
              "restore": "Before restoring a backup", "reset": "Before starting over",
              "paths": "Before updating photo paths (WSL / Windows)"}


BACKUP_EVERY = {"day": ("Every day", 20 * 3600, "daily"), "week": ("Every week", 6.5 * 86400, "weekly"),
                "off": ("Only before big steps", None, None)}
BACKUP_KEEPS = (1, 2, 3, 5, 10)


# Relations, without he / she: (base, side of the person named). up: the older generation. Stored once per pair:
# a is the parent / grandparent / aunt or uncle of b; for the others a < b.
ROLES = {"parent": ("parent", "up"), "child": ("parent", "down"), "sibling": ("sibling", "same"),
         "halfsibling": ("halfsibling", "same"), "stepsibling": ("stepsibling", "same"), "spouse": ("spouse", "same"),
         "exspouse": ("exspouse", "same"),
         "grandparent": ("grandparent", "up"), "grandchild": ("grandparent", "down"), "auntuncle": ("auntuncle", "up"),
         "niecenephew": ("auntuncle", "down"), "cousin": ("cousin", "same"), "parentinlaw": ("parentinlaw", "up"),
         "childinlaw": ("parentinlaw", "down"), "siblinginlaw": ("siblinginlaw", "same"), "relative": ("relative", "same")}
ROLE_LABEL = {"parent": "Parent", "child": "Child", "sibling": "Sibling", "halfsibling": "Half-sibling", "stepsibling": "Step-sibling",
              "spouse": "Spouse", "exspouse": "Ex-spouse", "grandparent": "Grandparent", "grandchild": "Grandchild", "auntuncle": "Aunt or uncle",
              "niecenephew": "Niece or nephew", "cousin": "Cousin", "parentinlaw": "Parent-in-law", "childinlaw": "Child-in-law",
              "siblinginlaw": "Sibling-in-law", "relative": "Relative"}
ROLE_ORDER = ("parent", "child", "sibling", "halfsibling", "stepsibling", "spouse", "exspouse", "grandparent", "grandchild",
              "auntuncle", "niecenephew", "cousin", "parentinlaw", "childinlaw", "siblinginlaw", "relative")
REL_GEN = {"parent": 1, "grandparent": 2, "auntuncle": 1, "parentinlaw": 1}  # generations between a and b
FAMILY_BASES = ("parent", "sibling", "halfsibling", "stepsibling", "spouse", "exspouse", "grandparent", "auntuncle", "cousin",
                "parentinlaw", "siblinginlaw", "relative")


def role_name(base, side):
    """The role of the person on `side` of a relation: role_name('parent', 'down') -> 'child'."""
    return next((k for k, (b, sd) in ROLES.items() if b == base and sd == side), "relative")


def all_relations(db):
    """Every relation: {(a, b, base): None for one you set, or the relations it follows from [(x, y): y is x's …]}.
    Worked out each time, so they follow what you change; one removed with × (relation_no) isn't worked out again.
    1. Parents, until nothing changes: a child's sibling is a child too; when only one parent of a child is shown and
       they have one spouse, the spouse is a parent too; the two parents of a child are a couple.
    2. Then siblings: children of one person are siblings, or half-siblings when both have two parents shown and
       share one (a child with only one parent shown isn't guessed at when that parent has children with more than
       one partner); a sibling's sibling is a sibling.
    3. The rest: grandparents, aunts and uncles (also by marriage), cousins, step-siblings (a parent's spouse's child)
       and in-laws (a spouse's parents and siblings, a sibling's spouse).
    Half- and step-siblings you set pass no parents on. Ex-spouses pass nothing on (and aren't made a couple)."""
    rows = db.execute("SELECT r.a, r.b, r.base FROM relations r JOIN persons pa ON pa.id=r.a JOIN persons pb ON pb.id=r.b "
                      "WHERE pa.name IS NOT NULL AND pb.name IS NOT NULL").fetchall()
    out = {tuple(r): None for r in rows}
    no = {tuple(r) for r in db.execute("SELECT a, b, base FROM relation_no")}

    def add(a, b, base, why):
        if a == b:
            return False
        if base not in REL_GEN:
            a, b = min(a, b), max(a, b)
        if (a, b, base) in out or (a, b, base) in no:
            return False
        if any((x, y, bb) in out for bb in FAMILY_BASES for x, y in ((a, b), (b, a))):
            return False  # already related another way
        out[(a, b, base)] = why
        return True
    apart = {}  # half- and step-siblings you set
    for a, b, base in list(out):
        if base in ("halfsibling", "stepsibling"):
            apart.setdefault(a, set()).add(b)
            apart.setdefault(b, set()).add(a)

    def maps():
        m = {k: {} for k in ("kid", "par", "sib", "half", "sp")}
        for a, b, base in out:
            if base == "parent":
                m["kid"].setdefault(a, set()).add(b)
                m["par"].setdefault(b, set()).add(a)
            elif base in ("sibling", "halfsibling", "spouse"):
                t = {"sibling": "sib", "halfsibling": "half", "spouse": "sp"}[base]
                m[t].setdefault(a, set()).add(b)
                m[t].setdefault(b, set()).add(a)
        return m["kid"], m["par"], m["sib"], m["half"], m["sp"]
    for _ in range(12):
        kid, par, sib, half, sp = maps()
        new = False
        for p, cs in list(kid.items()):
            for c in sorted(cs):
                for s_ in sib.get(c, ()):  # a child's sibling is a child too
                    if not apart.get(s_, set()) & cs:
                        new |= add(p, s_, "parent", [(c, s_), (p, c)])
                if len(par.get(c, ())) == 1 and len(sp.get(p, ())) == 1:  # the only parent shown, with one spouse:
                    for m in sp.get(p, ()):                                  # the spouse is a parent too
                        if not apart.get(c, set()) & kid.get(m, set()):
                            new |= add(m, c, "parent", [(p, m), (p, c)])
        for c, ps in par.items():  # the two parents of a child: a couple
            if len(ps) == 2:
                p1, p2 = sorted(ps)
                new |= add(p1, p2, "spouse", [(c, p1), (c, p2)])
        if new:
            continue  # parents first: siblings are worked out once the parents are settled
        for p, cs in kid.items():  # children of one person: siblings (half-siblings when their other parents differ)
            cl = sorted(cs)
            partners = {frozenset(par.get(c, set()) - {p}) for c in cl if len(par.get(c, ())) >= 2}
            for i, c1 in enumerate(cl):
                for c2 in cl[i + 1:]:
                    p1, p2 = par.get(c1, set()), par.get(c2, set())
                    if (len(p1) < 2 or len(p2) < 2) and len(partners) > 1:
                        continue  # this parent has children with more than one partner: which one is theirs isn't known
                    new |= add(c1, c2, "halfsibling" if len(p1) >= 2 and len(p2) >= 2 and p1 != p2 else "sibling", [(p, c1), (p, c2)])
        for a, ss in sib.items():
            for s_ in ss:
                for t in sib.get(s_, ()):
                    new |= add(a, t, "sibling", [(a, s_), (s_, t)])
        if not new:
            break
    kid, par, sib, half, sp = maps()
    for p, cs in kid.items():
        for c in sorted(cs):
            for g in par.get(p, ()):
                add(g, c, "grandparent", [(g, p), (p, c)])
            for u in sib.get(p, set()) | half.get(p, set()):
                add(u, c, "auntuncle", [(c, p), (p, u)])
                for m in sp.get(u, ()):  # an aunt's or uncle's spouse
                    add(m, c, "auntuncle", [(c, p), (p, u), (u, m)])
                for k_ in kid.get(u, ()):
                    add(c, k_, "cousin", [(c, p), (p, u), (u, k_)])
            for s_ in sp.get(p, ()):  # a parent's spouse's child, who isn't that parent's: a step-sibling
                if c in kid.get(s_, set()):
                    continue
                for b in kid.get(s_, ()):
                    if b not in cs:
                        add(c, b, "stepsibling", [(c, p), (p, s_), (s_, b)])
    for a, ss in sp.items():  # in-laws
        for s_ in ss:
            for q in par.get(s_, ()):
                add(q, a, "parentinlaw", [(a, s_), (s_, q)])
            for t in sib.get(s_, set()) | half.get(s_, set()):
                add(a, t, "siblinginlaw", [(a, s_), (s_, t)])
    for a, ss in sib.items():  # a sibling's spouse
        for s_ in ss:
            for m in sp.get(s_, ()):
                add(a, m, "siblinginlaw", [(a, s_), (s_, m)])
    return out


SAME_GEN = ("sibling", "halfsibling", "stepsibling", "spouse", "exspouse", "cousin", "siblinginlaw")


def rel_problems(db, rel=None):
    """Family that can't be right, across everyone: [{"kind", "key", "people", "rels"}], where rels are the
    relations involved [(a, b, base, set by the user?)] (removing one of them fixes it). Kinds:
      loop:     someone is their own ancestor (A is B's parent, and B is A's parent or grandparent …)
      parents:  a child with more than two parents
      twice:    two people set as two kinds of family (both parent and sibling …)
      gen:      a sibling, spouse or cousin who is also an ancestor (a spouse who is also your grandparent …)
    Uses what you set and what Whoto worked out from it."""
    rel = rel if rel is not None else all_relations(db)
    out = []
    up = {}  # child -> its parents and grandparents (who are above it)
    for (a, b, base) in rel:
        if base in ("parent", "grandparent"):
            up.setdefault(b, set()).add(a)
    anc_memo = {}

    def ancestors(x):
        if x not in anc_memo:
            seen, todo = set(), list(up.get(x, ()))
            while todo:
                y = todo.pop()
                if y not in seen:
                    seen.add(y)
                    todo.extend(up.get(y, ()))
            anc_memo[x] = seen
        return anc_memo[x]
    looped = set()
    for x in sorted(up):
        if x in looped or x not in ancestors(x):
            continue
        comp = {x} | {y for y in ancestors(x) if x in ancestors(y)}
        looped |= comp
        rels = sorted((a, b, base, why is None) for (a, b, base), why in rel.items()
                      if base in ("parent", "grandparent") and a in comp and b in comp)
        out.append({"kind": "loop", "key": ("loop", frozenset(comp)), "people": sorted(comp), "rels": rels})
    par = {}
    for (a, b, base) in rel:
        if base == "parent":
            par.setdefault(b, set()).add(a)
    many = {}  # the same parents too many for several children (siblings pass them on): one problem
    for c, ps in sorted(par.items()):
        if len(ps) > 2:
            many.setdefault(frozenset(ps), []).append(c)
    for ps, cs in sorted(many.items(), key=lambda kv: kv[1]):
        rels = sorted((p, c, "parent", rel[(p, c, "parent")] is None) for c in cs for p in ps)
        out.append({"kind": "parents", "key": ("parents", min(cs)), "people": [*cs, *sorted(ps)], "kids": len(cs), "rels": rels})
    pairs = {}
    for (a, b, base), why in rel.items():
        if why is None and base != "relative":
            pairs.setdefault(frozenset((a, b)), []).append((a, b, base, True))
    for k, rs in sorted(pairs.items(), key=lambda kv: sorted(kv[0])):
        bases = {r[2] for r in rs}
        rest = bases - {"spouse", "exspouse"}
        # people do marry a cousin, a step-sibling or a late spouse's sibling: that's two kinds of family, rightly
        if len(bases) > 1 and not (len(rest) == 1 and rest <= {"cousin", "stepsibling", "siblinginlaw"}):
            out.append({"kind": "twice", "key": ("twice", k), "people": sorted(k), "rels": sorted(rs)})
    twice = {p["key"][1] for p in out if p["kind"] == "twice"}
    for (a, b, base), why in sorted(rel.items()):
        if frozenset((a, b)) in twice:
            continue  # already said: set as two kinds of family
        if base in SAME_GEN and why is None and (a in ancestors(b) or b in ancestors(a)):
            older, younger = (a, b) if a in ancestors(b) else (b, a)
            out.append({"kind": "gen", "key": ("gen", frozenset((a, b))), "people": [younger, older],
                        "rels": [(a, b, base, True)]})
    return out


def rel_role(rel, x, y):
    """y's role to x ('parent', 'sibling' …) among these relations, or None (family first)."""
    best = None
    for (a, b, base) in rel:
        if {a, b} == {x, y}:
            r = role_name(base, "same" if base not in REL_GEN else ("up" if a == y else "down"))
            if base in FAMILY_BASES:
                return r
            best = best or r
    return best


def relations_of(rel, pid):
    """[(other, their role to pid, base, a, b, why)]: pid's relations (why: None if set, else what it follows from)."""
    out = []
    for (a, b, base), why in rel.items():
        if pid in (a, b):
            other = b if a == pid else a
            out.append((other, role_name(base, "same" if base not in REL_GEN else ("up" if a == other else "down")), base, a, b, why))
    order = list(ROLES)
    return sorted(out, key=lambda x: (order.index(x[1]), x[5] is not None))


def map_offline(db):
    """Settings: draw the map on this computer only (no map pictures from OpenStreetMap)."""
    r = db.execute("SELECT v FROM meta WHERE k='map'").fetchone()
    return bool(r and r[0] == "offline")


def backup_conf(db_path):
    """(how often, how many automatic backups to keep): set on the Settings page."""
    try:
        with closing(sqlite3.connect(str(db_path), timeout=10)) as c:
            m = dict(c.execute("SELECT k, v FROM meta WHERE k IN ('backup_every', 'backup_keep')"))
    except sqlite3.Error:
        m = {}
    every = m.get("backup_every") if m.get("backup_every") in BACKUP_EVERY else "day"
    try:
        keep = int(m.get("backup_keep") or BACKUPS_KEEP)
    except ValueError:
        keep = BACKUPS_KEEP
    return every, keep if keep in BACKUP_KEEPS else BACKUPS_KEEP


def backup_dir(db_path):
    return Path(db_path).resolve().parent / "backups"


def list_backups(db_path):
    """Backups of this library, newest first: [{path, time, why, size, ts}]."""
    stem, out = Path(db_path).stem, []
    bd = backup_dir(db_path)
    if not bd.is_dir():
        return out
    for f in bd.glob(f"{stem}_*.db"):
        m = re.match(re.escape(stem) + r"_(\d{4}-\d{2}-\d{2})_(\d{2})(\d{2})(\d{2})_(\w+)$", f.stem)
        if m:
            st = f.stat()
            out.append({"path": f, "time": f"{m[1]} {m[2]}:{m[3]}", "why": m[5], "size": st.st_size, "ts": st.st_mtime})
    return sorted(out, key=lambda b: b["path"].name, reverse=True)


_BACKUP_LOCK = threading.RLock()  # re-entrant: backup_if_old holds it while make_backup runs


def make_backup(db_path, why):
    """Copy the whole library (names, confirmations, answers, faces) into backups/. Safe while
    Whoto is running. Keeps the newest BACKUPS_KEEP automatic backups."""
    with _BACKUP_LOCK:
        bd = backup_dir(db_path)
        bd.mkdir(parents=True, exist_ok=True)
        dst = bd / f"{Path(db_path).stem}_{time.strftime('%Y-%m-%d_%H%M%S')}_{why}.db"
        tmp = dst.with_name(dst.name + ".part")
        tmp.unlink(missing_ok=True)
        for left in list(bd.glob("*.part")) + list(bd.glob("*.part-journal")):  # left from a backup that was cut off
            try:
                if time.time() - left.stat().st_mtime > 600:  # not written to for 10 minutes: not running any more
                    left.unlink()
            except OSError:
                pass
        with closing(sqlite3.connect(str(db_path), timeout=60)) as src, closing(sqlite3.connect(str(tmp))) as b:
            src.backup(b)
        tmp.replace(dst)
        # made by hand, and the library as it was before putting a backup back: never deleted automatically
        for old in [b for b in list_backups(db_path) if b["why"] not in ("hand", "restore")][backup_conf(db_path)[1]:]:
            old["path"].unlink(missing_ok=True)
        for side in list(bd.glob("*.db-shm")) + list(bd.glob("*.db-wal")):  # left from a backup that's gone
            if not side.with_name(side.name[:-4]).exists():
                side.unlink(missing_ok=True)
        return dst


def backup_if_old(db_path, why, max_age):
    """A backup, unless there's one from the last `max_age` seconds (that one covers this step too).
    Checked again once any backup already running is done, so steps started together make one backup, not one each."""
    def recent():
        bs = list_backups(db_path)
        return bool(bs) and time.time() - bs[0]["ts"] < max_age
    if recent():
        return None
    with _BACKUP_LOCK:
        if recent():
            return None
        return make_backup(db_path, why)


def cmd_backup(args):
    if args.restore:
        return restore_backup(args)
    if not Path(args.db).exists():
        sys.exit(f"No library at {args.db}.")
    if not args.list:
        t0 = time.time()
        p = make_backup(args.db, "hand")
        print(f"Saved {p} ({p.stat().st_size / 1e6:,.0f} MB, {time.time() - t0:.0f}s).")
    print("\nBackups (newest first):")
    for b in list_backups(args.db):
        print(f"  {b['path'].name}   {BACKUP_WHY.get(b['why'], b['why'])}, {b['size'] / 1e6:,.0f} MB")
    print('\nTo go back to one: stop Whoto, then run  python whoto.py backup --restore "NAME"')


def restore_backup(args):
    src = Path(args.restore)
    if not src.exists():
        src = backup_dir(args.db) / args.restore
    if not src.exists():
        sys.exit(f"Can't find the backup {args.restore}. Run 'python whoto.py backup --list' to see them.")
    try:
        with closing(sqlite3.connect(f"file:{src}?mode=ro", uri=True)) as s:
            np_ = s.execute("SELECT COUNT(*) FROM photos").fetchone()[0]
            nn = s.execute("SELECT COUNT(*) FROM persons WHERE name IS NOT NULL").fetchone()[0]
    except sqlite3.Error:
        sys.exit(f"{src} isn't a Whoto library.")
    if not args.yes:
        print(f"This puts the library back to {src.name} ({np_:,} photos, {nn:,} named people).\n"
              "Everything done since then is replaced (a backup of the library as it is now is saved first).\n"
              "Stop Whoto (serve) first, then run this again with --yes.")
        return
    put_back(args.db, src)
    print(f"Restored {src.name}. Start Whoto again with: python whoto.py serve")


def put_back(db_path, src):
    """Replace the library with the backup `src` (Whoto must not be using the library). Saves the library as it
    is now first."""
    if Path(db_path).exists():
        print("Backing up the library as it is now ...", flush=True)
        print("  saved", make_backup(db_path, "restore"), flush=True)
    with closing(sqlite3.connect(str(src))) as s, closing(sqlite3.connect(str(db_path), timeout=60)) as dst:
        s.backup(dst)
        bump_faces_version(dst, photos=True)  # anything cached about the faces is out of date
        dst.commit()
    Path(db_path).with_name(Path(db_path).stem + ".faces.npz").unlink(missing_ok=True)


def pending_restore_file(db_path):
    """Set from the web page: the backup to put back the next time Whoto starts (it can't while it runs)."""
    return Path(db_path).with_name(Path(db_path).stem + ".put-back")


def put_back_pending(db_path):
    """At the start, before the library is opened: put back the backup chosen on the web page, if any."""
    f = pending_restore_file(db_path)
    if not f.exists():
        return
    name = f.read_text(encoding="utf-8").strip()
    f.unlink()
    src = backup_dir(db_path) / Path(name).name
    if not src.exists():
        print(f"Couldn't put back the backup {name}: it's gone. Your library wasn't changed.", flush=True)
        return
    print(f"Putting back the backup {src.name} ...", flush=True)
    put_back(db_path, src)
    paths_here(db_path)
    print("Done.", flush=True)


# ----------------------------------------------------------------------------
# Copies of the same photo (copied to another folder, or saved smaller)
# ----------------------------------------------------------------------------

COPY_SAME = 0.015  # fingerprints this close: the same photo (maybe resized or saved again)
COPY_NEAR = 0.035  # this close: nearly the same shot (taken a second apart on a tripod): shown, never left out in bulk


def photo_fingerprint(path):
    """The whole photo, tiny and grey (32x32): copies match closely even when resized or saved again,
    while shots taken a second apart differ where people moved."""
    im = Image.open(path)
    im.draft("L", (128, 128))
    im = ImageOps.exif_transpose(im).convert("L").resize((32, 32), Image.BILINEAR)
    return np.asarray(im, np.uint8).tobytes()


def _fp_dist(a, b):
    a = np.frombuffer(a, np.uint8).astype(np.float32)
    b = np.frombuffer(b, np.uint8).astype(np.float32)
    a = (a - a.mean()) / (a.std() + 1e-6)
    b = (b - b.mean()) / (b.std() + 1e-6)
    return float(np.abs(a - b).mean())


def find_copies(db, progress=None, stop=None):
    """Pairs of photos that are copies of each other: [(a, b, distance)], distance <= COPY_NEAR.
    Only photos with faces matter here (they're the ones counted twice). Photos are candidates when
    every face in one matches a face in the other at the same spot; then their fingerprints decide.
    Fingerprints are kept in the library, so only new candidates are read from disk."""
    progress = progress or (lambda *a: None)
    stop = stop or (lambda: False)
    progress("Comparing faces …", 0, 0)
    fd = face_data(db)
    E, ph = fd["E"], fd["photo"]
    if len(E) < 2:
        return []
    idx, sim = knn(E, 4, min_sim=0.9)
    cur = db.cursor()
    cur.row_factory = None
    rows = cur.execute("SELECT id, x1, y1, x2, y2 FROM faces ORDER BY id").fetchall()
    rid = np.array([r[0] for r in rows], np.int64)
    rb = np.array([r[1:] for r in rows], np.float32).reshape(-1, 4)
    B = rb[np.clip(np.searchsorted(rid, fd["ids"]), 0, max(len(rid) - 1, 0))]
    nf = {}
    for p in ph.tolist():
        nf[p] = nf.get(p, 0) + 1
    cand = {}
    for k in range(idx.shape[1]):
        j = idx[:, k]
        m = (sim[:, k] >= 0.9) & (ph[j] != ph)
        i, j = np.nonzero(m)[0], j[m]
        close = np.abs(B[i] - B[j]).max(1) < 0.03
        for x, y in zip(i[close].tolist(), j[close].tolist()):
            a, b = int(ph[x]), int(ph[y])
            cand.setdefault((a, b) if a < b else (b, a), set()).update((x, y))
    pairs = [k for k, v in cand.items() if nf[k[0]] == nf[k[1]] and len(v) == nf[k[0]] * 2]
    need = sorted({p for k in pairs for p in k})
    have = {}
    for s in range(0, len(need), 500):
        ch = need[s:s + 500]
        have.update(cur.execute(f"SELECT photo_id, sig FROM photo_sig WHERE photo_id IN ({','.join('?' * len(ch))})", ch).fetchall())
    todo = [p for p in need if p not in have]
    if todo:
        tset = set(todo)
        paths = {r[0]: r[1] for r in cur.execute("SELECT id, path FROM photos") if r[0] in tset}

        def one(p):
            try:
                return p, photo_fingerprint(paths[p])
            except Exception:
                return p, b""  # can't be read: never called a copy
        done = 0
        with ThreadPoolExecutor(16) as pool:
            for s in range(0, len(todo), 400):
                if stop():
                    break
                got = list(pool.map(one, todo[s:s + 400]))
                db.executemany("INSERT OR REPLACE INTO photo_sig(photo_id, sig) VALUES(?,?)", got)
                db.commit()
                have.update(got)
                done += len(got)
                progress(f"Comparing photos: {done:,} of {len(todo):,}", done, len(todo))
    out = []
    for a, b in pairs:
        sa, sb = have.get(a), have.get(b)
        if sa and sb:
            dd = _fp_dist(sa, sb)
            if dd <= COPY_NEAR:
                out.append((a, b, round(dd, 4)))
    return out


def copy_sets(pairs, skip=()):
    """Group pairs into sets of copies: [(kind, [photo ids])], kind 'same' (copies) or 'near'
    (nearly the same shot). skip: pairs the user said aren't copies."""
    skip = set(skip)
    pairs = [(a, b, x) for a, b, x in pairs if (a, b) not in skip]

    def finder():
        par = {}

        def find(x):
            while par.setdefault(x, x) != x:
                par[x] = par[par[x]]
                x = par[x]
            return x
        return par, find
    par, find = finder()
    same, find2 = finder()
    for a, b, x in pairs:
        par[find(a)] = find(b)
        if x <= COPY_SAME:
            same[find2(a)] = find2(b)
    sets = {}
    for x in list(par):
        sets.setdefault(find(x), []).append(x)
    return [("same" if len({find2(m) for m in ms}) == 1 else "near", sorted(ms)) for ms in sets.values()]


def best_copy(rows):
    """Which copy to keep: not one in a folder of thumbnails, the biggest, then the larger file."""
    def rank(r):
        low = r["path"].lower()
        junk = any(s in low for s in (".files/", "/thumb", "_thumb", "/.", "@eadir", "/cache/"))
        return (not junk, (r["width"] or 0) * (r["height"] or 0), r["size"] or 0, -len(r["path"]), -r["id"])
    return max(rows, key=rank)["id"]


def skip_left_out(db, files):
    """Scans skip photos the user left out as copies."""
    left = {r[0] for r in db.execute("SELECT path FROM left_out")}
    return [f for f in files if f[0] not in left] if left else files


# ----------------------------------------------------------------------------
# Export: one folder per named person
# ----------------------------------------------------------------------------

EXPORT_MARK = ".whoto-export"  # in every export folder: scans skip folders holding it
EXPORT_MARKS = (EXPORT_MARK, ".facesort-export")  # and exports made when Whoto was called facesort


_WIN_RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(10)), *(f"lpt{i}" for i in range(10))}


def _safe(name):
    """A person's name as a folder name that works on every system: no path characters, never "." or ".."
    (which would put the photos outside the export folder), no trailing dots or spaces (Windows drops them),
    and not a name Windows reserves (a person called Con or Aux gets "Con_")."""
    s = "".join(c if c.isalnum() or c in " -_.()" else "_" for c in name).strip().rstrip(". ")
    if not s.strip("._ "):
        return "unnamed"
    return s + "_" if s.split(".")[0].lower() in _WIN_RESERVED else s


def inside_roots(db, path):
    """The scanned folder `path` is in (or holds), or None. Exporting there would scan the copies again."""
    path = os.path.abspath(path)
    for r in scan_roots(db):
        if path == r or path.startswith(os.path.join(r, "")) or r.startswith(os.path.join(path, "")):
            return r
    return None


def export_rows(db, pids=None):
    """(person id, name, photo id, path, size, taken) of every photo of these people (default:
    everyone named and not hidden), each photo once per person."""
    q = ("SELECT DISTINCT p.id, p.name, ph.id, ph.path, ph.size, ph.taken FROM faces f JOIN persons p ON p.id=f.person_id "
         "JOIN photos ph ON ph.id=f.photo_id WHERE p.name IS NOT NULL")
    if pids is None:
        rows = db.execute(q + " AND p.hidden=0").fetchall()
    else:
        want = {int(p) for p in pids}
        rows = [r for r in db.execute(q).fetchall() if r[0] in want]
    return sorted((tuple(r) for r in rows), key=lambda r: (r[1].lower(), r[5] or "~", r[3]))


def export_people(db, out, mode="copy", pids=None, progress=None, stop=None):
    """One folder per person with their photos, and people.csv (person, photo, date taken).
    mode: copy, hardlink (no extra space; same drive only), symlink, or csv (just the list).
    Running it again only adds what's missing. Returns (people, written, already there, missing)."""
    progress = progress or (lambda *a: None)
    stop = stop or (lambda: False)
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    (out / EXPORT_MARK).write_text("Made by Whoto export. Whoto doesn't scan folders holding this file.\n")
    rows = export_rows(db, pids)
    with open(out / "people.csv", "w", newline="", encoding="utf-8-sig") as f:  # -sig: Excel reads the names right
        w = csv.writer(f)
        w.writerow(["person", "photo", "taken"])
        for r in rows:
            w.writerow([r[1], shown_path(r[3]), r[5] or ""])
    people = len({r[0] for r in rows})
    if mode == "csv":
        return people, 0, 0, 0
    wrote = there = missing = 0
    made = set()
    for i, (pid, name, phid, path, size, _) in enumerate(rows):
        if stop():
            break
        if i % 20 == 0:
            progress(f"{name}: {i:,} of {len(rows):,} photos", i, len(rows))
        d = out / _safe(name)
        if d not in made:
            d.mkdir(exist_ok=True)
            made.add(d)
        src = Path(path)
        if not src.exists():
            missing += 1
            continue
        dst = d / src.name
        if dst.exists() and dst.stat().st_size != src.stat().st_size:  # another photo with the same file name
            dst = d / f"{src.stem} ({phid}){src.suffix}"
        if dst.exists():
            there += 1
            continue
        if mode == "symlink":
            os.symlink(src, dst)
        elif mode == "hardlink":
            try:
                os.link(src, dst)
            except OSError:
                raise ValueError("Hard links only work on the same drive as the photos. Choose 'Copy the photos' instead.")
        else:
            shutil.copy2(src, dst)
        wrote += 1
    progress("Done", len(rows), len(rows))
    return people, wrote, there, missing


def cmd_export(args):
    db = open_db(args.db)
    out = local_path(args.out)
    r = inside_roots(db, out)
    if r and args.mode != "csv":
        sys.exit(f"{args.out} is inside a folder Whoto scans ({shown_path(r)}): the copies would be found as new photos. "
                 "Pick a folder outside it.")
    pids = None
    if args.names:
        want = {n.strip().lower() for n in args.names.split(",")}
        pids = [r[0] for r in db.execute("SELECT id, name FROM persons WHERE name IS NOT NULL") if r[1].lower() in want]
    t0 = time.time()
    try:
        people, wrote, there, missing = export_people(
            db, out, args.mode, pids, progress=lambda t, d, n: print(f"\r  {t}   ", end="", flush=True))
    except ValueError as e:
        sys.exit(f"\n{e}")
    print(f"\nExported {people:,} people into {out} ({args.mode}): {wrote:,} files written, {there:,} already there"
          + (f", {missing:,} photos not found on disk" if missing else "") + f" ({time.time() - t0:.0f}s).")


# ----------------------------------------------------------------------------
# Places: where photos were taken (from the GPS the camera or phone saved in the photo)
# ----------------------------------------------------------------------------

PLACES_URL = "https://download.geonames.org/export/dump/"  # free list of the world's towns (GeoNames, CC BY 4.0)
PLACES_FILES = ("cities15000.zip", "admin1CodesASCII.txt", "countryInfo.txt")
PLACE_NEAR_KM = 25  # further than this from the closest town: "Near <town>"
# the map's code (Leaflet) and an outline of the world's countries (Natural Earth, public domain), kept in
# places/lib so the map works without internet (then without the OpenStreetMap pictures: a plainer map)
MAP_LIB = {"leaflet.js": "https://unpkg.com/leaflet@1.9.4/dist/leaflet.js",
           "leaflet.css": "https://unpkg.com/leaflet@1.9.4/dist/leaflet.css",
           "leaflet.markercluster.js": "https://unpkg.com/leaflet.markercluster@1.5.3/dist/leaflet.markercluster.js",
           "MarkerCluster.css": "https://unpkg.com/leaflet.markercluster@1.5.3/dist/MarkerCluster.css"}
WORLD_URL = "https://raw.githubusercontent.com/nvkelso/natural-earth-vector/v5.1.2/geojson/ne_50m_admin_0_countries.geojson"


def _fetch(url, dest):
    tmp = Path(str(dest) + ".part")
    urllib.request.urlretrieve(url, tmp)
    tmp.replace(dest)


def ensure_map_files(data_dir):
    """Downloads the map's files once (about 1.5 MB). Raises if that's not possible (no internet)."""
    d = Path(data_dir) / "lib"
    d.mkdir(parents=True, exist_ok=True)
    for f, u in MAP_LIB.items():
        if not (d / f).exists():
            _fetch(u, d / f)
    w = d / "world.json"
    if not w.exists():
        with urllib.request.urlopen(WORLD_URL, timeout=120) as r:
            raw = json.loads(r.read())
        rnd = lambda c: [round(c[0], 3), round(c[1], 3)] if c and isinstance(c[0], (int, float)) else [rnd(x) for x in c]
        feats = [{"type": "Feature", "geometry": {"type": f["geometry"]["type"], "coordinates": rnd(f["geometry"]["coordinates"])},
                  "properties": {"n": f["properties"].get("NAME_EN") or f["properties"].get("NAME"),
                                 "x": f["properties"].get("LABEL_X"), "y": f["properties"].get("LABEL_Y"),
                                 "r": f["properties"].get("LABELRANK") or 9}}
                 for f in raw["features"] if f.get("geometry")]
        tmp = Path(str(w) + ".part")
        tmp.write_text(json.dumps({"type": "FeatureCollection", "features": feats}, separators=(",", ":")), encoding="utf-8")
        tmp.replace(w)


def _gps_deg(v):
    if isinstance(v, (int, float)):
        return float(v)
    v = [float(x) for x in v] + [0.0, 0.0]
    return v[0] + v[1] / 60 + v[2] / 3600


def read_gps(path):
    """(lat, lon) where the photo was taken; None if it has no location (or isn't a photo PIL can read).
    Raises OSError if the file can't be opened at all (missing, drive not connected): try again later."""
    import math
    try:
        im = Image.open(path)
    except Exception as e:
        if isinstance(e, OSError) and e.errno is not None:  # missing, no access, drive gone
            raise
        return None  # a broken photo, or not one PIL knows
    try:
        with im:
            g = im.getexif().get_ifd(0x8825)
        if not g or 2 not in g or 4 not in g:
            return None
        lat, lon = _gps_deg(g[2]), _gps_deg(g[4])
        ref = lambda k: (g.get(k).decode("ascii", "ignore") if isinstance(g.get(k), bytes) else str(g.get(k) or "")).strip().upper()
        if ref(1).startswith("S"):
            lat = -lat
        if ref(3).startswith("W"):
            lon = -lon
    except Exception:
        return None
    if not (math.isfinite(lat) and math.isfinite(lon)) or abs(lat) > 90 or abs(lon) > 180 or (abs(lat) < 1e-6 and abs(lon) < 1e-6):
        return None  # 0,0 is what some cameras write when they had no GPS fix
    return round(lat, 6), round(lon, 6)


def photo_exif(path):
    """Camera details saved in the photo, as [(label, text)], and its real size in pixels (or None)."""
    out, size = [], None
    try:
        with Image.open(path) as im:
            size = im.size
            ex = im.getexif()
            sub = ex.get_ifd(0x8769)
    except Exception:
        return out, size
    if ex.get(274) in (5, 6, 7, 8) and size:  # turned on its side
        size = (size[1], size[0])
    num = lambda v: float(v) if v is not None else None

    def txt(v):
        return (v.decode("utf-8", "ignore") if isinstance(v, bytes) else str(v or "")).strip(" \x00")
    make, model = txt(ex.get(271)), txt(ex.get(272))
    cam = model if model.lower().startswith(make.lower().split()[0] if make else "") else f"{make} {model}".strip()
    if cam:
        out.append(("Camera", cam))
    if txt(sub.get(0xA434)):
        out.append(("Lens", txt(sub.get(0xA434))))
    try:
        bits = []
        f = num(sub.get(33437))
        if f:
            bits.append(f"f/{f:g}")
        t = num(sub.get(33434))
        if t:
            bits.append(f"1/{round(1 / t)} s" if t < 0.5 else f"{t:g} s")
        iso = sub.get(34855)
        if isinstance(iso, (tuple, list)):
            iso = iso[0] if iso else None
        if iso:
            bits.append(f"ISO {iso}")
        fl, fl35 = num(sub.get(37386)), sub.get(41989)
        if fl:
            bits.append(f"{fl:g} mm" + (f" ({fl35} mm equiv.)" if fl35 and abs(fl35 - fl) > 0.5 else ""))
        if bits:
            out.append(("Exposure", " · ".join(bits)))
    except Exception:
        pass
    sw = txt(ex.get(305))
    if sw and len(sw) < 40:
        out.append(("Software", sw))
    return out, size


def nice_date(taken):
    """'2018-09-02 16:56:04' -> 'Sunday 2 September 2018, 4:56 pm'."""
    import datetime
    try:
        t = datetime.datetime.strptime(taken[:19], "%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError):
        return taken or "No date"
    return f"{t:%A} {t.day} {t:%B %Y}, {t.hour % 12 or 12}:{t:%M} {'am' if t.hour < 12 else 'pm'}"


def _unit(lat, lon):
    la, lo = np.radians(np.asarray(lat, np.float64)), np.radians(np.asarray(lon, np.float64))
    return np.stack([np.cos(la) * np.cos(lo), np.cos(la) * np.sin(lo), np.sin(la)], 1).astype(np.float32)


_GAZ = {}


def gazetteer(data_dir):
    """Every town of 15,000+ people: where it is and 'Town, Region, Country'. Downloaded once (about 3 MB)."""
    if "v" in _GAZ:
        return _GAZ["v"]
    d = Path(data_dir)
    d.mkdir(parents=True, exist_ok=True)
    for f in PLACES_FILES:
        if not (d / f).exists():
            tmp = d / (f + ".part")
            urllib.request.urlretrieve(PLACES_URL + f, tmp)
            tmp.replace(d / f)
    countries, admin1 = {}, {}
    for line in open(d / "countryInfo.txt", encoding="utf-8"):
        if not line.startswith("#"):
            c = line.rstrip("\n").split("\t")
            if len(c) > 4:
                countries[c[0]] = c[4]
    for line in open(d / "admin1CodesASCII.txt", encoding="utf-8"):
        c = line.rstrip("\n").split("\t")
        if len(c) > 1:
            admin1[c[0]] = c[1]
    with zipfile.ZipFile(d / "cities15000.zip") as z:
        text = z.read("cities15000.txt").decode("utf-8")
    names, lat, lon, short, pop = [], [], [], [], []
    for line in text.splitlines():
        c = line.split("\t")
        if len(c) < 11:
            continue
        name, cc = c[1], c[8]
        region = admin1.get(f"{cc}.{c[10]}", "")
        parts = [name]
        if region and region not in name and name not in region:
            parts.append(region)
        country = countries.get(cc, cc)
        if country and country != name:
            parts.append(country)
        names.append(", ".join(parts))
        lat.append(float(c[4]))
        lon.append(float(c[5]))
        short.append(name)
        pop.append(int(c[14]) if len(c) > 14 and c[14].isdigit() else 0)
    _GAZ["v"] = {"names": names, "U": _unit(lat, lon), "short": short, "lat": np.array(lat, np.float32),
                 "lon": np.array(lon, np.float32), "pop": np.array(pop, np.int64)}
    return _GAZ["v"]


def place_names(points, data_dir):
    """The closest town to each (lat, lon), worked out on this computer."""
    gz = gazetteer(data_dir)
    if not len(points):
        return []
    P = np.asarray(points, np.float64)
    U, out = _unit(P[:, 0], P[:, 1]), []
    for i in range(0, len(U), 512):
        s = U[i:i + 512] @ gz["U"].T
        j = s.argmax(1)
        km = np.degrees(np.arccos(np.clip(s[np.arange(len(j)), j], -1, 1))) * 111.2
        out += [("Near " if k > PLACE_NEAR_KM else "") + gz["names"][x] for x, k in zip(j, km)]
    return out


def read_locations(db, data_dir, progress=None, stop=None, workers=16):
    """Reads the location of every photo not read yet, then names the places. Returns (read, with a location)."""
    progress = progress or (lambda *a: None)
    rows = db.execute("SELECT p.id, p.path FROM photos p LEFT JOIN photo_gps g ON g.photo_id=p.id "
                      "WHERE g.photo_id IS NULL ORDER BY p.id").fetchall()

    def one(r):
        try:
            return read_gps(r[1]) or (None, None)
        except OSError:
            return False  # can't open it now: leave it for next time
    found = 0
    with ThreadPoolExecutor(workers) as pool:
        for i in range(0, len(rows), 400):
            if stop and stop():
                return i, found
            progress(f"Reading where photos were taken: {i:,} of {len(rows):,} …", i, len(rows))
            chunk = rows[i:i + 400]
            res = list(pool.map(one, chunk))
            add = [(r[0], *g, r[0]) for r, g in zip(chunk, res) if g is not False]
            found += sum(1 for a in add if a[1] is not None)
            db.executemany("INSERT OR REPLACE INTO photo_gps(photo_id, lat, lon) SELECT ?, ?, ? "
                           "WHERE EXISTS(SELECT 1 FROM photos WHERE id=?)", add)  # it may have gone meanwhile
            db.commit()
    todo = db.execute("SELECT photo_id, lat, lon FROM photo_gps WHERE lat IS NOT NULL AND place IS NULL").fetchall()
    if todo:
        progress(f"Naming the places of {len(todo):,} photos …", 0, 0)
        names = place_names([(r[1], r[2]) for r in todo], data_dir)
        db.executemany("UPDATE photo_gps SET place=? WHERE photo_id=?", [(n, r[0]) for n, r in zip(names, todo)])
        db.commit()
    return len(rows), found


# ----------------------------------------------------------------------------
# Stats
# ----------------------------------------------------------------------------

def cmd_stats(args):
    db = open_db(args.db)
    one = lambda q: db.execute(q).fetchone()[0]
    print(f"Database:        {args.db}")
    print(f"Photos:          {one('SELECT COUNT(*) FROM photos'):,}  ({one('SELECT COUNT(*) FROM photos WHERE error IS NOT NULL'):,} unreadable)")
    print(f"Faces:           {one('SELECT COUNT(*) FROM faces'):,}")
    print(f"Named people:    {one('SELECT COUNT(*) FROM persons WHERE name IS NOT NULL'):,}")
    print(f"Unnamed groups:  {one('SELECT COUNT(*) FROM persons WHERE name IS NULL'):,}")
    print(f"Ungrouped faces: {one('SELECT COUNT(*) FROM faces WHERE person_id IS NULL'):,}")
    print(f"Same person?:    {len(find_suggestions(db)):,} questions waiting")
    print(f"Settings:        {get_settings(db)}")


_pick_lock = threading.Lock()


def can_pick_folder():
    """Can Whoto show a "Choose a folder" window on this computer? (Not in WSL or on a server without a screen.)"""
    if sys.platform not in ("win32", "darwin"):
        return False
    try:
        import tkinter  # noqa: F401
        return True
    except ImportError:
        return False


def pick_folder(title="Choose the folder with your photos"):
    """Show the system's folder picker. Returns the chosen folder, or None when cancelled."""
    if not _pick_lock.acquire(blocking=False):
        raise RuntimeError("A folder window is already open. Look for it behind this window.")
    try:
        import tkinter
        from tkinter import filedialog
        root = tkinter.Tk()
        root.withdraw()
        root.attributes("-topmost", True)  # in front of the browser
        try:
            p = filedialog.askdirectory(parent=root, title=title, mustexist=True)
        finally:
            root.destroy()
        return os.path.normpath(p) if p else None
    finally:
        _pick_lock.release()


def reveal_in_folder(path):
    """Open the folder holding `path` in the file manager, with the file selected
    (Windows File Explorer also when Whoto runs in WSL). Returns an error message or None."""
    import subprocess
    if not os.path.exists(path):
        return "This photo isn't there any more (moved or deleted?)."
    try:
        if sys.platform == "win32":
            subprocess.Popen(f'explorer /select,"{os.path.normpath(path)}"')
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-R", path])
        elif "microsoft" in Path("/proc/version").read_text(errors="ignore").lower() and shutil.which("explorer.exe"):
            win = subprocess.run(["wslpath", "-w", path], capture_output=True, text=True, check=True).stdout.strip()
            # "/select," and the path as separate arguments: then a path with spaces gets quoted the way
            # Explorer understands (as one "/select,D:\a b.jpg" argument it opens Documents instead)
            subprocess.Popen(["explorer.exe", "/select,", win], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            subprocess.Popen(["xdg-open", os.path.dirname(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.CalledProcessError) as e:
        return f"Couldn't open the folder: {e}"
    return None


# ----------------------------------------------------------------------------
# Web UI
# ----------------------------------------------------------------------------

# small line icons (24x24, drawn with the text colour)
ICONS = {
    "eye": '<path d="M2 12s3-7 10-7 10 7 10 7-3 7-10 7-10-7-10-7"/><circle cx="12" cy="12" r="3"/>',
    "image": '<rect x="3" y="3" width="18" height="18" rx="2"/><circle cx="8.5" cy="8.5" r="1.5"/><path d="m21 15-5-5L5 21"/>',
    "calendar": '<rect x="3" y="4" width="18" height="18" rx="2"/><path d="M16 2v4M8 2v4M3 10h18"/>',
    "people": '<path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M22 21v-2a4 4 0 0 0-3-3.87M16 3.13a4 4 0 0 1 0 7.75"/>',
    "todo": '<path d="m9 11 3 3L22 4"/><path d="M21 12v7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11"/>',
    "venn": '<circle cx="9" cy="12" r="6.5"/><circle cx="15" cy="12" r="6.5"/>',
    "together": '<rect x="3" y="3" width="18" height="18" rx="2"/><circle cx="9" cy="9" r="2"/><path d="m21 15-3.1-3.1a2 2 0 0 0-2.8 0L6 21"/>',
    "hidden": '<path d="M9.9 9.9a3 3 0 1 0 4.2 4.2"/><path d="M10.7 5.1A10.4 10.4 0 0 1 12 5c7 0 10 7 10 7a13 13 0 0 1-1.7 2.7"/><path d="M6.6 6.6A13.5 13.5 0 0 0 2 12s3 7 10 7a9.7 9.7 0 0 0 5.4-1.6"/><path d="m2 2 20 20"/>',
    "undo": '<path d="M3 7v6h6"/><path d="M21 17a9 9 0 0 0-15-6.7L3 13"/>',
    "merge": '<circle cx="18" cy="18" r="3"/><circle cx="6" cy="6" r="3"/><path d="M6 21V9a9 9 0 0 0 9 9"/>',
    "scan": '<path d="M3 7V5a2 2 0 0 1 2-2h2M17 3h2a2 2 0 0 1 2 2v2M21 17v2a2 2 0 0 1-2 2h-2M7 21H5a2 2 0 0 1-2-2v-2"/><path d="M8 14s1.5 2 4 2 4-2 4-2M9 9h.01M15 9h.01"/>',
    "pen": '<path d="M12 20h9"/><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4Z"/>',
    "userx": '<path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="m17 8 5 5M22 8l-5 5"/>',
    "inbox": '<path d="M22 12h-6l-2 3h-4l-2-3H2"/><path d="M5.5 5.1 2 12v6a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-6l-3.5-6.9A2 2 0 0 0 16.8 4H7.2a2 2 0 0 0-1.7 1.1z"/>',
    "refresh": '<path d="M21 12a9 9 0 0 0-9-9 9.8 9.8 0 0 0-6.7 2.7L3 8"/><path d="M3 3v5h5"/><path d="M3 12a9 9 0 0 0 9 9 9.8 9.8 0 0 0 6.7-2.7L21 16"/><path d="M16 21h5v-5"/>',
    "more": '<circle cx="12" cy="12" r="1"/><circle cx="19" cy="12" r="1"/><circle cx="5" cy="12" r="1"/>',
    "folder": '<path d="M20 20a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.7-.9l-.8-1.2A2 2 0 0 0 7.9 3H4a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2Z"/>',
    "plus": '<path d="M12 5v14M5 12h14"/>',
    "shield": '<path d="M20 13c0 5-3.5 7.5-7.7 9a1 1 0 0 1-.6 0C7.5 20.5 4 18 4 13V6a1 1 0 0 1 1-1c2 0 4.5-1.2 6.2-2.7a1.2 1.2 0 0 1 1.6 0C14.5 3.8 17 5 19 5a1 1 0 0 1 1 1z"/><path d="m9 12 2 2 4-4"/>',
    "copy": '<rect x="8" y="8" width="14" height="14" rx="2"/><path d="M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2 2"/>',
    "export": '<path d="M12 3v12"/><path d="m8 11 4 4 4-4"/><path d="M8 5H6a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7a2 2 0 0 0-2-2h-2"/>',
    "addbox": '<rect x="3" y="3" width="18" height="18" rx="2"/><path d="M12 8v8M8 12h8"/>',
    "map": '<path d="M20 10c0 5-5.5 10.2-7.4 11.8a1 1 0 0 1-1.2 0C9.5 20.2 4 15 4 10a8 8 0 0 1 16 0"/><circle cx="12" cy="10" r="3"/>',
    "sliders": '<path d="M4 21v-7M4 10V3M12 21v-9M12 8V3M20 21v-5M20 12V3M1 14h6M9 8h6M17 16h6"/>',
    "network": '<circle cx="12" cy="5" r="2.5"/><circle cx="5" cy="18" r="2.5"/><circle cx="19" cy="18" r="2.5"/><path d="M10.8 7.2 6.2 15.8M13.2 7.2l4.6 8.6M7.5 18h9"/>',
}


def ic(name, size=18):
    return (f'<svg class="ic" width="{size}" height="{size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" '
            f'stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">{ICONS[name]}</svg>')


# ---- Simplified Chinese (the language setting): see I18N_JS
I18N_ZH = {
# ---- navigation, header, common words
"People": "人物", "To do": "待办", "Photos together": "合影", "Calendar": "日历", "Places": "地点", "Hidden": "已隐藏",
"Folders": "文件夹", "Whoto": "Whoto", "Everything stays on this computer": "所有数据都保存在这台电脑上",
"{n} photos": "{n} 张照片", "{n} photo": "{n} 张照片", "{n} faces": "{n} 张人脸", "{n} face": "{n} 张人脸",
"Find a person, date or place…": "查找人物、日期或地点…",
"A name, a year ({n}), a month ({m} {n}, {n}-{n}, {n}{x}{n}{x}), a day, or a place": "名字、年份（{1}）、月份（{3}年{2}、{4}-{5}、{6}{7}{8}{9}）、日期或地点",
"Undo": "撤销", "Undo: {x} (Ctrl+Z)": "撤销：{x}（Ctrl+Z）",
"English": "English", "中文": "中文", "Language": "语言",
"Yes": "是", "No": "否", "Maybe": "也许", "maybe": "也许", "Both": "都是", "All": "全部", "Clear": "清除", "More": "更多",
"Skip": "跳过", "Stop": "停止", "Sort": "排序", "Show": "显示", "Show more": "显示更多", "See all": "查看全部",
"Next →": "下一页 →", "← Prev": "← 上一页", "← Back": "← 返回", "← To do": "← 待办", "Page {n} of {n}": "第 {n} 页，共 {n} 页",
"per page": "每页", "How many to show on each page": "每页显示多少", "Show N per page": "每页显示数量",
"Any number": "不限", "optional": "可选", "open": "打开", "open ↗": "打开 ↗", "Open in a new tab": "在新标签页打开",
"check": "检查", "not": "不是", "Name": "名字", "Named": "已命名", "Unnamed": "未命名", "Unnamed group": "未命名的组",
"a group": "一个组", "this group": "这个组", "Rename": "重命名", "Give a name": "命名", "Add a name": "添加名字",
"Name…": "命名…", "Type a name…": "输入名字…", "Type a name": "输入名字", "How this works": "使用说明",
"Working…": "处理中…", "Loading more…": "正在加载更多…", "↑ Show earlier": "↑ 显示更早的", "Counting…": "正在计数…",
"Deleting…": "正在删除…", "Starting …": "正在开始 …", "Details": "详细信息", "Close (Esc)": "关闭（Esc）",
"Previous (←)": "上一张（←）", "Next (→)": "下一张（→）", "Previous photo (←)": "上一张照片（←）", "Next photo (→)": "下一张照片（→）",
"Photos": "照片", "Faces": "人脸", "Pictures": "图片", "Drawing": "图画", "Size": "尺寸", "File": "文件", "Camera": "相机",
"Lens": "镜头", "Exposure": "曝光", "Software": "软件", "When": "时间", "Where": "地点", "Who": "人物", "Years": "年份",
"{n} MB": "{n} MB", "{n} × {n} pixels ({n} MP)": "{n} × {n} 像素（{n} 百万像素）", "{n} mm ({n} mm equiv.)": "{n} mm（等效 {n} mm）",
"{n} of {n}": "{n} / {n}", "{n} of {n} selected": "已选 {n} 个，共 {n} 个", "{n} selected": "已选 {n} 个",
"{n} selected · {n} faces": "已选 {n} 个 · {n} 张人脸",
"Select all": "全选", "Select page": "选择本页", "Recently seen": "最近出现", "By name": "按名字", "Most photos": "照片最多",
"Most photos first": "照片多的在前", "Fewest photos first": "照片少的在前", "Newest first": "最新的在前", "Oldest first": "最早的在前",
"The people in the most photos first": "出现在最多照片中的人在前", "The people in your newest photos first": "出现在最新照片中的人在前",
"Jump to…": "跳转到…", "Jump to a year": "跳到某一年", "Go to a year": "跳到某一年",
"Mon": "周一", "Tue": "周二", "Wed": "周三", "Thu": "周四", "Fri": "周五", "Sat": "周六", "Sun": "周日",
# ---- dates (month and weekday become 7月 / 星期二)
"{m}": "{m}", "{m} {n}": "{n}年{m}", "{n} {m}": "{m}{n}日", "{n} {m} {n}": "{3}年{2}{1}日", "{w} {n} {m} {n}": "{4}年{3}{2}日 {1}",
"{w} {n} {m} {n}, {n} am": "{4}年{3}{2}日 {1} 上午{5}", "{w} {n} {m} {n}, {n} pm": "{4}年{3}{2}日 {1} 下午{5}",
"{w} {n} {m} {n}: {n} photo": "{4}年{3}{2}日 {1}：{5} 张照片", "{w} {n} {m} {n}: {n} photos": "{4}年{3}{2}日 {1}：{5} 张照片",
"{n} {m}: {n} photo": "{m}{1}日：{2} 张照片", "{n} {m}: {n} photos": "{m}{1}日：{2} 张照片",
"{m}: {n} photo": "{m}：{n} 张照片", "{m}: {n} photos": "{m}：{n} 张照片", "{m} {n}: {n} photo": "{2}年{1}：{3} 张照片",
"{m} {n}: {n} photos": "{2}年{1}：{3} 张照片", "{n}: {n} photos": "{n}年：{n} 张照片", "{n}: {n} photo": "{n}年：{n} 张照片",
"On this day, {n} {m}": "历史上的今天：{m}{n}日", "{n} years ago": "{n} 年前", "{n} year ago": "{n} 年前", "Today": "今天",
"{n} day": "{n} 天", "{n} days": "{n} 天", "one day": "一天", "one day only": "只有一天", "No date": "没有日期",
"Calendar {n}": "日历 {n}", "Same day": "同一天", "Same day in other years": "其他年份的同一天", "See the month": "查看这个月",
"The day before with photos": "前一个有照片的日子", "The next day with photos": "后一个有照片的日子",
"← → keys: the day before / after": "← → 键：前一天 / 后一天", "← → keys: the month before / after": "← → 键：上个月 / 下个月",
"← → keys: the year before / after": "← → 键：上一年 / 下一年",
"Everyone": "所有人", "All photos": "所有照片", "With people": "有人的", "With people you named": "有已命名的人",
"{n} photos over {n} years. Click a year to see its days.": "{n} 张照片，跨越 {n} 年。点击一年查看它的日子。",
"{n} photos over {n} years. Click a year to see its days. {n} photos without a date aren't on the calendar.": "{n} 张照片，跨越 {n} 年。点击一年查看它的日子。{n} 张没有日期的照片不在日历上。",
"{n} photo over {n} years. Click a year to see its days.": "{n} 张照片，跨越 {n} 年。点击一年查看它的日子。",
"{n} photos with people over {n} years. Click a year to see its days.": "{n} 张有人的照片，跨越 {n} 年。点击一年查看它的日子。",
"{n} photos with people over {n} years. Click a year to see its days. {n} photos without a date aren't on the calendar.": "{n} 张有人的照片，跨越 {n} 年。点击一年查看它的日子。{n} 张没有日期的照片不在日历上。",
"{n} photos with people you named over {n} years. Click a year to see its days.": "{n} 张有已命名的人的照片，跨越 {n} 年。点击一年查看它的日子。",
"{n} photos with people you named over {n} years. Click a year to see its days. {n} photos without a date aren't on the calendar.": "{n} 张有已命名的人的照片，跨越 {n} 年。点击一年查看它的日子。{n} 张没有日期的照片不在日历上。",
"{n} photos with {x} over {n} years. Click a year to see its days.": "{n} 张有{x}的照片，跨越 {n} 年。点击一年查看它的日子。",
"{n} photos with {x} over {n} years. Click a year to see its days. {n} photos without a date aren't on the calendar.": "{n} 张有{x}的照片，跨越 {n} 年。点击一年查看它的日子。{n} 张没有日期的照片不在日历上。",
"{n} photos in {n}. Click a day to see its photos, or a month for a picture of each day.": "{2}年有 {1} 张照片。点击某天查看照片，或点击某月查看每天的照片。",
"{n} photo in {n}. Click a day to see its photos, or a month for a picture of each day.": "{2}年有 {1} 张照片。点击某天查看照片，或点击某月查看每天的照片。",
"{n} photos with people in {n}. Click a day to see its photos, or a month for a picture of each day.": "{2}年有 {1} 张有人的照片。点击某天查看照片，或点击某月查看每天的照片。",
"{n} photos with people you named in {n}. Click a day to see its photos, or a month for a picture of each day.": "{2}年有 {1} 张有已命名的人的照片。点击某天查看照片，或点击某月查看每天的照片。",
"{n} photos with {x} in {n}. Click a day to see its photos, or a month for a picture of each day.": "{3}年有 {1} 张有{2}的照片。点击某天查看照片，或点击某月查看每天的照片。",
"{n} photo with {x} in {n}. Click a day to see its photos, or a month for a picture of each day.": "{3}年有 {1} 张有{2}的照片。点击某天查看照片，或点击某月查看每天的照片。",
"{n} photos on {n} days this month. Click a day to see its photos.": "这个月有 {2} 天、{1} 张照片。点击某天查看照片。",
"{n} photos on {n} day this month. Click a day to see its photos.": "这个月有 {2} 天、{1} 张照片。点击某天查看照片。",
"{n} photo on {n} day this month. Click a day to see its photos.": "这个月有 {2} 天、{1} 张照片。点击某天查看照片。",
"{n} photos with people on {n} days this month. Click a day to see its photos.": "这个月有 {2} 天、{1} 张有人的照片。点击某天查看照片。",
"{n} photos with people you named on {n} days this month. Click a day to see its photos.": "这个月有 {2} 天、{1} 张有已命名的人的照片。点击某天查看照片。",
"{n} photos with {x} on {n} days this month. Click a day to see its photos.": "这个月有 {3} 天、{1} 张有{2}的照片。点击某天查看照片。",
"{n} photos with {x} on {n} day this month. Click a day to see its photos.": "这个月有 {3} 天、{1} 张有{2}的照片。点击某天查看照片。",
"{n} photo with {x} on {n} day this month. Click a day to see its photos.": "这个月有 {3} 天、{1} 张有{2}的照片。点击某天查看照片。",
"No photos this month.": "这个月没有照片。", "No photos with a date yet.": "还没有带日期的照片。",
"{n} photos taken that day.": "那天拍了 {n} 张照片。", "{n} photo taken that day.": "那天拍了 {n} 张照片。",
"{n} photos with people taken that day.": "那天拍了 {n} 张有人的照片。", "{n} photo with people taken that day.": "那天拍了 {n} 张有人的照片。",
"{n} photos with people you named taken that day.": "那天拍了 {n} 张有已命名的人的照片。",
"{n} photos with {x} taken that day.": "那天拍了 {n} 张有{x}的照片。", "{n} photo with {x} taken that day.": "那天拍了 {n} 张有{x}的照片。",
"{n} photos with {x}, of {n} photos that day.": "那天共 {3} 张照片，其中 {1} 张有{2}。",
"{n} photo with {x}, of {n} photos that day.": "那天共 {3} 张照片，其中 {1} 张有{2}。",
"{n} photos with {x}, of {n} photos with people that day.": "那天共 {3} 张有人的照片，其中 {1} 张有{2}。",
"{n} photo with {x}, of {n} photos with people that day.": "那天共 {3} 张有人的照片，其中 {1} 张有{2}。",
"{n} photos with {x}, of {n} photos with people you named that day.": "那天共 {3} 张有已命名的人的照片，其中 {1} 张有{2}。",
"{n} photo with {x}, of {n} photos with people you named that day.": "那天共 {3} 张有已命名的人的照片，其中 {1} 张有{2}。",
"{n} photos with {x}, of {n} photos with {x} that day.": "那天共 {3} 张有{4}的照片，其中 {1} 张有{2}。",
"{n} photo with {x}, of {n} photo with {x} that day.": "那天共 {3} 张有{4}的照片，其中 {1} 张有{2}。",
"{n} photo with {x}, of {n} photos with {x} that day.": "那天共 {3} 张有{4}的照片，其中 {1} 张有{2}。",
"Only the photos with {x}": "只看有{x}的照片", "Only the photos all of them are in": "只看他们都在的照片",
"Type a name to see only their photos…": "输入名字，只看他们的照片…", "Add someone else…": "再加一个人…",
"Up to {n} people": "最多 {n} 人", "Up to {n} people at once": "一次最多 {n} 人", "Take {x} out": "移除{x}", "Take out": "移除",
"Whose photos": "谁的照片", "Whose photos?": "谁的照片？", "+{n} more": "还有 {n} 个",
"The days with all of them in photos": "他们都在照片里的日子", "The days with both of them in photos": "两人都在照片里的日子",
"The days with {x} in photos": "{x}在照片里的日子", "The days {x} is in photos": "{x}在照片里的日子",
# ---- photo grids, viewer, photo page
"View photo (arrow keys for next)": "查看照片（方向键看下一张）", "Show in folder": "在文件夹中显示",
"Open the folder with this photo selected": "打开文件夹并选中这张照片", "Open the folder with this photo selected (O)": "打开文件夹并选中这张照片（O）",
"Open the photo page": "打开照片页面", "Show names on faces (F)": "在人脸上显示名字（F）", "Find faces": "查找人脸", "Add face": "添加人脸",
"Find more faces": "查找更多人脸", "Add a face": "添加人脸", "More: delete faces": "更多：删除人脸",
"Look at this photo again, more closely, for faces the scan missed (small or far away). Faces already here and their names are kept": "再仔细看一遍这张照片，找出扫描漏掉的人脸（小的或远处的）。已有的人脸和名字会保留",
"Look at this photo again, more closely, for faces the scan missed": "再仔细看一遍这张照片，找出扫描漏掉的人脸",
"Drag a box around a face Whoto didn't find, then say who it is": "在 Whoto 没找到的人脸周围拖一个框，然后说明是谁",
"Drag a box around a face Whoto missed (A)": "在 Whoto 漏掉的人脸周围拖一个框（A）",
"Drag a box around the face · Esc to cancel": "在人脸周围拖一个框 · Esc 取消", "Drag a box around the face.": "在人脸周围拖一个框。",
"Click faces to select them": "点击人脸来选择", "right-click for more": "右键查看更多", "scroll to zoom": "滚动来缩放",
"Click faces to select them · right-click for more · scroll to zoom": "点击人脸来选择 · 右键查看更多 · 滚动来缩放",
"Click to select": "点击选择", "right-click for options": "右键查看选项", "Click to select · right-click for options": "点击选择 · 右键查看选项",
"Scroll on the photo to zoom": "在照片上滚动来缩放", "{n}% · drag to move · {n} or double-click: fit": "{n}% · 拖动来移动 · {n} 或双击：适应窗口",
"Delete all faces": "删除所有人脸", "Delete the face": "删除这张人脸", "Delete all {n} faces": "删除全部 {n} 张人脸",
"Delete the selected face": "删除选中的人脸", "Delete the {n} selected faces": "删除选中的 {n} 张人脸",
"Click faces to pick some, or delete every face (for photos of people you don't know). Delete key; Undo brings them back": "点击人脸选择几张，或删除所有人脸（用于陌生人的照片）。Delete 键；撤销可以恢复",
"For photos of people you don't know: removes every face in this photo from Whoto. Undo can bring them back.": "用于陌生人的照片：从 Whoto 中删除这张照片里的所有人脸。撤销可以恢复。",
"For photos of people you don't know: removes the face in this photo from Whoto. Undo can bring it back.": "用于陌生人的照片：从 Whoto 中删除这张照片里的人脸。撤销可以恢复。",
"Removes the faces you picked from Whoto. Undo can bring them back.": "从 Whoto 中删除你选中的人脸。撤销可以恢复。",
"Who is this? Name this face…": "这是谁？给这张人脸命名…", "Name this face…": "给这张人脸命名…", "Name this face… (not {x})": "给这张人脸命名…（不是{x}）",
"✓ Yes, this is {x}": "✓ 是的，这是{x}", "Open {x}": "打开{x}", "Use as {x}'s picture": "用作{x}的头像", "Use as the group's picture": "用作这个组的头像",
"Remove from {x}": "从{x}中移除", "Delete this face": "删除这张人脸", "Keep selected, delete the other {n}": "保留选中的，删除其他 {n} 张",
"Delete all {n} faces in this photo": "删除这张照片中的全部 {n} 张人脸",
"Naming confirms this face. Delete: not a face, or one Whoto shouldn't use.": "命名会确认这张人脸。删除：不是人脸，或 Whoto 不该使用的人脸。",
"Use as their picture": "用作头像", "Use this face": "使用这张人脸", "Pick a picture": "选择头像", "Pick a picture for {x}": "为{x}选择头像",
"Pick a picture for this group": "为这个组选择头像", "Faces {n}–{n} of {n} (clearest first)": "第 {n}–{n} 张，共 {n} 张（最清晰的在前）",
"Say who this is": "说明这是谁", "Someone else? Say who this is": "是别人吗？说明这是谁", "Not them?": "不是他们？",
"Not in a group": "不在任何组里", "Confirmed by you": "你已确认", "✓ Confirmed": "✓ 已确认", "Confirmed ✓": "已确认 ✓",
"You said this is them": "你说过这是他们", "· guessed by Whoto": "· Whoto 猜测的",
"Not sure it's them ({n}). Confirm it, or remove it if it isn't them": "不确定是他们（{n}）。确认它，如果不是就移除",
"No faces found.": "没有找到人脸。", "looks again more closely, or": "会再仔细看一遍，或者", "to draw one.": "来画一个。",
"All {n} photos from that day": "那天的全部 {n} 张照片", "Other photos with {x} together": "其他有{x}的合影",
"Show on the map": "在地图上显示", "Show on the big map": "在大地图上显示", "Nearby": "附近",
"{n} photos within {n} km on other days": "其他日子在 {n} 公里内的 {n} 张照片", "{n} photos within {n} km, other days": "{2} 公里内的 {1} 张照片（其他日子）",
"Show on the map · {n} photos within {n} km on other days": "在地图上显示 · 其他日子在 {2} 公里内的 {1} 张照片",
"No location saved in this photo (the camera or phone didn’t record one).": "这张照片没有保存位置（相机或手机没有记录）。",
"Copies elsewhere:": "其他地方的副本：", "Nearly the same shot elsewhere:": "其他地方几乎相同的照片：", "Leave out that one": "排除那一张",
"Keep this photo; leave that one out of Whoto (the file isn't touched; Undo brings it back)": "保留这张照片；把那张从 Whoto 中排除（文件不会被改动；撤销可以恢复）",
# ---- People page
"★ Favourites": "★ 收藏", "★ on a person makes them a favourite: always first": "给人物点 ★ 即可收藏：总在最前面",
"Favourite: shown first on the People page. Click to remove": "已收藏：在人物页面显示在最前面。点击取消",
"Favourite: shown first. Click to remove": "已收藏：显示在最前面。点击取消", "Make a favourite: shown first": "收藏：显示在最前面",
"Make a favourite: shown first on the People page": "收藏：在人物页面显示在最前面",
"Added to favourites: shown first on People": "已收藏：在人物页面显示在最前面", "Added to favourites: now under ★ Favourites": "已收藏：现在在 ★ 收藏 中",
"Removed from favourites": "已取消收藏", "Hide: keep out of People (strangers)": "隐藏：不在人物中显示（陌生人）",
"Unhide: show in People again": "取消隐藏：重新在人物中显示", "Photos where this person and someone else are both in": "这个人和其他人同在的照片",
"Hidden people": "已隐藏的人", "Not named yet": "还没有命名", "unnamed groups": "未命名的组",
"click one to name it, or hide strangers": "点击一个来命名，或隐藏陌生人",
"{x}: it’s under Hidden now. Ctrl+Z undoes it.": "{x}：现在在已隐藏中。Ctrl+Z 可以撤销。", "{x}: it’s in People again. Ctrl+Z undoes it.": "{x}：已重新回到人物中。Ctrl+Z 可以撤销。",
"{x}. Ctrl+Z undoes it.": "{x}。Ctrl+Z 可以撤销。",
"Remove the name “{x}”? The group stays, without a name.": "删除名字“{x}”？这个组会保留，只是没有名字。",
"“{x}” is already a person ({n} photos). Merge this group into {x}?": "“{x}”已经是一个人物（{n} 张照片）。把这个组合并到{x}吗？",
"Photos together with…": "和谁的合影…", "Photos with…": "合影…",
# ---- a person's page
"{n} photos · {n} faces": "{n} 张照片 · {n} 张人脸", "not confirmed yet — give it a name to keep it": "还没有确认——命名后就会保留",
"Photos of {x}": "{x}的照片", "faces confirmed": "张人脸已确认", "{n}% confirmed": "已确认 {n}%",
"More: merge, hide, break up, delete": "更多：合并、隐藏、拆分、删除", "Merge into…": "合并到…", "Move to…": "移动到…",
"Same person as someone else? Move all of these faces there.": "和别人是同一个人？把这些人脸都移过去。",
"Hide": "隐藏", "Everyone": "所有人", "Photo folders": "照片文件夹", "Folders and scanning": "文件夹和扫描", "No folders yet.": "还没有文件夹。",
"Who? Type names to see the photos they’re in together…": "谁？输入名字，看他们一起出现的照片…", "← All photos": "← 所有照片", "← Settings": "← 设置",
"People you hid: strangers, people you don’t want to see": "你隐藏的人：陌生人、不想看到的人",
"Whoto looks for photos in {n} folders: {x}.": "Whoto 在 {n} 个文件夹里查找照片：{x}。", "Whoto looks for photos in {n} folder: {x}.": "Whoto 在 {n} 个文件夹里查找照片：{x}。", "✓ Accept Whoto’s names": "✓ 接受 Whoto 的名字", "✓ Accept Whoto’s names ({n})": "✓ 接受 Whoto 的名字（{n}）",
"Name them…": "给它们命名…", "Who are these {n} faces?": "这 {n} 张人脸是谁？", "{n} of {n} selected": "已选 {n}/{n}",
"✓ Accept Whoto’s names for the {n} selected faces": "✓ 接受 Whoto 给选中的 {n} 张人脸的名字", "✓ Accept Whoto’s names for the selected face": "✓ 接受 Whoto 给选中人脸的名字",
"Name the {n} selected faces…": "给选中的 {n} 张人脸命名…", "Name the selected face…": "给选中的人脸命名…",
"Whoto has no name to give these (or they’re confirmed already)": "Whoto 没有可以给它们的名字（或者已经确认过了）",
"Whoto has no name for these faces. Use Name them… instead.": "Whoto 没有这些人脸的名字。请改用“给它们命名…”。", "One at a time": "一次一张", "Sure ones, in bulk": "批量确认有把握的", "Whose": "谁的",
"The guesses Whoto is surest of, 30 faces of one person at a time. Click the ones that": "Whoto 最有把握的猜测，每次一个人的 30 张人脸。点击", "aren’t": "不是",
"them, then confirm the rest.": "他们的人脸，然后确认其余的。", "{x}, confirmed:": "{x}，已确认：", "Skip these": "跳过这些",
"Confirm all {n}": "全部确认 {n} 张", "Confirm {n}, take off {n}": "确认 {n} 张，移除 {n} 张", "{n} guesses of {x} left": "{x}还剩 {n} 个猜测",
"Confirmed {n} face of {x}, took off {n} face": "已确认{x}的 {n} 张人脸，移除 {n} 张", "Confirmed {n} faces of {x}, took off {n} faces": "已确认{x}的 {n} 张人脸，移除 {n} 张",
"Confirmed {n} faces of {x}, took off {n} face": "已确认{x}的 {n} 张人脸，移除 {n} 张", "Confirmed {n} face of {x}, took off {n} faces": "已确认{x}的 {n} 张人脸，移除 {n} 张",
"New photos": "新照片", "Look every day": "每天查找", "Only when I press Scan": "只在我点扫描时",
"Whoto can look in your folders for new photos by itself: a minute after it starts, then once a day. Their faces are sorted at the next Update groups.": "Whoto 可以自己在你的文件夹里查找新照片：启动一分钟后，然后每天一次。它们的人脸会在下次更新分组时整理。",
"See the newest": "看最新的", "update groups": "更新分组", "The new faces are sorted when you": "新的人脸会在你", "Close": "关闭",
"Looking for new photos (every day) …": "正在查找新照片（每天）…", "Check guesses": "检查猜测", "Is this {x}?": "这是{x}吗？", "Yes": "是", "No": "不是", "Someone else…": "其他人…", "Skip": "跳过",
"{n} left": "还剩 {n} 个", "Who is it?": "这是谁？", "All checked ✓": "全部检查完了 ✓", "Back to To do": "返回待办",
"Whoto’s guesses for the people you named, the least sure first. Each answer teaches Whoto: confirmed faces make the next group update more accurate.": "Whoto 对你命名的人的猜测，最不确定的排在前面。每个回答都在教 Whoto：确认过的人脸会让下次更新分组更准确。",
"Keys:": "按键：", "yes": "是", "no": "不是", "someone else": "其他人", "skip": "跳过", "undo": "撤销", "everyone’s": "所有人的",
"Faces in your named people that might be someone else, one at a time: yes, no or someone else (keys Y, N, S).": "你命名的人里可能是别人的人脸，一次一张：是、不是或其他人（按键 Y、N、S）。",
"Open the photo (new tab)": "打开照片（新标签页）", "No guesses left": "没有剩下的猜测", "show them again": "再显示它们", "Named, confirmed by you": "已命名，你确认过", "Named by Whoto’s guess: confirm it if it’s right": "Whoto 猜测的名字：如果正确请确认",
"A group without a name": "还没有名字的组", "Not in any group yet": "还不属于任何组", "named": "已命名", "guessed": "猜测的", "no name yet": "还没有名字", "no group": "没有分组", "Unhide": "取消隐藏", "Break up group": "拆分这个组", "Not one person? Its faces go back to Unsorted faces.": "不是同一个人？它的人脸会回到未分组的人脸中。",
"Delete all faces…": "删除所有人脸…", "Delete their faces…": "删除他们的人脸…", "Export their photos…": "导出他们的照片…", "Export…": "导出…",
"Copy every photo of {x} into a folder (or just make a list).": "把{x}的每张照片复制到一个文件夹（或只生成列表）。",
"Copy everyone's photos into a folder per person": "把每个人的照片复制到各自的文件夹",
"Keep them out of People (for strangers). New photos of them stay hidden.": "不在人物中显示（用于陌生人）。他们的新照片也会隐藏。",
"Keep them out of People; new photos of them stay hidden too": "不在人物中显示；他们的新照片也会隐藏",
"For strangers: removes every face here from Whoto. Asks first.": "用于陌生人：从 Whoto 中删除这里的所有人脸。会先确认。",
"Review faces": "检查人脸", "Not confirmed": "未确认", "Look-alikes": "相似的人脸", "Change picture…": "更换头像…",
"Most sure first": "最确定的在前", "Least sure first": "最不确定的在前",
"For confirming quickly: the faces most likely to be right come first": "用于快速确认：最可能正确的人脸在前",
"For cleaning up: the faces most likely to be wrong come first": "用于清理：最可能错误的人脸在前",
"Most sure first: good for confirming whole pages quickly. Faces you haven't confirmed are checked again at every group update and move if they clearly fit someone else better. Select the faces that are": "最确定的在前：适合快速确认整页。未确认的人脸在每次更新分组时会重新检查，如果明显更像别人就会移走。选择不是",
"Least sure first: good for finding faces that don't belong. Faces you haven't confirmed are checked again at every group update and move if they clearly fit someone else better. Select the faces that are": "最不确定的在前：适合找出不属于这里的人脸。未确认的人脸在每次更新分组时会重新检查，如果明显更像别人就会移走。选择不是",
"{x} (shift-click selects a range), then remove or move them.": "{x}的人脸（Shift 点击可选择一个范围），然后移除或移动它们。",
"Confirm": "确认", "Confirm selected": "确认选中的", "Confirm whole page": "确认整页", "Confirm whole page and show more": "确认整页并显示更多",
"Confirm every face on this page that isn't selected, then show the next ones": "确认本页所有未选中的人脸，然后显示下一批",
"Confirm every face on this page that isn't selected; the next unconfirmed faces then fill the page": "确认本页所有未选中的人脸；下一批未确认的人脸会填满本页",
"Everything on this page is already confirmed": "本页的所有人脸都已确认",
"Confirm {n} faces on this page as {x}?": "把本页的 {n} 张人脸确认为{x}？",
"Confirm {n} faces on this page as {x}? The {n} selected faces are left as they are.": "把本页的 {1} 张人脸确认为{2}？选中的 {3} 张人脸保持不变。",
"Confirm {n} faces on this page as this group?": "把本页的 {n} 张人脸确认为这个组？",
"The faces you confirmed as {x}": "你确认为{x}的人脸", "Faces you haven't confirmed yet: check them": "你还没确认的人脸：检查一下",
"fixes faces here for good and uses them to recognise {x}. Right-click a face to use it as their picture.": "会永久固定这里的人脸，并用它们来识别{x}。右键点击人脸可以用作头像。",
"Faces that look like {x} but aren't in this group (some Whoto gave to someone else): pick the ones that are them": "看起来像{x}但不在这个组里的人脸（有些被 Whoto 分给了别人）：选出是他们的",
"Faces that look a bit like {x} but weren't close enough to add on their own, closest first. Select the ones that are {x}.": "有点像{x}但不够接近、没有自动加入的人脸，最像的在前。选出是{x}的人脸。",
"Last group update ({n}-{n}-{n} {n}): {n} faces joined, {n} left (they fit someone else better, or were added by Whoto and no longer look close enough). Confirm faces to keep them here for good.": "上次更新分组（{1}-{2}-{3} {4}）：加入 {5} 张人脸，离开 {6} 张（它们更像别人，或是 Whoto 自动加入的、现在不够接近了）。确认人脸可以让它们永久留在这里。",
"Show faces": "显示人脸", "Show by photo": "按照片显示", "Assign to…": "分配给…", "Seen in": "出现在",
"Delete all {n} faces of {x}?": "删除{x}的全部 {n} 张人脸？", "Delete all {n} faces of this group?": "删除这个组的全部 {n} 张人脸？",
"Delete all {n} faces of {n} group?": "删除 {2} 个组的全部 {1} 张人脸？", "Delete all {n} faces of {n} groups?": "删除 {2} 个组的全部 {1} 张人脸？",
"Delete faces": "删除人脸", "Delete {n} faces": "删除 {n} 张人脸", "Delete {n} face": "删除 {n} 张人脸", "Delete all": "全部删除",
"Delete every face of the selected groups from Whoto (asks first)": "从 Whoto 中删除选中的组的所有人脸（会先确认）",
"Delete {n} face in this photo from Whoto? The photo stays. (Undo can bring them back.)": "从 Whoto 中删除这张照片里的 {n} 张人脸？照片会保留。（撤销可以恢复。）",
"Delete {n} faces in this photo from Whoto? The photo stays. (Undo can bring them back.)": "从 Whoto 中删除这张照片里的 {n} 张人脸？照片会保留。（撤销可以恢复。）",
"Cancel": "取消", "Delete": "删除",
# ---- Photos together, Places
"Pick two or more people to see the photos they're all in. Type part of a name, ↑↓ and Enter to add someone; Backspace in the empty box takes out the last one.": "选两个或更多人，查看他们都在的照片。输入名字的一部分，用 ↑↓ 和 Enter 添加；在空框里按 Backspace 移除最后一个。",
"With anyone else too": "也有其他人", "Just them": "只有他们", "Only photos where no one else has a face": "只看没有其他人脸的照片",
"{n} photos with both {x}": "{n} 张{x}两人都在的照片", "{n} photos with both {x} and no one else": "{n} 张只有{x}两人的照片",
"{n} photos with all {x}": "{n} 张{x}都在的照片", "{n} photos with all {x} and no one else": "{n} 张只有{x}的照片",
"{n} photo with both {x}": "{n} 张{x}两人都在的照片", "{n} photo with all {x}": "{n} 张{x}都在的照片",
"{n} photos of {x}. Add someone else to narrow it down.": "{x}的 {n} 张照片。再加一个人来缩小范围。",
"No photos with all of them.": "没有他们都在的照片。", "Together": "合影",
"Where the photos with all of them were taken": "他们都在的照片是在哪里拍的", "Where the photos with both of them were taken": "两人都在的照片是在哪里拍的",
"Where the photos with {x} were taken": "有{x}的照片是在哪里拍的", "Where the {n} photos of {x} with a location were taken": "{x}的 {n} 张带位置的照片是在哪里拍的",
"{n} photos have a location: where the phone or camera was when it took them. Click a bubble to zoom in, click a photo to open it. The photos in view are listed under the map.": "{n} 张照片有位置：拍照时手机或相机所在的地方。点击圆圈放大，点击照片打开。视野内的照片列在地图下面。",
"{n} photos with people have a location: where the phone or camera was when it took them. Click a bubble to zoom in, click a photo to open it. The photos in view are listed under the map.": "{n} 张有人的照片有位置：拍照时手机或相机所在的地方。点击圆圈放大，点击照片打开。视野内的照片列在地图下面。",
"{n} photos with people you named have a location: where the phone or camera was when it took them. Click a bubble to zoom in, click a photo to open it. The photos in view are listed under the map.": "{n} 张有已命名的人的照片有位置：拍照时手机或相机所在的地方。点击圆圈放大，点击照片打开。视野内的照片列在地图下面。",
"{n} photos with {x} have a location: where the phone or camera was when it took them. Click a bubble to zoom in, click a photo to open it. The photos in view are listed under the map.": "{n} 张有{x}的照片有位置：拍照时手机或相机所在的地方。点击圆圈放大，点击照片打开。视野内的照片列在地图下面。",
"The map pictures come from OpenStreetMap over the internet; your photos and their locations stay on this computer. Without internet, a plainer map drawn on this computer is shown instead. Place names: GeoNames; country outlines: Natural Earth.": "地图图片通过互联网来自 OpenStreetMap；你的照片和它们的位置都留在这台电脑上。没有网络时，会显示一张在本机绘制的简单地图。地名：GeoNames；国界：Natural Earth。",
"{n} photo in this part of the map": "地图这一部分有 {n} 张照片", "{n} photos in this part of the map": "地图这一部分有 {n} 张照片",
"{n} photo with a location": "{n} 张带位置的照片", "{n} photos with a location": "{n} 张带位置的照片",
"No photos here. Zoom out or move the map.": "这里没有照片。缩小或移动地图。", "Reading where photos were taken …": "正在读取照片的拍摄地点 …",
"The map could not be loaded: Whoto downloads it once, when there is internet. The photos with a location are below.": "地图无法加载：Whoto 会在有网络时下载一次。带位置的照片在下面。",
"Offline map: Natural Earth, GeoNames": "离线地图：Natural Earth、GeoNames", "No photos with a location yet.": "还没有带位置的照片。",
"Stopped. Open Places again to carry on.": "已停止。再次打开地点页面即可继续。",
# ---- To do
"Work from the top down. Every step can be undone with ↶ Undo (except updating groups).": "从上往下做。每一步都可以用 ↶ 撤销（更新分组除外）。",
"Same person?": "是同一个人吗？", "Groups to name": "要命名的组", "Faces to check": "要检查的人脸", "Strangers to clean up": "要清理的陌生人",
"Unsorted faces": "未分组的人脸", "Duplicate photos": "重复的照片", "Photos without people": "没有人的照片", "Photos without people →": "没有人的照片 →",
"Update groups": "更新分组", "Update groups now": "现在更新分组", "✓ Up to date": "✓ 已是最新",
"Groups that look like someone you named. Say yes or no and they're merged (or never asked again).": "看起来像你已命名的某个人的组。回答是或否，它们就会合并（或不再询问）。",
"Unnamed groups seen in more than {n} photos, on more than one day: probably people you know. Open one and type a name.": "出现在超过 {n} 张照片、不止一天的未命名组：可能是你认识的人。打开一个并输入名字。",
"Faces in your named people that might be someone else. Confirm the right ones, remove the wrong ones.": "你已命名的人物中可能是别人的人脸。确认正确的，移除错误的。",
"Small unnamed groups ({n} photos or fewer), or seen on one day only: mostly people in the background. Hide them, or delete their faces.": "小的未命名组（{n} 张照片或更少），或只出现在一天：大多是背景里的人。隐藏它们，或删除它们的人脸。",
"Clear faces not in any group, in photos where people you named are: often relatives and friends. Assign the ones you care about; delete the rest.": "不在任何组里的清晰人脸，所在照片里有你已命名的人：通常是亲戚朋友。把在意的分配给某人；其余的删除。",
"The same photo in more than one folder counts everyone in it twice. Leave out the extra copies (your files aren't touched).": "同一张照片在多个文件夹里会让每个人被算两次。排除多余的副本（你的文件不会被改动）。",
"{n} changes since the last update ({n}-{n}-{n} {n}). Sorts every face that isn't confirmed again, using everything you've named and confirmed: faces can join the right people and new questions appear.": "自上次更新（{2}-{3}-{4} {5}）以来有 {1} 处改动。用你已命名和确认的一切重新整理所有未确认的人脸：人脸会加入正确的人，也会出现新问题。",
"After some answers, click this so the other groups can join the people you confirmed. (Undo isn't possible for earlier answers after that.)": "回答一些问题后点击这里，其他组就能加入你确认过的人。（之后就不能撤销之前的回答了。）",
"Update groups now?\n\nEvery face you haven't confirmed is sorted again. Your names and confirmed faces are kept.\nUndo can't go back past this step. It can take a minute.": "现在更新分组吗？\n\n所有你没确认的人脸会重新整理。你的名字和已确认的人脸会保留。\n撤销无法回到这一步之前。可能需要一分钟。",
"Updating groups …": "正在更新分组 …", "Updating groups ({n} new faces) …": "正在更新分组（{n} 张新人脸）…",
"Undo can't go back past an update.": "撤销无法回到更新之前。",
"✓ No questions right now": "✓ 现在没有问题", "✓ Every big group has a name": "✓ 每个大的组都有名字", "✓ All faces of your named people look right": "✓ 你已命名的人的人脸看起来都对",
"✓ No small groups left": "✓ 没有剩下的小组", "✓ Nothing worth a look left": "✓ 没有值得看的了", "✓ No copies found": "✓ 没有找到副本",
"No questions right now": "现在没有问题", "Every big group has a name": "每个大的组都有名字", "All faces of your named people look right": "你已命名的人的人脸看起来都对",
"No small groups left": "没有剩下的小组", "Nothing worth a look left": "没有值得看的了", "No copies found": "没有找到副本", "Nothing to do here": "这里没有要做的",
"questions left": "个问题待回答", "Start checking": "开始检查", "Check them": "检查它们", "Name them": "命名它们", "Sort them": "整理它们",
"Clean up": "清理", "Clean up strangers": "清理陌生人", "Answer": "回答", "Start again": "重新开始", "Skip this person": "跳过这个人", "Skip {x}": "跳过{x}",
# Same person?
"Pairs": "成对", "One person at a time": "一次一个人", "{n} pairs of groups look alike. Every answer is remembered:": "{n} 对组看起来很像。每个回答都会被记住：",
"merges them,": "会合并它们，", "keeps them apart for good. Both answers confirm the groups, so later scans use their faces to sort new photos. Click a group to see all of it. New questions can appear after you answer.": "会永久分开它们。两种回答都会确认这些组，之后的扫描会用它们的人脸来整理新照片。点击一个组可以查看全部。回答后可能出现新问题。",
"Is this {x}?": "这是{x}吗？", "Yes, it’s {x}": "是的，是{x}", "Yes, {x}": "是，{x}", "Yes, this is {x}": "是的，这是{x}", "No, different people": "不，是不同的人",
"Not {x}": "不是{x}", "Not this person": "不是这个人", "None of these": "都不是", "None of these {n} groups are this person?": "这 {n} 个组都不是这个人？",
"Which of these are this person?": "哪些是这个人？", "Which of these are {x}?": "哪些是{x}？",
"Click the groups that are this person, then": "点击是这个人的组，然后", "Click the groups that are {x}, then": "点击是{x}的组，然后",
": the selected groups are merged into this person, and you won't be asked about the others again. Not sure about some?": "：选中的组会合并到这个人，其他的不会再问。有些不确定？",
": the selected groups are merged into {x}, and you won't be asked about the others again. Not sure about some?": "：选中的组会合并到{x}，其他的不会再问。有些不确定？",
"leaves the others to be asked again later. ↶ Undo (Ctrl+Z) takes back the last answer.": "会让其他的以后再问。↶ 撤销（Ctrl+Z）可以收回上一个回答。",
"Yes for selected only": "只对选中的回答是", "Yes for selected, No for the rest": "选中的是，其余的否", "✓ Yes": "✓ 是",
"{n} group that look alike, likeliest first": "{n} 个看起来像的组，最像的在前", "{n} groups that look alike, likeliest first": "{n} 个看起来像的组，最像的在前",
"Very likely": "很可能", "very likely": "很可能", "Select very likely": "选择很可能的", "No more people to ask about.": "没有更多要问的人了。",
"to see the ones you skipped.": "查看你跳过的。", "Same person: merged into {x}": "同一个人：已合并到{x}", "Different people": "不同的人",
"Open this group in a new tab": "在新标签页打开这个组", "Open this group in a new tab (to name it, for example)": "在新标签页打开这个组（例如为了命名）",
# Strangers / groups to name
"These are groups you haven't named, smallest first: mostly people in the background of your photos. Groups seen on": "这些是你没命名的组，最小的在前：大多是照片背景里的人。只出现在",
"are here too, however many photos: usually people at one event (a tour, a wedding). Click the groups you don't know (shift-click selects a range), then": "的组也在这里，无论有多少照片：通常是某次活动中的人（旅行、婚礼）。点击你不认识的组（Shift 点击可选择一个范围），然后",
"to keep them out of People, or": "来让他们不出现在人物中，或",
"to remove the faces from Whoto for good (rescans don't bring them back; your photos aren't touched). Someone you know? Click": "来从 Whoto 中永久删除这些人脸（重新扫描也不会恢复；你的照片不会被改动）。是认识的人？点击",
"and give them a name. ↶ Undo takes back the last step.": "并给他们命名。↶ 撤销可以收回上一步。",
"Hide selected": "隐藏选中的", "≤ {n} photos": "≤ {n} 张照片", "One day only": "只有一天",
"All on the same day: usually someone at one event": "都在同一天：通常是某次活动中的人",
"Groups seen on one day only, however many photos: usually people at one event": "只在一天出现的组，无论有多少照片：通常是某次活动中的人",
"Click groups to select them (shift-click: a range)": "点击组来选择（Shift 点击：一个范围）", "Click faces to select them (shift-click: a range)": "点击人脸来选择（Shift 点击：一个范围）",
# Unsorted faces
"Worth a look": "值得一看", "Other clear faces": "其他清晰的人脸", "Small or unclear": "小的或不清晰的",
"Clear faces in photos where people you named are: often relatives and friends.": "所在照片里有你已命名的人的清晰人脸：通常是亲戚朋友。",
"Clear faces in photos without anyone you named.": "所在照片里没有已命名的人的清晰人脸。",
"Faces too small or blurry to group: mostly background and crowds.": "太小或太模糊、无法分组的人脸：大多是背景和人群。",
"Every face that isn't in a group.": "所有不在组里的人脸。",
"{n} faces, clearest first. Select faces (shift-click selects a range) and assign them to someone, or delete the ones that don't matter.": "{n} 张人脸，最清晰的在前。选择人脸（Shift 点击可选择一个范围）并分配给某人，或删除不重要的。",
"{n} photos, the most faces first. Click a photo to open it.": "{n} 张照片，人脸最多的在前。点击照片打开。",
"Strangers, a crowd, a poster: removes these faces from Whoto (the photo stays). Undo can bring them back": "陌生人、人群、海报：从 Whoto 中删除这些人脸（照片保留）。撤销可以恢复",
"Not a face, or a face that shouldn't be used at all: removes it from Whoto": "不是人脸，或完全不该使用的人脸：从 Whoto 中删除",
"Delete {n} faces from Whoto? They won't be used for grouping, and rescanning won't bring them back. (Undo can.)": "从 Whoto 中删除 {n} 张人脸？它们不会用于分组，重新扫描也不会恢复。（撤销可以。）",
"Delete {n} face from Whoto? They won't be used for grouping, and rescanning won't bring them back. (Undo can.)": "从 Whoto 中删除 {n} 张人脸？它不会用于分组，重新扫描也不会恢复。（撤销可以。）",
# Copies, photos without people
"The same photo in more than one place: copied into another folder, or saved again smaller. Each copy counts the people in it again (in photo counts, Together and the groups).": "同一张照片出现在多个地方：复制到了另一个文件夹，或另存为更小的文件。每个副本都会把里面的人再算一次（在照片数、合影和分组中）。",
"Looking for copies …": "正在查找副本 …", "Leave out": "排除", "Keep this one": "保留这张",
"The first time this reads the photos that look alike (about a minute for every {n}); after that it's quick.": "第一次会读取看起来相似的照片（每 {n} 张约一分钟）；之后就很快了。",
"the extra copies: Whoto keeps the best one (the biggest), moves names and confirmations to it, and won't scan the copies again.": "多余的副本：Whoto 保留最好的一张（最大的），把名字和确认移到它上面，之后不再扫描这些副本。",
"↶ Undo brings copies back.": "↶ 撤销可以恢复副本。", "Leaving out copies… (saves a backup first, can take a minute)": "正在排除副本…（会先保存备份，可能需要一分钟）",
"Leave out {n} copies?\n\nIn each set the photo marked Keep stays, and names move to it. The copies leave Whoto and later scans skip them. Your files are not touched.\n\nUndo can bring them back.": "排除 {n} 个副本？\n\n每组中标记为保留的照片会留下，名字会移到它上面。副本会离开 Whoto，之后的扫描会跳过它们。你的文件不会被改动。\n\n撤销可以恢复。",
"Won't show these as copies again": "不会再把这些显示为副本", "The next scan of its folder adds it again": "下次扫描它的文件夹时会重新加入",
"{n} photos where Whoto found no faces: places, things, screenshots … Some may have people it missed: small, far away, turned away or in the dark. To check one, open it and click": "{n} 张 Whoto 没找到人脸的照片：风景、物品、截图……有些可能有被漏掉的人：很小、很远、背对或在暗处。要检查一张，打开它并点击",
"Same photo in several folders? See": "同一张照片在多个文件夹里？查看",
# ---- Folders, scanning, backups
"The folders Whoto looks in for photos. Your photos are only read, never changed or moved.": "Whoto 查找照片的文件夹。你的照片只会被读取，从不会被修改或移动。",
"Add a folder, for example D:\\Photos": "添加文件夹，例如 D:\\Photos", "Add and scan": "添加并扫描", "Scan for new photos": "扫描新照片",
"Downloading the face models (one time, about {n} MB): {n}%": "正在下载人脸模型（仅一次，约 {n} MB）：{n}%",
"Loading the face models …": "正在加载人脸模型 …",
"Put back…": "恢复…", "Go back to the library as it was then": "回到当时的资料库",
"A backup will be put back the next time Whoto starts": "下次启动 Whoto 时会恢复一份备份",
"Close Whoto and open it again to finish.": "关闭 Whoto 再重新打开即可完成。",
"Put back: go back to the library as it was then. It happens the next time Whoto starts, and the library as it is now is saved as a backup first.":
    "恢复：回到当时的资料库。会在下次启动 Whoto 时进行，并先把现在的资料库保存为一份备份。",
"Cancelled: no backup will be put back.": "已取消：不会恢复备份。",
"Close Whoto and open it again to put this backup back.": "关闭 Whoto 再重新打开，即可恢复这份备份。",
"That backup isn't there any more. Reload the page.": "这份备份已经不在了。请重新加载页面。",
"That backup can't be read (damaged?). Choose another one.": "这份备份无法读取（可能已损坏）。请选择另一份。",
"Everything you did after it is replaced by the library as it was then. The library as it is now is saved as a backup first, so you can come back to it.":
    "之后做的所有改动都会被当时的资料库取代。现在的资料库会先保存为一份备份，所以你还可以回来。",
"It happens the next time Whoto starts.": "会在下次启动 Whoto 时进行。",
"Groups updated.": "分组已更新。",
"Select very likely": "选择很可能的", "Keys: 1–9 select a group": "按键：1–9 选择一个组",
"Press {n} to select or unselect": "按 {n} 选择或取消选择",
"Hide all {n} in this list…": "隐藏这个列表中的全部 {n} 个…",
"Hide every group in this list, on all {n} pages (asks first; Undo takes it back)": "隐藏这个列表中所有页上的每个组（会先确认；撤销可以收回）",
"They leave People and go to Hidden, where you can bring any of them back. Their faces aren't deleted. ↶ Undo takes this back.":
    "它们会离开“人物”，移到“已隐藏”，在那里可以把任何一个找回来。它们的人脸不会被删除。↶ 撤销可以收回。",
"Problems": "问题", "See and fix": "查看并修正", "Family that can’t be right: fix it here": "不可能成立的家庭关系：在这里修正",
"{n} things in the family don’t add up.": "家庭关系里有 {n} 处说不通。", "{n} thing in the family don’t add up.": "家庭关系里有 {n} 处说不通。",
"Someone is their own ancestor": "有人成了自己的祖先", "More than two parents": "超过两位父母",
"Set as two kinds of family": "被设为两种亲属", "Family across generations": "跨代的关系",
"Nothing to fix": "没有需要修正的", "All the family you set adds up.": "你设置的家庭关系都说得通。",
"Remove this relation": "移除这个关系",
"Family that can’t be right. Remove the relation that’s wrong: the others follow. Whoto doesn’t let new ones like these in; these were set before, or follow from several together. ↶ Undo takes back a removal.":
    "不可能成立的家庭关系。移除错的那个关系，其余的会随之更新。Whoto 不会再让这类新关系加进来；这些是之前设置的，或由几个关系共同推出的。↶ 撤销可以收回移除。", "Saving a backup first …": "先保存一份备份 …", "Updating groups": "正在更新分组",
"Whoto is busy (scanning or updating groups). Try again when it's done.": "Whoto 正忙（扫描或更新分组）。完成后再试。",
"Choose a folder…": "选择文件夹…","Or type its path, for example D:\\Photos": "或输入路径，例如 D:\\Photos",
"Choosing a folder doesn't work here. Type the folder's path instead.": "这里无法选择文件夹。请改为输入文件夹的路径。",
"A folder window is already open. Look for it behind this window.": "选择文件夹的窗口已经打开了。请在这个窗口后面找找。",
"Welcome": "欢迎", "Welcome to Whoto": "欢迎使用 Whoto",
"Whoto finds the people in your photos and groups them by person, like the People album on a phone. It all happens on this computer: your photos and faces never leave it.":
    "Whoto 找出照片里的人，并按人分组，就像手机相册里的“人物”。一切都在这台电脑上完成：你的照片和人脸从不会离开它。",
"Choose your photo folder": "选择你的照片文件夹",
"For example your Pictures folder: the folders inside it are included too. Whoto only reads your photos. It never changes, moves or uploads them.":
    "例如你的“图片”文件夹：里面的文件夹也会包括在内。Whoto 只读取你的照片，从不修改、移动或上传它们。",
"Whoto finds the faces": "Whoto 找出人脸",
"The first time, it downloads its face models once (about {n} MB). A big library can take a few hours: you can keep using your computer, and stop and carry on later.":
    "第一次会下载一次人脸模型（约 {n} MB）。照片很多时可能需要几个小时：你可以继续使用电脑，也可以停下来，以后再继续。",
"Name the people": "给人物命名",
"Click a group of faces and give it a name: Whoto then finds that person in your other photos. The To do list walks you through the rest.":
    "点一组人脸并给它起名：Whoto 会在你的其他照片里找到这个人。“待办”会一步步带你完成其余的事。",
"You can add more folders later, in Settings → Folders.": "以后可以在 设置 → 文件夹 中添加更多文件夹。",
"No people found yet": "还没有找到人物",
"Whoto didn't find faces in your folders yet. Add the folder with your photos, or scan your folders again.":
    "Whoto 还没有在你的文件夹里找到人脸。添加放照片的文件夹，或再扫描一次你的文件夹。",
"Folders": "文件夹",
"Look for new, changed and deleted photos in this folder": "查找这个文件夹中新增、修改和删除的照片",
"Take out of Whoto…": "从 Whoto 中移除…", "Its photos and faces leave the library. The files on disk aren't touched. Asks first.": "它的照片和人脸会离开资料库。磁盘上的文件不会被改动。会先确认。",
"Take this folder out of Whoto?": "从 Whoto 中移除这个文件夹？", "{n} folders inside": "里面有 {n} 个文件夹", "{n} folder inside": "里面有 {n} 个文件夹",
"last scanned {n}-{n}-{n} {n}": "上次扫描 {n}-{n}-{n} {n}", "never scanned": "从未扫描",
"Face finder": "人脸检测器", "Standard": "标准", "Accurate": "精确",
"SCRFD-{n}G. The fastest.": "SCRFD-{n}G。最快。",
"SCRFD-{n}G: finds more faces in turned photos and small ones in the background. About half as fast. Downloads {n} MB once.": "SCRFD-{n}G：能在转过脸的照片里和背景中找到更多小人脸。速度约为一半。需下载一次 {n} MB。",
"Full rescan…": "全部重新扫描…", "Reads all {n} photos again with the face finder above (about {n} minutes). Names are kept. Asks first.": "用上面的人脸检测器重新读取全部 {n} 张照片（约 {n} 分钟）。名字会保留。会先确认。",
"Full rescan: read all {n} photos again?": "全部重新扫描：重新读取全部 {n} 张照片？", "Read all {n} photos again": "重新读取全部 {n} 张照片",
"A backup of the library is saved first (Folders, Backups). Undo can't undo a rescan.": "会先保存资料库的备份（文件夹、备份）。撤销无法撤销重新扫描。",
"Faces of people you named, and faces you confirmed, keep their names": "你已命名的人的人脸和你确认过的人脸会保留名字", ", also if the finder doesn't find them this time.": "，即使这次检测器没有找到它们。",
"Faces not found again that nobody named go; new faces are added and sorted into groups at the end.": "没有再次找到且没人命名的人脸会被删除；新人脸会被加入，并在最后分组。",
"Faces you deleted can come back.": "你删除的人脸可能会回来。",
"you can keep using Whoto, and Stop keeps what's done.": "你可以继续使用 Whoto，停止会保留已完成的部分。",
"Backups": "备份", "Back up now": "立即备份", "Show the backups": "显示备份", "Open the backups folder": "打开备份文件夹",
"{n} backups of your library": "资料库的 {n} 个备份", "{n} backup of your library": "资料库的 {n} 个备份",
"Whoto saves a copy of everything you sorted once a day and before big steps (taking a folder out, leaving out copies, deleting faces of groups, updating groups). The newest {n} are kept, plus the ones you make yourself. Your photos aren't in them, only the library.": "Whoto 每天一次、以及在大的操作之前（移除文件夹、排除副本、删除组的人脸、更新分组）保存你整理的一切。保留最新的 {n} 个，以及你自己做的备份。备份里没有你的照片，只有资料库。",
"To go back to a backup: stop Whoto, then run": "要恢复备份：停止 Whoto，然后运行", "(it saves the library as it is now first).": "（它会先保存当前的资料库）。",
"Saving… (a minute)": "正在保存…（约一分钟）", "Saving a backup first… (about a minute)": "正在先保存备份…（约一分钟）",
"Saved a backup ({n} MB)": "已保存备份（{n} MB）",
"Daily backup": "每日备份", "Before taking a folder out": "移除文件夹之前", "Before leaving out copies": "排除副本之前",
"Before deleting faces of groups": "删除组的人脸之前", "Before updating groups": "更新分组之前", "Made by hand": "手动备份",
"Before restoring a backup": "恢复备份之前", "Before starting over": "重新开始之前",
"Your files aren't touched.": "你的文件不会被改动。", "Your photos are not touched.": "你的照片不会被改动。", "The files on disk aren't touched.": "磁盘上的文件不会被改动。",
"This can't be undone with ↶ Undo.": "无法用 ↶ 撤销来恢复。", "↶ Undo can bring them back.": "↶ 撤销可以恢复它们。",
"Adding the folder again later scans it from the start.": "以后再次添加这个文件夹会从头扫描。",
"Open it in File Explorer.": "在文件资源管理器中打开。",
"A scan is already running.": "已经有扫描在进行。", "Wait for the scan to finish first.": "请先等扫描完成。", "Stopped. Open the page again to carry on.": "已停止。再次打开页面即可继续。",
"Done: {n} photos, {n} new or changed, {n} new faces": "完成：{n} 张照片，{n} 张新增或修改，{n} 张新人脸",
"Full rescan done: {n} photos read again, {n} new faces": "全部重新扫描完成：重新读取 {n} 张照片，{n} 张新人脸",
# ---- Export
"Export {x}": "导出{x}", "Export again": "再次导出", "Folder to put them in": "放到哪个文件夹",
"Copy the photos": "复制照片", "Link the photos (no extra space)": "链接照片（不占额外空间）", "Just a list": "只生成列表",
"A folder per person with copies of their photos. Takes as much space as the photos.": "每人一个文件夹，里面是他们照片的副本。占用和照片一样多的空间。",
"Looks the same as copies but takes no space. Only works on the same drive as your photos.": "看起来和副本一样，但不占空间。只能在照片所在的同一个磁盘上使用。",
"people.csv: every person and their photos, to open in Excel.": "people.csv：每个人和他们的照片，可以用 Excel 打开。",
"Your photos aren't moved or changed. Exporting again only adds what's new.": "你的照片不会被移动或修改。再次导出只会添加新的部分。",
"An export is already running.": "已经有导出在进行。",
# ---- server messages (toasts, Undo)
"Deleted {n} face": "已删除 {n} 张人脸", "Deleted {n} faces": "已删除 {n} 张人脸", "Deleted the face in this photo": "已删除这张照片中的人脸",
"Deleted all {n} faces in this photo": "已删除这张照片中的全部 {n} 张人脸", "Deleted all {n} faces of {x}": "已删除{x}的全部 {n} 张人脸",
"Deleted all {n} faces of an unnamed group": "已删除一个未命名组的全部 {n} 张人脸",
"Moved {n} face to {x}": "已把 {n} 张人脸移到{x}", "Moved {n} faces to {x}": "已把 {n} 张人脸移到{x}",
"Removed the name {x}": "已删除名字{x}", "Changed the picture of {x}": "已更换{x}的头像", "Added a face": "已添加人脸", "Added a face of {x}": "已添加{x}的人脸",
"Found {n} more face. Right-click one to name it.": "又找到 {n} 张人脸。右键点击可以命名。", "Found {n} more faces. Right-click one to name it.": "又找到 {n} 张人脸。右键点击可以命名。",
"Nothing to undo.": "没有可撤销的。", "Give this group a name first.": "请先给这个组命名。",
"The library changed since the page loaded. Reload the page.": "页面加载后资料库有变化。请刷新页面。",
"These groups changed since the page loaded. Reload the page.": "页面加载后这些组有变化。请刷新页面。",
"These faces changed since the page loaded. Reload the page and try again.": "页面加载后这些人脸有变化。请刷新页面后重试。",
"These faces are already gone. Reload the page.": "这些人脸已经不在了。请刷新页面。", "These groups are gone. Reload the page.": "这些组已经不在了。请刷新页面。",
"This person no longer exists. Reload the page.": "这个人已经不存在了。请刷新页面。",
"That face isn't in this group any more. Reload the page.": "那张人脸已经不在这个组里了。请刷新页面。",
"There are no other faces in this photo to delete.": "这张照片里没有其他可删除的人脸。",
"Whoto isn't running": "Whoto 没有在运行", "Opened ✓": "已打开 ✓",
"Up to {n} people at once": "一次最多 {n} 人",
"Fewer": "收起", "More photos": "更多照片", "Comparing faces …": "正在比较人脸 …", "Zoom in": "放大", "Zoom out": "缩小",
", or draw a box with": "，或者用", ". They still show on": "画一个框。它们仍然显示在", "and on the day pages.": "和每天的页面上。",
"{n} might not be them": "{n} 张可能不是他们", "{n} faces, clearest first.": "{n} 张人脸，最清晰的在前。",
"Select faces (shift-click selects a range) and assign them to someone, or delete the ones that don't matter.": "选择人脸（Shift 点击可选择一个范围）并分配给某人，或删除不重要的。",
"{n} photos, the most faces first.": "{n} 张照片，人脸最多的在前。", "Click a photo to open it.": "点击照片打开。",
"Sort all faces again using everyone you have confirmed, then show the new questions": "用你确认过的所有人重新整理所有人脸，然后显示新问题",
"Undo: {x}": "撤销：{x}", "{x}": "{x}",
"Settings": "设置", "Appearance": "外观", "Light": "浅色", "Dark": "深色", "Same as system": "跟随系统", "Language": "语言",
"The language of Whoto’s pages. Place names, file names and camera details stay as they are.": "Whoto 页面的语言。地名、文件名和相机信息保持原样。",
"Light or dark pages. Same as system follows your computer’s setting.": "浅色或深色页面。跟随系统会使用电脑的设置。",
"A copy of the library (names, confirmations, everything you sorted; not your photos). A backup is also saved before big steps: taking a folder out, leaving out copies, deleting faces of groups, updating groups.": "资料库的副本（名字、确认，你整理的一切；不包括照片）。在大的操作之前也会保存备份：移除文件夹、排除副本、删除组的人脸、更新分组。",
"Each one is about {n} GB.": "每个约 {n} GB。",
"A copy of the library (names, confirmations, everything you sorted; not your photos).": "资料库的副本（名字、确认，你整理的一切；不包括照片）。",
"A backup is also saved before big steps: taking a folder out, leaving out copies, deleting faces of groups, updating groups.": "在大的操作之前也会保存备份：移除文件夹、排除副本、删除组的人脸、更新分组。",
"Left out {n} copies, kept {n} photos": "已排除 {n} 个副本，保留 {n} 张照片", "Left out {n} copy, kept {n} photo": "已排除 {n} 个副本，保留 {n} 张照片", "How often": "多久一次", "Keep": "保留", "Newest {n}": "最新 {n} 个",
"Every day": "每天", "Every week": "每周", "Only before big steps": "只在大的操作之前", "Weekly backup": "每周备份", "Saved": "已保存",
"Backups you make with Back up now are always kept. Keeping fewer removes the older ones at the next backup.": "用“立即备份”做的备份会一直保留。保留得更少时，较早的备份会在下次备份时删除。",
"See the backups": "查看备份",
"People map": "人物关系图", "Father": "父亲", "Mother": "母亲", "Son": "儿子", "Daughter": "女儿", "Husband": "丈夫", "Wife": "妻子", "Brother": "兄弟", "Sister": "姐妹", "Grandfather": "祖父", "Grandmother": "祖母", "Grandson": "孙子", "Granddaughter": "孙女", "Uncle": "叔叔", "Aunt": "阿姨", "Nephew": "侄子", "Niece": "侄女", "Cousin": "堂表亲", "Friend": "朋友", "Classmate": "同学", "Colleague": "同事", "Relative": "亲戚", "Parent": "父母", "Child": "孩子", "Spouse": "配偶", "Sibling": "兄弟姐妹", "Grandparent": "祖父母", "Grandchild": "孙辈", "Aunt or uncle": "长辈", "Nephew or niece": "侄辈", 
"Father?": "父亲？", "{x} is {x}’s father": "{x}是{x}的父亲", "Mother?": "母亲？", "{x} is {x}’s mother": "{x}是{x}的母亲", "Son?": "儿子？", "{x} is {x}’s son": "{x}是{x}的儿子", "Daughter?": "女儿？", "{x} is {x}’s daughter": "{x}是{x}的女儿", "Husband?": "丈夫？", "{x} is {x}’s husband": "{x}是{x}的丈夫", "Wife?": "妻子？", "{x} is {x}’s wife": "{x}是{x}的妻子", "Brother?": "兄弟？", "{x} is {x}’s brother": "{x}是{x}的兄弟", "Sister?": "姐妹？", "{x} is {x}’s sister": "{x}是{x}的姐妹", "Grandfather?": "祖父？", "{x} is {x}’s grandfather": "{x}是{x}的祖父", "Grandmother?": "祖母？", "{x} is {x}’s grandmother": "{x}是{x}的祖母", "Grandson?": "孙子？", "{x} is {x}’s grandson": "{x}是{x}的孙子", "Granddaughter?": "孙女？", "{x} is {x}’s granddaughter": "{x}是{x}的孙女", "Uncle?": "叔叔？", "{x} is {x}’s uncle": "{x}是{x}的叔叔", "Aunt?": "阿姨？", "{x} is {x}’s aunt": "{x}是{x}的阿姨", "Nephew?": "侄子？", "{x} is {x}’s nephew": "{x}是{x}的侄子", "Niece?": "侄女？", "{x} is {x}’s niece": "{x}是{x}的侄女", "Cousin?": "堂表亲？", "{x} is {x}’s cousin": "{x}是{x}的堂表亲", "Friend?": "朋友？", "{x} is {x}’s friend": "{x}是{x}的朋友", "Classmate?": "同学？", "{x} is {x}’s classmate": "{x}是{x}的同学", "Colleague?": "同事？", "{x} is {x}’s colleague": "{x}是{x}的同事", "Relative?": "亲戚？", "{x} is {x}’s relative": "{x}是{x}的亲戚", "Parent?": "父母？", "{x} is {x}’s parent": "{x}是{x}的父母", "Child?": "孩子？", "{x} is {x}’s child": "{x}是{x}的孩子", "Spouse?": "配偶？", "{x} is {x}’s spouse": "{x}是{x}的配偶", "Sibling?": "兄弟姐妹？", "{x} is {x}’s sibling": "{x}是{x}的兄弟姐妹", "Grandparent?": "祖父母？", "{x} is {x}’s grandparent": "{x}是{x}的祖父母", "Grandchild?": "孙辈？", "{x} is {x}’s grandchild": "{x}是{x}的孙辈", "Aunt or uncle?": "长辈？", "{x} is {x}’s aunt or uncle": "{x}是{x}的长辈", "Nephew or niece?": "侄辈？", "{x} is {x}’s nephew or niece": "{x}是{x}的侄辈", 
"To confirm": "待确认", "Relations to confirm": "待确认的关系", "Father, sister, friend …": "父亲、姐妹、朋友……", "Yes": "是", "No": "否", "Not asked again": "不再询问",
"These follow from the relations you set: say Yes to add one, No and it isn’t asked again.": "这些是根据你设置的关系推断出来的：点“是”添加，点“否”就不再询问。",
"None yet: say who is their father, sister, friend …": "还没有：说明谁是他们的父亲、姐妹、朋友……", "Pick a relation, then type who it is.": "选择一种关系，然后输入是谁。",
"See the family tree": "查看家谱", "That changed since the page loaded. Reload the page.": "页面加载后有变化。请刷新页面。",
"Parent": "父母", "Child": "孩子", "Sibling": "兄弟姐妹", "Half-sibling": "同父异母/同母异父", "Step-sibling": "继兄弟姐妹",
"Spouse": "配偶", "Ex-spouse": "前配偶", "exes": "前配偶", "Grandparent": "祖父母", "Grandchild": "孙辈", "Aunt or uncle": "叔伯姑舅姨", "Niece or nephew": "侄甥", "Cousin": "堂表亲",
"Relative": "亲戚", "Parent-in-law": "配偶的父母", "Child-in-law": "子女的配偶", "Sibling-in-law": "姻亲兄弟姐妹",
"In-laws": "姻亲", "in-laws": "姻亲", "Doesn’t add up:": "对不上：", "Remove the wrong one.": "请移除错误的那个。",
"{x} is set as both parent and child.": "{x}同时被设为父母和孩子。", "{x} is set as both parent and sibling.": "{x}同时被设为父母和兄弟姐妹。", "{x} is set as both parent and spouse.": "{x}同时被设为父母和配偶。", "{x} is set as both parent and cousin.": "{x}同时被设为父母和堂表亲。", "{x} is set as both parent and half-sibling.": "{x}同时被设为父母和同父异母/同母异父的兄弟姐妹。", "{x} is set as both parent and grandparent.": "{x}同时被设为父母和祖父母。", "{x} is set as both parent and aunt or uncle.": "{x}同时被设为父母和叔伯姑舅姨。", "{x} is set as both child and parent.": "{x}同时被设为孩子和父母。", "{x} is set as both child and sibling.": "{x}同时被设为孩子和兄弟姐妹。", "{x} is set as both child and spouse.": "{x}同时被设为孩子和配偶。", "{x} is set as both child and cousin.": "{x}同时被设为孩子和堂表亲。", "{x} is set as both child and half-sibling.": "{x}同时被设为孩子和同父异母/同母异父的兄弟姐妹。", "{x} is set as both child and grandparent.": "{x}同时被设为孩子和祖父母。", "{x} is set as both child and aunt or uncle.": "{x}同时被设为孩子和叔伯姑舅姨。", "{x} is set as both sibling and parent.": "{x}同时被设为兄弟姐妹和父母。", "{x} is set as both sibling and child.": "{x}同时被设为兄弟姐妹和孩子。", "{x} is set as both sibling and spouse.": "{x}同时被设为兄弟姐妹和配偶。", "{x} is set as both sibling and cousin.": "{x}同时被设为兄弟姐妹和堂表亲。", "{x} is set as both sibling and half-sibling.": "{x}同时被设为兄弟姐妹和同父异母/同母异父的兄弟姐妹。", "{x} is set as both sibling and grandparent.": "{x}同时被设为兄弟姐妹和祖父母。", "{x} is set as both sibling and aunt or uncle.": "{x}同时被设为兄弟姐妹和叔伯姑舅姨。", "{x} is set as both spouse and parent.": "{x}同时被设为配偶和父母。", "{x} is set as both spouse and child.": "{x}同时被设为配偶和孩子。", "{x} is set as both spouse and sibling.": "{x}同时被设为配偶和兄弟姐妹。", "{x} is set as both spouse and cousin.": "{x}同时被设为配偶和堂表亲。", "{x} is set as both spouse and half-sibling.": "{x}同时被设为配偶和同父异母/同母异父的兄弟姐妹。", "{x} is set as both spouse and grandparent.": "{x}同时被设为配偶和祖父母。", "{x} is set as both spouse and aunt or uncle.": "{x}同时被设为配偶和叔伯姑舅姨。", "{x} is {x}’s parent-in-law": "{x}是{x}的配偶的父母", "Set {x} as {x}’s parent-in-law": "设为：{x}是{x}的配偶的父母", "Removed {x} as {x}’s parent-in-law": "已移除：{x}是{x}的配偶的父母", "{x} is {x}’s child-in-law": "{x}是{x}的子女的配偶", "Set {x} as {x}’s child-in-law": "设为：{x}是{x}的子女的配偶", "Removed {x} as {x}’s child-in-law": "已移除：{x}是{x}的子女的配偶", "{x} is {x}’s sibling-in-law": "{x}是{x}的姻亲兄弟姐妹", "Set {x} as {x}’s sibling-in-law": "设为：{x}是{x}的姻亲兄弟姐妹", "Removed {x} as {x}’s sibling-in-law": "已移除：{x}是{x}的姻亲兄弟姐妹", "Friend": "朋友", "Classmate": "同学", "Colleague": "同事",
"{x} is {x}’s parent": "{x}是{x}的父母", "{x} is {x}’s child": "{x}是{x}的孩子", "{x} is {x}’s sibling": "{x}是{x}的兄弟姐妹", "{x} is {x}’s half-sibling": "{x}是{x}的同父异母/同母异父的兄弟姐妹", "{x} is {x}’s step-sibling": "{x}是{x}的继兄弟姐妹", "{x} is {x}’s spouse": "{x}是{x}的配偶", "{x} is {x}’s grandparent": "{x}是{x}的祖父母", "{x} is {x}’s grandchild": "{x}是{x}的孙辈", "{x} is {x}’s aunt or uncle": "{x}是{x}的叔伯姑舅姨", "{x} is {x}’s niece or nephew": "{x}是{x}的侄甥", "{x} is {x}’s cousin": "{x}是{x}的堂表亲", "{x} is {x}’s relative": "{x}是{x}的亲戚", "{x} is {x}’s friend": "{x}是{x}的朋友", "{x} is {x}’s classmate": "{x}是{x}的同学", "{x} is {x}’s colleague": "{x}是{x}的同事", 
"Set {x} as {x}’s parent": "设为：{x}是{x}的父母", "{x} is {x}’s ex-spouse": "{x}是{x}的前配偶",
"Set {x} as {x}’s ex-spouse": "设为：{x}是{x}的前配偶", "Removed {x} as {x}’s ex-spouse": "已移除：{x}是{x}的前配偶", "Removed {x} as {x}’s parent": "已移除：{x}是{x}的父母", "Set {x} as {x}’s child": "设为：{x}是{x}的孩子", "Removed {x} as {x}’s child": "已移除：{x}是{x}的孩子", "Set {x} as {x}’s sibling": "设为：{x}是{x}的兄弟姐妹", "Removed {x} as {x}’s sibling": "已移除：{x}是{x}的兄弟姐妹", "Set {x} as {x}’s half-sibling": "设为：{x}是{x}的同父异母/同母异父的兄弟姐妹", "Removed {x} as {x}’s half-sibling": "已移除：{x}是{x}的同父异母/同母异父的兄弟姐妹", "Set {x} as {x}’s step-sibling": "设为：{x}是{x}的继兄弟姐妹", "Removed {x} as {x}’s step-sibling": "已移除：{x}是{x}的继兄弟姐妹", "Set {x} as {x}’s spouse": "设为：{x}是{x}的配偶", "Removed {x} as {x}’s spouse": "已移除：{x}是{x}的配偶", "Set {x} as {x}’s grandparent": "设为：{x}是{x}的祖父母", "Removed {x} as {x}’s grandparent": "已移除：{x}是{x}的祖父母", "Set {x} as {x}’s grandchild": "设为：{x}是{x}的孙辈", "Removed {x} as {x}’s grandchild": "已移除：{x}是{x}的孙辈", "Set {x} as {x}’s aunt or uncle": "设为：{x}是{x}的叔伯姑舅姨", "Removed {x} as {x}’s aunt or uncle": "已移除：{x}是{x}的叔伯姑舅姨", "Set {x} as {x}’s niece or nephew": "设为：{x}是{x}的侄甥", "Removed {x} as {x}’s niece or nephew": "已移除：{x}是{x}的侄甥", "Set {x} as {x}’s cousin": "设为：{x}是{x}的堂表亲", "Removed {x} as {x}’s cousin": "已移除：{x}是{x}的堂表亲", "Set {x} as {x}’s relative": "设为：{x}是{x}的亲戚", "Removed {x} as {x}’s relative": "已移除：{x}是{x}的亲戚", "Set {x} as {x}’s friend": "设为：{x}是{x}的朋友", "Removed {x} as {x}’s friend": "已移除：{x}是{x}的朋友", "Set {x} as {x}’s classmate": "设为：{x}是{x}的同学", "Removed {x} as {x}’s classmate": "已移除：{x}是{x}的同学", "Set {x} as {x}’s colleague": "设为：{x}是{x}的同事", "Removed {x} as {x}’s colleague": "已移除：{x}是{x}的同事", 
"worked out": "自动推断", "Remove: it won’t be worked out again": "移除：不会再自动推断", "spouses": "配偶", "grandparent · grandchild": "祖父母 · 孙辈", "aunt or uncle · niece or nephew": "叔伯姑舅姨 · 侄甥", "cousins": "堂表亲", "half- · step-siblings": "同父异母/同母异父 · 继兄弟姐妹", "relatives": "亲戚", "siblings": "兄弟姐妹",
"Parents, siblings, friends …": "父母、兄弟姐妹、朋友……", "None yet: say who are their parents, siblings, friends …": "还没有：说明谁是他们的父母、兄弟姐妹、朋友……",
"Set a few relations and Whoto works out the rest: children of one person are siblings, a child’s sibling is a child too, a parent’s parent a grandparent, a parent’s sibling an aunt or uncle … Worked-out ones are marked; × on one and it isn’t worked out again.": "设置几个关系，Whoto 会推断出其余的：同一个人的孩子是兄弟姐妹，孩子的兄弟姐妹也是孩子，父母的父母是祖父母，父母的兄弟姐妹是叔伯姑舅姨…… 自动推断的会有标记；点 × 后就不会再推断。",
"Parents": "父母", "Spouse": "配偶", "Siblings": "兄弟姐妹", "Children": "孩子", "Grandparents": "祖父母", "Grandchildren": "孙辈",
"Aunts & uncles": "叔伯姑舅姨", "Nieces & nephews": "侄甥", "Cousins": "堂表亲", "Other relatives": "其他亲戚",
"Add": "添加", "{n} people": "{n} 人", "+ Grandparents": "+ 祖父母", "+ Aunts, uncles & cousins": "+ 叔伯姑舅姨和堂表亲", "+ In-laws": "+ 姻亲",
"Show less": "少显示一些", "Show more": "多显示一些", "Show less: back to {x}": "少显示一些：回到{x}",
"This is the smallest": "已经是最小范围", "This is the biggest": "已经是最大范围",
"Show more: add grandparents and grandchildren ({n} people)": "多显示一些：加上祖父母和孙辈（{n} 人）",
"Show more: add aunts, uncles, cousins, nieces and nephews ({n} people)": "多显示一些：加上叔伯姑舅姨、堂表亲和侄甥（{n} 人）",
"Show more: add in-laws and great-grandparents ({n} people)": "多显示一些：加上姻亲和曾祖父母（{n} 人）",
"Show less: back to Close family": "少显示一些：回到直系家人", "Show less: back to + Grandparents": "少显示一些：回到 + 祖父母",
"Show less: back to + Aunts, uncles & cousins": "少显示一些：回到 + 叔伯姑舅姨和堂表亲", "All {n} photos in your library, newest first, duplicates included.": "资料库中的全部 {n} 张照片，最新的在前，包括重复的。",
"All {n} photos in your library, oldest first, duplicates included.": "资料库中的全部 {n} 张照片，最早的在前，包括重复的。",
"All {n} photos in your library, newest first, duplicates included ({n} without a date are at the end).": "资料库中的全部 {n} 张照片，最新的在前，包括重复的（{n} 张没有日期的在最后）。",
"All {n} photos in your library, oldest first, duplicates included ({n} without a date are at the end).": "资料库中的全部 {n} 张照片，最早的在前，包括重复的（{n} 张没有日期的在最后）。",
"No photos yet: add a folder on": "还没有照片：在以下页面添加文件夹", "No photos yet": "还没有照片", "Add your photo folder": "添加你的照片文件夹",
"Tell Whoto where your photos are: it finds the faces in them and groups them by person. Your photos are only read, never changed or moved.": "告诉 Whoto 你的照片在哪里：它会找出照片中的人脸并按人分组。你的照片只会被读取，不会被修改或移动。",
"{n} files that can’t be opened (damaged, or not really photos) aren’t shown.": "{n} 个无法打开的文件（损坏或不是照片）未显示。", "Whose family?": "谁的家人？", "Or pick one of the people with the most family set:": "或者从设置了最多家人的人中选一个：", "Great-grandparents’ generation": "曾祖辈", "Grandparents’ generation": "祖辈", "Parents’ generation": "父母辈",
"Their generation": "同辈", "Children’s generation": "子女辈", "Grandchildren’s generation": "孙辈", "Great-grandchildren’s generation": "曾孙辈", "Parents, children, siblings …": "父母、孩子、兄弟姐妹……", "Whose family": "谁的家人", "Type another name…": "输入另一个名字…", "How far": "范围", "Close family": "直系家人",
"2 steps": "两层", "3 steps": "三层", "Parents, children, siblings, spouse": "父母、孩子、兄弟姐妹、配偶",
"Also grandparents, grandchildren, aunts and uncles, nieces and nephews, in-laws": "还有祖父母、孙辈、叔伯姑舅姨、侄甥、姻亲",
"Also cousins, great-grandparents …": "还有堂表亲、曾祖父母……", "Every family you set": "你设置的所有家庭", "Show {x}’s family": "显示{x}的家人",
"Their family in generations: parents above their children, couples side by side. Click someone to see all their relations, or to show their family instead. Drag to move, scroll to zoom.": "按辈分显示他的家人：父母在孩子上方，夫妻并排。点击一个人查看他的所有关系，或改为显示他的家人。拖动来移动，滚动来缩放。",
"Every family in generations: parents above their children, couples side by side. Click someone to see all their relations, or to show their family instead. Drag to move, scroll to zoom.": "按辈分显示所有家庭：父母在孩子上方，夫妻并排。点击一个人查看他的所有关系，或改为显示他的家人。拖动来移动，滚动来缩放。",
"No family set for {x} yet.": "还没有为{x}设置家人。", "Add some on their page": "在他的页面上添加", "See in the family tree": "在家谱中查看", "Family tree": "家谱", "couples": "夫妻", "parents and their children": "父母和孩子",
"siblings (parents not known)": "兄弟姐妹（父母未知）", "Generations in rows: parents above their children": "按辈分分行：父母在孩子上方",
"Family as a web: drag people around": "家人关系网：可以拖动", "None yet: pick a relation and type a name, for example their parents.": "还没有：选择一种关系并输入名字，比如他们的父母。",
"Each family in generations: parents above their children, couples side by side. Click someone for all their relations. Drag to move, scroll to zoom.": "每个家庭按辈分排列：父母在孩子上方，夫妻并排。点击一个人查看他的所有关系。拖动来移动，滚动来缩放。",
"Family as you set it on each person’s page, and what follows from it: parents above their children, spouses and siblings side by side. Click someone to see their relations. Drag to move, scroll to zoom.": "你在每个人页面上设置的家人，以及由此推断出的关系：父母在孩子上方，配偶和兄弟姐妹并排。点击一个人查看他的关系。拖动来移动，滚动来缩放。",
"No family yet. Open a person, then the": "还没有家人。打开一个人，然后在", "tab: say who are their parents, children, siblings …": "标签页中说明谁是他们的父母、孩子、兄弟姐妹……",
"Set a few relations and Whoto works out the rest: children of one person are siblings, a child’s sibling is a child too, a parent’s parent a grandparent, a parent’s sibling an aunt or uncle … Worked-out ones are marked (hover for why); × on one and it isn’t worked out again. ↶ Undo takes back a change.": "设置几个关系，Whoto 会推断出其余的：同一个人的孩子是兄弟姐妹，孩子的兄弟姐妹也是孩子，父母的父母是祖父母，父母的兄弟姐妹是叔伯姑舅姨…… 自动推断的会有标记（悬停查看原因）；点 × 后就不会再推断。↶ 撤销可以收回改动。",
"Family": "家人", "Others": "其他", "Family & friends": "家人和朋友", "+ Add": "+ 添加", "Remove": "移除", "Relations": "关系",
"In photos together": "一起出现在照片里", "Pick a relation.": "请选择一种关系。", "Pick someone else you named.": "请选择另一个已命名的人。",
"Say who is their father, sister, friend …": "说明谁是他们的父亲、姐妹、朋友……", "Father, sister, friend …: set on each person’s page": "父亲、姐妹、朋友……：在每个人的页面上设置",
"No relations yet. Open a person, then": "还没有关系。打开一个人，然后点击", "under Family & friends: say who is their father, sister, friend …": "（在家人和朋友下）：说明谁是他们的父亲、姐妹、朋友……",
"Family and friends as you set them on each person’s page: parents above their children, partners and brothers and sisters side by side. Click someone to see their relations. Drag to move, scroll to zoom.": "你在每个人页面上设置的家人和朋友：父母在孩子上方，夫妻和兄弟姐妹并排。点击一个人查看他的关系。拖动来移动，滚动来缩放。",
"parent · child": "父母 · 孩子", "husband · wife": "丈夫 · 妻子", "brother · sister": "兄弟 · 姐妹", "other family": "其他亲属", "friend · classmate · colleague": "朋友 · 同学 · 同事", "Who is in photos with whom": "谁和谁一起出现在照片里",
"Top {n}": "前 {n} 名", "Most often with": "最常一起的", "{x} & {x}: {n} photos together": "{x}和{x}：{n} 张合影",
"Name a few people first: the map shows who is in photos with whom.": "先给几个人命名：关系图会显示谁和谁一起出现在照片里。",
"The people you named, in the most photos first: the bigger, the more photos. A line joins two people often in photos together (the thicker, the more often); colours are circles of people who are mostly together, like a family or friends. Click someone to see who they’re with most, a line to see their photos together. Drag to move, scroll to zoom.": "你命名的人，照片多的在前：圆越大，照片越多。经常一起出现在照片里的两个人之间有一条线（越粗越常在一起）；颜色是常在一起的一圈人，比如一家人或朋友。点击一个人看他最常和谁在一起，点击一条线看两人的合影。拖动来移动，滚动来缩放。", "Next (→)": "下一张（→）",
"and": "和",
"Full rescan": "全部重新扫描", "Map": "地图", "Online (OpenStreetMap)": "在线（OpenStreetMap）", "Offline only": "仅离线", "Online": "在线",
"Reads all {n} photos again with the face finder": "用人脸检测器重新读取全部 {n} 张照片：", "Standard": "标准", "Accurate": "精确",
"(": "（", "; about {n} minutes). Names are kept. Asks first.": "；约 {n} 分钟）。名字会保留。会先确认。",
"Finds the faces in your photos (who they are is worked out the same way with either). New photos are scanned with it; a Full rescan on Folders reads the photos you have again.": "在照片中找出人脸（无论用哪个，认出是谁的方法都一样）。新照片会用它扫描；在文件夹页面全部重新扫描会重新读取已有的照片。",
"The map on Places and on each photo’s page.": "地点页面和每张照片页面上的地图。",
"Detailed map pictures from OpenStreetMap over the internet. Your photos and their locations stay on this computer, but the map server sees which part of the map you look at.": "通过互联网从 OpenStreetMap 获取详细地图。你的照片和它们的位置留在这台电脑上，但地图服务器能看到你在看地图的哪一部分。",
"A plainer map (countries, regions, towns) drawn on this computer. Nothing goes over the internet.": "在这台电脑上绘制的简单地图（国家、地区、城镇）。不会通过互联网发送任何内容。",
"The map is drawn on this computer (offline map:": "地图在这台电脑上绘制（离线地图：", "). Place names: GeoNames; country outlines: Natural Earth.": "）。地名：GeoNames；国界：Natural Earth。",
"Whoto saves a copy of everything you sorted once a day and before big steps (taking a folder out, leaving out copies, deleting faces of groups, updating groups). The newest {n} are kept (": "Whoto 每天一次、以及在大的操作之前（移除文件夹、排除副本、删除组的人脸、更新分组）保存你整理的一切。保留最新的 {n} 个（",
"), plus the ones you make yourself. Your photos aren't in them, only the library.": "），以及你自己做的备份。备份里没有你的照片，只有资料库。",
}

I18N_JS = r'''(function(){
const D=I18N_D,MON=['January','February','March','April','May','June','July','August','September','October','November','December'],
 MS=['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'],WD=['Monday','Tuesday','Wednesday','Thursday','Friday','Saturday','Sunday'];
const RE=new RegExp('([　-鿿＀-￯]+)|\\b('+MON.join('|')+'|Sept|'+MS.join('|')+')\\b|\\b('+WD.join('|')+')\\b|(\\d+(?:[,.:]\\d+)*)','g');
const MISS=new Set();
function key(s){s=s.replace(/([㐀-鿿])(, | and )(?=[㐀-鿿])/g,(m,a,b)=>a+(b===', '?'、':'和'));const A=[];
 const k=s.replace(RE,(m,c,mo,wd)=>{if(c){A.push(['x',m]);return'{x}'}
  if(mo){let i=MON.indexOf(mo);if(i<0)i=mo==='Sept'?8:MS.indexOf(mo);A.push(['m',(i+1)+'月']);return'{m}'}
  if(wd){A.push(['w','星期'+'一二三四五六日'[WD.indexOf(wd)]]);return'{w}'}
  A.push(['n',m]);return'{n}'});return[k,A]}
function fill(v,A){if(/\{\d\}/.test(v))return v.replace(/\{(\d)\}/g,(m,i)=>A[i-1]?A[i-1][1]:'');
 const q={};return v.replace(/\{([nxmw])\}/g,(m,t)=>{const l=A.filter(a=>a[0]===t),i=q[t]=(q[t]||0)+1;return l[i-1]?l[i-1][1]:''})}
function one(t){const[k,A]=key(t);const v=D[k];return v==null?null:fill(v,A)}
function parts(t,sep,join){const p=t.split(sep);if(p.length<2)return null;const q=p.map(one);
 return q.some(x=>x!=null)?p.map((x,i)=>q[i]!=null?q[i]:(tr(x)||x)).join(join):null}
function tr(s){if(!s||!/[A-Za-z]{2}/.test(s))return null;const lead=s.match(/^\s*/)[0],trail=s.match(/\s*$/)[0];
 let t=s.replace(/\s+/g,' ').trim(),suf='';if(t.endsWith(' · Whoto')){t=t.slice(0,-8);suf=' · Whoto'}
 let r=one(t);
 if(r==null&&t.includes(' · '))r=parts(t,' · ',' · ');
 if(r==null)r=wrap(t);
 if(r==null)r=parts(t,/(?<=[.?!])\s+(?=[A-Z0-9✓↶(])/,'');
 if(r==null){MISS.add(key(t)[0]);return null}return lead+r+suf+trail}
// a message around another one (the Undo button, toasts), or arrows and dots around a text: translate the inside
const WR=[[/^Undo: (.+) \(Ctrl\+Z\)$/,'撤销：$1（Ctrl+Z）'],[/^Undo: (.+)$/,'撤销：$1'],
 [/^(.+): it’s under Hidden now\. Ctrl\+Z undoes it\.$/,'$1：现在在已隐藏中。Ctrl+Z 可以撤销。'],
 [/^(.+): it’s in People again\. Ctrl\+Z undoes it\.$/,'$1：已重新回到人物中。Ctrl+Z 可以撤销。'],
 [/^(.+)\. Ctrl\+Z undoes it\.$/,'$1。Ctrl+Z 可以撤销。'],
 [/^([‹›←→↑↓·★✓↶+≤]+ )(.+)$/,'$1$2'],[/^(.+?)( [‹›←→·]+)$/,'$1$2']];
function wrap(t){for(const[re,tp]of WR){const m=t.match(re);if(!m)continue;
 const ins=m.slice(1).map(x=>/[A-Za-z]{2}/.test(x)?(one(x)!=null?one(x):tr(x)):x);
 if(ins.every((x,i)=>x==null||x===m[i+1]))continue;return tp.replace(/\$(\d)/g,(z,i)=>ins[i-1]!=null?ins[i-1]:m[i])}return null}
function dlg(s){s=String(s);const r=one(s);if(r!=null)return r;return s.split('\n').map(l=>tr(l)||l).join('\n')}
const SKIP={SCRIPT:1,STYLE:1,TEXTAREA:1,CODE:1,NOSCRIPT:1},ATTR=['title','placeholder','aria-label','alt'],DONE=new WeakMap(),ADONE=new WeakMap();
function text(n){const p=n.parentNode;if(!p||SKIP[p.nodeName]||(p.closest&&p.closest('.path,.notr,[contenteditable]')))return;
 const v=n.nodeValue;if(DONE.get(n)===v)return;const r=tr(v);if(r!=null&&r!==v){DONE.set(n,r);n.nodeValue=r}else DONE.set(n,v)}
function attrs(e){if(!e.getAttribute)return;let o=ADONE.get(e);for(const a of ATTR){const v=e.getAttribute(a);if(!v||(o&&o[a]===v))continue;
 const r=tr(v);if(!o)ADONE.set(e,o={});o[a]=r!=null?r:v;if(r!=null&&r!==v)e.setAttribute(a,r)}}
function walk(n){if(n.nodeType===3)return text(n);if(n.nodeType!==1||SKIP[n.nodeName])return;attrs(n);
 const w=document.createTreeWalker(n,5);let c;while((c=w.nextNode())){if(c.nodeType===3)text(c);else if(SKIP[c.nodeName])continue;else attrs(c)}}
new MutationObserver(ms=>{for(const m of ms){if(m.type==='childList')m.addedNodes.forEach(walk);
 else if(m.type==='characterData')text(m.target);else attrs(m.target)}})
 .observe(document.documentElement,{childList:true,subtree:true,characterData:true,attributes:true,attributeFilter:ATTR});
const c0=window.confirm,a0=window.alert,p0=window.prompt;
window.confirm=m=>c0.call(window,dlg(m));window.alert=m=>a0.call(window,dlg(m));window.prompt=(m,d)=>p0.call(window,dlg(m),d);
window.I18N={tr,miss:MISS,lang:'zh'};document.documentElement.lang='zh-CN'})();'''

CSS = """
.newnote{display:flex;align-items:center;gap:12px;flex-wrap:wrap;background:var(--card);border:1px solid var(--line);border-left:4px solid var(--acc);
 border-radius:12px;padding:10px 14px;margin:4px 0 14px}.newnote>span{flex:1;min-width:200px}.newnote .x{background:none;border:0;font-size:20px;color:var(--mute);cursor:pointer}
.bkpeople{margin:4px 0 14px}.bkpeople .chip.on{outline:2px solid var(--acc)}
.bkgrid{display:grid;grid-template-columns:repeat(auto-fill,minmax(96px,1fr));gap:8px;margin:14px 0 4px}
.bkf{position:relative;cursor:pointer;border-radius:10px;overflow:hidden;border:3px solid #3ddc84;aspect-ratio:1}
.bkf img{width:100%;height:100%;object-fit:cover;display:block}
.bkf a{position:absolute;right:3px;top:3px;background:#000a;color:#fff;border-radius:6px;padding:0 5px;font-size:12px;opacity:0;transition:opacity .15s}
.bkf:hover a{opacity:1}.bkf b{display:none}
.bkf.wrong{border-color:#e05555}.bkf.wrong img{opacity:.45;filter:grayscale(.6)}
.bkf.wrong b{display:grid;place-items:center;position:absolute;inset:0;color:#ff6b6b;font-size:38px;text-shadow:0 1px 4px #000}
.bkrefs{margin-top:0}
.ckcard{max-width:760px;background:var(--card);border:1px solid var(--line);border-radius:16px;padding:20px 22px;box-shadow:var(--shadow)}
.ckq{font-size:21px;font-weight:600;margin:0 0 14px}
.ckrow{display:flex;gap:16px;align-items:flex-start;flex-wrap:wrap}
.ckface img{width:190px;height:190px;border-radius:14px;object-fit:cover;display:block;border:3px solid #ffbf3c}
.ckph{position:relative;display:inline-block;line-height:0}.ckph img{max-width:400px;max-height:260px;border-radius:10px;display:block}
.ckph i{position:absolute;border:2px solid #ffbf3c;border-radius:4px;box-shadow:0 0 0 1px #000a}
.ckrefs{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin:16px 0 0}.ckrefs img{width:62px;height:62px;border-radius:10px;object-fit:cover;border:2px solid #3ddc84}
.ckbtns{display:flex;gap:8px;flex-wrap:wrap;margin:18px 0 6px}.ckbtns button{display:inline-flex;align-items:center;gap:7px}
kbd.kb{font:600 10.5px/1 ui-monospace,monospace;padding:2px 4px;margin-left:6px;border-radius:4px;border:1px solid var(--line);color:var(--mute);background:var(--card2);vertical-align:1px}
button.pri kbd.kb,.btn.pri kbd.kb{background:#0003;color:#fff;border-color:#fff4}button:disabled kbd.kb{opacity:.5}
.gcard{position:relative}.gcard kbd.gnum{position:absolute;top:6px;left:6px;margin:0;z-index:1}.kbhint{margin-left:auto;font-size:12.5px}
.qlist .qcard:first-child{outline:2px solid var(--acc);outline-offset:2px}
.ckbtns kbd,.ckkeys kbd{font:600 11px/1 ui-monospace,monospace;padding:3px 5px;border-radius:5px;background:var(--card2);border:1px solid var(--line);color:var(--mute)}
.ckyes{background:#1b7f4c!important;color:#fff!important;border-color:#1b7f4c!important}.ckno{background:#a33b3b!important;color:#fff!important;border-color:#a33b3b!important}
.ckyes kbd,.ckno kbd{background:#0003;color:#fff;border-color:#fff4}.cknum{font-size:13px}.ckkeys{font-size:13px;margin-top:12px}
@media (max-width:600px){.ckface img{width:130px;height:130px}.ckph img{max-width:100%}}
.box.named{border-color:#3ddc84}.box.named span{background:#1b7f4c}
.box.guess{border-color:#ffbf3c}.box.guess span{background:#9a6a07}
.box.none{border-style:dashed;border-color:#ffffffcc}
.boxkey{display:flex;flex-wrap:wrap;gap:4px 14px;font-size:12.5px;color:var(--mute);margin:8px 0 0}
.boxkey i{display:inline-block;width:14px;height:10px;border:2px solid;border-radius:3px;margin-right:5px;vertical-align:-1px}
.boxkey .k-named{border-color:#3ddc84}.boxkey .k-guess{border-color:#ffbf3c}.boxkey .k-unnamed{border-color:#bbb}.boxkey .k-none{border-color:#bbb;border-style:dashed}
.face.gone,[data-view].gone{opacity:0;transform:scale(.92);transition:opacity .18s,transform .18s}
[data-view].vback{outline:3px solid var(--acc);outline-offset:2px;transition:outline-color 1.4s}
.ftlvl{display:inline-flex;align-items:center;gap:8px;margin-left:auto;padding:4px;border:1px solid var(--line);border-radius:12px;background:var(--card)}
.ftlvl>a{display:grid;place-items:center;width:34px;height:34px;border-radius:9px;color:var(--ink);transition:background .15s}
.ftlvl>a:hover{background:color-mix(in srgb,var(--acc) 15%,var(--card))}.ftlvl>a.off{opacity:.25;pointer-events:none}
.ftlvl svg{width:20px;height:20px;fill:none;stroke:currentColor;stroke-width:2.4;stroke-linecap:round;stroke-linejoin:round}
.ftmid{display:flex;flex-direction:column;align-items:center;gap:3px;min-width:13em;text-align:center}
.ftname{font-weight:600;font-size:14px}.ftpips{display:flex;gap:4px}
.ftpip{width:18px;height:4px;border-radius:2px;background:var(--line)}.ftpip.on{background:var(--acc)}
.ftlvl .ftn{font-size:12px;color:var(--mute)}.ftlvl .ftn:empty{display:none}
.ftask{max-width:720px;padding:18px 20px;border-radius:16px;background:var(--card);box-shadow:var(--shadow)}.ftask .fh2{margin-top:0}
.ftask .ftwho{height:40px;width:min(360px,100%);padding:0 12px;font-size:15px}.ftpicks{margin-top:4px}.ftpicks .chip{text-decoration:none;color:var(--ink)}
.ftcard{fill:var(--card);stroke:var(--line);stroke-width:1.5;filter:drop-shadow(0 2px 4px #0000002e);transition:stroke .15s}
.ftn{cursor:pointer}.ftn:hover .ftcard,.ftn.on .ftcard{stroke:var(--acc)}.ftn.me .ftcard{stroke:var(--acc);stroke-width:3}
.ftph{fill:var(--card2)}.ftname{font-size:13.5px;font-weight:650;fill:var(--ink)}.ftrole{font-size:11.5px;fill:var(--mute)}
.ftn.me .ftname{fill:var(--acc)}.ftl{fill:none;stroke:var(--mute);stroke-width:2;opacity:.7;stroke-linejoin:round;stroke-linecap:round}
.ftl.half{stroke-dasharray:6 5}.ftsp.ftex{stroke-dasharray:3 3;opacity:.6}.ftsp.ftexm{stroke-width:2.2;opacity:1}.ftsp{fill:none;stroke:#e05fa8;stroke-width:2.5;opacity:.9}.ftknot{fill:#e05fa8}
.ftgen{font-size:12px;font-weight:650;fill:var(--mute);letter-spacing:.3px}
.relkey .k-line{border-color:var(--mute)}.relkey .k-half2{border-color:var(--mute);border-top-style:dashed}
.ftbar{display:flex;flex-wrap:wrap;align-items:center;gap:8px;margin:0 0 10px}.ftbar .chip{text-decoration:none;color:var(--ink);font-weight:600}
.ftbar .ftwho{height:34px;width:190px;padding:0 10px}.ftbar .ftsteps{margin:0 0 0 auto}
.ftn.me .pmt{font-weight:700}
.ftl{fill:none;stroke-width:2.5;stroke-linejoin:round}
.ftree{cursor:grab}
.radd{display:flex;flex-wrap:wrap;align-items:center;gap:8px;padding:10px 12px;border-radius:14px;background:var(--card);box-shadow:var(--shadow);margin:0 0 18px}
.pbad{display:inline-block;min-width:18px;padding:0 5px;border-radius:99px;background:var(--warn);color:#fff;font-size:11.5px;font-weight:700;text-align:center;margin-left:4px}
.rprob{border-left:4px solid var(--warn)}.rptext{color:var(--mute);line-height:1.6}
.rbad .notr{font-weight:400;color:var(--mute)}
.rprob .rn,.rbad .notr .rn,.rprels .rn{color:var(--ink);font-weight:700}.rprob .rk,.rbad .notr .rk,.rprels .rk{color:var(--acc);font-weight:600}.rprob .chips{margin:8px 0 4px}.rprels{margin-top:8px}.rprels .frow{align-items:center}
.radd .btn{margin-left:auto}.rbad{margin:0 0 14px}.rbad span{margin-right:6px}.rsecs{display:grid;grid-template-columns:repeat(auto-fill,minmax(300px,1fr));gap:14px 22px}
.rsec h3{margin:0 0 8px;font-size:14px}.rcards{display:flex;flex-wrap:wrap;gap:10px}
.rcard{position:relative;width:104px;text-align:center;padding:10px 6px 8px;border-radius:14px;background:var(--card);box-shadow:var(--shadow)}
.rcard .rcimg img,.rcard .rnoimg{width:64px;height:64px;border-radius:50%;object-fit:cover;display:block;margin:0 auto 6px;background:var(--card2)}
.rcard .rname{display:block;font-weight:600;font-size:13.5px;color:var(--ink);text-decoration:none;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.rtags{display:flex;flex-wrap:wrap;justify-content:center;gap:3px;margin-top:4px;min-height:4px}.rtag,.rcard .rauto{font-size:10.5px;padding:0 6px;border-radius:6px;background:var(--card2);color:var(--mute);margin:0}
.rcard .rauto{cursor:help}.rcard.rgot{background:color-mix(in srgb,var(--card) 65%,transparent);box-shadow:none;border:1px dashed var(--line)}
.rcard .rx{position:absolute;top:4px;right:4px;width:22px;height:22px;padding:0;border:0;box-shadow:none;background:transparent;opacity:0;justify-content:center}
.rcard:hover .rx{opacity:.8}.rnote{font-size:12.5px;margin-top:18px}
.pml.rel-halfsibling,.pml.rel-stepsibling{stroke:#27ae60;opacity:.8;stroke-dasharray:7 4}.pml.auto{opacity:.5}
.rauto{display:inline-block;font-size:11px;padding:0 6px;border-radius:6px;background:var(--card2);color:var(--mute);margin-right:6px}
.rgot{background:color-mix(in srgb,var(--card) 70%,transparent)}
.relpage{max-width:760px}
.rnoimg{width:40px;height:40px;border-radius:50%;object-fit:cover;flex:none;background:var(--card2)}.rname{font-weight:600;color:var(--ink);text-decoration:none}

.relpage p>a{display:inline-flex;align-items:center;gap:6px}.relpage .reladd{display:flex;flex-wrap:wrap;align-items:center;gap:8px;margin:4px 0 10px}
.rels{display:flex;flex-wrap:wrap;align-items:center;gap:6px;margin:4px 0 2px}.rels .tlbl{margin-right:2px}
.reladd{display:inline-flex;align-items:center;gap:6px}
.reladd select,.reladd input{height:32px}.reladd input{width:170px;padding:0 10px}.reladd select{border-radius:8px;padding:0 6px}
.pml.rel-parent{stroke:#5b8dff;opacity:.85}.pml.rel-grandparent{stroke:#9b51e0;opacity:.85}.pml.rel-auntuncle{stroke:#f2994a;opacity:.85}
.pml.rel-spouse{stroke:#e05fa8;opacity:.9}.pml.rel-exspouse{stroke:#e05fa8;opacity:.55;stroke-dasharray:6 5}
.relkey .k-ex{border-color:#e05fa8;border-top-style:dashed;opacity:.7}.pml.rel-sibling{stroke:#27ae60;opacity:.85}
.pml.rel-parentinlaw,.pml.rel-siblinginlaw{stroke:#9097a3;opacity:.7;stroke-dasharray:2 5}.relkey .k-inlaw{border-color:#9097a3;border-top-style:dotted}
.pml.rel-cousin{stroke:#e2b93b;opacity:.85;stroke-dasharray:7 4}.pml.rel-relative{stroke:#9097a3;opacity:.8;stroke-dasharray:7 4}
.pml[class*=rel-].dim{opacity:.08}.pml[class*=rel-]{cursor:default}
.relkey{display:flex;flex-wrap:wrap;gap:14px;margin-top:10px;font-size:13px;color:var(--mute)}.relkey span{display:inline-flex;align-items:center;gap:6px}
.relkey i{display:inline-block;width:22px;height:0;border-top:3px solid}.relkey .k-parent{border-color:#5b8dff}.relkey .k-spouse{border-color:#e05fa8}
.relkey .k-sibling{border-color:#27ae60}.relkey .k-half{border-color:#27ae60;border-top-style:dashed}.relkey .k-grand{border-color:#9b51e0}
.relkey .k-aunt{border-color:#f2994a}.relkey .k-cousin{border-color:#e2b93b;border-top-style:dashed}.relkey .k-rel{border-color:#9097a3;border-top-style:dashed}
.pmapw{position:relative}.pmap{width:100%;height:calc(100vh - 250px);min-height:460px;background:var(--card);border-radius:16px;box-shadow:var(--shadow);touch-action:none;cursor:grab;display:block}
.pml{stroke:var(--mute);opacity:.28;cursor:pointer;transition:opacity .2s}.pml:not([class*=rel-]):hover,.pml.hl:not([class*=rel-]){opacity:.75;stroke:var(--acc)}.pml[class*=rel-].hl{opacity:1;stroke-width:4.5}.pml[class*=rel-].auto.hl{opacity:.85}.pml.dim{opacity:.05}
.pmn{cursor:pointer;transition:opacity .2s}.pmn.dim{opacity:.18}.pmt{font-size:12px;fill:var(--ink);paint-order:stroke;stroke:var(--card);stroke-width:3px;pointer-events:none}
.pmside[hidden]{display:none}.pmside>*{flex:none}.pmside .btn{justify-content:center}.pmside{position:absolute;top:12px;right:12px;width:240px;max-height:calc(100% - 24px);overflow:auto;background:var(--bg);border-radius:14px;box-shadow:var(--shadow2);padding:12px;display:flex;flex-direction:column;gap:8px}
.pmh{display:flex;gap:10px;align-items:center}.pmh img{width:48px;height:48px;border-radius:50%;object-fit:cover}.pmw{margin-top:4px}
.pmr{display:flex;align-items:center;gap:8px;padding:4px 6px;border-radius:8px;color:var(--ink);text-decoration:none}.pmr:hover{background:var(--card)}
.pmr img{width:28px;height:28px;border-radius:50%;object-fit:cover}.pmr span:nth-child(2){flex:1}
@media (max-width:700px){.pmside{position:static;width:auto;margin-top:10px}}
.setopts{display:grid;gap:4px;font-size:13px;max-width:760px}
.seg{display:inline-flex;flex-wrap:wrap;gap:2px;background:var(--card2);border-radius:10px;padding:3px}
.seg button{height:30px;border:0;box-shadow:none;background:transparent;color:var(--mute);border-radius:8px;padding:0 12px}
.seg button.on{background:var(--card);color:var(--ink);box-shadow:var(--shadow)}.seg button:not(.on):hover{color:var(--ink)}
.setrow{padding:0 16px 16px 70px;display:flex;flex-direction:column;align-items:flex-start;gap:10px}.setl{display:flex;align-items:center;gap:10px;flex-wrap:wrap}
.setl .tlbl{min-width:80px}.setnote{margin:0;font-size:13px}.fcard+.fcard{margin-top:14px}
@media (max-width:700px){.setrow{padding-left:16px}}
.whochips{margin:2px 0 12px}.chip .wx{border:0;background:transparent;box-shadow:none;cursor:pointer}
.bar [data-needsel]:disabled,.bar [data-needg]:disabled,.selc:empty{display:none}.bar.hassel .selhint{display:none}
.selhint{font-size:13px;padding:0 4px;white-space:nowrap}
.pnm{min-width:0;flex:1}.nmrow{display:flex;align-items:center;gap:4px}.nmrow .title-input{flex:0 1 auto;width:auto;field-sizing:content;min-width:6ch;max-width:calc(100% - 44px)}
.fstar{width:36px;height:36px;padding:0;border-radius:50%;font-size:20px;line-height:1;flex:none;box-shadow:none;border-color:transparent;background:transparent;color:var(--mute)}
.fstar:hover{color:#e8a600;background:var(--card)}.fstar.on{color:#e8a600}
.btngroup{display:inline-flex;flex-wrap:wrap;gap:8px}.btngroup>*{margin:0}
.wmax{font-size:12.5px;align-self:center}
.pager.infon>.btn,.pager.infon>.pgn,.pager.infon .persel{display:none}.pager.infon.inffail>.btn,.pager.infon.inffail>.pgn{display:inline-flex}
.infmsg{font-size:13px;padding:10px}.infup{display:block;margin:4px auto 10px}
.pcw .cb{position:absolute;width:30px;height:30px;padding:0;border-radius:50%;font-size:15px;line-height:1;opacity:0;transition:opacity .15s;
 box-shadow:0 1px 4px #0004;display:flex;align-items:center;justify-content:center;color:var(--mute)}
.pcw .cb:hover{color:var(--acc)}.pcw .fav{top:0;right:calc(50% + 30px)}.pcw .shuf{top:0;left:calc(50% + 30px)}
.pcw .ren{top:92px;left:calc(50% + 30px)}.pcw .hid{top:92px;right:calc(50% + 30px)}
.pcw:hover .cb,.pcw .cb:focus,.pcw.editing .cb{opacity:1}.pcw .fav.on{opacity:1;color:#e8a600}@media (hover:none){.pcw .cb{opacity:.85}}
.pcw .cb[hidden]{display:none}
.pcw.flash .pcard{background:color-mix(in srgb,var(--acc) 18%,transparent)}.pcw{transition:opacity .25s,transform .25s}.pcw.gone{opacity:0;transform:scale(.9)}
.pcw input.rn{width:100%;font:inherit;font-weight:600;text-align:center;padding:2px 4px;border:1px solid var(--acc);border-radius:6px;background:var(--card);color:var(--ink)}
.favb.on{color:#e8a600}.sortsw .gsub{margin-left:14px;font-size:12.5px}

.aci.ext .acx{width:34px;height:34px;flex:none;display:flex;align-items:center;justify-content:center;border-radius:50%;background:var(--line);color:var(--mute)}
.cyears{display:grid;grid-template-columns:repeat(auto-fill,minmax(210px,1fr));gap:16px}
.cyc{display:block;background:var(--card);border:1px solid var(--line);border-radius:12px;overflow:hidden}.cyc:hover{outline:2px solid var(--acc)}
.cyc img{width:100%;aspect-ratio:16/10;object-fit:cover;display:block;background:var(--line)}
.cyb{padding:10px 12px 12px}.cyy{font-size:20px;font-weight:700;line-height:1.2}.cyn{font-size:13px;color:var(--mute)}
.cbars{display:flex;align-items:flex-end;gap:2px;height:30px;margin-top:8px}.cbars i{flex:1;background:var(--acc);border-radius:2px 2px 0 0;opacity:.8}.cbars i.z{background:var(--line);opacity:1}
.calh2{font-size:17px;margin:20px 0 10px}
.cotd{display:flex;gap:12px;overflow-x:auto;padding-bottom:6px;margin-bottom:6px}.cotd a{flex:none;width:160px}
.cotd img{width:160px;height:115px;object-fit:cover;border-radius:10px;display:block;background:var(--line)}.cotd a:hover img{outline:2px solid var(--acc)}
.cotd b{display:block;margin-top:5px}.cotd span{font-size:12.5px;color:var(--mute)}
.cd.today{box-shadow:inset 0 0 0 2px var(--ink)}.cday.today{box-shadow:0 0 0 2px var(--ink)}
.calhint{font-size:12px;color:var(--mute);margin-left:6px}
.cppl{display:flex;flex-wrap:wrap;gap:6px;align-items:center;margin:0 0 10px}
.cpp{display:inline-flex;align-items:center;gap:6px;padding:3px 10px 3px 3px;border:1px solid var(--line);border-radius:99px;font-size:13px;background:var(--card)}
.cpp.all{padding:3px 10px}.cpp img{width:24px;height:24px;border-radius:50%;object-fit:cover}.cpp:hover{border-color:var(--acc)}
.cpp.on{background:var(--acc);border-color:var(--acc);color:#fff}.cpp.on .muted{color:#fffc}
.cppl .xtra{display:none}.cppl.open .xtra{display:inline-flex}.cppl.open .cmore{display:none}.cmore{cursor:pointer;color:var(--acc);font:inherit;font-size:13px}
.cstrip .tlbl,.cppl .tlbl{font-size:13px;color:var(--mute);margin-right:4px}.cstrip{align-items:center}
@media (max-width:600px){.cyears{grid-template-columns:repeat(2,1fr);gap:10px}.cotd a{width:130px}.cotd img{width:130px;height:95px}.calhint{display:none}}
.calcrumb{font-size:13px;color:var(--mute);margin-bottom:2px}.calcrumb a:hover{color:var(--acc)}.calcrumb b{color:var(--ink);font-weight:500}
.cstrip{display:flex;flex-wrap:wrap;gap:4px;margin:0 0 12px}.cstrip .cd{width:30px;height:30px;aspect-ratio:auto;background:color-mix(in srgb,var(--acc) 18%,transparent);color:var(--ink)}
.cstrip .cd.on{background:var(--acc);color:#fff;font-weight:600}
.calnav{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin:0 0 12px}.calnav select{font-size:14px;padding:5px 8px}
.calyear{display:grid;grid-template-columns:repeat(auto-fill,minmax(210px,1fr));gap:20px 24px;margin-top:8px}
.cmon .cmt{display:block;font-weight:600;margin-bottom:6px}.cmon .cmt span{font-weight:400;font-size:13px}a.cmt:hover{color:var(--acc)}
.cgrid{display:grid;grid-template-columns:repeat(7,1fr);gap:3px}.cgrid .cw{font-size:11px;color:var(--mute);text-align:center}
.cd{aspect-ratio:1;display:flex;align-items:center;justify-content:center;font-size:11.5px;border-radius:5px;color:var(--mute)}
a.cd{color:var(--ink)}a.cd:hover{outline:2px solid var(--acc)}
.cd.l1{background:color-mix(in srgb,var(--acc) 22%,transparent)}.cd.l2{background:color-mix(in srgb,var(--acc) 38%,transparent)}
.cd.l3{background:color-mix(in srgb,var(--acc) 50%,transparent)}.cd.l4{background:color-mix(in srgb,var(--acc) 72%,transparent);color:#fff}
.cd.l5{background:var(--acc);color:#fff}
.calleg{display:flex;gap:4px;align-items:center;font-size:12px;color:var(--mute);margin:6px 0}.calleg .cd{width:14px;height:14px}
.cmonth{display:grid;grid-template-columns:repeat(7,1fr);gap:6px;max-width:1100px}.cmonth .cw{font-size:13px;color:var(--mute);padding:0 4px}
.cday{position:relative;aspect-ratio:1;border-radius:8px;background:var(--card);border:1px solid var(--line);overflow:hidden;display:block}
.cday img{width:100%;height:100%;object-fit:cover;display:block}a.cday:hover{outline:2px solid var(--acc)}
.cday .dn{position:absolute;top:3px;left:7px;font-size:13px;font-weight:600;color:#fff;text-shadow:0 0 3px #000,0 0 6px #000}
.cday .dc{position:absolute;bottom:4px;right:5px;font-size:12px;background:#000a;color:#fff;padding:0 6px;border-radius:99px}
.cday.empty{background:transparent;border-style:dashed;opacity:.6}.cday.empty .dn{color:var(--mute);text-shadow:none;font-weight:400}
@media (max-width:600px){.cmonth{gap:3px}.cday{border-radius:5px}.cday .dn{font-size:11px;left:4px}.cday .dc{font-size:10px;padding:0 4px}}
:root{--bg:#f6f5f2;--card:#fff;--ink:#1d1d1f;--mute:#6e6e73;--line:#e4e2dd;--acc:#2f6fed;--sel:#2f6fed33}
@media (prefers-color-scheme:dark){:root{--bg:#141416;--card:#1e1e21;--ink:#f2f2f4;--mute:#9a9aa1;--line:#2d2d31;--acc:#5b8dff;--sel:#5b8dff44}}
*{box-sizing:border-box}body{margin:0;font:15px/1.45 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;background:var(--bg);color:var(--ink)}
a{color:inherit;text-decoration:none}header{position:sticky;top:0;z-index:5;display:flex;gap:18px;align-items:center;padding:12px 24px;background:var(--bg);border-bottom:1px solid var(--line)}
header .logo{font-weight:700;font-size:18px}header nav a{color:var(--mute);margin-right:14px}header nav a.on{color:var(--ink);font-weight:600}
header .sp{flex:1}main{padding:20px 24px 80px;max-width:1500px;margin:0 auto}h1{font-size:26px;margin:4px 0 14px}
.muted{color:var(--mute)}.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(132px,1fr));gap:18px}
.pcard{text-align:center}.pcard img{width:112px;height:112px;border-radius:50%;object-fit:cover;display:block;margin:0 auto 8px;background:var(--line);transition:transform .15s}
.pcard:hover img{transform:scale(1.05)}.pcard .n{font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}.pcard .c{font-size:13px;color:var(--mute)}
.pcard.unnamed .n{color:var(--mute);font-weight:500}
.cbox{width:min(640px,94vw)}.cpick{display:grid;grid-template-columns:repeat(auto-fill,minmax(84px,1fr));gap:8px;max-height:60vh;overflow:hidden auto;min-height:90px;padding:5px}
.cpick img{width:100%;aspect-ratio:1;object-fit:cover;border-radius:50%;cursor:pointer;background:var(--line);outline:3px solid transparent;outline-offset:-3px;transition:transform .1s}
.cpick img:hover{transform:scale(1.06);outline-color:var(--acc)}.cpick img.cur{outline-color:#3fb950}
.persel{font-size:13px;margin-left:auto;white-space:nowrap}.persel select{font-size:13px;padding:2px 4px}.pager .persel{margin-left:16px}
.pcw{position:relative}.pcw .shuf{position:absolute;top:0;left:calc(50% + 30px);width:30px;height:30px;padding:0;border-radius:50%;font-size:16px;line-height:1;opacity:0;transition:opacity .15s;box-shadow:0 1px 4px #0004}
.pcw:hover .shuf,.pcw .shuf:focus{opacity:1}@media (hover:none){.pcw .shuf{opacity:.85}}
.phead{display:flex;gap:16px;align-items:center}.phead .pcw img{width:72px;height:72px;border-radius:50%;object-fit:cover;display:block;background:var(--line)}.phead .pcw .shuf{left:auto;right:-10px;top:-6px;width:26px;height:26px;font-size:14px}.phead>div{flex:1;min-width:0}.phead>.pcw{flex:none}
.photos{display:grid;grid-template-columns:repeat(auto-fill,minmax(200px,1fr));gap:6px}.photos img{width:100%;aspect-ratio:1;object-fit:cover;display:block;border-radius:6px;background:var(--line)}
.faces{display:grid;grid-template-columns:repeat(auto-fill,minmax(96px,1fr));gap:8px}.face{position:relative;cursor:pointer;border-radius:10px;overflow:hidden;outline:3px solid transparent}
.face img{width:100%;display:block;aspect-ratio:1}.face.sel{outline-color:var(--acc)}.face.sel::after{content:"✓";position:absolute;top:4px;right:6px;background:var(--acc);color:#fff;border-radius:50%;width:22px;height:22px;text-align:center;font-size:14px;line-height:22px}
.face a{position:absolute;bottom:3px;left:5px;font-size:11px;color:#fff;text-shadow:0 1px 2px #000;opacity:.85}
.bar{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin:8px 0 18px}button,.btn{font:inherit;padding:7px 14px;border-radius:8px;border:1px solid var(--line);background:var(--card);color:var(--ink);cursor:pointer}
button.pri{background:var(--acc);color:#fff;border-color:var(--acc)}button:disabled{opacity:.45;cursor:default}input[type=text]{font:inherit;padding:7px 10px;border-radius:8px;border:1px solid var(--line);background:var(--card);color:var(--ink);min-width:220px}
.title-input{font-size:24px;font-weight:700;border:1px solid transparent;background:transparent;padding:4px 8px;margin-left:-9px;min-width:320px}.title-input:hover,.title-input:focus{border-color:var(--line);background:var(--card)}
.tabs a{display:inline-block;padding:6px 2px;margin-right:18px;color:var(--mute);border-bottom:2px solid transparent}.tabs a.on{color:var(--ink);border-color:var(--ink)}
.pager{margin-top:22px;display:flex;gap:8px;align-items:center}.stage{position:relative;display:inline-block;max-width:100%}.stage img{max-width:100%;max-height:80vh;display:block;border-radius:8px}
.box{position:absolute;border:2px solid #fff;border-radius:6px;box-shadow:0 0 0 1px #0006}.box span{position:absolute;top:100%;left:-2px;margin-top:3px;background:#000b;color:#fff;font-size:12px;padding:1px 6px;border-radius:4px;white-space:nowrap}
.toast{position:fixed;bottom:20px;left:50%;transform:translateX(-50%);background:#000d;color:#fff;padding:10px 18px;border-radius:10px;display:none;z-index:90}
#find{min-width:0;width:230px;padding:6px 10px}
.ac{position:fixed;z-index:95;display:none;max-height:min(420px,60vh);overflow:auto;background:var(--card);border:1px solid var(--line);border-radius:10px;box-shadow:0 8px 28px #0004;padding:4px}
.aci{display:flex;align-items:center;gap:10px;padding:5px 8px;border-radius:7px;cursor:pointer}.aci.on,.aci:hover{background:var(--sel)}
.aci img{width:34px;height:34px;border-radius:50%;object-fit:cover;flex:none;background:var(--line)}.acn{flex:1;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.acn b{color:var(--acc)}.acc{font-size:12px;color:var(--mute);white-space:nowrap}.aci.new{padding:10px 8px;color:var(--acc);font-weight:600}.acnone{padding:10px;color:var(--mute)}
.pmodal{position:fixed;inset:0;z-index:80;background:#0007;display:flex;align-items:flex-start;justify-content:center;padding-top:18vh}
.pbox{background:var(--card);color:var(--ink);border-radius:14px;padding:16px;width:min(440px,92vw);box-shadow:0 12px 40px #0006}
.ptitle{font-weight:600;font-size:17px;margin-bottom:10px}.pbox input{width:100%;min-width:0;font-size:16px}.phint{font-size:12px;margin-top:8px}
.fmenu{position:fixed;z-index:85;background:var(--card);color:var(--ink);border:1px solid var(--line);border-radius:10px;box-shadow:0 8px 28px #0006;padding:4px;min-width:230px;max-width:320px;font-size:14px}
.box.picked{border-color:#4da3ff;background:#4da3ff33;box-shadow:0 0 0 2px #4da3ff99}.box.picked span{background:#1f6fd1}
[data-zoom] .box{cursor:pointer}#viewer .vtop button,#viewer .vtop .btn,#vselbar span{white-space:nowrap}#viewer .vtop{flex-wrap:wrap}.fselbar{display:inline-flex;gap:8px;align-items:center;flex-wrap:wrap}.fselbar:empty{display:none}
.fmi{padding:7px 10px;border-radius:7px;cursor:pointer}.fmi:hover{background:var(--sel)}.fmi.danger{color:#d9443a}
.fmhint{font-size:11px;color:var(--mute);padding:6px 10px 4px;border-top:1px solid var(--line);margin-top:4px}
header nav a,header button{white-space:nowrap}
@media (max-width:1100px){header{gap:12px}}
@media (max-width:760px){#find{width:140px}}
.path{font-family:ui-monospace,Consolas,monospace;font-size:12px;color:var(--mute);word-break:break-all}
.qlist{display:grid;gap:18px;max-width:860px}.qcard{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:16px 18px 4px}
.qhead{display:flex;gap:12px;align-items:baseline;margin-bottom:12px;font-size:17px}.qhead .muted{font-size:13px}
.qpair{display:grid;grid-template-columns:1fr 1fr;gap:18px}.qside{display:block;padding:8px;border-radius:10px}.qside:hover{background:var(--bg)}
.qfaces{display:grid;grid-template-columns:repeat(3,1fr);gap:4px}.qfaces img{width:100%;aspect-ratio:1;object-fit:cover;border-radius:8px;display:block;background:var(--line)}
.qside .n{font-weight:600;margin-top:8px}.qside .c{font-size:13px;color:var(--mute)}
@media (max-width:560px){.qpair{grid-template-columns:1fr}}
.gtarget{display:flex;gap:18px;align-items:center;margin:6px 0 10px}.gtarget h2{margin:0 0 4px;font-size:21px}
.gtarget .qside{width:300px;flex:none;padding:0}.qfaces.wide{grid-template-columns:repeat(4,1fr)}
.ggrid{display:grid;grid-template-columns:repeat(auto-fill,minmax(190px,1fr));gap:14px}
.gcard{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:8px;cursor:pointer;position:relative;outline:3px solid transparent}
.gcard.sel{outline-color:var(--acc)}.gcard.sel::after{content:"✓";position:absolute;top:2px;right:2px;background:var(--acc);color:#fff;border-radius:50%;width:24px;height:24px;text-align:center;line-height:24px}
.gcard .c{display:flex;justify-content:space-between;align-items:center;gap:6px;font-size:12px;color:var(--mute);margin-top:6px;white-space:nowrap}
.gcard .c>span{display:inline-flex;align-items:center;gap:5px;min-width:0;overflow:hidden}.gcard .c a{flex:none}.gcard .c .tag{flex:none;font-size:10.5px;padding:0 5px;line-height:16px}.gcard .c a{text-decoration:underline}
.gbar{position:sticky;bottom:0;background:var(--bg);padding:10px 0;margin-bottom:0;border-top:1px solid var(--line)}
@media (max-width:560px){.gtarget{flex-direction:column;align-items:flex-start}.gtarget .qside{width:100%}}
.tag{font-size:11px;padding:1px 6px;border-radius:6px;background:var(--acc);color:#fff;font-weight:600}
.face .tag{position:absolute;top:4px;left:4px}.tag.ok{background:#2e9d5b}.tag.unsure{background:#d08a10}.tag.low{background:#d08a10}
.note{background:var(--line);border-radius:8px;padding:8px 12px;margin:0 0 12px}
#viewer{position:fixed;inset:0;z-index:50;background:#000;display:none;color:#fff}#viewer.on{display:block}
#viewer .vtop{position:absolute;top:0;left:0;right:0;z-index:2;display:flex;gap:14px;align-items:center;padding:10px 16px;background:linear-gradient(#000c,#0000);font-size:14px}
#viewer .vtop .sp{flex:1}#viewer .vfile{color:#bbb;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;max-width:40vw}
#viewer .vtop button,#viewer .vtop .btn{background:#ffffff1a;border-color:#ffffff33;color:#fff}#viewer .vtop button.pri{background:var(--acc);border-color:var(--acc)}
#viewer .vwrap{position:absolute;inset:0;display:flex;align-items:center;justify-content:center;padding:52px 64px 16px}
#viewer .vstage{position:relative;display:inline-block;line-height:0;min-width:120px;min-height:120px;transform-origin:0 0}#viewer .vstage.loading::after{content:'Loading…';position:absolute;inset:0;display:flex;align-items:center;justify-content:center;color:#ccc;line-height:1.2}#viewer .vstage.failed::after{content:'Can’t open this photo';position:absolute;inset:0;display:flex;align-items:center;justify-content:center;color:#f99;line-height:1.2}#viewer .vstage.loading #vboxes,#viewer .vstage.failed #vboxes{display:none}#viewer img{max-width:calc(100vw - 128px);max-height:calc(100vh - 68px);display:block}
#viewer .varrow{position:absolute;top:50%;transform:translateY(-50%);z-index:2;font-size:40px;line-height:1;width:52px;height:80px;padding:0;
 background:#ffffff14;border:0;color:#fff;border-radius:10px}#viewer .varrow:hover{background:#ffffff33}#viewer .varrow.l{left:6px}#viewer .varrow.r{right:6px}
#viewer .box span{line-height:1.4}#viewer{overflow:hidden}#viewer .vtop button.danger:hover{background:#c8453c;border-color:#c8453c}
#vzoom{color:#ccc;font-size:13px;white-space:nowrap}
.photos .month{grid-column:1/-1;font-weight:600;font-size:17px;margin:16px 0 2px}.photos .month:first-child{margin-top:0}.photos .month .muted{font-weight:400;font-size:13px}
.sortsw{display:flex;align-items:center;flex-wrap:wrap;margin-bottom:12px}.jump{font:inherit;padding:5px 8px;border-radius:8px;border:1px solid var(--line);background:var(--card);color:var(--ink)}
.chips{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin:4px 0 14px;padding:6px;border:1px solid var(--line);border-radius:12px;background:var(--card);max-width:900px}
.chip{display:inline-flex;align-items:center;gap:6px;background:var(--sel);border-radius:999px;padding:3px 6px 3px 3px;font-weight:600}
.chip img{width:28px;height:28px;border-radius:50%;object-fit:cover}.chip .x{color:var(--mute);font-size:18px;line-height:1;padding:0 4px;font-weight:400}.chip .x:hover{color:#d9443a}
.chips input[type=text]{border:0;flex:1;min-width:180px;background:transparent;padding:6px}.chips input:focus{outline:none}
.zwrap{display:inline-block;max-width:100%;overflow:hidden;border-radius:8px;vertical-align:top}.zwrap .stage img{border-radius:0}
[data-zoom]{transform-origin:0 0;user-select:none;-webkit-user-select:none}[data-zoom].zoomed{cursor:grab}[data-zoom].zoomed.drag{cursor:grabbing}
[data-zoom] .box{border-width:calc(2px / var(--vz,1))}[data-zoom] .box span{transform:scale(calc(1 / var(--vz,1)));transform-origin:0 0}@media (max-width:640px){#viewer .vwrap{padding:52px 0 0}#viewer img{max-width:100vw}#viewer .varrow{display:none}#viewer .vfile{display:none}}
/* ---- look and feel */
:root{--card2:#f0eee9;--ok:#2e9d5b;--warn:#d08a10;--bad:#c8453c;--r:10px;--shadow:0 1px 2px #0000000d,0 2px 8px #0000000a}
@media (prefers-color-scheme:dark){:root{--card2:#26262a;--shadow:0 1px 2px #0006}}
body{-webkit-font-smoothing:antialiased}
header{background:color-mix(in srgb,var(--bg) 85%,transparent);backdrop-filter:saturate(1.4) blur(10px);-webkit-backdrop-filter:saturate(1.4) blur(10px);padding:10px 24px}
header .logo{display:inline-flex;align-items:center;gap:8px;letter-spacing:-.2px}
header .lg{width:22px;height:22px;border-radius:50%;background:conic-gradient(from 210deg,#ff8a5b,#f5c34b,#4fc58a,#4da3ff,#a57bff,#ff8a5b);box-shadow:inset 0 0 0 4px var(--bg)}
header nav{display:flex;gap:2px}header nav a{margin:0;padding:6px 11px;border-radius:999px;font-size:14px;transition:background .15s,color .15s}
header nav a:hover{background:var(--card2);color:var(--ink)}header nav a.on{background:var(--card);color:var(--ink);box-shadow:var(--shadow);font-weight:600}
#find{font:inherit;font-size:14px;color:var(--ink);border:1px solid var(--line);outline:none;border-radius:999px;padding:6px 12px 6px 32px;background:var(--card) url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='16' height='16' fill='none' stroke='%23888' stroke-width='2'%3E%3Ccircle cx='7' cy='7' r='5'/%3E%3Cpath d='m11 11 4 4'/%3E%3C/svg%3E") no-repeat 11px 50%}
button,.btn{transition:background .15s,border-color .15s,box-shadow .15s,transform .05s;box-shadow:var(--shadow)}
button:not(:disabled):hover,.btn:hover{border-color:var(--mute)}button:not(:disabled):active{transform:translateY(1px)}
button.pri:not(:disabled):hover{filter:brightness(1.08);border-color:var(--acc)}
button.danger:not(:disabled):hover{color:#fff;background:var(--bad);border-color:var(--bad)}
button:focus-visible,.btn:focus-visible,a:focus-visible,select:focus-visible,input:focus-visible{outline:2px solid var(--acc);outline-offset:2px}
button:disabled{box-shadow:none}
select{font:inherit;border-radius:8px;border:1px solid var(--line);background:var(--card);color:var(--ink)}
h1{letter-spacing:-.4px}
/* sticky action bar: the buttons stay at hand while you scroll a long page of faces */
.bar.sticky{position:sticky;top:var(--hh,53px);z-index:4;background:color-mix(in srgb,var(--bg) 90%,transparent);backdrop-filter:blur(8px);-webkit-backdrop-filter:blur(8px);margin:0 -8px 14px;padding:8px;border-radius:12px}
.dbox{width:min(480px,94vw);border-top:4px solid var(--bad)}.dbox p{margin:0 0 10px;font-size:14px}.dbox label{display:block;font-size:14px}
.dbox input{display:block;width:100%;margin-top:6px}.dbox .dyes{background:var(--bad);border-color:var(--bad);color:#fff}.dbox .dyes:disabled{opacity:.4}
.sgrid{grid-template-columns:repeat(auto-fill,minmax(150px,1fr))}.scard .qfaces{grid-template-columns:repeat(2,1fr)}
.tag.opt{background:var(--card2);color:var(--mute);font-weight:500;vertical-align:2px;margin-left:4px}
.crumb{display:inline-block;font-size:13px;color:var(--mute);margin-bottom:4px}.crumb:hover{color:var(--ink)}
.tasks{display:grid;gap:12px;max-width:900px}.task{display:flex;gap:18px;align-items:center;background:var(--card);border:1px solid var(--line);border-radius:14px;padding:16px 18px;box-shadow:var(--shadow)}
.tnum{font-size:28px;font-weight:700;min-width:84px;text-align:right;font-variant-numeric:tabular-nums;color:var(--acc)}.ttext{flex:1;min-width:0}.ttitle{font-weight:700;font-size:17px;margin-bottom:2px}
.ttext .muted{font-size:14px}.tdone{display:none}.task.done .tnum{color:var(--ok)}.task.done .tnum::after{content:" ✓";font-size:20px}
.task.done .ttext>.muted:not(.tdone),.task.done .tact,.task.done .tpeople{display:none}.task.done .tdone{display:block}.task.done{box-shadow:none;background:transparent}
.tpeople{display:flex;flex-wrap:wrap;gap:6px;margin-top:8px}.tpeople a{font-size:13px;background:var(--card2);border-radius:99px;padding:2px 10px}.tpeople a:hover{background:var(--sel)}
.tact .btn{white-space:nowrap}.tact .btn.pri{background:var(--acc);border-color:var(--acc);color:#fff}
@media (max-width:640px){.task{flex-wrap:wrap;gap:8px 14px}.tnum{min-width:0;font-size:22px;text-align:left}.tact{width:100%}}
details.more{position:relative;display:inline-block}details.more summary{list-style:none;cursor:pointer;user-select:none}details.more summary::-webkit-details-marker{display:none}
details.more .menu{position:absolute;z-index:20;top:calc(100% + 6px);left:0;width:330px;background:var(--card);border:1px solid var(--line);border-radius:12px;box-shadow:0 10px 30px #0005;padding:6px}
details.more .menu button{display:block;width:100%;text-align:left;border:0;box-shadow:none;background:transparent;padding:8px 10px;border-radius:8px}
details.more .menu button:hover{background:var(--sel)}details.more .menu button span{display:block;font-size:12.5px;color:var(--mute);margin-top:1px}
details.more .menu hr{border:0;border-top:1px solid var(--line);margin:4px 2px}details.more .menu .mdanger b{color:var(--bad)}details.more .menu .mdanger:hover{background:#c8453c22}
.tlbl{color:var(--mute);margin-right:14px;font-size:14px}.selc{font-size:13px;font-weight:600;color:var(--acc)}.selc:empty{display:none}
.stats{display:flex;flex-wrap:wrap;gap:6px 18px;align-items:center;margin:4px 0 6px}
.prog{width:180px;height:8px;border-radius:99px;background:var(--line);overflow:hidden}.prog i{display:block;height:100%;background:var(--ok);border-radius:99px}
details.help{margin:0 0 10px;color:var(--mute);font-size:14px;max-width:900px}details.help summary{cursor:pointer;width:max-content;font-size:13px;padding:2px 0;list-style:none}
details.help summary::before{content:"ⓘ ";}details.help summary:hover{color:var(--ink)}details.help p{margin:6px 0 4px}
.note{background:var(--card);border:1px solid var(--line);border-left:3px solid var(--warn);font-size:14px}
/* thumbnails: a soft placeholder while they load, and a fade in */
.face{background:var(--line);transition:outline-color .1s,transform .1s}.face img{background:var(--line)}.face:hover{transform:translateY(-1px)}
.face a{opacity:0;transition:opacity .15s;background:#0009;border-radius:5px;padding:0 5px;text-shadow:none}.face:hover a{opacity:1}@media (hover:none){.face a{opacity:.85}}
.photos a{display:block;border-radius:8px;overflow:hidden;background:var(--line)}.photos img{border-radius:0;transition:transform .2s,opacity .2s}.photos a:hover img{transform:scale(1.04)}
img[loading=lazy]{animation:fadein .25s ease}@keyframes fadein{from{opacity:0}to{opacity:1}}
.photos .yanchor{grid-column:1/-1;height:0;scroll-margin-top:calc(var(--hh,53px) + 4px)}.month{position:sticky;top:var(--hh,53px);z-index:3;background:color-mix(in srgb,var(--bg) 90%,transparent);backdrop-filter:blur(6px);padding:6px 0;margin:10px 0 0}
/* people */
.grid{gap:22px 18px}.pcard img{box-shadow:0 0 0 3px var(--card),0 0 0 4px var(--line),var(--shadow)}.pcard:hover img{box-shadow:0 0 0 3px var(--card),0 0 0 4px var(--acc)}
.pcard.unnamed img{filter:saturate(.85)}
.gsec{grid-column:1/-1;font-weight:700;font-size:15px;display:flex;gap:10px;align-items:baseline;padding-bottom:6px;border-bottom:1px solid var(--line);margin-top:6px}.gsec .gsub{font-weight:400;font-size:13px}
.qcard,.gcard,.chips{box-shadow:var(--shadow)}.gcard{transition:outline-color .1s,transform .1s}.gcard:hover{transform:translateY(-1px);border-color:var(--mute)}
.tabs a{transition:color .15s}.tabs a:hover{color:var(--ink)}
.toast{box-shadow:0 8px 24px #0005;font-size:14px}
.pager{justify-content:center;flex-wrap:wrap}
@media (max-width:760px){header{padding:8px 12px;flex-wrap:wrap;gap:8px}header nav{order:3;width:100%;overflow-x:auto;scrollbar-width:none}header nav::-webkit-scrollbar{display:none}
 header>button,header>#undo{padding:5px 10px;font-size:13px}header .sp{display:none}#find{flex:1;width:auto}main{padding:14px 12px 60px}
 .bar.sticky{flex-wrap:nowrap;overflow-x:auto;scrollbar-width:none}.bar.sticky::-webkit-scrollbar{display:none}.bar.sticky>*{flex:none}
 .photos{grid-template-columns:repeat(auto-fill,minmax(110px,1fr))}.faces{grid-template-columns:repeat(auto-fill,minmax(80px,1fr))}.title-input{min-width:0;width:100%}}
/* ==== v2: a calmer, more modern look. Sidebar navigation, softer surfaces, one accent colour. ==== */
:root{--bg:#f6f7f9;--side:#fbfbfc;--card:#fff;--card2:#f0f1f4;--ink:#16181d;--mute:#6b7280;--line:#e5e7eb;
 --acc:#4f6bed;--acc2:#eef1fe;--sel:#4f6bed2e;--ok:#16a34a;--warn:#d97706;--bad:#dc2626;
 --shadow:0 1px 2px #1018280d,0 1px 3px #1018281a;--shadow2:0 12px 32px #10182826;--r:12px}
@media (prefers-color-scheme:dark){:root{--bg:#0e0f12;--side:#121317;--card:#17191e;--card2:#20232a;--ink:#eceef2;--mute:#9097a3;--line:#262a31;
 --acc:#7c93ff;--acc2:#7c93ff1f;--sel:#7c93ff38;--ok:#34c26b;--warn:#f0a43a;--bad:#f0544b;--shadow:0 1px 2px #0008;--shadow2:0 16px 40px #000a}}
body{font-family:"Segoe UI Variable Text","Segoe UI",system-ui,-apple-system,"Helvetica Neue",Roboto,"PingFang SC","Microsoft YaHei",sans-serif;
 font-size:15px;display:grid;grid-template-columns:236px minmax(0,1fr);min-height:100vh}
.ic{flex:none;display:block}
/* sidebar */
.side{position:sticky;top:0;height:100vh;display:flex;flex-direction:column;gap:18px;padding:18px 12px;background:var(--side);border-right:1px solid var(--line);z-index:6}
.side .logo{display:flex;align-items:center;gap:10px;font-weight:700;font-size:19px;letter-spacing:-.3px;padding:2px 10px}
.side .lg{width:26px;height:26px;border-radius:9px;background:conic-gradient(from 210deg,#ff8a5b,#f5c34b,#4fc58a,#4da3ff,#a57bff,#ff8a5b);box-shadow:inset 0 0 0 5px var(--side)}
.side nav{display:flex;flex-direction:column;gap:2px}
.side nav a{display:flex;align-items:center;gap:12px;padding:9px 12px;border-radius:10px;color:var(--mute);font-weight:500;transition:background .15s,color .15s}
.side nav a:hover{background:var(--card2);color:var(--ink)}.side nav a.on{background:var(--acc2);color:var(--acc);font-weight:600}
.sfoot{margin-top:auto;font-size:12px;line-height:1.6;color:var(--mute);padding:0 12px}.sfoot span{display:block;margin-top:6px;opacity:.8}
/* top bar */
.app{min-width:0}
header{position:sticky;top:0;z-index:5;display:flex;align-items:center;gap:12px;padding:12px 32px;border-bottom:1px solid var(--line);
 background:color-mix(in srgb,var(--bg) 82%,transparent);backdrop-filter:saturate(1.5) blur(12px);-webkit-backdrop-filter:saturate(1.5) blur(12px)}
#find{width:min(420px,48vw);height:38px;font-size:14.5px;border-radius:11px;background-color:var(--card);box-shadow:var(--shadow);padding-left:36px;background-position:12px 50%}
#find:focus{border-color:var(--acc);box-shadow:0 0 0 4px var(--sel)}
.fk{margin-left:-44px;font:12px ui-monospace,Consolas,monospace;color:var(--mute);border:1px solid var(--line);border-radius:6px;padding:1px 6px;pointer-events:none}
#find:focus+.fk{opacity:0}
.undo{display:inline-flex;align-items:center;gap:7px;max-width:380px}.undo .ulbl{color:var(--mute);font-size:13px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:220px}
.undo .ulbl::before{content:"· "}
main{padding:26px 32px 90px;max-width:1560px;margin:0}
h1{font-size:28px;font-weight:700;letter-spacing:-.6px;margin:2px 0 6px}
/* controls */
button,.btn,summary.btn{display:inline-flex;align-items:center;gap:7px;height:36px;padding:0 14px;border-radius:10px;font-weight:500;font-size:14px;
 border:1px solid var(--line);background:var(--card);color:var(--ink);box-shadow:var(--shadow);line-height:1}
button.pri,.btn.pri{background:var(--acc);border-color:var(--acc);color:#fff;box-shadow:0 1px 2px #0002,inset 0 1px 0 #ffffff26}
button.danger{color:var(--bad)}button.danger:not(:disabled):hover{background:var(--bad);border-color:var(--bad);color:#fff}
button:disabled{background:var(--card2);color:var(--mute);border-color:transparent;opacity:.75}
input[type=text],select,.jump{border-radius:10px;border:1px solid var(--line);background:var(--card);color:var(--ink)}
input[type=text]:focus,select:focus{outline:none;border-color:var(--acc);box-shadow:0 0 0 4px var(--sel)}
.title-input{font-size:28px;font-weight:700;letter-spacing:-.5px;height:auto;padding:2px 8px;margin-left:-9px}
/* segmented tabs (Photos / Review faces, sort switches) */
.tabs{display:flex;align-items:center;flex-wrap:wrap;gap:2px;margin:6px 0 14px}
.tabs a{margin:0;padding:6px 12px;border:0;border-radius:9px;color:var(--mute);font-weight:500;font-size:14px}
.tabs a:hover{background:var(--card2);color:var(--ink)}.tabs a.on{background:var(--card);color:var(--ink);box-shadow:var(--shadow);border:0}
.tabs .tlbl{margin:0 8px 0 0;font-size:13px}.sortsw .jump{margin-left:10px;height:32px}
/* cards & grids */
.grid{grid-template-columns:repeat(auto-fill,minmax(140px,1fr));gap:26px 18px}
.pcard{display:block;padding:12px 6px 10px;border-radius:16px;transition:background .15s}.pcard:hover{background:var(--card)}
.pcard img{width:108px;height:108px;box-shadow:0 0 0 3px var(--bg),0 0 0 4px var(--line)}.pcard:hover img{transform:none;box-shadow:0 0 0 3px var(--card),0 0 0 5px var(--acc)}
.pcard .n{margin-top:2px;font-size:14.5px}.pcard .c{font-size:12.5px}
.gsec{border:0;font-size:13px;text-transform:uppercase;letter-spacing:.6px;color:var(--mute);padding:6px 0 0}.gsec .muted{font-weight:500}
.gsec .gsub{text-transform:none;letter-spacing:0}
.photos{gap:4px}.photos a{border-radius:6px}.photos .month{font-size:15px;padding:12px 0 8px;margin:0}
.faces{grid-template-columns:repeat(auto-fill,minmax(104px,1fr));gap:10px}.face{border-radius:12px;outline-width:3px;outline-offset:2px}
.face.sel{outline-color:var(--acc)}.face.sel img{filter:brightness(.92)}
.tag{border-radius:6px;font-size:10.5px;letter-spacing:.2px;padding:2px 6px}
.qcard,.gcard,.task,.chips,.note,.pbox,.fmenu,.ac,details.more .menu{border-radius:14px}
.gcard{padding:10px;border-color:var(--line)}.gcard.sel{outline-offset:2px}
.note{background:var(--card);border:1px solid var(--line);border-left:4px solid var(--warn);padding:10px 14px}
.stats{gap:6px 20px}.prog{height:8px;width:220px;background:var(--card2)}
.bar{gap:8px}.bar.sticky{border:1px solid var(--line);background:color-mix(in srgb,var(--card) 88%,transparent);box-shadow:var(--shadow);padding:8px 10px;margin:4px 0 16px;top:calc(var(--hh,63px) + 8px)}
.photos .month{top:var(--hh,63px)}
.selc{background:var(--acc2);color:var(--acc);padding:4px 10px;border-radius:99px}
.crumb{display:inline-flex;gap:6px;font-weight:500;margin-bottom:8px}
.toast{background:var(--ink);color:var(--bg);border-radius:12px;padding:11px 18px;font-weight:500}
.toast a{color:inherit}
.pager .btn{height:34px}
/* To do */
.tasks{gap:10px}.task{gap:16px;padding:16px 18px;align-items:center}
.ticon{width:44px;height:44px;border-radius:12px;display:grid;place-items:center;background:var(--acc2);color:var(--acc);flex:none}
.task.done .ticon{background:color-mix(in srgb,var(--ok) 14%,transparent);color:var(--ok)}
.tnum{order:3;min-width:0;font-size:26px;letter-spacing:-.5px;color:var(--ink)}.task .ttext{order:2}.task .tact{order:4}
.task.done{background:transparent;border-style:dashed}.task.done .tnum{color:var(--ok);font-size:20px}
/* person page */
.phead{gap:18px;margin-bottom:4px}.phead .pcw img{width:84px;height:84px;box-shadow:0 0 0 3px var(--bg),0 0 0 4px var(--line)}
/* add a face by hand */
.drawlayer{position:absolute;inset:0;z-index:3;cursor:crosshair;background:#0003;touch-action:none}
.drawhint{position:absolute;left:50%;top:10px;transform:translateX(-50%) scale(calc(1 / var(--vz,1)));transform-origin:50% 0;background:#000c;color:#fff;
 font-size:13px;padding:6px 12px;border-radius:99px;white-space:nowrap;line-height:1.3;pointer-events:none}
.box.drawing{border-color:var(--acc);border-style:dashed;background:#4f6bed22}
/* Folders */
.addf{display:flex;gap:8px;margin:16px 0 18px;max-width:760px}.addf input{flex:1;height:38px;font-size:14.5px}
.welcome{max-width:720px;margin:28px auto 40px}.welcome h1{font-size:30px;margin:10px 0 8px}.welcome .wlead{font-size:16px;line-height:1.55;margin:0 0 22px}
.wicon{width:60px;height:60px;border-radius:16px;display:grid;place-items:center;background:var(--acc);color:#fff}
.wsteps{list-style:none;counter-reset:w;padding:0;margin:0 0 20px;display:grid;gap:10px}
.wsteps li{counter-increment:w;display:grid;grid-template-columns:34px 1fr;gap:2px 12px;padding:14px 16px;border-radius:14px;background:var(--card);border:1px solid var(--line)}
.wsteps li::before{content:counter(w);grid-row:1/3;width:30px;height:30px;border-radius:50%;display:grid;place-items:center;font-weight:700;background:var(--line);color:var(--ink)}
.wsteps li.on{border-color:var(--acc);box-shadow:var(--shadow)}.wsteps li.on::before{background:var(--acc);color:#fff}
.wsteps b{font-size:15.5px}.wsteps span{color:var(--mute);font-size:14px;line-height:1.5}
.welcome .addf{margin:6px 0 10px}.welcome .addf button.pri{height:42px;padding:0 18px;font-size:15px}.welcome .wmore{font-size:13px}
.flist{display:grid;gap:12px;max-width:980px}.fcard{background:var(--card);border:1px solid var(--line);border-radius:14px;box-shadow:var(--shadow)}
.fhead{display:flex;gap:14px;align-items:center;padding:14px 16px}.ficon{width:44px;height:44px;border-radius:12px;display:grid;place-items:center;background:var(--acc2);color:var(--acc);flex:none}
.ftext{flex:1;min-width:0}.ftitle{font-weight:700;font-size:16px;word-break:break-all}.ftext .muted{font-size:13.5px}.fact{display:flex;gap:6px;align-items:center}
.warn{color:var(--warn)}
.fsubs{border-top:1px solid var(--line);padding:4px 16px 8px}.fsubs summary{cursor:pointer;color:var(--mute);font-size:13.5px;padding:8px 0}
.frow{display:flex;justify-content:space-between;gap:12px;padding:6px 0;border-top:1px solid var(--line);font-size:14px}.frow:first-of-type{border-top:0}
.fname{display:flex;gap:8px;align-items:center;min-width:0;word-break:break-all}.fname .ic{color:var(--mute)}.frow .muted{white-space:nowrap;font-size:13px}
.scanjob{display:grid;grid-template-columns:1fr auto;gap:8px 14px;align-items:center;background:var(--card);border:1px solid var(--line);border-left:4px solid var(--acc);
 border-radius:14px;padding:12px 16px;margin:14px 0;max-width:980px;box-shadow:var(--shadow)}.scanjob .prog{grid-column:1;width:auto}.scanjob .sjstop{grid-row:1/3;grid-column:2}
.scanjob .prog i{background:var(--acc);transition:width .4s}.scanjob.done{border-left-color:var(--ok)}.scanjob.done .prog i{background:var(--ok)}
.scanjob.error,.scanjob.stopped{border-left-color:var(--warn)}
@media (max-width:640px){.fhead{flex-wrap:wrap}.fact{width:100%}.addf{flex-direction:column}}
details.more summary.btn{list-style:none}details.more .menu button{display:block;height:auto;line-height:1.35}
button{justify-content:center}#viewer .varrow{display:block}
/* dialogs */
.pmodal{background:#0b0d1299;backdrop-filter:blur(3px);-webkit-backdrop-filter:blur(3px)}.pbox{padding:20px;box-shadow:var(--shadow2);border:1px solid var(--line)}
.ptitle{font-size:18px;letter-spacing:-.2px}
.fmenu,.ac,details.more .menu{box-shadow:var(--shadow2)}
/* phones: the sidebar becomes a tab bar at the bottom */
@media (max-width:760px){
 body{display:block}
 .side{position:fixed;top:auto;bottom:0;left:0;right:0;height:auto;flex-direction:row;padding:4px 6px calc(4px + env(safe-area-inset-bottom));border-right:0;border-top:1px solid var(--line);
  background:color-mix(in srgb,var(--side) 92%,transparent);backdrop-filter:blur(12px);-webkit-backdrop-filter:blur(12px);z-index:40}
 .side .logo,.sfoot{display:none}.side nav{flex-direction:row;width:100%;justify-content:space-around}
 .side nav a{flex-direction:column;gap:3px;padding:6px 4px;font-size:11px;flex:1;text-align:center;align-items:center}.side nav a.on{background:transparent}
 header{padding:10px 12px}#find{width:auto;flex:1}.fk{display:none}.undo .ulbl{display:none}
 main{padding:16px 12px 96px}h1,.title-input{font-size:23px}
 .bar.sticky{margin:4px -4px 14px}
 .grid{grid-template-columns:repeat(auto-fill,minmax(104px,1fr));gap:18px 8px}.pcard img{width:84px;height:84px}
 .task{flex-wrap:wrap}.tact{order:5;width:100%}.tact .btn,.tact button{width:100%;justify-content:center}
}
/* duplicate photos */
.csets{display:flex;flex-direction:column;gap:12px;max-width:1180px}
.cset{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:12px;display:flex;flex-wrap:wrap;gap:10px;box-shadow:var(--shadow)}
.ctile{width:232px;display:flex;flex-direction:column;gap:5px;border:2px solid transparent;border-radius:12px;padding:6px;cursor:pointer;opacity:.72;transition:opacity .15s}
.ctile:hover{opacity:1}.ctile.keep{border-color:var(--ok);opacity:1;background:color-mix(in srgb,var(--ok) 7%,transparent)}
.ctile .cimg img{width:100%;height:160px;object-fit:contain;background:var(--card2);border-radius:8px;display:block}
.crad{display:flex;align-items:center;gap:6px;font-size:14px}.crad input{width:auto;margin:0}.crad i{font-style:normal;color:var(--mute);font-size:12px;margin-left:auto}
.ctile:not(.keep) .crad b{color:var(--mute);font-weight:500}.ctile.keep .crad i{color:var(--ok);font-weight:600}
.cpath{font-size:12px;color:var(--mute);word-break:break-all;line-height:1.35}.cpath b{display:block;color:var(--ink);font-weight:500}
.cmeta{font-size:12px}
.cact{display:flex;flex-direction:column;gap:8px;justify-content:center;margin-left:auto}
.hrow{display:flex;align-items:center;gap:12px;flex-wrap:wrap}.hrow h1{margin-right:auto}
.fh2{font-size:18px;margin:28px 0 10px}
/* export */
.ebox{width:min(540px,94vw)}.ebox .elbl{display:block;font-size:14px}.ebox .epath{display:block;width:100%;margin-top:6px}
.emodes{display:flex;flex-direction:column;gap:8px;margin:14px 0 4px}
.emodes label{display:flex;gap:10px;align-items:flex-start;border:1px solid var(--line);border-radius:10px;padding:9px 11px;cursor:pointer}
.emodes label:has(input:checked){border-color:var(--acc);background:var(--sel)}
.emodes input{width:auto!important;margin-top:3px}.emodes span{display:flex;flex-direction:column;gap:2px;font-size:14px}.emodes i{font-style:normal;color:var(--mute);font-size:13px}
.ejob{margin-top:12px;font-size:14px}.ejob .prog{width:100%;margin-top:8px}
.map{height:62vh;min-height:320px;border-radius:var(--r);overflow:hidden;border:1px solid var(--line);background:var(--card2);z-index:0}
.mpin{background:none;border:none}.mpin img{width:50px;height:50px;object-fit:cover;border-radius:12px;border:3px solid #fff;box-shadow:0 2px 8px #0007;display:block;background:#ccc;box-sizing:border-box}
.mpin b{position:absolute;top:-9px;right:-12px;background:var(--acc);color:#fff;font-size:11px;line-height:18px;padding:0 6px;border-radius:9px;font-weight:600;box-shadow:0 1px 3px #0005}
.minimap{height:200px;max-width:440px;border-radius:var(--r);border:1px solid var(--line);margin-top:8px;cursor:pointer;z-index:0}
.minimap .leaflet-interactive{cursor:pointer}
.tabs .tright{margin-left:auto;border:0;background:none}
.finder{margin-top:14px;padding:14px 16px}
.urow{display:flex;gap:12px;align-items:center;padding:8px 0;border-bottom:1px solid var(--line)}.urow>button{flex:none}
.uph img{width:120px;height:90px;object-fit:cover;border-radius:6px;display:block;background:var(--line)}.uph{flex:none}
.ufaces{flex:1;display:flex;flex-wrap:wrap;gap:4px;align-items:center;min-width:0}.ufaces img{width:56px;height:56px;border-radius:6px;object-fit:cover;background:var(--line)}
.mlbl span{position:absolute;transform:translate(-50%,-50%);white-space:nowrap;font-size:12px;color:#55534d;text-shadow:0 0 3px #fff,0 0 3px #fff}
.mlbl.mc span{font-size:12px;font-weight:600;letter-spacing:.06em;text-transform:uppercase;color:#7a766c}
@media (prefers-color-scheme:dark){.mlbl span{color:#b8bcc6;text-shadow:0 0 3px #000,0 0 3px #000}.mlbl.mc span{color:#8d929c}}.mhead{display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin:18px 0 8px}.mhead .month{margin:0}
@media (prefers-color-scheme:dark){.leaflet-tile-pane{filter:invert(1) hue-rotate(180deg) brightness(.9) contrast(.9)}.leaflet-container{background:#222}}
.pdet{display:grid;grid-template-columns:minmax(0,1fr) 340px;gap:28px;align-items:start}.pmain{min-width:0}
.pinfo{display:flex;flex-direction:column;gap:14px}.pinfo section{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:14px 16px}
.pinfo h3,.shead h3{margin:0 0 10px;font-size:13px;text-transform:uppercase;letter-spacing:.06em;color:var(--mute);font-weight:600}
.pinfo .pbig{margin:0 0 8px;font-size:16px;font-weight:500}.pinfo .minimap{max-width:none;margin:0 0 8px}
.pperson{display:flex;align-items:center;gap:10px;padding:5px 0}.pperson img{width:42px;height:42px;border-radius:50%;object-fit:cover;flex:none;background:var(--line)}
.ppn{flex:1;min-width:0;font-size:14px;overflow:hidden;text-overflow:ellipsis}.ppn a{color:inherit;font-weight:500}.ppn .muted{font-size:12.5px}
button.sm{height:28px;padding:0 9px;font-size:12.5px}.pok{font-size:12.5px;color:var(--ok);white-space:nowrap}
.plink{display:flex;align-items:center;gap:6px;margin-top:8px;font-size:13.5px;color:var(--acc)}
.pdl{display:grid;grid-template-columns:auto 1fr;gap:5px 12px;margin:0;font-size:13.5px}.pdl dt{color:var(--mute)}.pdl dd{margin:0}
.pfile{margin:0 0 10px;font-size:14px;word-break:break-all}.pcopies{margin-top:12px;font-size:13.5px}
.pcopy{display:flex;align-items:center;gap:8px;margin-top:6px}.pcopy img{width:48px;height:48px;object-fit:cover;border-radius:6px;display:block}.pcopy .path{flex:1}
.shead{display:flex;align-items:baseline;gap:10px;margin:22px 0 8px}.shead h3{margin:0}.shead a{margin-left:auto;font-size:13.5px}
.pstrip{display:flex;gap:6px;overflow-x:auto;padding-bottom:6px;scrollbar-width:thin;scrollbar-color:var(--line) transparent;position:relative}.pstrip a{flex:none;border-radius:6px;outline:3px solid transparent;outline-offset:-3px}
.pstrip img{width:96px;height:96px;object-fit:cover;border-radius:6px;display:block;background:var(--line)}.pstrip a.cur{outline-color:var(--acc)}
.pnav[hidden]{display:none}.pnav{display:inline-flex;align-items:center;gap:6px}.pnav button{width:36px;padding:0;justify-content:center;font-size:20px}
.stage .box.hl{outline:3px solid var(--acc);outline-offset:1px;z-index:2}
@media (max-width:1000px){.pdet{grid-template-columns:1fr}}
@media (max-width:700px){.ctile{width:calc(50% - 6px)}.ctile .cimg img{height:110px}.cact{flex-direction:row;margin-left:0;width:100%}}
"""

JS = """
// ---- People cards: ★, name, hide right on the card, without reloading (the card moves or goes)
function undoShow(label){const b=document.getElementById('undo');if(!b||!label)return;b.hidden=false;b.title='Undo: '+label+' (Ctrl+Z)';
 const l=b.querySelector('.ulbl');if(l)l.textContent=label}
const SECN={fav:'★ Favourites',named:'Named',unnamed:'Not named yet'};
function secCount(grid,sec,d){const h=grid.querySelector(':scope>.gsec[data-sec="'+sec+'"] .gn');
 if(h)h.textContent=Math.max(0,+h.textContent.replace(/[^0-9]/g,'')+d).toLocaleString()}
function secTidy(grid,sec){const h=grid.querySelector(':scope>.gsec[data-sec="'+sec+'"]');if(!h)return;const n=h.nextElementSibling;
 if(!n||n.classList.contains('gsec'))h.remove()}
function cardMove(card,sec,where){const grid=card.parentNode,old=card.dataset.sec;if(old===sec)return;
 secCount(grid,old,-1);card.remove();secTidy(grid,old);
 let h=grid.querySelector(':scope>.gsec[data-sec="'+sec+'"]');
 if(!h){h=document.createElement('div');h.className='gsec';h.dataset.sec=sec;h.innerHTML=SECN[sec]+' <span class="muted gn">0</span>';
  const order=['fav','named','unnamed'],after=order.slice(order.indexOf(sec)+1).map(s=>grid.querySelector(':scope>.gsec[data-sec="'+s+'"]')).find(x=>x);
  if(after)grid.insertBefore(h,after);else grid.appendChild(h)}
 if(where==='start')h.after(card);else{let last=h,n=h.nextElementSibling;while(n&&!n.classList.contains('gsec')){last=n;n=n.nextElementSibling}last.after(card)}
 card.dataset.sec=sec;secCount(grid,sec,1);card.classList.add('flash');setTimeout(()=>card.classList.remove('flash'),1500)}
function cardGone(card){const grid=card.parentNode,sec=card.dataset.sec;card.classList.add('gone');
 setTimeout(()=>{card.remove();secCount(grid,sec,-1);secTidy(grid,sec);if(INF&&INF.check)INF.check()},250)}
async function favToggle(id,b){const on=!b.classList.contains('on');if(!await apiq('/api/person/'+id+'/fav',{fav:on?1:0}))return;
 b.classList.toggle('on',on);
 if(b.classList.contains('favb')){b.title=on?'Favourite: shown first on the People page. Click to remove':'Make a favourite: shown first on the People page';
  ntoast(on?'Added to favourites: shown first on People':'Removed from favourites',2500);return}
 b.title=on?'Favourite: shown first. Click to remove':'Make a favourite: shown first';
 const card=b.closest('.pcw[data-pid]');if(card)cardMove(card,on?'fav':'named',on?'end':'start');
 ntoast(on?'Added to favourites: now under ★ Favourites':'Removed from favourites',2500)}
async function cardHide(id,b,h){const card=b.closest('.pcw[data-pid]');const j=await apiq('/api/person/'+id+'/hide',{hidden:h});if(!j)return;
 undoShow(j.label);ntoast(j.label+(h?': it’s under Hidden now':': it’s in People again')+'. Ctrl+Z undoes it.',3500);if(card)cardGone(card)}
function cardRename(id,b){const card=b.closest('.pcw[data-pid]'),a=card.querySelector('.pcard'),n=a.querySelector('.n');
 if(card.querySelector('input.rn'))return;const old=card.dataset.name||'';
 const inp=document.createElement('input');inp.className='rn';inp.value=old;inp.placeholder='Type a name';inp.autocomplete='off';inp.spellcheck=false;
 n.style.display='none';n.after(inp);card.classList.add('editing');
 inp.addEventListener('click',e=>{e.preventDefault();e.stopPropagation()});
 let busy=false,closed=false;
 const close=()=>{if(closed)return;closed=true;inp.remove();box.remove();n.style.display='';card.classList.remove('editing')};
 const save=async v=>{if(busy||closed)return;v=(v==null?inp.value:v).trim();if(v===old){close();return}busy=true;
  if(!v&&!confirm('Remove the name “'+old+'”? The group stays, without a name.')){busy=false;inp.focus();return}
  const ex=v&&(await people()).find(p=>p.id!==id&&p.name.toLowerCase()===v.toLowerCase());
  if(ex&&!confirm('“'+ex.name+'” is already a person ('+ex.n.toLocaleString()+' photos). Merge this group into '+ex.name+'?')){busy=false;inp.focus();return}
  const j=await apiq('/api/person/'+id+'/rename',{name:ex?ex.name:v});close();if(!j)return;undoShow(j.label);ntoast(j.label+'. Ctrl+Z undoes it.',3500);
  if(ex){cardGone(card);return}
  card.dataset.name=v;n.textContent=v||'Add a name';a.classList.toggle('unnamed',!v);
  card.querySelector('.ren').title=v?'Rename':'Give a name';const f=card.querySelector('.fav');
  if(v&&!old){f.hidden=false;cardMove(card,'named','start')}
  else if(!v&&old){f.hidden=true;f.classList.remove('on');cardMove(card,'unnamed','start')}
  else{card.classList.add('flash');setTimeout(()=>card.classList.remove('flash'),1500)}};
 const box=acAttach(inp,{allowNew:true,exclude:id,onPick:p=>save(p.name),onCancel:close});
 inp.addEventListener('keydown',e=>{if(e.key==='Enter'&&!inp.value.trim()){e.preventDefault();save('')}});
 inp.addEventListener('blur',()=>setTimeout(()=>{if(document.activeElement!==inp)save()},200));
 inp.focus();inp.select()}
// Calendar and Places: ?person=1,2,3 picks people (only the photos they're all in), up to WHO_MAX
const WHO_MAX=5;
function whoIds(p){return (new URL(location.href).searchParams.get(p)||'').split(',').filter(x=>/^[0-9]+$/.test(x)).map(Number)}
function whoGo(p,ids){const u=new URL(location.href);if(ids.length)u.searchParams.set(p,ids.join(','));else u.searchParams.delete(p);
 ['who','page','show','start','box','photo'].forEach(k=>u.searchParams.delete(k));location.href=u.toString().replace(/%2C/g,',')}
function whoDel(b){whoGo(b.dataset.param,whoIds(b.dataset.param).filter(x=>x!==+b.dataset.id))}
addEventListener('DOMContentLoaded',()=>{document.querySelectorAll('.whoin').forEach(t=>{const p=t.dataset.param,ids=whoIds(p);
 acAttach(t,{allowNew:false,onPick:x=>{if(ids.length>=WHO_MAX){ntoast('Up to '+WHO_MAX+' people at once',2500);t.value=''}
  else if(!ids.includes(x.id))whoGo(p,[...ids,x.id]);else t.value=''},onCancel:()=>{t.value='';t.blur()}});
 t.addEventListener('keydown',e=>{if(e.key==='Backspace'&&!t.value&&ids.length)whoGo(p,ids.slice(0,-1))})})});
const SVG_CAL='<svg class="ic" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="4" width="18" height="18" rx="2"/><path d="M16 2v4M8 2v4M3 10h18"/></svg>';
const SVG_PIN='<svg class="ic" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M20 10c0 5-5.5 10.2-7.4 11.8a1 1 0 0 1-1.2 0C9.5 20.2 4 15 4 10a8 8 0 0 1 16 0"/><circle cx="12" cy="10" r="3"/></svg>';
async function findMore(q){try{return await (await fetch('/api/search?q='+encodeURIComponent(q))).json()}catch(e){return []}}
// Jump to a year: on this page just scroll there, otherwise open its page (which lands on it)
function jumpTo(sel){const h=sel.value.split('#')[1],el=h&&document.getElementById(h);
 if(el){el.scrollIntoView({block:'start'});history.replaceState(null,'','#'+h)}else location.href=sel.value}
// Load as you scroll: photo grids and People fetch the next batch near the bottom (and ↑ Show earlier when
// opened in the middle). The grid is the element just before its pager.
let INF=null;
function setCookie(k,v){document.cookie=k+'='+v+';path=/;max-age=315360000;samesite=lax'}
addEventListener('click',async e=>{const b=e.target.closest('.seg[data-set] button');if(!b||b.classList.contains('on'))return;
 const s=b.closest('.seg').dataset.set,v=b.dataset.v;
 if(s==='lang'||s==='theme'){setCookie(s,v);location.reload();return}
 const r=await apiq('/api/settings',{[s]:v});if(r){b.parentNode.querySelectorAll('button').forEach(x=>x.classList.toggle('on',x===b));ntoast(r.label,1500)}});
// ---- relations (a person's page)
function relInit(){const t=document.querySelector('.relpage .relwho');if(!t||t._ac)return;t._ac=1;
 acAttach(t,{allowNew:false,onPick:async x=>{const r=await apiq('/api/relations',{pid:+t.dataset.pid,other:x.id,role:document.querySelector('.relpage .relrole').value});
  if(r)location.reload();else t.value=''},onCancel:()=>{t.value='';t.blur()}})}
async function relNo(a,b,base){const r=await apiq('/api/relations/reject',{a,b,base});if(r)location.reload()}
async function relDel(a,b,base){const r=await apiq('/api/relations/delete',{a,b,base});if(r)location.reload()}
// ---- People map: bubbles pushed apart, lines pulling together; laid out here, then drag, zoom, click
// ---- Family tree, around one person. Each person's children are laid out under them, so every couple sits over its
// own children (a spouse's own parents go above the spouse). Cards: photo, name, how they're related to the person
// in the middle; soft lines with rounded corners; the generations named down the left.
function familyTree(D){const svg=document.getElementById('pmap'),side=document.getElementById('pmside'),NS='http://www.w3.org/2000/svg';
 const CW=116,CH=142,GX=20,GB=44,RY=215,PR=31,RC=12;
 const N0=D.nodes.map(([id,name,n,cover,fam,lv,role])=>({id,name,n,cover,fam,lv,role:role||'',x:null}));const by=Object.fromEntries(N0.map(n=>[n.id,n]));
 const LA=D.links.map(([a,b,base,ra,rb,au])=>({a:by[a],b:by[b],base,ra,rb,au}));
 const put=(m,k,v)=>{if(!m.has(k))m.set(k,new Set());m.get(k).add(v)},get=(m,k)=>[...(m.get(k)||[])];
 // around one person: the people of the level picked on the slider (see ftLevel)
 const me=D.focus&&by[D.focus],keep=me&&D.deg?ftLevel(LA,me,D.deg):new Set(N0);
 const N=N0.filter(n=>keep.has(n)),L=LA.filter(l=>keep.has(l.a)&&keep.has(l.b));
 const par=new Map(),kid=new Map(),sp=new Map(),sib=new Map();
 const ex=new Map();
 for(const l of L){if(l.base==='parent'){put(par,l.b,l.a);put(kid,l.a,l.b)}else if(l.base==='spouse'){put(sp,l.a,l.b);put(sp,l.b,l.a)}
  else if(l.base==='exspouse'){put(ex,l.a,l.b);put(ex,l.b,l.a)}
  else if(/^(sibling|halfsibling|stepsibling)$/.test(l.base)){put(sib,l.a,l.b);put(sib,l.b,l.a)}}  // not sibling-in-law
 // blocks: a person (and spouse) over their children's blocks
 const claimed=new Set(),ord=(a,b)=>b.n-a.n;
 // someone who married into a family that is also on the tree goes at an end of their siblings, so that family
 // (their spouse's parents and siblings) has room on the outside
 const jm=new Map(),joins=c=>{if(jm.has(c))return jm.get(c);jm.set(c,false);  // they, or anyone below them
  const v=get(sp,c).some(s=>get(par,s).length>0)||get(kid,c).some(k=>k.lv>c.lv&&joins(k));jm.set(c,v);return v};
 // a block: a person and their partners shown (one on each side: partner, person, partner), over their children
 // partners: spouses first, then the other parent of one of their children (not set as a couple, with no spouse of
 // their own shown), so a child's two parents are always side by side
 const cop=p=>{const o=new Set();for(const c of get(kid,p))for(const q of get(par,c))if(q!==p&&!get(sp,q).length)o.add(q);return[...o]};
 // then an ex (when they have no new spouse shown: else they go with the new one)
 const mk=p=>{const sps=[...new Set([...get(sp,p).sort(ord),...get(ex,p).filter(q=>!get(sp,q).length).sort(ord),...cop(p).sort(ord)])]
   .filter(x=>!claimed.has(x)&&x.lv===p.lv).slice(0,2);for(const x of sps)claimed.add(x);
  const mem=sps.length===2?[sps[1],p,sps[0]]:[p,...sps];
  let ks=[];for(const m of mem)for(const c of get(kid,m).sort(ord))if(!claimed.has(c)&&!ks.includes(c)&&c.lv>p.lv)ks.push(c);
  const out=ks.filter(joins),rest=ks.filter(c=>!joins(c));
  if(out.length)ks=(out.length>1?[out[0]]:[]).concat(rest,out.slice(out.length>1?2:0),out.length>1?[out[1]]:[]);
  for(const c of ks)claimed.add(c);const ch=ks.map(mk);
  const own=mem.length*CW+(mem.length-1)*GX,cw=ch.reduce((t,b)=>t+b.w,0)+Math.max(0,ch.length-1)*GB;return{p,mem,ch,own,cw,w:Math.max(own,cw)}};
 const owner=new Map();  // person -> the block they were placed in (its left edge and width, children included)
 const place=(b,x0)=>{b.x0=x0;let x=x0+(b.w-b.own)/2+CW/2;for(const m of b.mem){m.x=x;x+=CW+GX;owner.set(m,b)}let c=x0+(b.w-b.cw)/2;
  // each child under the parent(s) they belong to: children of a couple under the couple, a child of only one of
  // them (a half-sibling) on that parent's outer side
  const at=k=>{const is=get(par,k.p).map(q=>b.mem.indexOf(q)).filter(i=>i>=0);return is.length?is.reduce((t,i)=>t+i,0)/is.length:(b.mem.length-1)/2};
  const kids=b.ch.map((k,i)=>({k,i,v:at(k)})).sort((u,w)=>(u.v-w.v)||(u.i-w.i)).map(o=>o.k);
  kids.forEach((k,i)=>{if(k.mem.length===2&&i===0&&kids.length>1)k.mem.reverse();  // a spouse who married in: on the outer side
   place(k,c);c+=k.w+GB})};
 // 1. the family of the person in the middle: their ancestors' trees (or their own, if no parents are shown)
 const anc=new Set();if(me){let fr=[me];while(fr.length){const nx=[];for(const n of fr)for(const p of get(par,n))if(!anc.has(p)){anc.add(p);nx.push(p)}fr=nx}}
 const roots=N.filter(n=>!get(par,n).length).sort((a,b)=>(anc.has(b)-anc.has(a))||(a.lv-b.lv)||(b.n-a.n));
 const right=()=>Math.max(0,...N.filter(n=>n.x!=null).map(n=>n.x+CW/2));
 const placeRoot=r=>{claimed.add(r);const b=mk(r);place(b,N.some(n=>n.x!=null)?right()+GB*1.6:0)};
 // 2. in-laws, one generation at a time outwards: someone not placed yet with a child already on the tree goes over
 // that child; their other children go beyond that child's whole branch (everyone below them), where there's room
 const below=ks=>{const seen=new Set(),fr=[...ks];while(fr.length){const n=fr.pop();if(seen.has(n))continue;seen.add(n);
   for(const s of get(sp,n))if(s.x!=null&&s.lv===n.lv)fr.push(s);for(const c of get(kid,n))if(c.x!=null&&c.lv>n.lv)fr.push(c)}return seen};
 const attach=()=>{for(;;){const cand=N.filter(n=>!claimed.has(n)&&get(kid,n).some(c=>c.x!=null));if(!cand.length)return;
   const u=cand.sort((a,b)=>(b.lv-a.lv)||(b.n-a.n))[0];claimed.add(u);const b=mk(u);
   const placedKids=[...new Set(b.mem.flatMap(m=>get(kid,m)).filter(c=>c.x!=null))];
   const br=below(placedKids),xs0=[...br].map(n=>n.x),lo=Math.min(...xs0)-CW/2,hi=Math.max(...xs0)+CW/2;
   const others=N.filter(n=>n.x!=null&&!br.has(n)&&n.lv>=Math.min(...placedKids.map(k=>k.lv)));
   const left=others.some(n=>n.x>hi)&&!others.some(n=>n.x<lo);
   let c=left?lo-GB-b.cw:hi+GB;for(const ch of b.ch){place(ch,c);c+=ch.w+GB}
   const xs=[...placedKids.map(q=>q.x),...b.ch.flatMap(ch=>ch.mem.map(m=>m.x))];let cx=(Math.min(...xs)+Math.max(...xs))/2;
   const row=N.filter(n=>n.x!=null&&n.lv===u.lv&&!b.mem.includes(n)).map(n=>n.x);  // not in among others in their row
   if(row.length){const hit=row.some(x=>Math.abs(x-cx)<(b.own+CW)/2+GX);
    if(hit)cx=left?Math.min(...row)-CW-GB-(b.own-CW)/2:Math.max(...row)+CW+GB+(b.own-CW)/2}
   let x=cx-(b.own-CW)/2;for(const m of b.mem){m.x=x;x+=CW+GX;owner.set(m,b)}}};
 // one ancestor's tree first; the other sides then go over their own child (step 2), not out at the end
 for(const r of roots)if(!claimed.has(r)&&(anc.has(r)||r===me)){placeRoot(r);attach()}
 attach();
 // 3. other families, and people only joined by a sibling (next to that sibling); their in-laws as above
 for(const r of roots){if(claimed.has(r))continue;const placedSib=get(sib,r).find(c=>c.x!=null);
  if(placedSib&&!get(kid,r).length&&!get(sp,r).length){claimed.add(r);r.x=placedSib.x+CW+GX}else placeRoot(r);attach()}
 for(const n of N)if(n.x==null)n.x=right()+GB+CW/2;
 // no overlaps: in each row, push cards right where they'd overlap
 const lvs=[...new Set(N.map(n=>n.lv))].sort((a,b)=>a-b),top=lvs[0];
 for(const v of lvs){const row=N.filter(n=>n.lv===v).sort((a,b)=>a.x-b.x);for(let i=1;i<row.length;i++){const need=row[i-1].x+CW+GX;if(row[i].x<need)row[i].x=need}}
 for(const n of N)n.y=(n.lv-top)*RY;
 const el=(t,a,p)=>{const e=document.createElementNS(NS,t);for(const k in a)e.setAttribute(k,a[k]);if(p)p.appendChild(e);return e};
 const defs=el('defs',{},svg),g=el('g',{},svg),gg=el('g',{},g),gl=el('g',{},g),gn=el('g',{},g);
 const path=(d,cls)=>el('path',{d,class:cls},gl);
 // the generations, named from the person in the middle
 const GEN={'-3':'Great-grandparents’ generation','-2':'Grandparents’ generation','-1':'Parents’ generation','0':'Their generation',1:'Children’s generation',2:'Grandchildren’s generation',3:'Great-grandchildren’s generation'};
 const minX=Math.min(...N.map(n=>n.x))-CW/2;
 if(me)for(const v of lvs){const t=GEN[v-me.lv];if(!t)continue;const e=el('text',{x:minX-26,y:(v-top)*RY+4,'text-anchor':'end',class:'ftgen'},gg);e.textContent=t}
 // couples: a line between them, a knot in the middle
 for(const l of L)if(l.base==='spouse'){const[a,b]=l.a.x<l.b.x?[l.a,l.b]:[l.b,l.a];
  if(a.y===b.y){path(`M${a.x+CW/2} ${a.y}H${b.x-CW/2}`,'ftsp');el('circle',{cx:(a.x+b.x)/2,cy:a.y,r:4.5,class:'ftknot'},gl)}else path(`M${a.x} ${a.y}L${b.x} ${b.y}`,'ftsp')}
 // exes: a dashed couple line, no knot, side by side only (else nothing: they'd cross the tree)
 for(const l of L)if(l.base==='exspouse'&&l.a.y===l.b.y&&Math.abs(l.a.x-l.b.x)<CW+GX+1){const[a,b]=l.a.x<l.b.x?[l.a,l.b]:[l.b,l.a];
  const mx=(a.x+b.x)/2;path(`M${a.x+CW/2} ${a.y}H${b.x-CW/2}`,'ftsp ftex');path(`M${mx-6} ${a.y+7}L${mx-1} ${a.y-7}M${mx+1} ${a.y+7}L${mx+6} ${a.y-7}`,'ftsp ftexm')}
 // parents -> children: a trunk from the couple (or the one parent) down to a bar over their children
 const groups=new Map();
 for(const c of N){const ps=get(par,c);if(!ps.length)continue;const k=ps.map(p=>p.id).sort().join(',');if(!groups.has(k))groups.set(k,{ps,cs:[]});groups.get(k).cs.push(c)}
 for(const{ps,cs}of groups.values()){const py=Math.max(...ps.map(p=>p.y));
  const couple=ps.length===2&&ps[0].y===ps[1].y&&((sp.get(ps[0])||new Set()).has(ps[1])||(ex.get(ps[0])||new Set()).has(ps[1])&&Math.abs(ps[0].x-ps[1].x)<CW+GX+1);
  const ax=couple?(ps[0].x+ps[1].x)/2:ps.reduce((t,p)=>t+p.x,0)/ps.length,y0=couple?py:py+CH/2+(ps.length>1?14:0);  // two parents, not a couple: from their bracket
  if(ps.length>1&&!couple){const lo=Math.min(...ps.map(p=>p.x)),hi=Math.max(...ps.map(p=>p.x));
   path(`M${lo} ${py+CH/2}V${py+CH/2+14}H${hi}V${py+CH/2}`,'ftl')}
  const below=cs.filter(c=>c.y>py);if(!below.length){for(const c of cs)for(const p of ps)path(`M${p.x} ${p.y}L${c.x} ${c.y}`,'ftl');continue}
  const lone=ps.length===1&&get(sp,ps[0]).some(q=>q.x!=null&&q.y===ps[0].y&&Math.abs(q.x-ps[0].x)<CW+GX+1);  // one of a couple
  const cy=Math.min(...below.map(c=>c.y))-CH/2,mid=Math.max(y0+18,(py+CH/2+cy)/2)+(ps.length>1&&!couple?14:0)-(lone?16:0);
  let d=`M${ax} ${y0}V${mid}`;
  for(const c of below){const ty=c.y-CH/2;if(Math.abs(c.x-ax)<1){d+=`M${ax} ${mid}V${ty}`;continue}
   const sg=c.x>ax?1:-1,r=Math.min(RC,Math.abs(c.x-ax)/2,(ty-mid)/2);d+=`M${ax} ${mid}H${c.x-sg*r}Q${c.x} ${mid} ${c.x} ${mid+r}V${ty}`}
  path(d,'ftl')}
 // siblings with no parent shown: a bracket above them (dashed: half- or step-siblings)
 for(const l of L)if(/^(sibling|halfsibling|stepsibling)$/.test(l.base)){if(get(par,l.a).some(p=>get(par,l.b).includes(p)))continue;if(l.base==='sibling'&&l.au)continue;
  const[a,b]=l.a.x<l.b.x?[l.a,l.b]:[l.b,l.a],y=Math.min(a.y,b.y)-CH/2-18;
  path(`M${a.x} ${a.y-CH/2}V${y+RC}Q${a.x} ${y} ${a.x+RC} ${y}H${b.x-RC}Q${b.x} ${y} ${b.x} ${y+RC}V${b.y-CH/2}`,'ftl'+(l.base==='sibling'?'':' half'))}
 // cards
 const short=s=>s.length>9?s.slice(0,8)+'…':s;
 for(const n of N){const cp=el('clipPath',{id:'tc'+n.id},defs);el('circle',{cy:-CH/2+PR+14,r:PR},cp);
  n.e=el('g',{class:'ftn'+(n===me?' me':''),transform:'translate('+n.x+','+n.y+')'},gn);
  el('rect',{x:-CW/2,y:-CH/2,width:CW,height:CH,rx:16,class:'ftcard'},n.e);
  el('circle',{cy:-CH/2+PR+14,r:PR+2,class:'ftph'},n.e);
  if(n.cover)el('image',{href:'/face/'+n.cover+'.jpg',x:-PR,y:-CH/2+14,width:2*PR,height:2*PR,'clip-path':'url(#tc'+n.id+')',preserveAspectRatio:'xMidYMid slice'},n.e);
  const t=el('text',{y:-CH/2+2*PR+38,'text-anchor':'middle',class:'ftname'},n.e);t.textContent=short(n.name);
  const r=el('text',{y:-CH/2+2*PR+56,'text-anchor':'middle',class:'ftrole'},n.e);r.textContent=n===me?'':n.role;
  const tt=el('title',{},n.e);tt.textContent=n.name+(n.role&&n!==me?' · '+n.role:'')}
 let vx=0,vy=0,vs=1;const view=()=>g.setAttribute('transform','translate('+vx+','+vy+') scale('+vs+')');
 const fit=()=>{const Wd=svg.clientWidth||900,Hd=svg.clientHeight||600;const a=minX-(me?150:20),b=Math.min(...N.map(n=>n.y))-CH/2-30,
   c=Math.max(...N.map(n=>n.x))+CW/2+20,e=Math.max(...N.map(n=>n.y))+CH/2+20;vs=Math.min(Wd/(c-a),Hd/(e-b),1.15);vx=Wd/2-vs*(a+c)/2;vy=Hd/2-vs*(b+e)/2;view()};
 svg.addEventListener('wheel',e=>{e.preventDefault();const rr=svg.getBoundingClientRect(),mx=e.clientX-rr.left,my=e.clientY-rr.top,k=Math.exp(-e.deltaY*.0015);
  vx=mx-(mx-vx)*k;vy=my-(my-vy)*k;vs*=k;view()},{passive:false});
 let drag=null;svg.addEventListener('pointerdown',e=>{drag={x:e.clientX,y:e.clientY,vx,vy,m:false,n:e.target.closest('.ftn')};svg.setPointerCapture(e.pointerId)});
 svg.addEventListener('pointermove',e=>{if(!drag)return;const dx=e.clientX-drag.x,dy=e.clientY-drag.y;if(Math.abs(dx)+Math.abs(dy)>3)drag.m=true;
  if(drag.m){vx=drag.vx+dx;vy=drag.vy+dy;view()}});
 svg.addEventListener('pointerup',()=>{const d=drag;drag=null;if(d&&!d.m)pick(d.n?N.find(n=>n.e===d.n):null)});
 const pick=n=>{for(const m of N)m.e.classList.toggle('on',m===n);if(!n){side.hidden=true;return}
  const rs=LA.filter(l=>l.a===n||l.b===n).map(l=>l.a===n?[l.b,l.rb]:[l.a,l.ra]);
  side.hidden=false;side.innerHTML='<div class="pmh">'+(n.cover?'<img src="/face/'+n.cover+'.jpg">':'')+'<div><b>'+esc(n.name)+'</b><div class="muted">'+
   n.n.toLocaleString()+' photos</div></div></div>'+(n!==me?'<a class="btn pri" href="/peoplemap?view=tree&deg='+(D.deg||2)+'&focus='+n.id+'">Show '+esc(n.name)+'’s family</a>':'')+
   '<a class="btn" href="/p/'+n.id+'?tab=family">Open '+esc(n.name)+'</a><div class="tlbl pmw">Family</div>'+
   rs.map(([m,r])=>'<a class="pmr" href="/p/'+m.id+'?tab=family">'+(m.cover?'<img src="/face/'+m.cover+'.jpg">':'')+'<span>'+esc(m.name)+'</span><span class="muted">'+esc(r)+'</span></a>').join('')};
 requestAnimationFrame(fit);if(window.__ftFit)removeEventListener('resize',window.__ftFit);window.__ftFit=fit;addEventListener('resize',fit);
 // the level arrows: down a level / up a level; the middle says which level and how many people; a click redraws (no reload)
 const lv=document.getElementById('ftlvl');
 if(lv&&me){const go=k=>{if(k<1||k>4||k===D.deg)return;const u=new URL(location.href);u.searchParams.set('deg',k);history.replaceState(null,'',u);
    for(const a of document.querySelectorAll('.ftpicks a,.pmside a'))a.href=a.href.replace(/deg=[0-9]/,'deg='+k);
    const fresh=svg.cloneNode(false);svg.replaceWith(fresh);side.hidden=true;familyTree(Object.assign({},D,{deg:k}))};
  const dn=lv.querySelector('.ftdn'),up=lv.querySelector('.ftup'),k=D.deg;
  lv.querySelector('.ftname').textContent=FT_LEVELS[k];lv.querySelector('.ftn').textContent=ftLevel(LA,me,k).size+' people';
  lv.querySelectorAll('.ftpip').forEach((p,i)=>p.classList.toggle('on',i<k));
  dn.classList.toggle('off',k<=1);up.classList.toggle('off',k>=4);
  dn.title=k>1?'Show less: back to '+FT_LEVELS[k-1]:'This is the smallest';
  up.title=k<4?'Show more: '+FT_ADD[k+1]+' ('+ftLevel(LA,me,k+1).size+' people)':'This is the biggest';
  dn.onclick=e=>{e.preventDefault();go(k-1)};up.onclick=e=>{e.preventDefault();go(k+1)}}
 ftWho(D.deg)}
const FT_LEVELS=['','Close family','+ Grandparents','+ Aunts, uncles & cousins','+ In-laws'];
const FT_ADD=['','','add grandparents and grandchildren','add aunts, uncles, cousins, nieces and nephews','add in-laws and great-grandparents'];
// who is in a level of the family tree, around one person:
// 1 parents, spouse, siblings, children; 2 + grandparents, grandchildren; 3 + aunts and uncles, cousins, nieces and nephews;
// 4 + great-grandparents, a spouse's parents and siblings, children's, siblings' and aunts' and uncles' spouses.
// Also the other parent of a child shown, when they're the partner of someone shown (so couples are drawn as couples).
function ftLevel(LA,me,lv){const m={par:new Map(),kid:new Map(),sp:new Map(),sib:new Map(),ex:new Map()};
 const put=(k,a,b)=>{if(!m[k].has(a))m[k].set(a,new Set());m[k].get(a).add(b)};
 for(const l of LA){if(l.base==='parent'){put('par',l.b,l.a);put('kid',l.a,l.b)}else if(l.base==='spouse'){put('sp',l.a,l.b);put('sp',l.b,l.a)}
  else if(/^(sibling|halfsibling|stepsibling)$/.test(l.base)){put('sib',l.a,l.b);put('sib',l.b,l.a)}
  else if(l.base==='exspouse'){put('ex',l.a,l.b);put('ex',l.b,l.a)}}
 const f=(k,xs)=>{const o=new Set();for(const x of xs)for(const y of m[k].get(x)||[])o.add(y);return o};
 const S=new Set([me]),add=xs=>{for(const x of xs)S.add(x)},I=[me];
 const P=f('par',I),B=f('sib',I),SP=f('sp',I),C=f('kid',I);add(P);add(B);add(SP);add(C);add(f('ex',I));
 if(lv>=2){add(f('par',P));add(f('kid',C))}
 if(lv>=3){const AU=f('sib',P);add(AU);add(f('kid',AU));add(f('kid',B))}
 if(lv>=4){add(f('par',f('par',P)));add(f('par',SP));add(f('sib',SP));add(f('sp',C));add(f('sp',B));add(f('sp',f('sib',P)))}
 for(const x of [...S])for(const q of m.par.get(x)||[])if(!S.has(q)&&[...(m.sp.get(q)||[])].some(y=>S.has(y)))S.add(q);
 return S}
function ftWho(deg){const who=document.querySelector('.ftwho');if(!who||who._ac)return;who._ac=1;
 acAttach(who,{allowNew:false,onPick:x=>{location.href='/peoplemap?view=tree&deg='+(deg||2)+'&focus='+x.id},onCancel:()=>{who.value='';who.blur()}})}
function peopleMap(D){const svg=document.getElementById('pmap'),side=document.getElementById('pmside'),NS='http://www.w3.org/2000/svg';
 const COL=['#5b8dff','#f2994a','#27ae60','#eb5757','#9b51e0','#2d9cdb','#f2c94c','#e05fa8','#6fcf97','#bb6bd9'];
 const maxn=Math.max(...D.nodes.map(n=>n[2])),N=D.nodes.map(([id,name,n,cover,c],k)=>({id,name,n,cover,c,
  r:14+30*Math.sqrt(n/maxn),x:Math.cos(k*2.4)*(60+k*9),y:D.family?D.nodes[k][5]*170+Math.sin(k*2.4)*20:Math.sin(k*2.4)*(60+k*9),lv:D.nodes[k][5]||0,vx:0,vy:0}));
 if(D.family)for(const n of N)n.r=Math.max(18,n.r*.8);
 const by=Object.fromEntries(N.map(n=>[n.id,n])),maxt=Math.max(...D.links.map(l=>l[2]),1);
 const L=D.family?D.links.map(([a,b,base,ra,rb,au])=>({a:by[a],b:by[b],base,ra,rb,au,t:1,w:/^(spouse|sibling)$/.test(base)?.5:.3}))
  :D.links.map(([a,b,t,w])=>({a:by[a],b:by[b],t,w}));
 const step=al=>{for(let i=0;i<N.length;i++){const p=N[i];for(let j=i+1;j<N.length;j++){const q=N[j];let dx=q.x-p.x,dy=q.y-p.y,d2=dx*dx+dy*dy+.01;
   const d=Math.sqrt(d2),min=p.r+q.r+(D.family?46:14);let f=3600*al/d2;if(d<min)f+=(min-d)*.5*al;dx/=d;dy/=d;p.vx-=dx*f;p.vy-=dy*f;q.vx+=dx*f;q.vy+=dy*f}}
  for(const l of L){const dx=l.b.x-l.a.x,dy=l.b.y-l.a.y,d=Math.sqrt(dx*dx+dy*dy)+.01,want=l.a.r+l.b.r+55+150*(1-Math.min(1,l.w*2.2)),
   f=(d-want)*.04*al*(.3+l.w*3);l.a.vx+=dx/d*f;l.a.vy+=dy/d*f;l.b.vx-=dx/d*f;l.b.vy-=dy/d*f}
  if(D.family)for(const p of N)p.vy+=(p.lv*170-p.y)*.15*al;
  for(const p of N){p.vx-=p.x*.004*al;if(!D.family)p.vy-=p.y*.004*al;if(p.fix)continue;p.vx*=.6;p.vy*=.6;p.x+=p.vx;p.y+=p.vy}};
 for(let k=0;k<420;k++)step(Math.max(.05,1-k/420));
 const el=(t,a,p)=>{const e=document.createElementNS(NS,t);for(const k in a)e.setAttribute(k,a[k]);if(p)p.appendChild(e);return e};
 const defs=el('defs',{},svg),g=el('g',{},svg),gl=el('g',{},g),gn=el('g',{},g);
 for(const l of L){if(D.family){l.e=el('line',{class:'pml rel-'+l.base+(l.au?' auto':''),'stroke-width':l.au?2:3},gl);continue}
  l.e=el('line',{class:'pml','stroke-width':1+6*Math.sqrt(l.t/maxt)},gl);
  const tt=el('title',{},l.e);tt.textContent=l.a.name+' & '+l.b.name+': '+l.t.toLocaleString()+' photos together';
  l.e.addEventListener('click',()=>location.href='/together?ids='+l.a.id+','+l.b.id)}
 for(const n of N){const cp=el('clipPath',{id:'pc'+n.id},defs);el('circle',{r:n.r},cp);
  n.e=el('g',{class:'pmn'},gn);const col=n.c>=0?COL[n.c%COL.length]:'#9097a3';
  el('circle',{r:n.r+3,fill:col},n.e);
  if(n.cover)el('image',{href:'/face/'+n.cover+'.jpg',x:-n.r,y:-n.r,width:2*n.r,height:2*n.r,'clip-path':'url(#pc'+n.id+')',preserveAspectRatio:'xMidYMid slice'},n.e);
  const t=el('text',{y:n.r+15,'text-anchor':'middle',class:'pmt'},n.e);t.textContent=n.name;
  const tt=el('title',{},n.e);tt.textContent=n.name+': '+n.n.toLocaleString()+' photos'}
 const draw=()=>{for(const l of L){l.e.setAttribute('x1',l.a.x);l.e.setAttribute('y1',l.a.y);l.e.setAttribute('x2',l.b.x);l.e.setAttribute('y2',l.b.y)}
  for(const n of N)n.e.setAttribute('transform','translate('+n.x+','+n.y+')')};
 // view: fit everything, then wheel zooms and dragging the background pans
 let vx=0,vy=0,vs=1;const fit=()=>{const W=svg.clientWidth||900,H=svg.clientHeight||600;let a=1e9,b=1e9,c=-1e9,e=-1e9;
  for(const n of N){a=Math.min(a,n.x-n.r);b=Math.min(b,n.y-n.r);c=Math.max(c,n.x+n.r);e=Math.max(e,n.y+n.r+20)}
  vs=Math.min(W/(c-a+40),H/(e-b+40),1.6);vx=W/2-vs*(a+c)/2;vy=H/2-vs*(b+e)/2;view()};
 const view=()=>g.setAttribute('transform','translate('+vx+','+vy+') scale('+vs+')');
 svg.addEventListener('wheel',e=>{e.preventDefault();const r=svg.getBoundingClientRect(),mx=e.clientX-r.left,my=e.clientY-r.top,k=Math.exp(-e.deltaY*.0015);
  vx=mx-(mx-vx)*k;vy=my-(my-vy)*k;vs*=k;view()},{passive:false});
 let drag=null,moved=false;
 svg.addEventListener('pointerdown',e=>{const ne=e.target.closest('.pmn');const n=ne&&N.find(x=>x.e===ne);moved=false;
  drag={n,x:e.clientX,y:e.clientY,vx,vy};svg.setPointerCapture(e.pointerId)});
 svg.addEventListener('pointermove',e=>{if(!drag)return;const dx=e.clientX-drag.x,dy=e.clientY-drag.y;if(Math.abs(dx)+Math.abs(dy)>3)moved=true;
  if(drag.n){drag.n.x+=dx/vs;drag.n.y+=dy/vs;drag.n.fix=true;drag.x=e.clientX;drag.y=e.clientY;for(let k=0;k<3;k++)step(.15);draw()}
  else{vx=drag.vx+dx;vy=drag.vy+dy;view()}});
 svg.addEventListener('pointerup',e=>{const d=drag;drag=null;if(d&&d.n){d.n.fix=false;if(!moved)pick(d.n)}else if(d&&!moved)pick(null)});
 // click someone: who they're with most
 const pick=n=>{for(const m of N)m.e.classList.toggle('dim',!!n&&m!==n&&!L.some(l=>(l.a===n&&l.b===m)||(l.b===n&&l.a===m)));
  for(const l of L){l.e.classList.toggle('dim',!!n&&l.a!==n&&l.b!==n);l.e.classList.toggle('hl',!!n&&(l.a===n||l.b===n))}
  if(!n){side.hidden=true;return}
  if(D.family){const rs=L.filter(l=>l.a===n||l.b===n).map(l=>l.a===n?[l.b,l.rb]:[l.a,l.ra]);
   side.hidden=false;side.innerHTML='<div class="pmh">'+(n.cover?'<img src="/face/'+n.cover+'.jpg">':'')+'<div><b>'+esc(n.name)+'</b><div class="muted">'+
    n.n.toLocaleString()+' photos</div></div></div><a class="btn" href="/p/'+n.id+'">Open '+esc(n.name)+'</a><div class="tlbl pmw">Family</div>'+
    rs.map(([m,r])=>'<a class="pmr" href="/p/'+m.id+'">'+(m.cover?'<img src="/face/'+m.cover+'.jpg">':'')+'<span>'+esc(m.name)+'</span><span class="muted">'+esc(r)+'</span></a>').join('');return}
  const w=L.filter(l=>l.a===n||l.b===n).map(l=>[l.a===n?l.b:l.a,l.t]).sort((p,q)=>q[1]-p[1]);
  side.hidden=false;side.innerHTML='<div class="pmh">'+(n.cover?'<img src="/face/'+n.cover+'.jpg">':'')+'<div><b>'+esc(n.name)+'</b><div class="muted">'+
   n.n.toLocaleString()+' photos</div></div></div><a class="btn" href="/p/'+n.id+'">Open '+esc(n.name)+'</a><div class="tlbl pmw">Most often with</div>'+
   w.map(([m,t])=>'<a class="pmr" href="/together?ids='+n.id+','+m.id+'">'+(m.cover?'<img src="/face/'+m.cover+'.jpg">':'')+'<span>'+esc(m.name)+'</span><span class="muted">'+t.toLocaleString()+'</span></a>').join('')};
 draw();requestAnimationFrame(fit);addEventListener('resize',fit)}
function txt(s){return (window.I18N&&I18N.tr(s))||s}  // the shown text, as it reads once translated
function infInit(){const pg=document.querySelector('.pager[data-inf]'),grid=pg&&pg.previousElementSibling;if(!grid)return;
 let next=pg.querySelector('[data-pg="next"]'),prev=pg.querySelector('[data-pg="prev"]'),job=null,failed=false;
 const msg=pg.querySelector('.infmsg');pg.classList.add('infon');
 const up=document.createElement('button');up.className='btn infup';up.textContent='↑ Show earlier';grid.before(up);
 const heads=g=>[...g.querySelectorAll(':scope>.month,:scope>.gsec')];
 const show=()=>{up.style.display=prev?'':'none';msg.textContent=failed?'':next?'Loading more…':'';
  pg.classList.toggle('inffail',failed)};
 const load=(a,dir)=>{if(job)return job;if(!a)return Promise.resolve();
  let href=a.href;
  if(dir>0&&pg.dataset.offset!=null){const u=new URL(href);u.searchParams.delete('page');  // People: from the cards shown now
   u.searchParams.set('start',+pg.dataset.offset+grid.querySelectorAll(':scope>[data-pid]').length);href=u.toString()}
  job=(async()=>{try{const get=async h=>new DOMParser().parseFromString(await (await fetch(h)).text(),'text/html');
   const doc=await get(href);
   const npg=doc.querySelector('.pager[data-inf]'),ng=npg&&npg.previousElementSibling;if(!ng)throw 0;
   const kids=[...ng.children];
   // photos taken off this page since (dropEls): the next batches start that many later, so the end of the batch
   // before comes again first (the photos already here are skipped below)
   const pu=new URL(href),pn=+pu.searchParams.get('page'),extra=[];
   if(dir>0&&window.DROPPED>0&&pn>1&&pg.dataset.offset==null){pu.searchParams.set('page',pn-1);
    const pd=await get(pu.toString()),pgg=pd.querySelector('.pager[data-inf]'),pk=pgg&&pgg.previousElementSibling;
    if(pk)extra.push(...[...pk.children].filter(k=>k.dataset&&k.dataset.view));window.DROPPED=0}
   const key=h=>h.dataset.sec||txt(h.textContent);
   if(dir>0){const h=heads(ng)[0],last=heads(grid).pop();  // the same month (or section) going on: no second heading
    if(h&&last&&key(h)===key(last)&&kids.indexOf(h)<=1){kids.splice(kids.indexOf(h),1);
     const k0=kids[0];if(k0&&k0.classList.contains('yanchor'))kids.shift()}
    let added=0;
    for(const k of [...extra,...kids]){if(k.id&&document.getElementById(k.id))k.removeAttribute('id');
     if(k.dataset.pid&&grid.querySelector(':scope>[data-pid="'+k.dataset.pid+'"]'))continue;
     if(k.dataset.view&&grid.querySelector(':scope>[data-view="'+k.dataset.view+'"]'))continue;grid.appendChild(k);added++}
    next=added?npg.querySelector('[data-pg="next"]'):null}
   else{const h=heads(grid)[0],last=heads(ng).pop(),y0=window.scrollY,hh=document.documentElement.scrollHeight;
    if(h&&last&&txt(h.textContent)===txt(last.textContent)&&[...grid.children].indexOf(h)<=1){const a0=grid.firstElementChild;
     if(a0&&a0.classList.contains('yanchor')&&a0!==h)a0.remove();h.remove()}
    for(const k of kids)if(k.id){const old=document.getElementById(k.id);if(old)old.remove()}
    grid.prepend(...kids);window.scrollTo(0,y0+document.documentElement.scrollHeight-hh);
    prev=npg.querySelector('[data-pg="prev"]')}
   if(dir>0){const pn=pg.querySelector('[data-pg="next"]');if(pn&&next)pn.href=next.href}
  }catch(e){failed=true}job=null;show();setTimeout(check,50)})();show();return job};
 const check=()=>{if(failed||!next||job)return;if(pg.getBoundingClientRect().top<innerHeight+1500)load(next,1)};
 up.onclick=()=>load(prev,-1);addEventListener('scroll',check,{passive:true});addEventListener('resize',check);
 INF={can:d=>!failed&&!!(d>0?next:prev),more:d=>load(d>0?next:prev,d),check};show();check()}
addEventListener('DOMContentLoaded',infInit);
function calKeys(p,n){document.addEventListener('keydown',e=>{if((typeof VI!=='undefined'&&VI>=0)||/INPUT|TEXTAREA|SELECT/.test(e.target.tagName)||e.ctrlKey||e.metaKey||e.altKey||e.shiftKey)return;
 if(e.key==='ArrowLeft'&&p)location.href=p;else if(e.key==='ArrowRight'&&n)location.href=n})}
const sel=new Set();
// click = select or unselect a face; shift-click = do the same to every face from the last one clicked
let LASTF=null;
function fset(el,on){const id=+el.dataset.id;if(on)sel.add(id);else sel.delete(id);el.classList.toggle('sel',on)}
function tog(el,ev){const on=!el.classList.contains('sel');
 if(ev&&ev.shiftKey&&LASTF&&LASTF.isConnected){const all=[...document.querySelectorAll('.face')];let a=all.indexOf(LASTF),b=all.indexOf(el);
  if(a>b)[a,b]=[b,a];const want=LASTF.classList.contains('sel');for(let i=a;i<=b;i++)fset(all[i],want);document.getSelection().removeAllRanges()}
 else fset(el,on);LASTF=el;upd()}
function selAll(){document.querySelectorAll('.face').forEach(e=>{sel.add(+e.dataset.id);e.classList.add('sel')});upd()}
function selNone(){sel.clear();document.querySelectorAll('.face.sel').forEach(e=>e.classList.remove('sel'));upd()}
function confirmPage(pid,who){const ids=[...document.querySelectorAll('.face:not(.sel)')].filter(e=>!e.dataset.conf).map(e=>+e.dataset.id);
 if(!ids.length){toast('Everything on this page is already confirmed');return}
 if(confirm('Confirm '+ids.length+' faces on this page as '+who+'?'+(sel.size?' The '+sel.size+' selected faces are left as they are.':'')))
  api('/api/faces/confirm',{ids:ids,person:pid},true)}  // back at the top: confirmed faces moved to the end, the next ones fill the page
// header height, for the bars that stick under it; "How this works" stays open or closed as you left it
addEventListener('DOMContentLoaded',()=>{const h=document.querySelector('header'),set=()=>document.documentElement.style.setProperty('--hh',h.offsetHeight+'px');
 if(h){set();addEventListener('resize',set)}
 document.querySelectorAll('details.help').forEach(d=>{try{if(localStorage.getItem('help')==='1')d.open=true}catch(e){}
  d.addEventListener('toggle',()=>{try{localStorage.setItem('help',d.open?'1':'0')}catch(e){}})})});
// "Show N per page": remembered (cookie), back to page 1
function setPer(kind,n){document.cookie='per_'+kind+'='+n+';path=/;max-age=31536000;SameSite=Lax';
 const u=new URL(location.href);u.searchParams.delete('page');u.searchParams.delete('view');location.href=u}
function upd(){document.querySelectorAll('[data-needsel]').forEach(b=>b.disabled=!sel.size);
 document.querySelectorAll('.bar.sticky').forEach(b=>b.classList.toggle('hassel',sel.size>0));const c=document.getElementById('selc');if(c)c.textContent=sel.size?sel.size+' selected':''}
function toast(t){const e=document.getElementById('toast');e.textContent=t;e.style.display='block'}
// a person's page: the page you came from (another tab of the same person doesn't count), to go back to if the person goes
const PID_=(()=>{const p=location.pathname.split('/');return p[1]==='p'&&/^[0-9]+$/.test(p[2]||'')?p[2]:null})();
if(PID_)try{const r=document.referrer?new URL(document.referrer):null;
 if(r&&r.origin===location.origin){const rp=r.pathname.split('/');if(!(rp[1]==='p'&&rp[2]===PID_))sessionStorage.setItem('pback'+PID_,r.pathname+r.search)}}catch(e){}
function goAway(to){let b=null;if(to==='/'&&PID_)try{b=sessionStorage.getItem('pback'+PID_)}catch(e){}
 location.replace(b||to)}  // replace: Back doesn't lead to the page of someone who's gone
async function api(url,body,go){toast('Working…');const r=await fetch(url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body||{})});
 const j=await r.json();if(j.error){toast(j.error);return}
 if(j.msg)try{sessionStorage.setItem('toast',j.msg)}catch(e){}
 if(go===true){try{history.scrollRestoration='manual'}catch(e){}scrollTo(0,0);location.reload()}  // reload at the top
 else if(go||j.go)goAway(go||j.go);else location.reload()}
function undo(){api('/api/undo')}
function delRow(ids){if(confirm('Delete '+ids.length+' face'+(ids.length>1?'s':'')+' in this photo from Whoto? The photo stays. (Undo can bring them back.)'))api('/api/faces/delete',{ids:ids})}
function delSel(){if(confirm('Delete '+sel.size+' face'+(sel.size>1?'s':'')+' from Whoto? They won\\'t be used for grouping, and '+
 'rescanning won\\'t bring them back. (Undo can.)'))selAct('/api/faces/delete',{ids:[...sel]})}
function esc(s){return String(s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))}

// ---- name suggestions: type part of a name, pick with ↑↓ + Enter or the mouse
let PEOPLE=null;
function people(){if(!PEOPLE)PEOPLE=fetch('/api/people').then(r=>r.json()).catch(()=>{PEOPLE=null;return []});return PEOPLE}
function acRank(n,q){n=n.toLowerCase();if(!q)return 5;if(n===q)return 0;if(n.startsWith(q))return 1;
 if(n.split(/[\\s\\-_.·,()]+/).some(w=>w.startsWith(q)))return 2;if(n.includes(q))return 3;
 let i=0;for(const ch of n){if(ch===q[i])i++;if(i===q.length)return 4}return -1}
function acMark(name,q){const i=q?name.toLowerCase().indexOf(q):-1;if(i<0)return esc(name);
 return esc(name.slice(0,i))+'<b>'+esc(name.slice(i,i+q.length))+'</b>'+esc(name.slice(i+q.length))}
// o: {onPick(person or {new:true,name}), onCancel, allowNew, exclude: person id}
function acAttach(inp,o){const box=document.createElement('div');box.className='ac';document.body.appendChild(box);let items=[],hi=-1,seq=0;
 const place=()=>{const r=inp.getBoundingClientRect();box.style.left=Math.max(8,Math.min(r.left,innerWidth-box.offsetWidth-8))+'px';
  box.style.top=(r.bottom+4)+'px';box.style.minWidth=Math.max(r.width,300)+'px'};
 const hl=()=>box.querySelectorAll('.aci').forEach((e,i)=>{e.classList.toggle('on',i===hi);if(i===hi)e.scrollIntoView({block:'nearest'})});
 const render=async()=>{const my=++seq;const all=await people();if(my!==seq||document.activeElement!==inp)return;
  const raw=inp.value.trim(),q=raw.toLowerCase();
  items=all.filter(p=>p.id!==o.exclude).map(p=>[acRank(p.name,q),p]).filter(x=>x[0]>=0)
   .sort((a,b)=>a[0]-b[0]||b[1].n-a[1].n).slice(0,q?(o.extra?8:12):8).map(x=>x[1]);
  if(o.extra&&raw){const ex=await o.extra(raw);if(my!==seq||document.activeElement!==inp)return;
   if(ex.length&&items.length&&acRank(items[0].name,q)>1)items=ex.concat(items);else items=items.concat(ex)}
  if(o.allowNew&&raw&&!all.some(p=>p.name.toLowerCase()===q))items.push({new:true,name:raw});
  hi=items.length&&q?0:-1;
  box.innerHTML=items.map((p,i)=>p.url?`<div class="aci ext" data-i="${i}"><span class="acx">${p.kind==='place'?SVG_PIN:SVG_CAL}</span>`+
   `<span class="acn">${esc(p.label)}</span><span class="acc">${p.n.toLocaleString()} photo${p.n>1?'s':''}</span></div>`:p.new?`<div class="aci new" data-i="${i}"><span class="acn">＋ New person “${esc(p.name)}”</span></div>`:
   `<div class="aci" data-i="${i}"><img src="/face/${p.cover}.jpg" alt=""><span class="acn">${acMark(p.name,q)}</span>`+
   `<span class="acc">${p.n.toLocaleString()} photo${p.n>1?'s':''}${p.hidden?' · hidden':''}</span></div>`).join('')
   ||`<div class="acnone">${q?(o.extra?'Nothing found for “':'No one named “')+esc(raw)+'”':'No named people yet'}</div>`;
  box.style.display='block';place();hl()};
 const pick=i=>{const p=items[i];if(!p)return;box.style.display='none';o.onPick(p)};
 inp.addEventListener('input',render);inp.addEventListener('focus',render);
 inp.addEventListener('blur',()=>setTimeout(()=>{if(document.activeElement!==inp)box.style.display='none'},150));
 inp.addEventListener('compositionend',render);  // typing with an input method (e.g. pinyin)
 inp.addEventListener('keydown',e=>{const open=box.style.display==='block';
  if(e.key==='ArrowDown'&&open){hi=Math.min(hi+1,items.length-1);hl();e.preventDefault()}
  else if(e.key==='ArrowUp'&&open){hi=Math.max(hi-1,0);hl();e.preventDefault()}
  else if(e.key==='Enter'){e.preventDefault();if(open&&hi>=0)pick(hi);else if(o.allowNew&&inp.value.trim())o.onPick({new:true,name:inp.value.trim()})}
  else if(e.key==='Escape'){e.stopPropagation();box.style.display='none';o.onCancel&&o.onCancel()}});
 box.addEventListener('mousedown',e=>{const it=e.target.closest('.aci');e.preventDefault();if(it)pick(+it.dataset.i)});
 addEventListener('scroll',()=>{if(box.style.display==='block')place()},true);addEventListener('resize',()=>{if(box.style.display==='block')place()});
 return box}
// a small window asking for a person; resolves to the person picked (or {new:true,name}), or null
function pickPerson(title,o={}){return new Promise(res=>{const m=document.createElement('div');m.className='pmodal';
 m.innerHTML=`<div class="pbox"><div class="ptitle">${esc(title)}</div><input type="text" placeholder="Type a name…" autocomplete="off" spellcheck="false">`+
  `<div class="muted phint">Type part of a name · ↑↓ to choose · Enter to pick · Esc to cancel</div></div>`;
 document.body.appendChild(m);const inp=m.querySelector('input');let box=null,done=false;
 const close=v=>{if(done)return;done=true;m.remove();if(box)box.remove();res(v)};
 box=acAttach(inp,{allowNew:o.allowNew!==false,exclude:o.exclude,onPick:close,onCancel:()=>close(null)});
 m.addEventListener('mousedown',e=>{if(e.target===m)close(null)});setTimeout(()=>inp.focus(),0)})}
// the name box at the top of a person's page
function titleAttach(inp){const pid=+inp.dataset.pid,orig=inp.value;let busy=false;
 const save=async v=>{v=v.trim();if(busy||v===orig)return;busy=true;
  const ex=v&&(await people()).find(p=>p.id!==pid&&p.name.toLowerCase()===v.toLowerCase());
  if(ex&&!confirm(`“${ex.name}” is already a person (${ex.n.toLocaleString()} photos). Merge this group into ${ex.name}?`)){inp.value=orig;busy=false;inp.blur();return}
  api('/api/person/'+pid+'/rename',{name:ex?ex.name:v})};
 acAttach(inp,{allowNew:true,exclude:pid,onPick:p=>{inp.value=p.name;save(p.name)},onCancel:()=>{inp.value=orig;inp.blur()}});
 inp.addEventListener('blur',()=>setTimeout(()=>{if(!busy&&document.activeElement!==inp)save(inp.value)},200))}
function photosWith(pid,who){pickPerson('Photos of '+who+' with…',{exclude:pid,allowNew:false}).then(p=>{if(p)location.href='/together?ids='+pid+','+p.id})}
// Together: add people one by one; the page shows the photos they're all in
addEventListener('DOMContentLoaded',()=>{const t=document.getElementById('tadd');if(!t)return;
 const go=ids=>{const u=new URL(t.dataset.go||location.href,location.origin);u.searchParams.set('ids',ids.join(','));u.searchParams.delete('page');u.searchParams.set('add','1');location.href=u};
 const ids=t.dataset.ids?t.dataset.ids.split(',').map(Number):[];
 acAttach(t,{allowNew:false,onPick:p=>{if(ids.length>=WHO_MAX){ntoast('Up to '+WHO_MAX+' people at once',2500);t.value=''}
  else if(!ids.includes(p.id))go([...ids,p.id]);else t.value=''},onCancel:()=>{t.value='';t.blur()}});
 t.addEventListener('keydown',e=>{if(e.key==='Backspace'&&!t.value&&ids.length)go(ids.slice(0,-1))});
 if((!ids.length&&!t.dataset.nofocus)||new URLSearchParams(location.search).get('add'))t.focus()});
addEventListener('DOMContentLoaded',()=>{const f=document.getElementById('find');
 if(f)acAttach(f,{allowNew:false,extra:findMore,onPick:p=>{location.href=p.url||'/p/'+p.id},onCancel:()=>{f.value='';f.blur()}});
 const nm=document.getElementById('nm');if(nm)titleAttach(nm)});
document.addEventListener('keydown',e=>{if(e.key==='/'&&!/INPUT|TEXTAREA/.test(e.target.tagName)&&VI<0){const f=document.getElementById('find');if(f){e.preventDefault();f.focus()}}});

// ---- right-click a face box (in the photo viewer or on a photo page)
let VDIRTY=false;const VED=new Set();  // photos whose faces were changed in the viewer
function fmenuClose(){const m=document.getElementById('fmenu');if(m){m.remove();return true}return false}
document.addEventListener('contextmenu',e=>{const b=e.target.closest('.box[data-fid]');fmenuClose();if(!b)return;e.preventDefault();
 const fid=+b.dataset.fid,pid=b.dataset.pid?+b.dataset.pid:null,name=b.dataset.name||'',who=name||'this group';
 const items=[[name?'Name this face… (not '+name+')':(pid?'Name this face…':'Who is this? Name this face…'),'name']];
 if(pid&&b.dataset.conf!=='1')items.push(['✓ Yes, this is '+who,'confirm']);
 if(pid)items.push(['Open '+who,'open'],['Use as '+(name?name+'\\'s':'the group\\'s')+' picture','cover'],['Remove from '+who,'remove']);
 items.push(['Delete this face','delete']);
 const st=b.closest('[data-zoom]'),nb=st?st.querySelectorAll('.box[data-fid]').length:0;
 const phid=st&&(st.id==='vstage'?(VI>=0&&VL[VI].dataset.view):st.dataset.id);
 const np=st?st.querySelectorAll('.box.picked[data-fid]').length:0;
 if(np){items.push(['✓ Accept Whoto’s names for the '+(np===1?'selected face':np+' selected faces'),'accsel'],['Name the '+(np===1?'selected face…':np+' selected faces…'),'namesel'],
   ['Delete the '+(np===1?'selected face':np+' selected faces'),'delsel']);if(nb>np)items.push(['Keep selected, delete the other '+(nb-np),'delkeep'])}
 if(nb>1&&phid&&!np)items.push(['Delete all '+nb+' faces in this photo','delall']);
 const m=document.createElement('div');m.id='fmenu';m.className='fmenu';
 m.innerHTML=items.map(([t,a])=>`<div class="fmi${a.startsWith('del')?' danger':''}" data-a="${a}">${esc(t)}</div>`).join('')+
  '<div class="fmhint">Naming confirms this face. Delete: not a face, or one Whoto shouldn\\'t use.</div>';
 document.body.appendChild(m);
 m.style.left=Math.max(4,Math.min(e.clientX,innerWidth-m.offsetWidth-8))+'px';m.style.top=Math.max(4,Math.min(e.clientY,innerHeight-m.offsetHeight-8))+'px';
 m.addEventListener('click',ev=>{const it=ev.target.closest('.fmi');if(!it)return;fmenuClose();
  const a=it.dataset.a;if(a==='delall')delPhotoFaces(phid);else if(a==='pick'){b.classList.toggle('picked');fselUpd()}
  else if(a==='cover')setCover(pid,fid);else if(a==='delsel')fselDel(false);else if(a==='namesel')fselName();
  else if(a==='accsel'){const ids=fselIds(st);apiq('/api/faces/accept',{ids}).then(r=>{if(r){fselClear();afterFace(r.label)}})}else if(a==='delkeep')fselDel(true);else faceAct(a,fid,pid)})},true);
document.addEventListener('mousedown',e=>{if(!e.target.closest('#fmenu'))fmenuClose()});
document.addEventListener('keydown',e=>{if(e.key==='Escape'&&fmenuClose())e.stopImmediatePropagation()},true);
// face changes without reloading the page: the Undo button says what was done; cards fade out where they are
function setUndo(label){const b=document.getElementById('undo');if(!b||!label)return;b.hidden=false;b.title='Undo: '+label+' (Ctrl+Z)';
 const l=b.querySelector('.ulbl');if(l)l.textContent=label}
function dropEls(els){els=els.filter(e=>e&&e.isConnected);for(const e of els)e.classList.add('gone');
 window.DROPPED=(window.DROPPED||0)+els.filter(e=>e.dataset.view&&!e.closest('.face')).length;
 setTimeout(()=>{for(const e of els)e.remove();const g=document.querySelector('.faces');  // a page of faces emptied: the next ones
  if(els.length&&g&&!g.querySelector('.face'))location.reload();else if(typeof INF!=='undefined'&&INF)INF.check()},200)}
async function selAct(url,body){const j=await apiq(url,body);if(!j)return;if(j.go){location.href=j.go;return}
 dropEls([...document.querySelectorAll('.face.sel')]);sel.clear();upd();setUndo(j.label);utoast(j.label||'Done')}
async function apiq(url,body){const r=await fetch(url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body||{})});
 const j=await r.json();if(j.error){toast(j.error);return null}PEOPLE=null;return j}
async function faceAct(a,fid,pid){let r=null;
 if(a==='open'){location.href='/p/'+pid;return}
 if(a==='name'){const p=await pickPerson('Who is this?',{exclude:pid});if(!p)return;r=await apiq('/api/faces/assign',{ids:[fid],name:p.name})}
 else if(a==='confirm')r=await apiq('/api/faces/confirm',{ids:[fid],person:pid});
 else if(a==='remove')r=await apiq('/api/faces/remove',{ids:[fid],person:pid});
 else if(a==='delete')r=await apiq('/api/faces/delete',{ids:[fid]});
 if(!r)return;
 if(VI<0&&a!=='confirm'){dropEls([...document.querySelectorAll('.face[data-id="'+fid+'"]')]);setUndo(r.label);utoast(r.label||'Done')}
 else afterFace(r.label||'Done')}
// in the viewer: redraw its boxes and offer Undo; on a page: reload it
function afterFace(msg){if(VI>=0){VDIRTY=true;VED.add(VL[VI].dataset.view);setUndo(msg);vboxes(VL[VI].dataset.view);utoast(msg)}
 else{try{sessionStorage.setItem('toast',msg)}catch(e){}location.reload()}}
function utoast(msg){const e=document.getElementById('toast');e.innerHTML=esc(msg)+' · <a href="#" onclick="undoQ();return false"><u>Undo</u></a>';
 e.style.display='block';clearTimeout(e._t);e._t=setTimeout(()=>{e.style.display='none'},7000)}
async function undoQ(){const j=await apiq('/api/undo');if(!j)return;
 if(VI>=0){vboxes(VL[VI].dataset.view);const e=document.getElementById('toast');e.textContent=j.msg;clearTimeout(e._t);e._t=setTimeout(()=>{e.style.display='none'},3000)}
 else{try{sessionStorage.setItem('toast',j.msg)}catch(e){}location.reload()}}
// ---- Same person?: pick the groups that are the person
function gupd(){const s=[...document.querySelectorAll('.gcard.sel')],n=s.length;const c=document.getElementById('gselc');
 const nf=s.reduce((a,e)=>a+(+e.dataset.nf||0),0);
 if(c)c.textContent=n?n+' selected'+(nf?' · '+nf.toLocaleString()+' faces':''):'';document.querySelectorAll('[data-needg]').forEach(b=>b.disabled=!n);
 document.querySelectorAll('.bar.sticky').forEach(b=>b.classList.toggle('hassel',n>0))}
let LASTG=null;
function gtog(el,ev){if(ev&&ev.shiftKey&&LASTG&&LASTG.isConnected){const all=[...document.querySelectorAll('.gcard')];let a=all.indexOf(LASTG),b=all.indexOf(el);
  if(a>b)[a,b]=[b,a];const want=LASTG.classList.contains('sel');for(let i=a;i<=b;i++)all[i].classList.toggle('sel',want);document.getSelection().removeAllRanges()}
 else el.classList.toggle('sel');LASTG=el;gupd()}
function gall(q){document.querySelectorAll('.gcard').forEach(e=>e.classList.toggle('sel',!!q&&e.matches(q)));gupd()}
function gsend(target,restNo){const all=[...document.querySelectorAll('.gcard')];
 const yes=all.filter(e=>e.classList.contains('sel')).map(e=>+e.dataset.gid);
 const no=restNo?all.filter(e=>!e.classList.contains('sel')).map(e=>+e.dataset.gid):[];
 if(!yes.length&&!confirm('None of these '+all.length+' groups are this person?'))return;
 api('/api/suggest/batch',{target:target,yes:yes,no:no})}
document.addEventListener('keydown',e=>{if(!((e.ctrlKey||e.metaKey)&&!e.shiftKey&&e.key.toLowerCase()==='z')||e.target.tagName==='INPUT')return;
 if(VI>=0){e.preventDefault();undoQ()}else if(document.getElementById('undo')){e.preventDefault();undo()}});
addEventListener('DOMContentLoaded',()=>{let m=null;try{m=sessionStorage.getItem('toast');sessionStorage.removeItem('toast')}catch(e){}
 if(m){toast(m);setTimeout(()=>{document.getElementById('toast').style.display='none'},3000)}});
function ask(q,def){const v=prompt(q,def||'');return v&&v.trim()?v.trim():null}

// ---- photo viewer: click a photo; arrow keys / swipe to move, F = faces, Esc = close
let VL=[],VI=-1,VFACES=true,VTX=null;
function vel(id){return document.getElementById(id)}
function vbuild(){if(vel('viewer'))return;const o=document.createElement('div');o.id='viewer';
 o.innerHTML='<div class="vtop"><span id="vcount"></span><span id="vdate"></span><span id="vfile" class="vfile"></span><span class="sp"></span>'+
 '<span id="vzoom"></span><span id="vselbar" class="fselbar"></span><button title="Look at this photo again, more closely, for faces the scan missed" onclick="findFaces(VL[VI].dataset.view,this)">Find faces</button><button title="Drag a box around a face Whoto missed (A)" onclick="drawFace(vel(\\'vstage\\'))">Add face</button><button id="vdel" class="danger" title="Click faces to pick some, or delete every face (for photos of people you don\\'t know). Delete key; Undo brings them back" onclick="fdel(VL[VI].dataset.view)">Delete all faces</button>'+
 '<button id="vfbtn" title="Show names on faces (F)">Faces</button><button id="vreveal" title="Open the folder with this photo selected (O)" onclick="reveal(VL[VI].dataset.view,this)">Show in folder</button><a id="vopen" class="btn" title="Open the photo page">Details</a><button title="Close (Esc)" onclick="vclose()">✕</button></div>'+
 '<button class="varrow l" title="Previous (←)" onclick="vstep(-1)">‹</button><div class="vwrap"><div class="vstage" id="vstage" data-zoom><img id="vimg" alt="" draggable="false"><div id="vboxes"></div></div></div>'+
 '<button class="varrow r" title="Next (→)" onclick="vstep(1)">›</button>';
 document.body.appendChild(o);vel('vfbtn').onclick=()=>{VFACES=!VFACES;vfaces()};
 o.addEventListener('click',e=>{if(e.target.classList.contains('vwrap'))vclose()});
 o.addEventListener('touchstart',e=>{VTX=e.touches[0].clientX},{passive:true});
 o.addEventListener('touchend',e=>{if(VTX===null||zget(vel('vstage')).s>1)return;const dx=e.changedTouches[0].clientX-VTX;VTX=null;if(Math.abs(dx)>50)vstep(dx<0?1:-1)})}
function vopen(i){VL=[...document.querySelectorAll('[data-view]')];if(!VL.length)return;vbuild();VI=Math.max(0,Math.min(i,VL.length-1));
 vel('viewer').classList.add('on');document.body.style.overflow='hidden';vshow()}
function vclose(){const o=vel('viewer');if(o)o.classList.remove('on');document.body.style.overflow='';if(FSEL)fselMode(false);
 const cur=VI>=0&&VL[VI]&&VL[VI].isConnected?VL[VI]:null;VI=-1;
 if(VDIRTY){VDIRTY=false;const ed=[...VED];VED.clear();vrefresh(ed)}  // faces changed in the viewer: the page follows
 if(cur)vspot(cur)}
// after the viewer changed faces: on this page, faces that went (deleted, moved to someone else) and photos the
// person is no longer in fade out where they are; nothing else moves
async function vrefresh(ids){const seg=location.pathname.split('/'),pid=seg[1]==='p'&&/^[0-9]+$/.test(seg[2]||'')?+seg[2]:null,uns=location.pathname==='/unsorted';
 const gone=[];
 for(const id of ids){let j;try{j=await (await fetch('/api/photo/'+id)).json()}catch(e){continue}
  const fs=new Map((j.faces||[]).map(f=>[f.id,f]));
  for(const a of document.querySelectorAll('.face [data-view="'+id+'"]')){const c=a.closest('.face'),f=fs.get(+c.dataset.id);
   if(!f||(pid&&f.pid!==pid)||(uns&&f.pid!=null))gone.push(c)}
  if(pid&&!(j.faces||[]).some(f=>f.pid===pid))for(const a of document.querySelectorAll('[data-view="'+id+'"]'))if(!a.closest('.face'))gone.push(a)}
 dropEls(gone)}
// the photo you were on: on screen (if it isn't), outlined for a moment
function vspot(el){const r=el.getBoundingClientRect(),hh=parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--hh'))||0;
 if(r.top<hh||r.bottom>innerHeight)el.scrollIntoView({block:'center'});
 el.classList.remove('vback');void el.offsetWidth;el.classList.add('vback');setTimeout(()=>el.classList.remove('vback'),1600)}

function vfaces(){vel('vboxes').style.display=VFACES?'':'none';vel('vfbtn').classList.toggle('pri',VFACES)}
function vshow(){const id=VL[VI].dataset.view;const img=vel('vimg');
 // hide the old photo at once: otherwise it stays on screen (with the new photo's face boxes) until the new one loads
 img.style.visibility='hidden';vel('vstage').classList.add('loading');vel('vstage').classList.remove('failed');zreset(vel('vstage'),true);
 img.onload=()=>{if(VL[VI]&&VL[VI].dataset.view===id){img.style.visibility='';vel('vstage').classList.remove('loading')}};
 img.onerror=()=>{if(VL[VI]&&VL[VI].dataset.view===id){vel('vstage').classList.remove('loading');vel('vstage').classList.add('failed')}};
 img.removeAttribute('src');img.src='/img/'+id+'.jpg';vel('vopen').href='/photo/'+id;
 vel('vcount').textContent=(VI+1)+' / '+VL.length;vel('vdate').textContent='';vel('vfile').textContent='';vel('vboxes').innerHTML='';vfaces();
 vel('vdel').style.display='none';fselUpd();vboxes(id);
 for(const k of [VI+1,VI-1,VI+2])if(VL[k])new Image().src='/img/'+VL[k].dataset.view+'.jpg'}  // ready before you get there
// the face boxes: click = open that person, right-click = name / confirm / remove / delete the face
// a face box's colour: named and confirmed (green), named by a guess (amber), a group without a name (white),
// in no group (white, dashed)
function boxKind(pid,named,conf){return !pid?'none':!named?'unnamed':conf?'named':'guess'}
const BOXTIP={named:'Named, confirmed by you',guess:'Named by Whoto’s guess: confirm it if it’s right',unnamed:'A group without a name',none:'Not in any group yet'};
function vboxes(id){fetch('/api/photo/'+id).then(r=>r.json()).then(j=>{if(VL[VI]&&VL[VI].dataset.view!==id)return;
  vel('vdate').textContent=(j.taken||'')+(j.place?' · '+j.place:'');vel('vfile').textContent=j.file;vel('vfile').title=j.path;
  const del=vel('vdel');del.style.display=j.faces.length?'':'none';
  del.textContent=j.faces.length>1?'Delete all '+j.faces.length+' faces':'Delete the face';
  const b=vel('vboxes');b.innerHTML='';for(const f of j.faces){const a=document.createElement('a');a.className='box '+boxKind(f.pid,f.pid&&f.name!=='Unnamed',f.conf);
   a.style.cssText=`left:${f.x1*100}%;top:${f.y1*100}%;width:${(f.x2-f.x1)*100}%;height:${(f.y2-f.y1)*100}%`;
   a.href=f.pid?'/p/'+f.pid:'/unsorted';a.title=BOXTIP[boxKind(f.pid,f.pid&&f.name!=='Unnamed',f.conf)]+' · click to select · right-click for options';
   Object.assign(a.dataset,{fid:f.id,pid:f.pid||'',name:f.pid&&f.name!=='Unnamed'?f.name:'',conf:f.conf?'1':'0'});
   const s=document.createElement('span');s.textContent=(f.name||'?')+(f.conf?' ✓':'');a.appendChild(s);b.appendChild(a)}
  fselUpd()})}
function vstep(d){const j=VI+d;if(j>=0&&j<VL.length){VI=j;vshow();return}
 if(INF&&INF.can(d)){const cur=VL[VI];INF.more(d).then(()=>{VL=[...document.querySelectorAll('[data-view]')];VI=VL.indexOf(cur);
  const k=VI+d;if(VI>=0&&k>=0&&k<VL.length){VI=k;vshow()}});return}
 const pg=document.querySelector('[data-pg="'+(d>0?'next':'prev')+'"]');
 if(pg)location.href=pg.href+'&view='+(d>0?'first':'last')}
document.addEventListener('click',e=>{const a=e.target.closest('[data-view]');if(!a||e.ctrlKey||e.metaKey||e.shiftKey||e.button)return;
 e.preventDefault();e.stopPropagation();vopen([...document.querySelectorAll('[data-view]')].indexOf(a))},true);
document.addEventListener('keydown',e=>{if(VI<0||e.target.tagName==='INPUT')return;
 if(e.key==='ArrowRight'){vstep(1);e.preventDefault()}else if(e.key==='ArrowLeft'){vstep(-1);e.preventDefault()}
 else if(e.key==='Escape'){if(FSEL||fselIds(vel('vstage')).length)fselMode(false);else vclose()}
 else if(e.key==='f'||e.key==='F'){VFACES=!VFACES;vfaces()}
 else if((e.key==='a'||e.key==='A')&&!e.ctrlKey&&!e.metaKey)drawFace(vel('vstage'))
 else if((e.key==='o'||e.key==='O')&&!e.ctrlKey&&!e.metaKey)reveal(VL[VI].dataset.view,vel('vreveal'))
 else if(e.key==='Delete'&&fselIds(vel('vstage')).length)fselDel(false)
 else if(e.key==='Delete'&&vel('vdel').style.display!=='none')delPhotoFaces(VL[VI].dataset.view)
 else if((e.key==='+'||e.key==='=')&&!e.ctrlKey)zstep(vel('vstage'),1.5);else if(e.key==='-'&&!e.ctrlKey)zstep(vel('vstage'),1/1.5)
 else if(e.key==='0'&&!e.ctrlKey)zreset(vel('vstage'))});
// remove every face in a photo (strangers): they aren't used for grouping and don't come back on a rescan
// a group's picture: ✎ shows their clearest faces to pick from; right-click a face: "Use as … picture"
async function setCover(pid,fid,img){const j=await apiq('/api/person/'+pid+'/cover',{face:fid});if(!j)return false;
 (img?[img]:document.querySelectorAll('#pcover')).forEach(e=>e.src='/face/'+fid+'.jpg');
 const t=document.getElementById('toast');t.textContent=j.label;t.style.display='block';clearTimeout(t._t);t._t=setTimeout(()=>{t.style.display='none'},2500);return true}
async function coverPick(pid,el){const img=el.parentNode.querySelector('img');let off=0;
 const m=document.createElement('div');m.className='pmodal';
 m.innerHTML='<div class="pbox cbox"><div class="ptitle">Pick a picture</div><div class="cpick"></div>'+
  '<div class="bar" style="margin:12px 0 0"><span class="muted cinfo"></span><span class="sp" style="flex:1"></span><button class="cmore">More faces</button><button class="ccancel">Cancel</button></div></div>';
 document.body.appendChild(m);const grid=m.querySelector('.cpick'),close=()=>{m.remove();removeEventListener('keydown',key,true)};
 const key=e=>{if(e.key==='Escape'){e.stopImmediatePropagation();close()}};addEventListener('keydown',key,true);
 m.addEventListener('mousedown',e=>{if(e.target===m)close()});m.querySelector('.ccancel').onclick=close;
 const load=async()=>{const j=await (await fetch('/api/person/'+pid+'/faces?n=24&offset='+off)).json();
  m.querySelector('.ptitle').textContent='Pick a picture for '+(j.name==='a group'?'this group':j.name);
  if(!j.ids.length&&off){off=0;return load()}  // past the end: start again from the clearest
  const cur=parseInt(img.src.split('/face/')[1]);
  grid.innerHTML=j.ids.map(i=>`<img src="/face/${i}.jpg" data-f="${i}" class="${i===cur?'cur':''}" title="Use this face">`).join('');
  m.querySelector('.cinfo').textContent=j.total>24?`Faces ${off+1}–${off+j.ids.length} of ${j.total.toLocaleString()} (clearest first)`:'';
  m.querySelector('.cmore').style.display=j.total>24?'':'none'};
 m.querySelector('.cmore').onclick=()=>{off+=24;load()};
 grid.addEventListener('click',async e=>{const f=e.target.closest('[data-f]');if(f&&await setCover(pid,+f.dataset.f,img))close()});
 load()}
// right-click a face on Review faces: use it as the picture
document.addEventListener('contextmenu',e=>{const f=e.target.closest('.faces[data-pid] .face[data-id]');if(!f)return;e.preventDefault();fmenuClose();
 const m=document.createElement('div');m.id='fmenu';m.className='fmenu';m.innerHTML='<div class="fmi" data-a="cover">Use as their picture</div>';
 document.body.appendChild(m);m.style.left=Math.min(e.clientX,innerWidth-m.offsetWidth-8)+'px';m.style.top=Math.min(e.clientY,innerHeight-m.offsetHeight-8)+'px';
 m.addEventListener('click',()=>{fmenuClose();setCover(+f.closest('.faces').dataset.pid,+f.dataset.id)})});
// deleting every face of a group (strangers) is a big step: it always asks first, and goes ahead only on the
// red button (Cancel has the keyboard focus, so a stray Enter cancels)
function delConfirm(title,n,payload,after){const m=document.createElement('div');m.className='pmodal';
 m.innerHTML=`<div class="pbox dbox"><div class="ptitle">${esc(title)}</div>`+
  `<p>These faces are removed from Whoto: they disappear from People, aren't used for grouping, and rescanning `+
  `the photos doesn't bring them back. <b>Your photos are not touched.</b></p>`+
  `<p class="muted">Only for strangers or groups that aren't real people. To keep the faces but drop the group, use <b>Break up group</b> instead. `+
  `↶ Undo can bring them back.</p>`+
  `<div class="bar" style="margin:14px 0 0;justify-content:flex-end"><button class="cno">Cancel</button>`+
  `<button class="dyes">Delete ${n.toLocaleString()} face${n===1?'':'s'}</button></div></div>`;
 document.body.appendChild(m);const yes=m.querySelector('.dyes'),no=m.querySelector('.cno');
 const close=()=>{m.remove();removeEventListener('keydown',key,true)},key=e=>{if(e.key==='Escape'){e.stopImmediatePropagation();close()}};
 addEventListener('keydown',key,true);m.addEventListener('mousedown',e=>{if(e.target===m)close()});no.onclick=close;
 yes.onclick=async()=>{yes.disabled=true;no.disabled=true;yes.textContent='Deleting…';const j=await apiq('/api/faces/delete',Object.assign({expect:n},payload));
  if(!j){close();return}try{sessionStorage.setItem('toast',j.label)}catch(e){}if(j.go)goAway(j.go);else location.reload()};
 setTimeout(()=>no.focus(),0)}
function delGroup(pid,who,n){delConfirm('Delete all '+n.toLocaleString()+' faces of '+who+'?',n,{person:pid})}
// To do: the two counts that take a moment are filled in after the page shows
// Check guesses: one at a time; answers go to the server in order (so Undo takes back the last one); the next
// batch loads in the background while you answer
let CK=null;
function checkInit(person){CK={person,q:[],skip:new Set(),done:new Set(),hist:[],total:0,chain:Promise.resolve(),loading:null};
 try{for(const x of JSON.parse(sessionStorage.getItem('ckskip')||'[]'))CK.skip.add(x)}catch(e){}
 ckLoad().then(ckShow);
 document.addEventListener('keydown',e=>{if(!CK||/INPUT|TEXTAREA|SELECT/.test(e.target.tagName)||e.ctrlKey||e.metaKey||e.altKey||document.querySelector('.pmodal,.pbox'))return;
  const a={y:'yes',n:'no',s:'else',arrowright:'skip',' ':'skip',z:'undo',backspace:'undo'}[e.key.toLowerCase()];if(a){e.preventDefault();ckAct(a)}})}
function ckLoad(){if(CK.loading)return CK.loading;
 const ex=[...CK.skip,...CK.done,...CK.q.map(x=>x.fid)];
 CK.loading=fetch('/api/check',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({person:CK.person,skip:ex,n:30})})
  .then(r=>r.json()).then(j=>{const have=new Set(CK.q.map(x=>x.fid));for(const it of j.items)if(!have.has(it.fid)&&!CK.done.has(it.fid))CK.q.push(it);
   CK.total=j.total;for(const it of CK.q.slice(0,4)){new Image().src='/thumb/'+it.photo+'.jpg'}}).catch(()=>{}).finally(()=>{CK.loading=null;if(!document.querySelector('.ckcard'))ckShow()});
 return CK.loading}
function ckShow(){const el=document.getElementById('ck'),it=CK.q[0];if(CK.q.length<10)ckLoad();
 const left=CK.q.length+Math.max(CK.total-0,0);
 if(!it){el.innerHTML=CK.loading?'<p class="muted">Loading…</p>':'<div class="ftask"><h2 class="fh2">All checked ✓</h2><p class="muted">No guesses left'
   +(CK.skip.size?' (except the '+CK.skip.size.toLocaleString()+' you skipped: <a href="#" onclick="ckUnskip();return false">show them again</a>)':'')+'. '
   +'<a href="/todo">Back to To do</a></p></div>';return}
 const b=it.box,bx=`left:${b[0]*100}%;top:${b[1]*100}%;width:${(b[2]-b[0])*100}%;height:${(b[3]-b[1])*100}%`;
 el.innerHTML=`<div class="ckcard"><div class="ckq">${esc('Is this '+it.name+'?')}</div>
  <div class="ckrow"><div class="ckface"><img src="/face/${it.fid}.jpg" alt=""></div>
  <a class="ckph" href="/photo/${it.photo}" target="_blank" title="Open the photo (new tab)"><img src="/thumb/${it.photo}.jpg" alt=""><i style="${bx}"></i></a></div>
  <div class="ckrefs"><span class="muted">${esc(it.name)}:</span>${it.refs.map(f=>`<img src="/face/${f}.jpg" alt="">`).join('')}</div>
  <div class="ckbtns"><button class="ckyes" onclick="ckAct('yes')"><kbd>Y</kbd>Yes</button><button class="ckno" onclick="ckAct('no')"><kbd>N</kbd>No</button>
  <button onclick="ckAct('else')"><kbd>S</kbd>Someone else…</button><button onclick="ckAct('skip')"><kbd>→</kbd>Skip</button>
  <button onclick="ckAct('undo')"${CK.hist.length?'':' disabled'}><kbd>Z</kbd>Undo</button></div>
  <div class="muted cknum">${(CK.q.length+CK.total).toLocaleString()} left</div></div>`}
function ckSave(){try{sessionStorage.setItem('ckskip',JSON.stringify([...CK.skip].slice(-5000)))}catch(e){}}
function ckUnskip(){CK.skip.clear();ckSave();ckLoad().then(ckShow)}
async function ckAct(a){const it=CK.q[0];
 if(a==='undo'){const h=CK.hist.pop();if(!h)return;
  if(h.skip){CK.skip.delete(h.it.fid);ckSave()}else{CK.chain=CK.chain.then(()=>apiq('/api/undo')).then(j=>{if(!j)return;ntoast(j.msg||'Undone',1500);
   const u=document.getElementById('undo');if(j.next)setUndo(j.next);else if(u)u.hidden=true})}
  CK.done.delete(h.it.fid);CK.q.unshift(h.it);ckShow();return}
 if(!it)return;
 if(a==='skip'){CK.skip.add(it.fid);ckSave();CK.q.shift();CK.hist.push({it,skip:true});ckShow();return}
 let url,body;
 if(a==='yes'){url='/api/faces/confirm';body={ids:[it.fid],person:it.pid}}
 else if(a==='no'){url='/api/faces/remove';body={ids:[it.fid],person:it.pid}}
 else{const p=await pickPerson('Who is it?',{exclude:it.pid});if(!p||CK.q[0]!==it)return;url='/api/faces/assign';body={ids:[it.fid],name:p.name}}
 CK.q.shift();CK.done.add(it.fid);CK.hist.push({it});ckShow();
 CK.chain=CK.chain.then(()=>apiq(url,body)).then(j=>{if(!j){CK.hist=CK.hist.filter(h=>h.it!==it);CK.done.delete(it.fid);CK.q.unshift(it);ckShow();return}
  setUndo(j.label);ntoast(j.label,1400)})}
// Check guesses in bulk: 30 of one person's surest guesses; click the wrong ones, confirm the rest
let BK=null;
async function bulkInit(person){BK={person,items:[],done:new Set(),people:[]};
 try{BK.people=await (await fetch('/api/check/people')).json()}catch(e){}
 if(!BK.person&&BK.people.length)BK.person=BK.people[0][0];bulkPeople();bulkLoad()}
function bulkPeople(){const el=document.getElementById('bkp');
 el.innerHTML='<span class="tlbl">Whose</span>'+BK.people.slice(0,16).map(([id,n,c])=>`<a class="chip${id===BK.person?' on':''}" href="#" onclick="bulkPick(${id});return false">${esc(n)} <span class="muted">${c.toLocaleString()}</span></a>`).join('')}
function bulkPick(id){BK.person=id;const u=new URL(location.href);u.searchParams.set('person',id);history.replaceState(null,'',u);bulkPeople();bulkLoad()}
async function bulkLoad(){const el=document.getElementById('bk');el.innerHTML='<p class="muted">Loading…</p>';
 if(!BK.person){el.innerHTML='<div class="ftask"><h2 class="fh2">All checked ✓</h2><p class="muted">No guesses left. <a href="/todo">Back to To do</a></p></div>';return}
 let j;try{j=await (await fetch('/api/check',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({person:BK.person,sure:1,n:30,skip:[...BK.done]})})).json()}catch(e){el.innerHTML='<p class="muted">Whoto isn’t running.</p>';return}
 BK.items=j.items;
 if(!j.items.length){const nx=BK.people.find(p=>p[0]!==BK.person&&p[2]>0);BK.people=BK.people.filter(p=>p[0]!==BK.person);
  if(nx){bulkPick(nx[0])}else{BK.person=null;bulkPeople();bulkLoad()}return}
 const nm=j.items[0].name;
 el.innerHTML=`<div class="ckcard bkcard"><div class="ckq">${esc(nm)}</div><div class="ckrefs bkrefs"><span class="muted">${esc(nm)}, confirmed:</span>${j.items[0].refs.map(f=>`<img src="/face/${f}.jpg" alt="">`).join('')}</div>
  <div class="bkgrid">${j.items.map(it=>`<div class="bkf" data-fid="${it.fid}" onclick="this.classList.toggle('wrong');bulkCount()" title="Click if this isn’t ${esc(nm)}">
   <img src="/face/${it.fid}.jpg" alt=""><a href="/photo/${it.photo}" target="_blank" onclick="event.stopPropagation()" title="Open the photo (new tab)">↗</a><b>✕</b></div>`).join('')}</div>
  <div class="ckbtns"><button class="ckyes" id="bkgo" onclick="bulkGo()"></button><button onclick="bulkSkip()">Skip these</button></div>
  <div class="muted cknum">${(j.total+j.items.length).toLocaleString()} guesses of ${esc(nm)} left</div></div>`;
 bulkCount()}
function bulkCount(){const w=document.querySelectorAll('.bkf.wrong').length,n=document.querySelectorAll('.bkf').length;
 document.getElementById('bkgo').textContent=w?`Confirm ${n-w}, take off ${w}`:`Confirm all ${n}`}
async function bulkGo(){const fs=[...document.querySelectorAll('.bkf')],no=fs.filter(f=>f.classList.contains('wrong')).map(f=>+f.dataset.fid),yes=fs.filter(f=>!f.classList.contains('wrong')).map(f=>+f.dataset.fid);
 const btn=document.getElementById('bkgo');btn.disabled=true;
 const j=await apiq('/api/faces/review',{person:BK.person,yes,no});if(!j){btn.disabled=false;return}
 for(const f of [...yes,...no])BK.done.add(f);setUndo(j.label);ntoast(j.label,1800);
 const p=BK.people.find(p=>p[0]===BK.person);if(p)p[2]=Math.max(0,p[2]-yes.length-no.length);bulkPeople();bulkLoad()}
function bulkSkip(){for(const f of document.querySelectorAll('.bkf'))BK.done.add(+f.dataset.fid);bulkLoad()}
async function newSeen(b){const n=b.closest('.newnote');n.remove();try{await fetch('/api/autoscan/seen',{method:'POST'})}catch(e){}}
async function todoCounts(){let j;try{j=await (await fetch('/api/todo/counts')).json()}catch(e){return}
 const set=(k,n)=>{const t=document.getElementById('t-'+k);if(!t)return;t.querySelector('.tnum').textContent=n.toLocaleString();t.classList.toggle('done',!n)};
 set('q',j.questions);set('check',j.check);
 const t=document.getElementById('t-check');if(!t)return;
 if(j.people.length){
  const l=document.createElement('div');l.className='tpeople';
  l.innerHTML=j.people.map(([id,n,c])=>`<a href="/check?person=${id}" title="Check only ${esc(n)}’s">${esc(n)} <span class="muted">${c.toLocaleString()}</span></a>`).join('');
  t.querySelector('.ttext').appendChild(l)}}
function updateGroups(){if(confirm('Update groups now?\\n\\nEvery face you haven\\'t confirmed is sorted again. Your names and confirmed faces are kept.\\nUndo can\\'t go back past this step. It can take a minute.'))
 regroup('/todo')}
// Update groups: runs in the background (20 s to a minute); a box shows its steps, then go to `go`
async function regroup(go){const j=await apiq('/api/recluster',{});if(!j)return;
 const m=document.createElement('div');m.className='pmodal';
 m.innerHTML='<div class="pbox dbox"><div class="ptitle">Updating groups …</div><p class="muted rgtext" style="min-height:2.6em"></p>'+
  '<div class="prog" style="width:100%"><i class="rgbar" style="width:6%"></i></div></div>';
 document.body.appendChild(m);const t=m.querySelector('.rgtext'),bar=m.querySelector('.rgbar');let w=6;
 for(;;){await new Promise(r=>setTimeout(r,700));let s;try{s=await (await fetch('/api/folders/status')).json()}catch(e){continue}
  t.textContent=s.text.replace(/^Updating groups · /,'');w=Math.min(95,w+(95-w)*0.04);bar.style.width=w+'%';
  if(s.state!=='running'){try{sessionStorage.setItem('toast',s.text)}catch(e){}if(s.state==='error'){m.remove();toast(s.text);return}
   location.href=go;return}}}
// ⋯ More menu: close it when clicking elsewhere
document.addEventListener('click',e=>{document.querySelectorAll('details.more[open]').forEach(m=>{if(!m.contains(e.target)||e.target.closest('.menu button'))m.open=false})});
// a message that goes away by itself (no Undo: for steps the Undo button doesn't cover)
function ntoast(msg,ms){const e=document.getElementById('toast');e.textContent=msg;e.style.display='block';clearTimeout(e._t);e._t=setTimeout(()=>{e.style.display='none'},ms||4500)}
function afterAdd(msg){if(VI>=0){VDIRTY=true;VED.add(VL[VI].dataset.view);vboxes(VL[VI].dataset.view);ntoast(msg)}else{try{sessionStorage.setItem('toast',msg)}catch(e){}location.reload()}}
// one photo: look again, more closely, for faces the scan missed
async function findFaces(phid,btn){const lbl=btn&&btn.innerHTML;if(btn){btn.disabled=true;btn.textContent='Looking…'}
 const j=await apiq('/api/photo/'+phid+'/findfaces',{});if(btn){btn.disabled=false;btn.innerHTML=lbl}
 if(!j)return;if(j.n)afterAdd(j.label);else ntoast(j.label,6000)}
// add a face by hand: drag a box around it on the photo, then say who it is
function drawFace(st){if(!st||st.querySelector('.drawlayer'))return;
 const L=document.createElement('div');L.className='drawlayer';L.innerHTML='<div class="drawhint">Drag a box around the face · Esc to cancel</div>';st.appendChild(L);
 let sx=0,sy=0,box=null;
 const pos=e=>{const r=st.getBoundingClientRect();return [Math.min(1,Math.max(0,(e.clientX-r.left)/r.width)),Math.min(1,Math.max(0,(e.clientY-r.top)/r.height))]};
 const key=e=>{if(e.key==='Escape'){e.stopImmediatePropagation();end()}},end=()=>{L.remove();removeEventListener('keydown',key,true)};
 addEventListener('keydown',key,true);
 for(const t of ['click','dblclick','contextmenu'])L.addEventListener(t,e=>{e.stopPropagation();if(t!=='click')e.preventDefault()});
 L.addEventListener('pointerdown',e=>{if(e.button!==0)return;e.preventDefault();e.stopPropagation();[sx,sy]=pos(e);
  L.querySelectorAll('.box').forEach(b=>b.remove());box=document.createElement('div');box.className='box drawing';L.appendChild(box);L.setPointerCapture(e.pointerId)});
 L.addEventListener('pointermove',e=>{if(!box)return;const [x,y]=pos(e);
  Object.assign(box.style,{left:Math.min(sx,x)*100+'%',top:Math.min(sy,y)*100+'%',width:Math.abs(x-sx)*100+'%',height:Math.abs(y-sy)*100+'%'})});
 L.addEventListener('pointerup',async e=>{if(!box)return;const [x,y]=pos(e);box=null;
  if(Math.abs(x-sx)<0.008||Math.abs(y-sy)<0.008){L.querySelectorAll('.box').forEach(b=>b.remove());return}
  const p=await pickPerson('Who is this?');if(!p){L.querySelectorAll('.box').forEach(b=>b.remove());return}
  const ph=st.id==='vstage'?VL[VI].dataset.view:st.dataset.id;end();
  const j=await apiq('/api/photo/'+ph+'/addface',{box:[sx,sy,x,y],name:p.name});if(j)afterAdd(j.label)})}
// Folders page: scan in the background and show how far it got
let SCANT=null;
async function scanPoll(){let j;try{j=await (await fetch('/api/folders/status')).json()}catch(e){return}
 const box=document.getElementById('scanjob');if(!box)return;
 if(j.state==='idle'){box.style.display='none';return}
 box.style.display='';box.className='scanjob '+j.state;box.querySelector('.sjtext').textContent=(j.state==='running'&&j.folders.length?j.folders.join(', ')+': ':'')+j.text;
 box.querySelector('.prog i').style.width=(j.total?Math.round(100*j.done/j.total):(j.state==='running'?8:100))+'%';
 box.querySelector('.sjstop').style.display=j.state==='running'?'':'none';
 document.querySelectorAll('.fact button.pri,.addf button,[onclick^="scanFolders"]').forEach(b=>b.disabled=j.state==='running');
 clearTimeout(SCANT);if(j.state==='running')SCANT=setTimeout(scanPoll,1000);
 else if(box.dataset.was==='running'){try{sessionStorage.setItem('toast',j.text)}catch(e){}location.reload()}
 box.dataset.was=j.state}
async function scanFolders(list){const j=await apiq('/api/folders/scan',list?{folders:list}:{});if(j){document.getElementById('scanjob').dataset.was='running';scanPoll()}}
async function putBack(b){  // a backup to put back at the next start (null: cancel that)
 if(b&&!confirm('Put back the backup from '+b.dataset.time+'?\\n\\nEverything you did after it is replaced by the library as it was then. '+
  'The library as it is now is saved as a backup first, so you can come back to it.\\n\\nIt happens the next time Whoto starts.'))return;
 const j=await apiq('/api/backup/putback',b?{name:b.dataset.name}:{cancel:1});if(!j)return;
 try{sessionStorage.setItem('toast',j.msg)}catch(e){}location.reload()}
async function pickFolder(b){b.disabled=true;let j;try{j=await apiq('/api/folders/pick',{})}finally{b.disabled=false}
 if(j&&j.path){document.getElementById('newfolder').value=j.path;addFolder()}}
async function addFolder(){const i=document.getElementById('newfolder');if(!i.value.trim()){i.focus();return}
 const j=await apiq('/api/folders/scan',{path:i.value});if(!j)return;
 if(document.querySelector('.welcome')){location.reload();return}  // the first start: show step 2 with the scan's progress
 i.value='';document.getElementById('scanjob').dataset.was='running';scanPoll()}
async function stopScan(){await apiq('/api/folders/stop',{});scanPoll()}
function fullRescan(n,mins,finder){const m=document.createElement('div');m.className='pmodal';
 m.innerHTML=`<div class="pbox dbox"><div class="ptitle">Full rescan: read all ${n.toLocaleString()} photos again?</div>`+
  `<p>Every photo is read again with the <b>${esc(finder)}</b> face finder, also photos scanned before. It takes about ${mins} minutes; `+
  `you can keep using Whoto, and Stop keeps what's done.</p><ul>`+
  `<li><b>Faces of people you named, and faces you confirmed, keep their names</b>, also if the finder doesn't find them this time.</li>`+
  `<li>Faces you deleted can come back.</li><li>Faces not found again that nobody named go; new faces are added and sorted into groups at the end.</li></ul>`+
  `<p class="muted">A backup of the library is saved first (Folders, Backups). Undo can't undo a rescan.</p>`+
  `<div class="bar" style="margin:14px 0 0;justify-content:flex-end"><button class="cno">Cancel</button><button class="pri dyes">Read all ${n.toLocaleString()} photos again</button></div></div>`;
 document.body.appendChild(m);const close=()=>m.remove();m.addEventListener('mousedown',e=>{if(e.target===m)close()});m.querySelector('.cno').onclick=close;
 m.querySelector('.dyes').onclick=async()=>{close();const j=await apiq('/api/folders/scan',{full:1,expect:n});if(j){document.getElementById('scanjob').dataset.was='running';scanPoll()}}}
function revealFolder(p){apiq('/api/folder/reveal',{path:p})}
function removeFolder(p,n){const m=document.createElement('div');m.className='pmodal';
 m.innerHTML=`<div class="pbox dbox"><div class="ptitle">Take this folder out of Whoto?</div><p><b>${esc(p)}</b></p>`+
  `<p>Its ${n.toLocaleString()} photos and all their faces leave the library, including names and confirmations of those faces. `+
  `<b>The files on disk aren't touched.</b> Adding the folder again later scans it from the start.</p>`+
  `<p class="muted">This can't be undone with ↶ Undo.</p><label>Type <b>remove</b> to confirm<input type="text" autocomplete="off" spellcheck="false"></label>`+
  `<div class="bar" style="margin:14px 0 0;justify-content:flex-end"><button class="cno">Cancel</button><button class="dyes" disabled>Take out ${n.toLocaleString()} photos</button></div></div>`;
 document.body.appendChild(m);const inp=m.querySelector('input'),yes=m.querySelector('.dyes'),close=()=>m.remove();
 m.addEventListener('mousedown',e=>{if(e.target===m)close()});m.querySelector('.cno').onclick=close;
 inp.addEventListener('keydown',e=>{if(e.key==='Escape')close();if(e.key==='Enter'&&!yes.disabled)yes.click()});
 inp.addEventListener('input',()=>{yes.disabled=inp.value.trim().toLowerCase()!=='remove'});
 yes.onclick=async()=>{yes.disabled=true;yes.textContent='Saving a backup first… (about a minute)';const j=await apiq('/api/folders/remove',{path:p,expect:n});close();
  if(j){try{sessionStorage.setItem('toast',j.label)}catch(e){}location.reload()}};setTimeout(()=>inp.focus(),0)}
// Clean up strangers: the selected groups
function selGroups(){return [...document.querySelectorAll('.gcard.sel')]}
function delGroups(){const g=selGroups();if(!g.length)return;const n=g.reduce((a,e)=>a+ +e.dataset.nf,0);
 delConfirm('Delete all '+n.toLocaleString()+' faces of '+g.length+' group'+(g.length>1?'s':'')+'?',n,{persons:g.map(e=>+e.dataset.gid)})}
// To do screens: one key per button (shown on it). Not while typing, in a dialog, or with the photo viewer open.
function todoKeys(map){document.addEventListener('keydown',e=>{
 if(/INPUT|TEXTAREA|SELECT/.test(e.target.tagName)||e.ctrlKey||e.metaKey||e.altKey||document.querySelector('.pmodal')||
  (typeof VI!=='undefined'&&VI>=0))return;
 const k=e.key.toLowerCase(),f=map[k]||(map.num&&/^[1-9]$/.test(k)?()=>map.num(+k):null);if(f){e.preventDefault();f()}})}
function qkey(sel){const b=document.querySelector('.qlist .qcard '+sel);if(b)b.click()}  // pairs: the first question
async function hideAll(b){const ids=JSON.parse(b.dataset.ids),nf=+b.dataset.nf;
 if(!confirm('Hide all '+ids.length.toLocaleString()+' groups in this list ('+nf.toLocaleString()+' faces), on every page?\\n\\n'+
  'They leave People and go to Hidden, where you can bring any of them back. Their faces aren\\'t deleted. ↶ Undo takes this back.'))return;
 const j=await apiq('/api/persons/hide',{ids});if(j){try{sessionStorage.setItem('toast',j.label)}catch(e){}location.reload()}}
async function hideGroups(){const g=selGroups();if(!g.length)return;const j=await apiq('/api/persons/hide',{ids:g.map(e=>+e.dataset.gid)});
 if(j){try{sessionStorage.setItem('toast',j.label)}catch(e){}location.reload()}}
// ---- the photo page: arrows (and the arrow keys) through the photos of the page you came from
document.addEventListener('click',e=>{const a=e.target.closest('a[href^="/photo/"]');if(!a||location.pathname.startsWith('/photo/'))return;
 const ids=[...document.querySelectorAll('[data-view]')].map(x=>x.dataset.view);
 try{if(ids.length)sessionStorage.setItem('plist',JSON.stringify(ids));else sessionStorage.removeItem('plist')}catch(err){}},true);
function photoNav(id){for(const c of document.querySelectorAll('.pstrip a.cur')){const s=c.parentNode;s.scrollLeft=c.offsetLeft-s.offsetLeft-(s.clientWidth-c.offsetWidth)/2}
 let L=[];try{L=JSON.parse(sessionStorage.getItem('plist')||'[]')}catch(e){}
 const i=L.indexOf(String(id));if(i<0||L.length<2)return;
 const go=k=>{if(L[k])location.replace('/photo/'+L[k])};
 document.getElementById('pnav').hidden=false;document.getElementById('ppos').textContent=(i+1).toLocaleString()+' / '+L.length.toLocaleString();
 const pv=document.getElementById('pprev'),nx=document.getElementById('pnext');pv.disabled=i===0;nx.disabled=i===L.length-1;
 pv.onclick=()=>go(i-1);nx.onclick=()=>go(i+1);
 if(L[i+1])new Image().src='/img/'+L[i+1]+'.jpg';
 document.addEventListener('keydown',e=>{if(VI>=0||/INPUT|TEXTAREA|SELECT/.test(e.target.tagName)||e.ctrlKey||e.metaKey||e.altKey)return;
  if(e.key==='ArrowLeft')go(i-1);else if(e.key==='ArrowRight')go(i+1)})}
function ppHover(e,on){const r=e.target.closest('.pperson');if(!r)return;
 const b=document.querySelector('.stage .box[data-fid="'+r.dataset.fid+'"]');if(b)b.classList.toggle('hl',on)}
document.addEventListener('mouseover',e=>ppHover(e,true));document.addEventListener('mouseout',e=>ppHover(e,false));
async function delPhotoFaces(id){const r=await apiq('/api/faces/delete',{photo:+id});if(r)afterFace(r.label)}
// ---- select faces in a photo: click a face (again to unselect). The Delete button then deletes just those;
// right-click: keep the selected ones and delete the rest. Esc clears.
let FSEL=false;
function fstage(){return VI>=0?vel('vstage'):document.querySelector('.stage[data-zoom]')}
function fselIds(st){return st?[...st.querySelectorAll('.box.picked[data-fid]')].map(b=>+b.dataset.fid):[]}
function fdelLabel(all,n){return n?'Delete '+(n===1?'the selected face':'the '+n+' selected faces'):(all>1?'Delete all '+all+' faces':'Delete the face')}
function fselUpd(){const st=fstage(),bar=document.getElementById(VI>=0?'vselbar':'fselbar');
 const all=st?st.querySelectorAll('.box[data-fid]').length:0,n=fselIds(st).length;
 if(bar){bar.innerHTML=n?`<span>${n} of ${all} selected</span><button class="pri" id="fsacc" disabled>✓ Accept Whoto’s names</button><button onclick="fselName()">Name them…</button>`:'';
  if(n)fselNames(st)}
 if(VI>=0){const v=vel('vdel');if(v&&all)v.textContent=fdelLabel(all,n)}
 else{const p=document.getElementById('pdelb');if(p){p.querySelector('b').textContent=fdelLabel(all,n);
  p.querySelector('span').textContent=n?'Removes the faces you picked from Whoto. Undo can bring them back.':p.dataset.all}}}
// what Whoto would call the selected faces: the Accept button says how many it can name, and who
async function fselNames(st){const ids=fselIds(st);let w={};
 try{w=await (await fetch('/api/faces/names',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({ids})})).json()}catch(e){return}
 const b=document.getElementById('fsacc');if(!b||fselIds(st).join()!==ids.join())return;
 const todo=ids.filter(f=>w[f]&&w[f].kind!=='named'),sug=todo.filter(f=>w[f].kind==='suggest').length;
 const who=[...new Set(todo.map(f=>w[f].name))];
 b.disabled=!todo.length;b.textContent=todo.length?`✓ Accept Whoto’s names (${todo.length})`:'✓ Accept Whoto’s names';
 b.title=todo.length?who.join(', ')+(sug?` · ${sug} suggested by Whoto (no name yet)`:''):'Whoto has no name to give these (or they’re confirmed already)';
 b.onclick=async()=>{b.disabled=true;const r=await apiq('/api/faces/accept',{ids});if(r){fselClear();afterFace(r.label)}else b.disabled=false}}
async function fselName(){const st=fstage(),ids=fselIds(st);if(!ids.length)return;
 const p=await pickPerson(ids.length===1?'Who is this?':'Who are these '+ids.length+' faces?');if(!p)return;
 const r=await apiq('/api/faces/assign',{ids,name:p.name});if(r){fselClear();afterFace(r.label)}}
function fselMode(){fselClear()}
function fselClear(){const st=fstage();if(st)st.querySelectorAll('.box.picked').forEach(b=>b.classList.remove('picked'));fselUpd()}
function fdel(ph){if(fselIds(fstage()).length)fselDel(false);else delPhotoFaces(ph)}
async function fselDel(keep){const st=fstage(),ids=fselIds(st);if(!ids.length)return;
 const ph=st.id==='vstage'?VL[VI].dataset.view:st.dataset.id;
 const r=await apiq('/api/faces/delete',keep?{photo:+ph,keep:ids}:{ids:ids});if(r)afterFace(r.label)}
document.addEventListener('click',e=>{const b=e.target.closest('[data-zoom] .box[data-fid]');if(!b||e.button)return;
 e.preventDefault();e.stopPropagation();b.classList.toggle('picked');fselUpd()});
document.addEventListener('keydown',e=>{if(VI>=0||e.target.tagName==='INPUT'||!fstage())return;
 if(e.key==='Escape'&&fselIds(fstage()).length)fselClear();else if(e.key==='Delete'&&fselIds(fstage()).length)fselDel(false)});

// ---- zoom: scroll (or pinch) on a photo to zoom where the pointer is, drag to move around,
// double-click to zoom in there or back out. Zoomed in far enough, the full-size photo is loaded.
function zget(st){return st._z||(st._z={s:1,x:0,y:0,full:false})}
function zclamp(st){const z=zget(st),w=st.offsetWidth,h=st.offsetHeight;  // the photo always covers its own place
 z.x=Math.min(0,Math.max(w*(1-z.s),z.x));z.y=Math.min(0,Math.max(h*(1-z.s),z.y))}
function zapply(st){const z=zget(st);zclamp(st);st.style.transform=z.s>1?`translate(${z.x}px,${z.y}px) scale(${z.s})`:'';
 st.style.setProperty('--vz',z.s);st.classList.toggle('zoomed',z.s>1);
 if(st.id==='vstage')vel('vzoom').textContent=z.s>1?Math.round(z.s*100)+'% · drag to move · 0 or double-click: fit':'';
 if(z.s>1.3&&!z.full)zfull(st)}
function zto(st,s,cx,cy){const z=zget(st);s=Math.max(1,Math.min(12,s));const r=st.getBoundingClientRect();
 const u=(cx-r.left)/z.s,v=(cy-r.top)/z.s;z.x+=(z.s-s)*u;z.y+=(z.s-s)*v;z.s=s;zapply(st)}
function zstep(st,k){const r=st.parentElement.getBoundingClientRect();zto(st,zget(st).s*k,r.left+r.width/2,r.top+r.height/2)}
function zreset(st,newPhoto){if(!st)return;const z=zget(st);z.s=1;z.x=z.y=0;
 if(newPhoto){z.full=false;const im=st.querySelector('img');im.style.width=im.style.height=''}zapply(st)}
function zfull(st){const z=zget(st),im=st.querySelector('img');if(!im.src||im.src.includes('full=1'))return;z.full=true;
 const want=im.src.split('?')[0]+'?full=1',big=new Image();
 big.onload=()=>{if(im.src.split('?')[0]!==want.split('?')[0]||!im.complete)return;
  if(big.naturalWidth<=im.naturalWidth)return;  // the photo isn't any bigger than what's shown
  im.style.width=im.offsetWidth+'px';im.style.height=im.offsetHeight+'px';im.src=want};big.src=want}
let ZDRAG=0;
document.addEventListener('wheel',e=>{let st=e.target.closest('[data-zoom]');if(!st&&VI>=0&&e.target.closest('#viewer .vwrap'))st=vel('vstage');
 if(!st||!st.querySelector('img').complete)return;e.preventDefault();
 zto(st,zget(st).s*Math.exp(-e.deltaY*(e.deltaMode===1?0.06:0.002)),e.clientX,e.clientY)},{passive:false});
document.addEventListener('dblclick',e=>{const st=e.target.closest('[data-zoom]');if(!st||e.target.closest('.box'))return;
 e.preventDefault();if(zget(st).s>1)zreset(st);else zto(st,3,e.clientX,e.clientY)});
document.addEventListener('pointerdown',e=>{const st=e.target.closest('[data-zoom]');if(!st||e.button!==0||zget(st).s<=1)return;
 const z=zget(st),x0=e.clientX,y0=e.clientY,ox=z.x,oy=z.y;let moved=false;e.preventDefault();
 const mv=ev=>{if(!moved&&Math.hypot(ev.clientX-x0,ev.clientY-y0)<4)return;moved=true;st.classList.add('drag');
  z.x=ox+ev.clientX-x0;z.y=oy+ev.clientY-y0;zapply(st)};
 const up=()=>{removeEventListener('pointermove',mv);removeEventListener('pointerup',up);st.classList.remove('drag');if(moved)ZDRAG=Date.now()};
 addEventListener('pointermove',mv);addEventListener('pointerup',up)});
document.addEventListener('dragstart',e=>{if(e.target.closest&&e.target.closest('[data-zoom]'))e.preventDefault()});
// a drag isn't a click (don't open the face under the pointer, don't close the viewer)
document.addEventListener('click',e=>{if(Date.now()-ZDRAG<300){e.preventDefault();e.stopImmediatePropagation()}},true);
// open the photo's folder (File Explorer) with the photo selected; the button says how it went
async function reveal(id,btn){const t=btn.textContent;btn.disabled=true;let j;
 try{j=await (await fetch('/api/photo/'+id+'/reveal',{method:'POST'})).json()}catch(e){j={error:'Whoto isn\\'t running'}}
 btn.textContent=j.error?'✕ '+j.error:'Opened ✓';btn.title=j.error||btn.title;
 setTimeout(()=>{btn.textContent=t;btn.disabled=false},j.error?4000:1500)}
addEventListener('DOMContentLoaded',()=>{const v=new URLSearchParams(location.search).get('view');
 if(v){const n=document.querySelectorAll('[data-view]').length;if(n)vopen(v==='last'?n-1:0)}});

// Backups
async function backupNow(b){b.disabled=true;const t=b.innerHTML;b.textContent='Saving… (a minute)';const j=await apiq('/api/backup',{});b.disabled=false;b.innerHTML=t;
 if(j){try{sessionStorage.setItem('toast',j.label)}catch(e){}location.reload()}}
// Duplicate photos
// ---- Places
const OSM='https://tile.openstreetmap.org/{z}/{x}/{y}.png',OSMC='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>';
async function placesPoll(){let j;try{j=await (await fetch('/api/places/status')).json()}catch(e){return}
 const box=document.getElementById('pljob');if(!box)return;
 box.querySelector('.sjtext').textContent=j.text||'Reading where photos were taken …';
 box.querySelector('.prog i').style.width=(j.total?Math.round(100*j.done/j.total):4)+'%';
 if(j.state==='running')setTimeout(placesPoll,1500);else if(j.state==='done')location.reload();
 else{box.querySelector('.sjstop').style.display='none';if(j.state==='error')box.querySelector('.sjtext').textContent=j.text}}
// the map pictures come from OpenStreetMap; with no internet, the offline map setting (or ?offline=1), a plain map drawn here instead
function mapBase(map,onOff){const t=L.tileLayer(OSM,{maxZoom:19,attribution:OSMC});let ok=false,off=false;
 const go=()=>{if(off||ok)return;off=true;map.removeLayer(t);offlineBase(map);if(onOff)onOff()};
 t.on('tileload',()=>{ok=true});t.on('tileerror',go);
 if(window.MAPOFF||navigator.onLine===false||/[?&]offline=1/.test(location.search))go();else{t.addTo(map);setTimeout(go,8000)}}
const he=s=>String(s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
async function offlineBase(map){const el=map.getContainer(),th=document.documentElement.dataset.theme,
 dark=th?th==='dark':matchMedia('(prefers-color-scheme:dark)').matches;
 el.classList.add('moff');el.style.background=dark?'#15171c':'#d4e3ef';
 map.attributionControl.addAttribution('Offline map: Natural Earth, GeoNames');
 map.createPane('land').style.zIndex=250;const lp=map.createPane('lbls');lp.style.zIndex=450;lp.style.pointerEvents='none';
 let W;try{W=await (await fetch('/lib/world.json')).json()}catch(e){return}
 L.geoJSON(W,{pane:'land',interactive:false,renderer:L.canvas({pane:'land'}),
  style:{color:dark?'#4a4e57':'#b9b5aa',weight:0.8,fillColor:dark?'#2a2d33':'#f2f0ea',fillOpacity:1}}).addTo(map);
 const C=W.features.map(f=>f.properties).filter(p=>p.x!=null).sort((a,b)=>a.r-b.r),lg=L.layerGroup().addTo(map);let seq=0;
 async function labels(){const my=++seq,z=map.getZoom(),b=map.getBounds().pad(0.05);let all=[];
  if(z<=5)for(const p of C)if(p.r<=z+2&&b.contains([p.y,p.x]))all.push([p.n,p.y,p.x,1]);
  if(z>=5){try{const t=await (await fetch('/api/towns?s='+b.getSouth()+'&w='+b.getWest()+'&n='+b.getNorth()+'&e='+b.getEast())).json();
   if(my!==seq)return;all=all.concat(t.map(x=>[x[0],x[1],x[2],0]))}catch(e){}}
  lg.clearLayers();const used=[];
  for(const [n,la,lo,c] of all){const q=map.latLngToContainerPoint([la,lo]),w=n.length*7+16;
   if(used.some(u=>Math.abs(u.x-q.x)<(u.w+w)/2&&Math.abs(u.y-q.y)<18))continue;used.push({x:q.x,y:q.y,w});
   lg.addLayer(L.marker([la,lo],{pane:'lbls',interactive:false,keyboard:false,
    icon:L.divIcon({className:'mlbl'+(c?' mc':''),html:'<span>'+he(n)+'</span>',iconSize:[0,0]})}))}}
 map.on('moveend',labels);labels()}
function miniMap(lat,lon,id){const el=document.getElementById('mini');if(!window.L){el.remove();return}
 const m=L.map(el,{maxZoom:19,zoomControl:false,dragging:false,scrollWheelZoom:false,doubleClickZoom:false,boxZoom:false,keyboard:false,touchZoom:false}).setView([lat,lon],12);
 mapBase(m,()=>m.setView([lat,lon],5));
 L.circleMarker([lat,lon],{radius:8,color:'#fff',weight:3,fillColor:'#2f6fed',fillOpacity:1}).addTo(m);
 m.on('click',()=>{location.href='/places?photo='+id})}
function placesMap(){const D=window.PLACESDATA,grid=document.getElementById('mphotos'),lbl=document.getElementById('mvis'),btn=document.getElementById('mmore');
 let vis=D.pts,shown=0;
 function more(){const add=vis.slice(shown,shown+120);
  grid.insertAdjacentHTML('beforeend',add.map(p=>'<a href="/photo/'+p[0]+'" data-view="'+p[0]+'"><img loading="lazy" src="/thumb/'+p[0]+'.jpg"></a>').join(''));
  shown+=add.length;btn.style.display=shown<vis.length?'':'none'}
 function show(list,what){vis=list;shown=0;grid.innerHTML='';
  lbl.textContent=list.length?list.length.toLocaleString()+' photo'+(list.length>1?'s':'')+' '+what:'No photos here. Zoom out or move the map.';more()}
 btn.onclick=more;
 if(!window.L||!L.markerClusterGroup){document.getElementById('map').innerHTML='<p class="muted" style="padding:20px">The map could not be loaded: Whoto downloads it once, when there is internet. The photos with a location are below.</p>';
  show(D.pts,'with a location');return}
 const map=L.map('map',{worldCopyJump:true,maxZoom:19,maxBounds:[[-85,-540],[85,540]],maxBoundsViscosity:1});
 const minZ=()=>{const h=map.getContainer().clientHeight;if(h)map.setMinZoom(Math.max(1,Math.ceil(Math.log2(h/256))))};minZ();map.on('resize',minZ);
 mapBase(map);
 const pin=(id,n)=>L.divIcon({className:'mpin',html:'<img src="/thumb/'+id+'.jpg" alt="">'+(n>1?'<b>'+n.toLocaleString()+'</b>':''),iconSize:[50,50],iconAnchor:[25,25]});
 const cl=L.markerClusterGroup({showCoverageOnHover:false,maxClusterRadius:70,chunkedLoading:true,spiderfyDistanceMultiplier:2.4,
  iconCreateFunction:c=>{let b=null;for(const m of c.getAllChildMarkers())if(!b||m.k<b.k)b=m;return pin(b.pid,c.getChildCount())}});  // the newest photo shows
 cl.addLayers(D.pts.map((p,k)=>{const m=L.marker([p[1],p[2]],{icon:pin(p[0],1),title:''});m.pid=p[0];m.k=k;
  m.on('click',()=>{const a=grid.querySelector('[data-view="'+p[0]+'"]');if(a)a.click();else location.href='/photo/'+p[0]});return m}));
 map.addLayer(cl);
 function inView(){const b=map.getBounds(),w=b.getWest(),e=b.getEast(),s=b.getSouth(),n=b.getNorth();
  return D.pts.filter(p=>{if(p[1]<s||p[1]>n)return false;if(e-w>=360)return true;let x=p[2];while(x<w)x+=360;while(x>w+360)x-=360;return x<=e})}
 map.on('moveend',()=>show(inView(),'in this part of the map'));
 const el=document.getElementById('map'),fit=()=>{if(D.focus)map.setView(D.focus,16);else if(D.box)map.fitBounds([[D.box[0],D.box[1]],[D.box[2],D.box[3]]],{maxZoom:14,padding:[30,30]});else map.fitBounds(L.latLngBounds(D.pts.map(p=>[p[1],p[2]])),{maxZoom:13,padding:[30,30]})};
 if(el.clientWidth)fit();else{map.setView([20,0],2);const ro=new ResizeObserver(()=>{if(el.clientWidth){ro.disconnect();map.invalidateSize();minZ();fit()}});ro.observe(el)}}  // not laid out yet: fit once it is
async function copiesPoll(){let j;try{j=await (await fetch('/api/copies/status')).json()}catch(e){return}
 const box=document.getElementById('cpjob');if(!box)return;
 box.querySelector('.sjtext').textContent=j.text||'Looking for copies …';
 box.querySelector('.prog i').style.width=(j.total?Math.round(100*j.done/j.total):4)+'%';
 if(j.state==='running')setTimeout(copiesPoll,1000);else if(j.state==='done')location.reload();else box.querySelector('.sjstop').style.display='none'}
async function todoCopies(){let j;try{j=await (await fetch('/api/copies/count')).json()}catch(e){return}
 const t=document.getElementById('t-copies');if(!t)return;
 if(j.n==null){setTimeout(todoCopies,2500);return}
 t.querySelector('.tnum').textContent=j.n.toLocaleString();t.classList.toggle('done',!j.n)}
function ckeep(r){r.closest('.cset').querySelectorAll('.ctile').forEach(t=>{const k=t.dataset.id===r.value;t.classList.toggle('keep',k);
 const w=t.querySelector('.cwhat');w.textContent=k?'Keep this one':w.dataset.what})}
function csetGone(s){s.remove();if(!document.querySelector('.cset'))location.reload()}
async function leaveOut(sets){sets=sets.filter(s=>s.querySelector('input:checked'));if(!sets.length)return;
 const body=sets.map(s=>{const k=+s.querySelector('input:checked').value;return {keep:k,drop:[...s.querySelectorAll('.ctile')].map(t=>+t.dataset.id).filter(i=>i!==k)}});
 const n=body.reduce((a,s)=>a+s.drop.length,0);
 if(sets.length>1&&!confirm('Leave out '+n.toLocaleString()+' copies?\\n\\nIn each set the photo marked Keep stays, and names move to it. The copies leave Whoto and later scans skip them. Your files are not touched.\\n\\nUndo can bring them back.'))return;
 if(sets.length>1)toast('Leaving out copies… (saves a backup first, can take a minute)');
 const j=await apiq('/api/copies/leaveout',{sets:body});if(!j)return;
 if(sets.length>1){try{sessionStorage.setItem('toast',j.label)}catch(e){}location.reload();return}
 ntoast(j.label);csetGone(sets[0])}
async function notCopies(s){const j=await apiq('/api/copies/notcopies',{photos:[...s.querySelectorAll('.ctile')].map(t=>+t.dataset.id)});if(j){ntoast(j.label);csetGone(s)}}
async function unleave(b){const r=b.closest('.frow');const j=await apiq('/api/copies/bringback',{path:r.dataset.path});if(j){ntoast(j.label);r.remove()}}
// Export: one folder per person (or just a list)
function exportDlg(pids,who){const m=document.createElement('div');m.className='pmodal';let busy=false,last='';
 try{last=localStorage.getItem('exportPath')||''}catch(e){}
 m.innerHTML=`<div class="pbox ebox"><div class="ptitle">Export ${esc(who)}</div><p class="muted ecount">Counting…</p>`+
  `<label class="elbl">Folder to put them in<input type="text" class="epath" placeholder="for example D:&#92;People" autocomplete="off" spellcheck="false"></label>`+
  `<div class="emodes"><label><input type="radio" name="em" value="copy" checked><span><b>Copy the photos</b><i>A folder per person with copies of their photos. Takes as much space as the photos.</i></span></label>`+
  `<label><input type="radio" name="em" value="hardlink"><span><b>Link the photos (no extra space)</b><i>Looks the same as copies but takes no space. Only works on the same drive as your photos.</i></span></label>`+
  `<label><input type="radio" name="em" value="csv"><span><b>Just a list</b><i>people.csv: every person and their photos, to open in Excel.</i></span></label></div>`+
  `<p class="muted" style="font-size:13px;margin:6px 0 0">Your photos aren't moved or changed. Exporting again only adds what's new.</p>`+
  `<div class="ejob" style="display:none"><div class="sjtext"></div><div class="prog"><i></i></div></div>`+
  `<div class="bar" style="margin:14px 0 0;justify-content:flex-end"><button class="cno">Close</button><button class="ereveal" style="display:none">Show in folder</button>`+
  `<button class="estop" style="display:none">Stop</button><button class="pri eyes">Export</button></div></div>`;
 document.body.appendChild(m);const q=x=>m.querySelector(x);q('.epath').value=last;
 const close=()=>{m.remove();removeEventListener('keydown',key,true)},key=e=>{if(e.key==='Escape'&&!busy){e.stopImmediatePropagation();close()}};
 addEventListener('keydown',key,true);m.addEventListener('mousedown',e=>{if(e.target===m&&!busy)close()});q('.cno').onclick=close;
 fetch('/api/export/count'+(pids?'?persons='+pids.join(','):'')).then(r=>r.json()).then(c=>{q('.ecount').textContent=
  c.people.toLocaleString()+(c.people===1?' person':' people')+' · '+c.photos.toLocaleString()+(c.people>1?' photos in all (a photo of 3 people goes in all 3 folders)':' photos')+' · '+(c.bytes/1e9).toFixed(1)+' GB as copies'});
 q('.epath').addEventListener('keydown',e=>{if(e.key==='Enter')q('.eyes').click()});
 const poll=async()=>{let j;try{j=await (await fetch('/api/export/status')).json()}catch(e){setTimeout(poll,1500);return}
  q('.ejob').style.display='';const t=q('.ejob .sjtext');t.textContent=j.text;t.classList.toggle('warn',j.state==='error');
  q('.ejob .prog i').style.width=(j.total?Math.round(100*j.done/j.total):(j.state==='running'?3:100))+'%';
  if(j.state==='running'){setTimeout(poll,700);return}
  busy=false;q('.estop').style.display='none';const y=q('.eyes');y.style.display='';y.disabled=false;y.textContent='Export again';
  if(j.state!=='error')q('.ereveal').style.display=''};
 q('.estop').onclick=()=>apiq('/api/export/stop',{});q('.ereveal').onclick=()=>apiq('/api/export/reveal',{});
 q('.eyes').onclick=async()=>{const path=q('.epath').value.trim();if(!path){q('.epath').focus();return}
  const y=q('.eyes');y.disabled=true;const j=await apiq('/api/export',{path,mode:q('input[name=em]:checked').value,persons:pids});
  if(!j){y.disabled=false;return}try{localStorage.setItem('exportPath',path)}catch(e){}
  busy=true;y.style.display='none';q('.estop').style.display='';q('.ereveal').style.display='none';poll()};
 setTimeout(()=>q('.epath').focus(),0)}
"""


def create_app(db_path, models_dir=None):
    from flask import Flask, Response, abort, g, jsonify, redirect, request, send_file
    from markupsafe import escape

    models_dir = models_dir or str(APP_DIR / "models")
    app = Flask(__name__)

    # Only this computer's own Whoto pages may talk to Whoto. Whoto listens on 127.0.0.1, but every web page
    # open in the same browser can still send requests there:
    #  - Host: a site that points its own name at 127.0.0.1 ("DNS rebinding") could read your photos and
    #    names as if they were its own. Its name is in the Host header: only 127.0.0.1 / localhost pass.
    #  - Origin: another site's page could send changes (delete faces, export, take out a folder) without
    #    ever seeing the answer. Browsers say which page sent a POST: only Whoto's own pages pass.
    from urllib.parse import urlsplit
    LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}

    def _where(netloc):  # "127.0.0.1:8765" -> ("127.0.0.1", 8765)
        try:
            u = urlsplit("//" + (netloc or ""))
            return (u.hostname or "").lower(), u.port or 80
        except ValueError:
            return "", 0

    @app.before_request
    def only_this_computer():
        host, port = _where(request.host)
        if host not in LOCAL_HOSTS:
            abort(403)
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            origin = request.headers.get("Origin")
            if origin is not None:  # browsers send it with every POST (tools like curl leave it out)
                ohost, oport = _where(urlsplit(origin).netloc) if origin.startswith("http") else ("", 0)
                if ohost not in LOCAL_HOSTS or oport != port:
                    abort(403)
            elif request.headers.get("Sec-Fetch-Site", "same-origin") not in ("same-origin", "none"):
                abort(403)

    cache = APP_DIR / "cache"
    cache.mkdir(parents=True, exist_ok=True)
    with closing(open_db(db_path)) as d0:
        lib_tag = d0.execute("SELECT v FROM meta WHERE k='library_id'").fetchone()[0]
    for old in cache.glob("*_*.jpg"):  # older versions named thumbnails by photo number: remove those
        if old.stem.replace("_", "").isdigit():
            old.unlink(missing_ok=True)

    import queue
    import threading
    pool = queue.SimpleQueue()  # connections are reused: opening one each time costs ~10 ms per image

    def db():
        if "db" not in g:
            try:
                g.db = pool.get_nowait()
            except queue.Empty:
                g.db = connect_db(db_path)
        return g.db

    @app.teardown_appcontext
    def _close(_):
        d = g.pop("db", None)
        if d:
            try:
                if d.in_transaction:  # an action failed halfway: don't keep its changes (or its lock)
                    d.rollback()
                pool.put(d)
            except sqlite3.Error:
                d.close()

    # Results that take a while to work out are kept until the library changes. data_version
    # changes whenever any other connection commits (this app's own actions, a scan, a re-group).
    watch, wlock, memos = connect_db(db_path), threading.Lock(), {}

    def memo(key, make):
        with wlock:
            ver = watch.execute("PRAGMA data_version").fetchone()[0]
        hit = memos.get(key)
        if hit and hit[0] == ver:
            return hit[1]
        val = make()
        if len(memos) > 300:
            memos.clear()
        memos[key] = (ver, val)
        return val

    def state(d):
        """face_state of every face (person, confirmed, not_person, auto), aligned with face_data."""
        return memo("state", lambda: face_state(d, face_data(d)["ids"], with_auto=True))

    pmeta = {}

    def photo_order(d):
        """Every photo id (sorted) and its place when sorted newest first (undated last).
        Counting or sorting photos in the database is slow, and photos only change in a scan."""
        key = (d.execute("SELECT IFNULL(MAX(id), 0) FROM photos").fetchone()[0],
               (d.execute("SELECT v FROM meta WHERE k='photos_version'").fetchone() or [0])[0])
        if pmeta.get("v", {}).get("key") != key:
            cur = d.cursor()
            cur.row_factory = None
            rows = cur.execute("SELECT id, taken, error IS NULL FROM photos ORDER BY id").fetchall()
            ids = np.array([r[0] for r in rows], np.int64)
            o = sorted(range(len(rows)), key=lambda i: (rows[i][1] is None, rows[i][1] or "", rows[i][0]))
            undated = sum(1 for r in rows if r[1] is None)
            dated = o[:len(o) - undated][::-1] + o[len(o) - undated:][::-1]  # newest first, then undated (newest id first)
            rank = np.empty(len(ids), np.int64)
            rank[np.array(dated, np.int64)] = np.arange(len(ids))
            pmeta["v"] = dict(key=key, ids=ids, rank=rank, taken={r[0]: r[1] for r in rows},
                              bytime=sorted((r[1], r[0]) for r in rows if r[1] is not None),  # for the Calendar
                              good=np.array([r[0] for r in rows if r[2]], np.int64))  # photos that could be read
        return pmeta["v"]

    def page(title, body, nav=""):
        d = db()
        nphotos = len(photo_order(d)["ids"])
        nfaces = memo("nfaces", lambda: d.execute("SELECT COUNT(*) FROM faces").fetchone()[0])
        tabs = [("people", "/", "People", "people"), ("photos", "/photos", "Photos", "image"), ("together", "/together", "Photos together", "venn"),
                ("calendar", "/calendar", "Calendar", "calendar"),
                ("places", "/places", "Places", "map"), ("peoplemap", "/peoplemap", "Family", "network"), ("todo", "/todo", "To do", "todo"),
                ("settings", "/settings", "Settings", "sliders")]
        nav = {"hidden": "people", "folders": "settings"}.get(nav, nav)  # where they live now
        if nav in ("suggest", "unsorted", "strangers", "copies"):  # the To do jobs: show where you came from
            nav = "todo"
            body = '<a class="crumb" href="/todo">← To do</a>' + body
        navh = "".join(f'<a href="{u}" class="{"on" if nav == k else ""}">{ic(i, 20)}<span>{t}</span></a>' for k, u, t, i in tabs)
        people_js = memo("people_js", lambda: json.dumps(memo("named", lambda: named_people(d)), ensure_ascii=False).replace("</", "<\\/"))
        last = d.execute("SELECT label FROM undo ORDER BY id DESC LIMIT 1").fetchone()
        undo_btn = (f'<button id="undo" class="undo" onclick="undo()" title="Undo: {escape(last["label"])} (Ctrl+Z)">'
                    f'{ic("undo", 16)}<span>Undo</span><span class="ulbl">{escape(last["label"])}</span></button>' if last else
                    f'<button id="undo" class="undo" onclick="undo()" hidden>{ic("undo", 16)}<span>Undo</span><span class="ulbl"></span></button>')
        zh, th = lang() == "zh", theme()
        return (f'<!doctype html><html lang="{"zh-CN" if zh else "en"}"' + (f' data-theme="{th}"' if th != "auto" else "") + '><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
                + (f'<script src="/i18n/zh.js?v={I18N_V}"></script>' if zh else "")
                + f'<title>{escape(title)} · Whoto</title><style>{CSS_T[th]}</style><script>{JS}</script>'
                + ('<script>MAPOFF=1</script>' if memo("mapoff", lambda: map_offline(d)) else "")
                + '</head><body>'
                f'<aside class="side"><a class="logo" href="/"><span class="lg"></span>Whoto</a><nav>{navh}</nav>'
                f'<div class="sfoot">{nphotos:,} photos<br>{nfaces:,} faces<br><span>Everything stays on this computer</span></div></aside>'
                f'<div class="app"><header>'
                f'<input id="find" type="search" placeholder="Find a person, date or place…" title="A name, a year (2015), a month (March 2015, 2015-03, 2015年3月), a day, or a place" autocomplete="off" spellcheck="false"><kbd class="fk">/</kbd>'
                f'<div class="sp"></div>{undo_btn}'
                f'</header>'
                f'<main>{body}</main></div><div id="toast" class="toast"></div>'
                f'<script>PEOPLE=Promise.resolve({people_js})</script>'
                f'</body></html>')

    PER_CHOICES = {"groups": (60, 120, 300, 600), "people": (120, 240, 600, 1200), "photos": (100, 200, 500, 1000),
                   "faces": (100, 300, 600, 1000, 2000)}
    PER_DEFAULT = {"groups": 120, "people": 240, "photos": 200, "faces": 300}

    def per_arg(kind):
        """How many to show per page: picked in the 'Show N per page' menu, kept in a cookie. Photos and People load as you
        scroll, so they always fetch the same amount at a time."""
        if kind in ("photos", "people"):
            return PER_DEFAULT[kind]
        try:
            n = int(request.cookies.get("per_" + kind, ""))
        except ValueError:
            n = 0
        return n if n in PER_CHOICES[kind] else PER_DEFAULT[kind]

    def per_select(kind, per, total=None):
        if total is not None and total <= PER_CHOICES[kind][0]:
            return ""
        opts = "".join(f'<option value="{n}"{" selected" if n == per else ""}>{n:,}</option>' for n in PER_CHOICES[kind])
        return (f'<label class="persel muted">Show <select onchange="setPer(\'{kind}\',this.value)" '
                f'title="How many to show on each page">{opts}</select> per page</label>')

    def pager(pg, total, per, base, kind=None):
        pages = max(1, (total + per - 1) // per)
        ps = per_select(kind, per, total) if kind and kind not in ("photos", "people") else ""  # those load as you scroll
        if pages == 1:
            return f'<div class="pager">{ps}</div>' if ps else ""
        sep = "&" if "?" in base else "?"
        prev = f'<a class="btn" data-pg="prev" href="{base}{sep}page={pg - 1}">← Prev</a>' if pg > 1 else ""
        nxt = f'<a class="btn" data-pg="next" href="{base}{sep}page={pg + 1}">Next →</a>' if pg < pages else ""
        # photos and people load more as you scroll (the links stay for the viewer, and if that fails)
        inf = (' data-inf="1"' if kind in ("photos", "people") else "") + (f' data-offset="{(pg - 1) * per}"' if kind == "people" else "")
        return (f'<div class="pager"{inf}>{prev}<span class="muted pgn">Page {pg} of {pages}</span>{nxt}{ps}'
                + ('<span class="infmsg muted"></span>' if inf else "") + '</div>')

    MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August",
              "September", "October", "November", "December"]

    def month_of(r):
        t = r["taken"] or ""
        return t[:7] if len(t) >= 7 and t[:4].isdigit() and t[5:7].isdigit() and 1 <= int(t[5:7]) <= 12 else ""

    def by_time(phs):
        """?sort=old: oldest first (photos without a date stay at the end)."""
        old = request.args.get("sort") == "old"
        if old:
            phs = [r for r in phs if month_of(r)][::-1] + [r for r in phs if not month_of(r)]  # no (or a broken) date
        return phs, old

    SHOWS = (("", "All photos"), ("people", "With people"), ("named", "With people you named"))

    def show_arg():
        s_ = request.args.get("show", "")
        return s_ if s_ in ("people", "named") else ""

    def show_sql(show, a):
        """SQL that keeps only the photos (table alias a) with people, or with people you named."""
        if show == "people":
            return f" AND {a}.nfaces > 0"
        if show == "named":
            return (f" AND EXISTS(SELECT 1 FROM faces sf JOIN persons sq ON sq.id=sf.person_id "
                    f"WHERE sf.photo_id={a}.id AND sq.name IS NOT NULL)")
        return ""

    def show_tabs(base, show, extra=""):
        return ('<div class="tabs"><span class="tlbl">Show</span>'
                + "".join(f'<a href="{base}{"?show=" + k if k else ""}" class="{"on" if k == show else ""}">{t}</a>' for k, t in SHOWS)
                + f'{extra}</div>')

    def photo_grid(phs, pg, per, base, old):
        """One page of photos with a heading for each month, a newest/oldest switch and a
        'jump to a year' menu. base: the page's URL without sort/page."""
        rows = phs[(pg - 1) * per: pg * per]
        sep = "&" if "?" in base else "?"
        months = {}
        for r in phs:
            m = month_of(r)
            months[m] = months.get(m, 0) + 1
        out, last, ys = [], None, set()
        for r in rows:
            m = month_of(r)
            if m != last:
                label = f"{MONTHS[int(m[5:7]) - 1]} {m[:4]}" if m else "No date"
                y_ = m[:4] if m else "nodate"
                if y_ not in ys:  # where "Jump to" lands (not the heading itself: it sticks to the top)
                    out.append(f'<div class="yanchor" id="y{y_}"></div>')
                ys.add(y_)
                out.append(f'<div class="month">{label} <span class="muted">· {months[m]:,} photo{"s" if months[m] != 1 else ""}</span></div>')
                last = m
            out.append(f'<a href="/photo/{r["id"]}" data-view="{r["id"]}" title="{escape(r["taken"] or "No date")}">'
                       f'<img loading="lazy" src="/thumb/{r["id"]}.jpg"></a>')
        sbase = base + (f"{sep}sort=old" if old else "")
        year = lambda r: r["taken"][:4] if month_of(r) else "No date"
        years = {}  # year -> the page its first photo is on
        for i, r in enumerate(phs):
            years.setdefault(year(r), i // per + 1)
        jump = ""
        if len(years) > 1:
            now = year(rows[0]) if rows else None
            ss = "&" if "?" in sbase else "?"
            opts = "".join(f'<option value="{sbase}{ss}page={p_}#y{y if y != "No date" else "nodate"}"{" selected" if y == now else ""}>{y}</option>'
                           for y, p_ in years.items())
            jump = (f'<select class="jump" data-pg="{pg}" onchange="jumpTo(this)" title="Jump to a year">'
                    f'<option value="" disabled>Jump to…</option>{opts}</select>')
        sw = (f'<div class="tabs sortsw"><span class="tlbl">Sort</span><a href="{base}" class="{"" if old else "on"}">Newest first</a>'
              f'<a href="{base}{sep}sort=old" class="{"on" if old else ""}">Oldest first</a>{jump}</div>')
        return sw + f'<div class="photos">{"".join(out)}</div>' + pager(pg, len(phs), per, sbase, "photos")

    def pg_arg():
        try:
            return max(1, int(request.args.get("page", 1)))
        except ValueError:
            return 1

    def people_summary(d):
        """Every person with faces: {id, name, hidden, np (photos), nd (days, from photo dates), cover (face id)}.
        Counts and cover faces come from the face cache: reading them from the database means
        reading every face row, which takes seconds on a big library."""
        fd = face_data(d)
        person, conf = state(d)[:2]
        m = np.nonzero(person >= 0)[0]
        pp = np.unique(np.stack([person[m], fd["photo"][m]], 1), axis=0)[:, 0] if len(m) else np.zeros(0, np.int64)
        nphotos = dict(zip(*[a.tolist() for a in np.unique(pp, return_counts=True)]))
        # on how many different days (photos without a date don't count)
        day, tk = {}, {}
        for pid, t in d.execute("SELECT id, substr(taken, 1, 10) FROM photos WHERE taken IS NOT NULL"):
            day[pid] = day.setdefault(("d", t), len(day))
            tk[pid] = t
        last = {}  # the day each person was last in a photo
        if len(m):
            pd = np.unique(np.stack([person[m], fd["photo"][m]], 1), axis=0)
            for pr, ph in pd.tolist():
                t = tk.get(ph)
                if t and t[:4].isdigit() and t > last.get(pr, ""):
                    last[pr] = t
            dd = np.array([day.get(int(p), -1) for p in pd[:, 1].tolist()], np.int64)
            pd = np.unique(np.stack([pd[:, 0], dd], 1)[dd >= 0], axis=0)
            ndays = dict(zip(*[a.tolist() for a in np.unique(pd[:, 0], return_counts=True)]))
        else:
            ndays = {}
        quality = fd["score"][m] * np.minimum(fd["px"][m], 160)
        side = side_faces(d, fd["ids"][m])
        o = m[np.lexsort((-quality, -conf[m], side, person[m]))]  # per person: not side-on, confirmed, clearest first
        first = np.ones(len(o), bool)
        first[1:] = person[o[1:]] != person[o[:-1]]
        cover = dict(zip(person[o[first]].tolist(), fd["ids"][o[first]].tolist()))
        cover.update(chosen_covers(d))
        return [dict(id=r["id"], name=r["name"], hidden=r["hidden"], np=nphotos[r["id"]], nd=ndays.get(r["id"], 0), cover=cover[r["id"]],
                     fav=r["fav"] or 0, last=last.get(r["id"], ""))
                for r in d.execute("SELECT id, name, hidden, fav FROM persons") if r["id"] in nphotos]

    covers = {}  # person id -> face shown next to their name (kept while it is still theirs)

    def chosen_covers(d):
        """Pictures picked with ↻, while that face is still in the group."""
        return {r[0]: r[1] for r in d.execute(
            "SELECT p.id, p.cover FROM persons p JOIN faces f ON f.id=p.cover AND f.person_id=p.id")}

    def named_people(d):
        """Named people for the name boxes' suggestions, most photos first. Built into every page
        (so typing never waits behind the page's thumbnails) and served by /api/people.
        n counts photos (a person can be in a photo twice: a mirror, a collage)."""
        # counted from the face cache: in the database this reads every named face (2 s on a big library)
        names = {r[0]: (r[1], r[2]) for r in d.execute("SELECT id, name, hidden FROM persons WHERE name IS NOT NULL")}
        fd, person = face_data(d), state(d)[0]
        m = np.isin(person, list(names))
        pp = np.unique(np.stack([person[m], fd["photo"][m]], 1), axis=0)[:, 0] if m.any() else np.zeros(0, np.int64)
        up, cnt = np.unique(pp, return_counts=True)
        rows = sorted(((p, names[p][0], names[p][1], n) for p, n in zip(up.tolist(), cnt.tolist())), key=lambda r: (-r[3], r[0]))
        have = {r[0]: r[1] for r in _in(d, "SELECT id, person_id FROM faces WHERE id IN (?)",
                                        [covers[r[0]] for r in rows if r[0] in covers])}
        for p, f in chosen_covers(d).items():
            covers[p] = f
            have[f] = p
        for r in rows:
            if have.get(covers.get(r[0])) != r[0]:  # new person, or their cover face moved: pick again
                covers[r[0]] = d.execute("SELECT id FROM faces WHERE person_id=? ORDER BY IFNULL(turn,9)<?, pinned DESC, "
                                         "score*MIN(px,160) DESC LIMIT 1", (r[0], SIDE_TURN)).fetchone()[0]
        return [dict(id=r[0], name=r[1], hidden=r[2], n=r[3], cover=covers[r[0]]) for r in rows]

    @app.route("/api/people")
    def api_people():
        return jsonify(named_people(db()))

    @app.route("/")
    def home():
        hidden = 1 if request.args.get("hidden") else 0
        pg, per = pg_arg(), per_arg("people")
        import calendar as _cal
        people = [r for r in memo("people", lambda: people_summary(db())) if r["hidden"] == hidden]
        srt = request.args.get("sort") or request.cookies.get("people_sort", "")
        srt = srt if srt in ("most", "az", "recent") else "most"
        people.sort(key=lambda r: -r["np"])
        if srt == "az":
            people.sort(key=lambda r: (r["name"] or "").casefold())
        elif srt == "recent":
            people.sort(key=lambda r: r["last"], reverse=True)
        people.sort(key=lambda r: (r["name"] is None, not (r["name"] and r["fav"])))  # favourites, then named, then the rest
        total = len(people)
        st = request.args.get("start", "")
        start = int(st) if st.isdigit() else (pg - 1) * per
        pg = start // per + 1
        rows = people[start: start + per]
        sec = lambda r: "fav" if r["name"] and r["fav"] else "named" if r["name"] else "unnamed"
        cnt = {}
        for r in people:
            cnt[sec(r)] = cnt.get(sec(r), 0) + 1
        nnamed = cnt.get("fav", 0) + cnt.get("named", 0)
        seen = lambda t: f"{_cal.month_abbr[int(t[5:7])]} {t[:4]}" if len(t) >= 7 and t[5:7].isdigit() and 1 <= int(t[5:7]) <= 12 else ""
        out, last = [], None
        for r in rows:
            named, k = bool(r["name"]), sec(r)
            if k != last:  # a heading where favourites, named people and unnamed groups start
                out.append(f'<div class="gsec" data-sec="{k}">{ {"fav": "★ Favourites", "named": "Named", "unnamed": "Not named yet"}[k]} '
                           f'<span class="muted gn">{cnt[k]:,}</span>'
                           + ('<span class="muted gsub">click one to name it, or hide strangers</span>' if k == "unnamed" else "") + '</div>')
                last = k
            sub = f'{r["np"]:,} photos' + (f' · {seen(r["last"])}' if srt == "recent" and seen(r["last"]) else "")
            out.append(
                f'<div class="pcw" data-pid="{r["id"]}" data-sec="{k}" data-name="{escape(r["name"] or "")}">'
                f'<a class="pcard {"" if named else "unnamed"}" href="/p/{r["id"]}"><img loading="lazy" src="/face/{r["cover"]}.jpg">'
                f'<div class="n">{escape(r["name"] or "Add a name")}</div><div class="c">{sub}</div></a>'
                f'<button class="cb fav{" on" if r["fav"] else ""}" title="{"Favourite: shown first. Click to remove" if r["fav"] else "Make a favourite: shown first"}" '
                f'onclick="favToggle({r["id"]},this)"{"" if named else " hidden"}>★</button>'
                f'<button class="cb shuf" title="Change picture…" onclick="coverPick({r["id"]},this)">{ic("together", 15)}</button>'
                f'<button class="cb ren" title="{"Rename" if named else "Give a name"}" onclick="cardRename({r["id"]},this)">✎</button>'
                f'<button class="cb hid" title="{"Unhide: show in People again" if hidden else "Hide: keep out of People (strangers)"}" '
                f'onclick="cardHide({r["id"]},this,{0 if hidden else 1})">{ic("eye" if hidden else "hidden", 15)}</button></div>')
        cards = "".join(out)
        if not people and not hidden and (JOB["state"] == "running" or not scan_roots(db())):
            return page("Welcome", welcome_html(), "people")  # the first start: no folders yet, or the first scan
        if not rows:
            cards = ('<div class="ftask" style="grid-column:1/-1;max-width:560px"><h2 class="fh2">No people found yet</h2><p class="muted">Whoto didn\'t find '
                         'faces in your folders yet. Add the folder with your photos, or scan your folders again.</p>'
                         f'<a class="btn pri" href="/folders">{ic("folder", 16)}Folders</a></div>') if not hidden else '<p class="muted">No hidden people.</p>'
        head = "Hidden people" if hidden else "People"
        exp = ("" if hidden or not nnamed else
               f'<button class="hbtn" onclick="exportDlg(null,\'everyone you named\')" title="Copy everyone\'s photos into a folder per person">'
               f'{ic("export", 16)}Export…</button>')
        hq = "hidden=1&" if hidden else ""
        nhid = sum(1 for r in memo("people", lambda: people_summary(db())) if r["hidden"])
        htabs = ('<div class="tabs"><span class="tlbl">Show</span>'
                 f'<a href="/" class="{"" if hidden else "on"}">Everyone</a>'
                 f'<a href="/?hidden=1" class="{"on" if hidden else ""}" title="People you hid: strangers, people you don’t want to see">'
                 f'Hidden <span class="muted">{nhid:,}</span></a></div>')
        sortsw = ('<div class="tabs sortsw"><span class="tlbl">Sort</span>' + "".join(
            f'<a href="/?{hq}sort={k}" class="{"on" if k == srt else ""}" title="{tip}" '
            f'onclick="document.cookie=\'people_sort={k};path=/;max-age=31536000;SameSite=Lax\'">{t}</a>'
            for k, t, tip in (("most", "Most photos", "The people in the most photos first"),
                              ("az", "Name", "By name"),
                              ("recent", "Recently seen", "The people in your newest photos first")))
            + '<span class="muted gsub">★ on a person makes them a favourite: always first</span></div>')
        body = f'<div class="hrow"><h1>{head}</h1>{exp}</div>{"" if hidden else new_photos_note(db())}{htabs if nhid or hidden else ""}{sortsw if people else ""}<div class="grid">{cards}</div>{pager(pg, total, per, "/?hidden=1" if hidden else "/", "people")}'
        return page(head, body, "hidden" if hidden else "people")

    def welcome_html():
        """The first start: what Whoto does, in three steps, and the first folder to add (with the scan's progress)."""
        running = JOB["state"] == "running"
        steps = (("Choose your photo folder",
                  "For example your Pictures folder: the folders inside it are included too. "
                  "Whoto only reads your photos. It never changes, moves or uploads them."),
                 ("Whoto finds the faces",
                  "The first time, it downloads its face models once (about 280 MB). A big library can take a few hours: "
                  "you can keep using your computer, and stop and carry on later."),
                 ("Name the people",
                  "Click a group of faces and give it a name: Whoto then finds that person in your other photos. "
                  "The To do list walks you through the rest."))
        ol = "".join(f'<li class="{"on" if (i == 1 if running else i == 0) else ""}"><b>{t}</b><span>{s}</span></li>'
                     for i, (t, s) in enumerate(steps))
        return (f'<div class="welcome"><div class="wicon">{ic("scan", 34)}</div><h1>Welcome to Whoto</h1>'
                '<p class="wlead">Whoto finds the people in your photos and groups them by person, like the People album on a phone. '
                'It all happens on this computer: your photos and faces never leave it.</p>'
                f'<ol class="wsteps">{ol}</ol>'
                '<div id="scanjob" class="scanjob" style="display:none"><div class="sjtext"></div><div class="prog"><i></i></div>'
                '<button class="sjstop" onclick="stopScan()">Stop</button></div>'
                + ("" if running else addf_html())
                + '<p class="muted wmore">You can add more folders later, in Settings → Folders.</p></div>'
                '<script>scanPoll()</script>')

    def faces_grid(rows, pid=None):  # pid: the faces are this person's (right-click: use as their picture)
        out = []
        for r in rows:
            link = f'<a href="/photo/{r["photo_id"]}" data-view="{r["photo_id"]}" title="View photo (arrow keys for next)">open</a>'
            keys = r.keys()
            badge, extra = "", ""
            if "conf" in keys and r["conf"]:
                badge, extra = '<span class="tag ok" title="Confirmed by you">✓</span>', ' data-conf="1"'
            elif "tag" in keys and r["tag"]:
                cls, txt, tip = r["tag"]
                badge = f'<span class="tag {cls}" title="{tip}">{txt}</span>'
            out.append(f'<div class="face" data-id="{r["id"]}"{extra} onclick="tog(this,event)"><img loading="lazy" src="/face/{r["id"]}.jpg">{badge}{link}</div>')
        return f'<div class="faces"{f" data-pid={pid}" if pid else ""}>{"".join(out)}</div>'

    def people_photos(d):
        """{person id: photos they're in}, for the people you named (not hidden): the size of a person on the maps."""
        def make():
            fd, person = face_data(d), state(d)[0]
            named = np.array([r[0] for r in d.execute("SELECT id FROM persons WHERE name IS NOT NULL AND hidden=0")], np.int64)
            m = np.isin(person, named)
            if not m.any():
                return {}
            pp = np.unique(np.stack([fd["photo"][m], person[m]], 1), axis=0)  # each person once per photo
            return dict(zip(*[x.tolist() for x in np.unique(pp[:, 1], return_counts=True)]))
        return memo("people_photos", make)

    @app.post("/api/relations")
    def relation_add():
        """On pid's page: other is pid's role (other is pid's parent …)."""
        d, b = db(), body()
        pid, other, role = b.get("pid"), b.get("other"), b.get("role")
        if role not in ROLES:
            return jsonify(error="Pick a relation.")
        names = {r[0]: r[1] for r in d.execute("SELECT id, name FROM persons WHERE id IN (?, ?)", (pid, other))}
        if pid == other or len(names) < 2 or not all(names.values()):
            return jsonify(error="Pick someone else you named.")
        base, side = ROLES[role]
        a, b_ = (other, pid) if side == "up" else (pid, other) if side == "down" else (min(pid, other), max(pid, other))
        before = {p["key"] for p in rel_problems(d)}
        snap = snapshot(d, (pid, other), with_faces=False)
        d.execute("DELETE FROM relation_no WHERE a=? AND b=? AND base=?", (a, b_, base))
        if base in ("spouse", "exspouse"):  # married now or before: one or the other
            d.execute("DELETE FROM relations WHERE a=? AND b=? AND base=?", (a, b_, "exspouse" if base == "spouse" else "spouse"))
        d.execute("INSERT OR IGNORE INTO relations VALUES(?,?,?)", (a, b_, base))
        new = [p for p in rel_problems(d) if p["key"] not in before]  # what this one would make impossible
        if new:  # say the most direct one: other problems often only follow from it
            d.rollback()
            new.sort(key=lambda p: ("twice", "loop", "gen", "parents").index(p["kind"]))
            return jsonify(error=("无法添加：" if lang() == "zh" else "Can’t add this: ") + rel_problem_text(d, new[0], would=True))
        return done(d, snap, f"Set {names[other]} as {names[pid]}’s {ROLE_LABEL[role].lower()}")

    # names and relation words in these sentences: marked while the sentence is built, then shown in bold / colour
    # on the page (html=True), or left plain (a message box can't show them)
    _NM, _KW = ("", ""), ("", "")
    nm_ = lambda s: f"{_NM[0]}{s}{_NM[1]}"
    kw_ = lambda s: f"{_KW[0]}{s}{_KW[1]}"

    def rel_markup(text, html):
        if not html:
            return re.sub("[-]", "", text)
        return (str(escape(text)).replace(_NM[0], '<b class="rn">').replace(_NM[1], "</b>")
                .replace(_KW[0], '<b class="rk">').replace(_KW[1], "</b>"))

    def _rel_phrase(names, a, b, base):
        role = ROLE_LABEL[role_name(base, "up" if base in REL_GEN else "same")]
        if lang() == "zh":
            return f"{nm_(names.get(a, ''))}是{nm_(names.get(b, ''))}的{kw_(I18N_ZH.get(role, role))}"
        return f"{nm_(names.get(a, ''))} is {nm_(names.get(b, ''))}’s {kw_(role.lower())}"

    def rel_phrase(names, a, b, base, html=False):
        """'丁昆 is 阿拉丁’s parent' (a's role to b), or in Chinese '丁昆是阿拉丁的父母' when the pages are in Chinese."""
        return rel_markup(_rel_phrase(names, a, b, base), html)

    def rel_problem_text(d, p, names=None, would=False, html=False):
        """One rel_problems() problem, in words (would: about adding one, "would have 3 parents"; html: names and
        relation words highlighted). These hold names and lists, so the Chinese is written here rather than looked
        up in I18N_ZH like the rest of the page."""
        if names is None:
            ids = sorted({*p["people"], *(x for r in p["rels"] for x in r[:2])})
            names = {r[0]: r[1] for r in _in(d, "SELECT id, name FROM persons WHERE id IN (?)", ids)}
        n = lambda i: nm_(names.get(i, ""))
        phrases = [_rel_phrase(names, a, b, base) for a, b, base, _ in p["rels"]]
        return rel_markup(_rel_problem_words(p, n, phrases, would), html)

    def _rel_problem_words(p, n, phrases, would):
        if lang() == "zh":
            if p["kind"] == "loop":
                return (f"{'、'.join(n(i) for i in p['people'])}{'会' if would else ''}互为{kw_('父母或祖父母')}，形成一个循环"
                        f"（{'；'.join(phrases)}）。没有人能是自己的{kw_('祖先')}。")
            if p["kind"] == "parents":
                k = p.get("kids", 1)
                cs, ps = p["people"][:k], p["people"][k:]
                kids = [n(c) for c in cs]
                kids = "、".join(kids[:-1]) + "和" + kids[-1] if len(kids) > 1 else kids[0]  # 丁昆、丁红和丁刚
                return (f"{kids}{'会' if would else ''}有 {kw_(f'{len(ps)} 位父母')}"
                        f"（{'、'.join(n(x) for x in ps)}）。一个孩子最多有{kw_('两位父母')}。")
            if p["kind"] == "twice":
                return "，而且".join(phrases) + f"。两个人只能是{kw_('一种亲属关系')}。"
            younger, older = p["people"]
            return (f"{phrases[0]}，但根据你设置的家庭关系，{n(older)}也是{n(younger)}的{kw_('长辈')}"
                    f"（{kw_('父母或祖父母')}）。")
        be, have = ("would be", "would have") if would else ("are", "has")
        if p["kind"] == "loop":
            return (f"{', '.join(n(i) for i in p['people'])} {be} each other’s {kw_('parents or grandparents')} in a circle "
                    f"({'; '.join(phrases)}). Nobody can be their own {kw_('ancestor')}.")
        if p["kind"] == "parents":
            k = p.get("kids", 1)
            cs, ps = p["people"][:k], p["people"][k:]
            who = " and ".join(n(c) for c in cs)
            return (f"{who} {have if k == 1 else ('would have' if would else 'have')} {kw_(f'{len(ps)} parents')} "
                    f"({', '.join(n(x) for x in ps)}). A child has {kw_('two at most')}.")
        if p["kind"] == "twice":
            return " and ".join(phrases) + f". Two people can only be {kw_('one kind of family')}."
        younger, older = p["people"]
        return (f"{phrases[0]}, but {n(older)} is also {kw_('above')} {n(younger)} in the family tree "
                f"({kw_('a parent or grandparent')}, through the family you set).")

    @app.post("/api/relations/reject")
    def relation_no():
        """× on a worked-out relation: it isn't worked out again."""
        d, b = db(), body()
        k = (b.get("a"), b.get("b"), b.get("base"))
        snap = snapshot(d, k[:2], with_faces=False)
        d.execute("INSERT OR IGNORE INTO relation_no VALUES(?,?,?)", k)
        return done(d, snap, rel_label("Removed", d, *k))

    @app.post("/api/relations/delete")
    def relation_del():
        d, b = db(), body()
        k = (b.get("a"), b.get("b"), b.get("base"))
        snap = snapshot(d, k[:2], with_faces=False)
        d.execute("DELETE FROM relations WHERE a=? AND b=? AND base=?", k)
        return done(d, snap, rel_label("Removed", d, *k))

    def rel_label(verb, d, a, b, base):
        """'Removed 丁昆 as 阿拉丁’s parent' (a's role to b)."""
        return f"{verb} {pname(d, a)} as {pname(d, b)}’s {ROLE_LABEL[role_name(base, 'up' if base in REL_GEN else 'same')].lower()}"

    def family_map_data(d):
        """Everyone in a relation: nodes [id, name, photos, cover, family, generation], links [a, b, base, a's role, b's role, worked out]."""
        rel = {k: v for k, v in memo("relall", lambda: all_relations(d)).items() if k[2] in FAMILY_BASES}
        ids = sorted({k[0] for k in rel} | {k[1] for k in rel})
        if not ids:
            return [], []
        names = {r[0]: r[1] for r in _in(d, "SELECT id, name FROM persons WHERE id IN (?)", ids)}
        nph = people_photos(d)
        # generations: parents a row above their children, spouses and siblings on the same row
        adj = {}
        for a, b, base in rel:
            g_ = REL_GEN.get(base, 0)
            adj.setdefault(a, []).append((b, g_))
            adj.setdefault(b, []).append((a, -g_))
        lvl, fam = {}, {}
        for k, start in enumerate(sorted(ids, key=lambda i: -nph.get(i, 0))):
            if start in lvl:
                continue
            lvl[start], q, comp = 0, [start], []
            while q:
                u = q.pop()
                comp.append(u)
                fam[u] = k
                for v, g_ in adj.get(u, []):
                    if v not in lvl:
                        lvl[v] = lvl[u] + g_
                        q.append(v)
            m = min(lvl[u] for u in comp)
            for u in comp:
                lvl[u] -= m
        famno = {f: n for n, f in enumerate(sorted(set(fam.values())))}
        covers = pick_covers(d, ids)
        nodes = [[i, names[i], nph.get(i, 0), covers.get(i), famno[fam[i]], lvl[i]] for i in ids]
        links = []
        for (a, b, base), why in rel.items():
            sa, sb = ("up", "down") if base in REL_GEN else ("same", "same")
            links.append([a, b, base, ROLE_LABEL[role_name(base, sa)], ROLE_LABEL[role_name(base, sb)], 0 if why is None else 1])
        return nodes, links

    @app.route("/peoplemap")
    def people_map():
        d = db()
        view = request.args.get("view")
        view = view if view in ("family", "problems") else "tree"
        probs = memo("relprob", lambda: rel_problems(d, memo("relall", lambda: all_relations(d))))
        vsw = ('<div class="tabs"><span class="tlbl">Show</span>'
               f'<a href="/peoplemap?view=tree" class="{"on" if view == "tree" else ""}" title="Generations in rows: parents above their children">Family tree</a>'
               f'<a href="/peoplemap?view=family" class="{"on" if view == "family" else ""}" title="Family as a web: drag people around">Relations</a>'
               + (f'<a href="/peoplemap?view=problems" class="{"on" if view == "problems" else ""}" title="Family that can’t be right: fix it here">'
                  f'Problems{f" <span class=pbad>{len(probs)}</span>" if probs else ""}</a>' if probs or view == "problems" else "") + '</div>')
        if view == "problems":
            return page("Family", f'<h1>Family</h1>{vsw}' + rel_problems_html(d, probs), "peoplemap")
        if probs:  # on the other views: say so, once, above them
            vsw += (f'<div class="note rbad"><b>{len(probs)} thing{"s" if len(probs) != 1 else ""} in the family don’t add up.</b> '
                    f'<a href="/peoplemap?view=problems">See and fix</a></div>')
        nodes, links = family_map_data(d)
        if not nodes:
            body = (f'<h1>Family</h1>{vsw}<p class="muted">No family yet. Open a person, then the <b>Family</b> tab: '
                    f'say who are their parents, children, siblings …</p>')
            return page("Family", body, "peoplemap")
        focus = request.args.get("focus", "")
        focus = int(focus) if focus.isdigit() else None
        ids = {n[0] for n in nodes}
        deg = request.args.get("deg", "2")
        deg = int(deg) if deg in ("1", "2", "3", "4") else 2
        if view == "tree" and focus is None:  # nobody picked yet: ask whose family, with the people with the most family set
            close = {}
            for a, b, base, *_ in links:
                if base in ("parent", "spouse", "exspouse", "sibling", "halfsibling", "stepsibling"):
                    close[a], close[b] = close.get(a, 0) + 1, close.get(b, 0) + 1
            top = sorted(ids, key=lambda i: (-close.get(i, 0), -next(n[2] for n in nodes if n[0] == i)))[:10]
            names = {n[0]: n[1] for n in nodes}
            cv = pick_covers(d, top)
            picks = "".join(f'<a class="chip" href="/peoplemap?view=tree&deg={deg}&focus={i}">'
                            + (f'<img src="/face/{cv[i]}.jpg" alt="">' if cv.get(i) else "") + f'{escape(names[i])}</a>' for i in top)
            body = (f'<h1>Family</h1>{vsw}<div class="ftask"><h2 class="fh2">Whose family?</h2>'
                    f'<input type="text" class="ftwho" placeholder="Type a name…" autocomplete="off" spellcheck="false">'
                    f'<p class="muted">Or pick one of the people with the most family set:</p><div class="chips ftpicks">{picks}</div></div>'
                    f'<script>ftWho({deg})</script>')
            return page("Family", body, "peoplemap")
        if view == "tree" and focus is not None:
            rl = {o: ROLE_LABEL[r] for o, r, *_ in relations_of(memo("relall", lambda: all_relations(d)), focus)}
            nodes = [n + [rl.get(n[0], "")] for n in nodes]
        data = json.dumps({"nodes": nodes, "links": links, "family": 1, "focus": focus, "deg": deg if view == "tree" else 0}, ensure_ascii=False)
        if view == "tree":
            fname = d.execute("SELECT name FROM persons WHERE id=?", (focus,)).fetchone()
            fname = fname[0] if fname else ""
            cov = pick_covers(d, [focus]).get(focus)
            steps = (f'<div class="ftlvl" id="ftlvl" data-lv="{deg}">'
                     f'<a class="ftdn{" off" if deg <= 1 else ""}" href="/peoplemap?view=tree&deg={max(1, deg - 1)}&focus={focus}" aria-label="Show less">'
                     '<svg viewBox="0 0 24 24"><path d="M15 6l-6 6 6 6"/></svg></a>'
                     '<span class="ftmid"><span class="ftname"></span><span class="ftpips">'
                     + "".join(f'<i class="ftpip{" on" if k <= deg else ""}"></i>' for k in range(1, 5))
                     + '</span><span class="ftn"></span></span>'
                     f'<a class="ftup{" off" if deg >= 4 else ""}" href="/peoplemap?view=tree&deg={min(4, deg + 1)}&focus={focus}" aria-label="Show more">'
                     '<svg viewBox="0 0 24 24"><path d="M9 6l6 6-6 6"/></svg></a></div>')
            pick = (f'<div class="ftbar"><span class="tlbl">Whose family</span><a class="chip" href="/p/{focus}?tab=family">'
                    + (f'<img src="/face/{cov}.jpg" alt="">' if cov else "") + f'{escape(fname)}</a>'
                    f'<input type="text" class="ftwho" placeholder="Type another name…" autocomplete="off" spellcheck="false">{steps}</div>')
            if focus not in ids:
                body = (f'<h1>Family</h1>{vsw}{pick}<p class="muted">No family set for {escape(fname)} yet. '
                        f'<a href="/p/{focus}?tab=family">Add some on their page</a>.</p>'
                        f'<script>ftWho({deg})</script>')
                return page("Family", body, "peoplemap")
            body = (f'<h1>Family</h1>{vsw}{pick}<p class="muted">Their family in generations: parents '
                    f'above their children, couples side by side. Click someone to see all their relations, or to show their family instead. '
                    f'Drag to move, scroll to zoom.</p>'
                    f'<div class="pmapw"><svg id="pmap" class="pmap ftree"></svg><div id="pmside" class="pmside" hidden></div></div>'
                    '<div class="relkey"><span><i class="k-line"></i>parents and their children</span><span><i class="k-spouse"></i>couples</span>'
                    '<span><i class="k-ex"></i>exes</span>'
                    '<span><i class="k-half2"></i>half- · step-siblings</span></div>'
                    f'<script>familyTree({data})</script>')
        else:
            body = (f'<h1>Family</h1>{vsw}<p class="muted">Family as you set it on each person’s page, and what follows from it: '
                    f'parents above their children, spouses and siblings side by side. Click someone to see their relations. '
                    f'Drag to move, scroll to zoom.</p>'
                    f'<div class="pmapw"><svg id="pmap" class="pmap"></svg><div id="pmside" class="pmside" hidden></div></div>'
                    '<div class="relkey"><span><i class="k-parent"></i>parent · child</span><span><i class="k-grand"></i>grandparent · grandchild</span>'
                    '<span><i class="k-aunt"></i>aunt or uncle · niece or nephew</span><span><i class="k-cousin"></i>cousins</span>'
                    '<span><i class="k-spouse"></i>spouses</span><span><i class="k-ex"></i>exes</span><span><i class="k-sibling"></i>siblings</span>'
                    '<span><i class="k-half"></i>half- · step-siblings</span><span><i class="k-inlaw"></i>in-laws</span><span><i class="k-rel"></i>relatives</span></div>'
                    f'<script>peopleMap({data})</script>')
        return page("Family", body, "peoplemap")

    def rel_problems_html(d, probs):
        """Family → Problems: each thing that can't be right, in words, with the relations behind it and Remove."""
        if not probs:
            return ('<div class="ftask"><h2 class="fh2">Nothing to fix</h2><p class="muted">All the family you set adds up.</p></div>')
        ids = sorted({x for p in probs for x in (*p["people"], *(y for r in p["rels"] for y in r[:2]))})
        names = {r[0]: r[1] for r in _in(d, "SELECT id, name FROM persons WHERE id IN (?)", ids)}
        covers = pick_covers(d, ids)
        title = {"loop": "Someone is their own ancestor", "parents": "More than two parents",
                 "twice": "Set as two kinds of family", "gen": "Family across generations"}
        cards = ""
        for p in probs:
            who = "".join(f'<a class="chip" href="/p/{i}?tab=family">'
                          + (f'<img src="/face/{covers[i]}.jpg" alt="">' if covers.get(i) else "") + f'{escape(names.get(i, ""))}</a>'
                          for i in p["people"])
            rows = "".join(
                f'<div class="frow"><span class="fname notr"><span>{rel_phrase(names, a, b, base, html=True)}</span>'
                + ("" if mine else ' <span class="rauto" title="Whoto worked this out from other relations">worked out</span>')
                + f'</span><button class="sm" onclick="{"relDel" if mine else "relNo"}({a},{b},\'{base}\')" '
                f'title="{"Remove this relation" if mine else "Remove: it won’t be worked out again"}">Remove</button></div>'
                for a, b, base, mine in p["rels"])
            cards += (f'<div class="fcard rprob"><div class="ftitle">{title[p["kind"]]}</div>'
                      f'<p class="rptext notr">{rel_problem_text(d, p, names, html=True)}</p><div class="chips">{who}</div>'
                      f'<div class="rprels">{rows}</div></div>')
        return (f'<p class="muted">Family that can’t be right. Remove the relation that’s wrong: the others follow. '
                f'Whoto doesn’t let new ones like these in; these were set before, or follow from several together. '
                f'↶ Undo takes back a removal.</p><div class="flist">{cards}</div>')

    REL_SECTIONS = (("Parents", ("parent",)), ("Spouse", ("spouse", "exspouse")), ("Siblings", ("sibling", "halfsibling", "stepsibling")),
                    ("Children", ("child",)), ("Grandparents", ("grandparent",)), ("Grandchildren", ("grandchild",)),
                    ("Aunts & uncles", ("auntuncle",)), ("Nieces & nephews", ("niecenephew",)), ("Cousins", ("cousin",)),
                    ("In-laws", ("parentinlaw", "childinlaw", "siblinginlaw")), ("Other relatives", ("relative",)))

    def relrow(d, pid):
        """The Family & friends tab: adding one at the top, then their relations in sections (parents, siblings …) as
        cards; worked-out ones are marked (the reason on hover). × removes one."""
        rel = memo("relall", lambda: all_relations(d))
        rels = relations_of(rel, pid)
        ids = list({o for o, *_ in rels} | {x for *_, why in rels if why for p_ in why for x in p_})
        names = {r[0]: r[1] for r in _in(d, "SELECT id, name FROM persons WHERE id IN (?)", ids)} if ids else {}
        nm = lambda i: escape(names.get(i) or "")
        covers = pick_covers(d, ids)
        secs = ""
        for title, roles in REL_SECTIONS:
            items = [r for r in rels if r[1] in roles]
            if not items:
                continue
            cards = ""
            for o, role, base, a, b, why in items:
                reason = "" if why is None else " · ".join(f'{names.get(y, "")} is {names.get(x, "")}’s {ROLE_LABEL.get(rel_role(rel, x, y), "relative").lower()}'
                                                         for x, y in why)
                tags = ((f'<span class="rtag">{ROLE_LABEL[role]}</span>' if len(roles) > 1 and role != roles[0] else "")
                        + (f'<span class="rauto" title="{escape(reason)}">worked out</span>' if why else ""))
                rm = (f'relDel({a},{b},\'{base}\')' if why is None else f'relNo({a},{b},\'{base}\')')
                cards += (f'<div class="rcard{" rgot" if why else ""}"><a href="/p/{o}?tab=family" class="rcimg">'
                          + (f'<img src="/face/{covers[o]}.jpg" alt="">' if covers.get(o) else '<span class="rnoimg"></span>')
                          + f'</a><a class="rname" href="/p/{o}?tab=family">{nm(o)}</a><div class="rtags">{tags}</div>'
                          f'<button class="x rx" title="{"Remove" if why is None else "Remove: it won’t be worked out again"}" onclick="{rm}">×</button></div>')
            secs += f'<section class="rsec"><h3>{escape(title)} <span class="muted">{len(items)}</span></h3><div class="rcards">{cards}</div></section>'
        opts = "".join(f'<option value="{k}">{ROLE_LABEL[k]}</option>' for k in ROLE_ORDER)
        add = (f'<div class="reladd radd"><span class="tlbl">Add</span><select class="relrole">{opts}</select>'
               f'<input type="text" class="relwho" data-pid="{pid}" placeholder="Type a name…" autocomplete="off" spellcheck="false">'
               f'<a class="btn" href="/peoplemap?view=tree&focus={pid}">{ic("network", 16)}See in the family tree</a></div>')
        bad = [p for p in memo("relprob", lambda: rel_problems(d, rel))
               if pid in p["people"] or any(pid in r[:2] for r in p["rels"])]
        if bad:
            add += ('<div class="note rbad"><b>Doesn’t add up:</b> ' + " ".join(
                f'<span class="notr">{rel_problem_text(d, p, html=True)}</span>' for p in bad)
                + ' <a href="/peoplemap?view=problems">See and fix</a></div>')
        return ('<div class="relpage">' + add
                + (f'<div class="rsecs">{secs}</div>' if secs else '<p class="muted">None yet: pick a relation and type a name, for example their parents.</p>')
                + '<p class="muted rnote">Set a few relations and Whoto works out the rest: children of one person are siblings, a child’s '
                  'sibling is a child too, a parent’s parent a grandparent, a parent’s sibling an aunt or uncle … Worked-out ones are '
                  'marked (hover for why); × on one and it isn’t worked out again. ↶ Undo takes back a change.</p></div>'
                + '<script>relInit()</script>')

    @app.route("/p/<int:pid>")
    def person(pid):
        d = db()
        p = d.execute("SELECT * FROM persons WHERE id=?", (pid,)).fetchone()
        if not p:
            abort(404)
        tab = request.args.get("tab", "photos")
        pg = pg_arg()
        # this person's photos, newest first (kept until something changes, so paging is quick)
        def make():
            po, fd = photo_order(d), face_data(d)
            m = state(d)[0] == pid
            u = np.unique(fd["photo"][m])
            pos = np.clip(np.searchsorted(po["ids"], u), 0, max(len(po["ids"]) - 1, 0))
            u = u[np.argsort(po["rank"][pos], kind="stable")] if len(po["ids"]) else u
            return int(m.sum()), [{"id": int(x), "taken": po["taken"].get(int(x))} for x in u]
        nf, phs = memo(("photos", pid), make)
        np_ = len(phs)
        name = escape(p["name"] or "")
        hide_lbl = "Unhide" if p["hidden"] else "Hide"
        npl = d.execute("SELECT COUNT(DISTINCT f.photo_id) FROM faces f JOIN photo_gps g ON g.photo_id=f.photo_id "
                        "WHERE f.person_id=? AND g.lat IS NOT NULL", (pid,)).fetchone()[0]
        cv = next((r["cover"] for r in memo("people", lambda: people_summary(d)) if r["id"] == pid), None)
        head = ('<div class="phead">'
                + (f'<div class="pcw"><img id="pcover" src="/face/{cv}.jpg" alt="" title="Change picture…" onclick="coverPick({pid},this)" '
                   f'style="cursor:pointer"><button class="shuf" title="Change picture…" onclick="coverPick({pid},this)">✎</button></div>' if cv else "")
                + f'<div class="pnm"><div class="nmrow"><input class="title-input" id="nm" type="text" value="{name}" placeholder="Add a name" '
                f'autocomplete="off" spellcheck="false" data-pid="{pid}">'
                + (f'<button class="favb fstar{" on" if p["fav"] else ""}" onclick="favToggle({pid},this)" '
                   f'title="{"Favourite: shown first on the People page. Click to remove" if p["fav"] else "Make a favourite: shown first on the People page"}">★</button>'
                   if p["name"] else "") + '</div>'
                f'<div class="muted">{np_:,} photos · {nf:,} faces{" · not confirmed yet — give it a name to keep it" if not p["locked"] else ""}</div></div></div>'
                + f'<div class="bar"><div class="btngroup"><button data-who="{name or "this person"}" onclick="photosWith({pid},this.dataset.who)" '
                f'title="Photos where this person and someone else are both in">{ic("venn", 16)}Photos with…</button>'
                + (f'<a class="btn" href="/places?person={pid}" title="Where the {npl:,} photos of {name or "this person"} with a location were taken">'
                   f'{ic("map", 16)}Places</a>' if npl else "")
                + f'<a class="btn" href="/calendar?person={pid}" title="The days {name or "this person"} is in photos">{ic("calendar", 16)}Calendar</a></div>'
                + f'<details class="more"><summary class="btn" title="More: merge, hide, break up, delete">{ic("more", 16)}More</summary><div class="menu">'
                + (f'<button data-who="{name}" onclick="exportDlg([{pid}],this.dataset.who)"><b>Export their photos…</b>'
                   f'<span>Copy every photo of {name} into a folder (or just make a list).</span></button><hr>' if p["name"] else "")
                + f'<button onclick="pickPerson(\'Merge everyone here into…\',{{exclude:{pid}}}).then(p=>p&&api(\'/api/person/{pid}/merge\',{{name:p.name}}))">'
                f'<b>Merge into…</b><span>Same person as someone else? Move all of these faces there.</span></button>'
                f'<button onclick="api(\'/api/person/{pid}/hide\',{{hidden:{0 if p["hidden"] else 1}}},\'/\')"><b>{hide_lbl}</b>'
                f'<span>{"Show them in People again." if p["hidden"] else "Keep them out of People (for strangers). New photos of them stay hidden."}</span></button>'
                f'<hr><button class="mdanger" onclick="if(confirm(\'Break up this group? Its faces go to Unsorted faces and the name is removed. (Undo can bring it back.)\'))api(\'/api/person/{pid}/dissolve\',{{}},\'/\')">'
                f'<b>Break up group</b><span>Not one person? Its faces go back to Unsorted faces.</span></button>'
                f'<button class="mdanger" data-who="{name or "this group"}" onclick="delGroup({pid},this.dataset.who,{nf})">'
                f'<b>Delete all faces…</b><span>For strangers: removes every face here from Whoto. Asks first.</span></button>'
                f'</div></details></div>'
                f'<div class="tabs"><a href="/p/{pid}" class="{"on" if tab == "photos" else ""}">Photos</a>'
                + (f'<a href="/p/{pid}?tab=family" class="{"on" if tab == "family" else ""}" title="Parents, children, siblings …">Family</a>'
                   if p["name"] else "")
                + f'<a href="/p/{pid}?tab=faces" class="{"on" if tab == "faces" else ""}">Review faces</a>'
                + (f'<a href="/p/{pid}?tab=maybe" class="{"on" if tab == "maybe" else ""}" title="Faces that look like {name or "this person"} but aren\'t in this group (some Whoto gave to someone else): pick the ones that are them">Look-alikes</a>'
                   if p["locked"] else "") + '</div><br>')
        who = name or "this person"
        note = ""
        lr = d.execute("SELECT v FROM meta WHERE k='last_regroup'").fetchone()
        if lr and p["locked"]:
            lr = json.loads(lr[0])
            n_out, n_in = lr["out"].get(str(pid), 0), lr["in"].get(str(pid), 0)
            if n_out or n_in:
                note = (f'<p class="note">Last group update ({lr["time"]}): {n_in:,} faces joined, {n_out:,} left '
                        f'(they fit someone else better, or were added by Whoto and no longer look close enough). '
                        'Confirm faces to keep them here for good.</p>')
        head += note
        if tab == "faces":
            per = per_arg("faces")
            thr = get_settings(d)["threshold"]
            fd = face_data(d)
            person_, conf, _, auto = state(d)
            mi = np.nonzero(person_ == pid)[0]
            if p["locked"] and len(mi):
                fit = memo(("fit", pid), lambda: person_fit(fd["E"][mi], person_[mi], conf[mi], auto[mi], thr)[1])
            else:
                fit = np.ones(len(mi), np.float32)
            most = request.args.get("sort") == "most"
            cview = request.args.get("conf") == "1"  # the Confirmed tab
            insub = (conf[mi] > 0) == cview
            fsub = fit[insub]
            order = mi[insub][np.argsort(-fsub if most else fsub, kind="stable")]
            cq = "&conf=1" if cview else ""
            fbase = f"/p/{pid}?tab=faces{cq}" + ("&sort=most" if most else "")
            sortsw = ('<div class="tabs"><span class="tlbl">Show</span>'
                      f'<a href="/p/{pid}?tab=faces{cq}" class="{"" if most else "on"}" title="For cleaning up: the faces most likely to be wrong come first">Least sure first</a>'
                      f'<a href="/p/{pid}?tab=faces{cq}&sort=most" class="{"on" if most else ""}" title="For confirming quickly: the faces most likely to be right come first">Most sure first</a></div>')
            nconf_ = int((conf[mi] > 0).sum())
            sortsw = ('<div class="tabs">'
                      f'<a href="/p/{pid}?tab=faces" class="{"" if cview else "on"}" title="Faces you haven\'t confirmed yet: check them">'
                      f'Not confirmed <span class="muted">{len(mi) - nconf_:,}</span></a>'
                      f'<a href="/p/{pid}?tab=faces&conf=1" class="{"on" if cview else ""}" title="The faces you confirmed as {who}">'
                      f'Confirmed ✓ <span class="muted">{nconf_:,}</span></a></div>' + sortsw)
            fit_of = dict(zip(mi.tolist(), fit.tolist()))
            ncf = int(conf[mi].sum())
            nlow = int(((fit < thr) & (conf[mi] == 0)).sum())

            def tag(i):
                f = fit_of[i]
                if f < thr - UNSURE_MARGIN:
                    return ("low", "check", f"Doesn't look much like the others ({f:.2f}). Confirm it, or remove it if it isn't them")
                if f < thr:
                    return ("unsure", "check", f"Not sure it's them ({f:.2f}). Confirm it, or remove it if it isn't them")
                if auto[i]:
                    return None  # added by Whoto: checked again at every group update until you confirm it
                return None
            rows = [{"id": int(fd["ids"][i]), "photo_id": int(fd["photo"][i]), "conf": int(conf[i]), "tag": tag(i)}
                    for i in order[(pg - 1) * per: pg * per].tolist()]
            if p["locked"]:
                pct = ncf * 100 // max(len(mi), 1)
                intro = (sortsw + f'<div class="stats"><div class="prog" title="{pct}% confirmed"><i style="width:{pct}%"></i></div>'
                         f'<span><b>{ncf:,} of {len(mi):,}</b> faces confirmed <span class="tag ok">✓</span></span>'
                         f'<span class="muted"><span class="tag unsure">check</span> {nlow:,} might not be them</span></div>'
                         '<details class="help"><summary>How this works</summary><p>'
                         + ('Most sure first: good for confirming whole pages quickly. ' if most else
                            'Least sure first: good for finding faces that don\'t belong. ')
                         + 'Faces you haven\'t confirmed are checked again at '
                         'every group update and move if they clearly fit someone else better. Select the faces that are <b>not</b> '
                         f'{who} (shift-click selects a range), then remove or move them. <b>Confirm</b> fixes faces here for good and uses them to '
                         f'recognise {who}. Right-click a face to use it as their picture.</p></details>')
            else:
                intro = ('<p class="muted">Give this group a name (or confirm faces) to keep it. Until then it is '
                         'formed again at every group update.</p>')
            body = (intro +
                    f'<div class="bar sticky"><button onclick="selAll()">Select page</button><button data-needsel disabled onclick="selNone()">Clear</button><span id="selc" class="selc"></span><span class="selhint muted">Click faces to select them (shift-click: a range)</span>'
                    f'<button data-needsel disabled onclick="selAct(\'/api/faces/remove\',{{ids:[...sel],person:{pid}}})">Not this person</button>'
                    f'<button data-needsel disabled onclick="pickPerson(\'Move the selected faces to…\',{{exclude:{pid}}}).then(p=>p&&selAct(\'/api/faces/assign\',{{ids:[...sel],name:p.name}}))">Move to…</button>'
                    f'<button data-needsel disabled onclick="delSel()" title="Not a face, or a face that shouldn\'t be used at all: removes it from Whoto">Delete faces</button>'
                    + ("" if cview else
                       f'<button data-needsel disabled class="pri" onclick="api(\'/api/faces/confirm\',{{ids:[...sel],person:{pid}}},true)">Confirm selected</button>'
                       f'<button title="Confirm every face on this page that isn\'t selected; the next unconfirmed faces then fill the page" onclick="confirmPage({pid},{escape(json.dumps(p["name"] or "this person"))})">Confirm whole page</button>')
                    + f'{per_select("faces", per, len(order))}</div>'
                    + (faces_grid(rows, pid) if rows else
                       '<p class="muted">' + ("No confirmed faces yet: confirm faces on the Not confirmed tab." if cview else
                                              "Every face here is confirmed. They're on the Confirmed tab.") + '</p>')
                    + pager(pg, len(order), per, fbase, "faces")
                    + (f'<div class="bar" style="justify-content:center;margin-top:14px"><button class="pri" title="Confirm every face on this page '
                       f'that isn\'t selected, then show the next ones" onclick="confirmPage({pid},{escape(json.dumps(p["name"] or "this person"))})">'
                       f'Confirm whole page and show more</button></div>' if p["locked"] and len(rows) > 24 and not cview else ""))
        elif tab == "family" and p["name"]:
            body = relrow(d, pid)
        elif tab == "maybe":
            fids = maybe_faces(d, pid)
            rows = [{"id": f, "photo_id": ph} for f, ph in fids]
            if rows:
                body = (f'<p class="muted">Faces that look a bit like {who} but weren\'t close enough to add on their own, closest first. '
                        f'Select the ones that are {who}.</p>'
                        f'<div class="bar sticky"><button onclick="selAll()">Select all</button><button data-needsel disabled onclick="selNone()">Clear</button><span id="selc" class="selc"></span><span class="selhint muted">Click faces to select them (shift-click: a range)</span>'
                        f'<button data-needsel disabled class="pri" onclick="api(\'/api/faces/confirm\',{{ids:[...sel],person:{pid},add:1}})">Yes, {who}</button>'
                        f'<button data-needsel disabled onclick="api(\'/api/faces/reject\',{{ids:[...sel],person:{pid}}})">Not {who}</button></div>'
                        + faces_grid(rows))
            else:
                body = f'<p class="muted">No more faces that look like {who}. Update groups (on To do), or confirm more faces, to find others.</p>'
        else:
            sp, old = by_time(phs)
            body = photo_grid(sp, pg, per_arg("photos"), f"/p/{pid}", old)
        return page(p["name"] or "Unnamed person", head + body)

    @app.route("/suggest")
    def suggest():
        d = db()
        thr = get_settings(d)["threshold"]
        st = state(d)

        def make():
            gr = _Groups(d, st)
            return gr, find_suggestions(d, gr)
        groups, sugg = memo("suggest", make)
        per = 15

        fd = face_data(d)  # cached, so the page doesn't read thumbnails from the database
        person, conf = st[:2]
        quality = fd["score"] * np.minimum(fd["px"], 160)
        sidef = memo("side", lambda: side_faces(d, fd["ids"]))

        def faces_of(pid, k=6):
            m = np.nonzero(person == pid)[0]
            fids = fd["ids"][m[np.lexsort((-quality[m], -conf[m], sidef[m]))[:k]]]  # not side-on, confirmed, clearest first
            return "".join(f'<img loading="lazy" src="/face/{f}.jpg">' for f in fids), len(np.unique(fd["photo"][m]))

        def side(pid):
            name = d.execute("SELECT name FROM persons WHERE id=?", (pid,)).fetchone()["name"]
            imgs, nphotos = faces_of(pid)
            nm = escape(name) if name else '<span class="muted">Unnamed group</span>'
            return (f'<a class="qside" href="/p/{pid}" target="_blank" title="Open this group in a new tab">'
                    f'<div class="qfaces">{imgs}</div><div class="n">{nm}</div><div class="c">{nphotos:,} photos</div></a>'), name

        regroup = ('<div class="bar"><button onclick="regroup(\'/suggest\')" '
                   'title="Sort all faces again using everyone you have confirmed, then show the new questions">'
                   'Update groups now</button><span class="muted">After some answers, click this so the other groups '
                   'can join the people you confirmed. (Undo isn\'t possible for earlier answers after that.)</span></div>')

        if request.args.get("view") != "pairs":
            # one person at a time, with every group that might be them
            skip = {int(x) for x in request.args.get("skip", "").split(",") if x.isdigit()}
            target, cands = None, []
            for _, b, _ in sugg:
                if b not in skip:
                    cands = groups.candidates(b)
                    if cands:
                        target = b
                        break
            switch = ('<div class="tabs"><span class="tlbl">Show</span><a href="/suggest" class="on">One person at a time</a>'
                      '<a href="/suggest?view=pairs">Pairs</a></div>')
            if target is None:
                msg = ("No questions right now. Naming more people, or updating groups, can bring up new ones."
                       if not skip else 'No more people to ask about. <a href="/suggest"><u>Start again</u></a> '
                                        'to see the ones you skipped.')
                return page("Same person?", f'<h1>Same person?</h1>{switch}<p class="muted">{msg}</p>{regroup}', "suggest")
            tname = groups.info[target]["name"]
            who = escape(tname) if tname else "this person"
            imgs, nph = faces_of(target, 8)
            head = (f'<div class="gtarget"><a class="qside" href="/p/{target}" target="_blank" title="Open in a new tab">'
                    f'<div class="qfaces wide">{imgs}</div></a><div><h2>Which of these are {who}?</h2>'
                    f'<div class="muted">{escape(tname) if tname else "Unnamed group"} · {nph:,} photos · '
                    f'{len(cands)} group{"s" if len(cands) != 1 else ""} that look alike, likeliest first</div></div></div>')
            cards = []
            for k, (pid, s) in enumerate(cands, 1):
                im, n = faces_of(pid)
                likely = s >= thr
                cards.append(f'<div class="gcard{" likely" if likely else ""}" data-gid="{pid}" onclick="gtog(this,event)">'
                             + (f'<kbd class="kb gnum" title="Press {k} to select or unselect">{k}</kbd>' if k <= 9 else "")
                             + f'<div class="qfaces">{im}</div><div class="c"><span>{n:,} photo{"s" if n != 1 else ""} · '
                             f'{"very likely" if likely else "maybe"}</span>'
                             f'<a href="/p/{pid}" target="_blank" title="Open this group in a new tab" '
                             f'onclick="event.stopPropagation()">open ↗</a></div></div>')
            nxt = ",".join(str(x) for x in sorted(skip | {target}))
            body = (f'<h1>Same person?</h1>{switch}'
                    f'<div class="stats"><span><b>{len(sugg):,}</b> questions left</span></div>'
                    f'<details class="help"><summary>How this works</summary><p>Click the groups that are {who}, then '
                    f'<b>Yes for selected, No for the rest</b>: the selected groups are merged into {who}, and you '
                    f'won\'t be asked about the others again. Not sure about some? <b>Yes for selected only</b> '
                    f'leaves the others to be asked again later. ↶ Undo (Ctrl+Z) takes back the last answer.</p></details>{head}'
                    f'<div class="bar"><button onclick="gall(\'.gcard.likely\')">Select very likely <kbd class="kb">L</kbd></button>'
                    f'<button onclick="gall(\'.gcard\')">Select all <kbd class="kb">A</kbd></button>'
                    f'<button onclick="gall(null)">Clear <kbd class="kb">C</kbd></button>'
                    f'<span id="gselc" class="muted"></span><span class="muted kbhint">Keys: 1–9 select a group</span></div>'
                    f'<div class="ggrid">{"".join(cards)}</div>'
                    f'<div class="bar gbar"><button class="pri" onclick="gsend({target},1)">Yes for selected, No for the rest <kbd class="kb">Y</kbd></button>'
                    f'<button data-needg disabled onclick="gsend({target},0)">Yes for selected only <kbd class="kb">O</kbd></button>'
                    f'<a class="btn" href="/suggest?skip={nxt}" id="gskip">Skip {who} <kbd class="kb">S</kbd></a></div>{regroup}'
                    f'<script>todoKeys({{num:i=>{{const c=document.querySelectorAll(".gcard")[i-1];if(c)gtog(c)}},'
                    f'l:()=>gall(".gcard.likely"),a:()=>gall(".gcard"),c:()=>gall(null),y:()=>gsend({target},1),'
                    f'o:()=>{{if(selGroups().length)gsend({target},0)}},s:()=>document.getElementById("gskip").click()}})</script>')
            return page("Same person?", body, "suggest")

        cards = []
        for a, b, s in sugg[:per]:
            ha, _ = side(a)
            hb, nb = side(b)
            q = f"Is this {escape(nb)}?" if nb else "Are these the same person?"
            hint = "Very likely" if s >= thr else "Maybe"
            yes = "Yes, merge" if not nb else f"Yes, it’s {escape(nb)}"
            cards.append(
                f'<div class="qcard"><div class="qhead"><b>{q}</b><span class="muted">{hint}</span></div>'
                f'<div class="qpair">{ha}{hb}</div><div class="bar">'
                f'<button class="pri qy" onclick="api(\'/api/suggest/answer\',{{a:{a},b:{b},same:1}})">{yes} <kbd class="kb">Y</kbd></button>'
                f'<button class="qn" onclick="api(\'/api/suggest/answer\',{{a:{a},b:{b},same:0}})">No, different people <kbd class="kb">N</kbd></button>'
                f'<button class="qs" onclick="this.closest(\'.qcard\').remove()">Skip <kbd class="kb">S</kbd></button></div></div>')
        if cards:
            intro = (f'<p class="muted">{len(sugg):,} pair{"s" if len(sugg) != 1 else ""} of groups look alike. '
                     'Every answer is remembered: <b>Yes</b> merges them, <b>No</b> keeps them apart for good. '
                     'Both answers confirm the groups, so later scans use their faces to sort new photos. '
                     'Click a group to see all of it. New questions can appear after you answer.</p>')
        else:
            intro = ('<p class="muted">No questions right now. Naming more people, or updating groups, '
                     'can bring up new ones.</p>')
        switch = ('<div class="tabs"><span class="tlbl">Show</span><a href="/suggest">One person at a time</a>'
                  '<a href="/suggest?view=pairs" class="on">Pairs</a></div>')
        keys = ('<script>todoKeys({y:()=>qkey(".qy"),n:()=>qkey(".qn"),s:()=>qkey(".qs")})</script>' if cards else "")
        return page("Same person?", f'<h1>Same person?</h1>{switch}{intro}{regroup}<div class="qlist">{"".join(cards)}</div>{keys}', "suggest")

    @app.route("/together")
    def together():
        """Photos that several people are all in (only=1: and no one else)."""
        d = db()
        want = list(dict.fromkeys(int(x) for x in request.args.get("ids", "").split(",") if x.strip().isdigit()))[:PEOPLE_MAX]
        only = request.args.get("only") == "1"
        names = {r["id"]: r["name"] for r in _in(d, "SELECT id, name FROM persons WHERE id IN (?)", want)}
        ids = [i for i in want if i in names]
        covers = {p["id"]: p["cover"] for p in memo("people", lambda: people_summary(d))}

        def make():
            fd, person, po = face_data(d), state(d)[0], photo_order(d)
            ph = None
            for i in ids:
                s = np.unique(fd["photo"][person == i])
                ph = s if ph is None else np.intersect1d(ph, s, assume_unique=True)
            if only:  # no faces of anyone else (ungrouped faces count too)
                ph = np.setdiff1d(ph, np.unique(fd["photo"][~np.isin(person, ids)]), assume_unique=True)
            if len(ph) and len(po["ids"]):
                pos = np.clip(np.searchsorted(po["ids"], ph), 0, len(po["ids"]) - 1)
                ph = ph[np.argsort(po["rank"][pos], kind="stable")]
            return [{"id": int(x), "taken": po["taken"].get(int(x))} for x in ph]
        phs = memo(("together", tuple(ids), only), make) if ids else []

        q = lambda **kw: "/together?" + "&".join(f"{k}={v}" for k, v in
                                                 {"ids": ",".join(map(str, ids)), "only": "1" if only else "",
                                                  "sort": "old" if request.args.get("sort") == "old" else "", **kw}.items() if v)
        chips = "".join(
            f'<span class="chip">' + (f'<img src="/face/{covers[i]}.jpg" alt="">' if i in covers else "")
            + f'<a href="/p/{i}">{escape(names[i] or "Unnamed group")}</a>'
            f'<a class="x" href="{q(ids=",".join(str(j) for j in ids if j != i))}" title="Take out">×</a></span>' for i in ids)
        pick = (f'<div class="chips">{chips}<input type="text" id="tadd" data-ids="{",".join(map(str, ids))}" '
                f'placeholder="{"Add someone else…" if ids else "Type a name…"}" autocomplete="off" spellcheck="false"></div>'
                if len(ids) < PEOPLE_MAX else f'<div class="chips">{chips}<span class="muted wmax">Up to {PEOPLE_MAX} people</span></div>')
        if not ids:
            body = (f'<h1>Photos together</h1>'
                    f'<p class="muted">Pick two or more people to see the photos they\'re all in. '
                    'Type part of a name, ↑↓ and Enter to add someone; Backspace in the empty box takes out the last one.</p>' + pick)
            return page("Together", body, "together")
        nm = [str(escape(names[i] or "Unnamed group")) for i in ids]
        who = nm[0] if len(nm) == 1 else ", ".join(nm[:-1]) + " and " + nm[-1]
        pg, per = pg_arg(), per_arg("photos")
        rows = phs[(pg - 1) * per: pg * per]
        sw = (f'<div class="tabs"><span class="tlbl">Show</span><a href="{q(only="")}" class="{"" if only else "on"}">With anyone else too</a>'
              f'<a href="{q(only="1")}" class="{"on" if only else ""}" title="Only photos where no one else has a face">Just them</a></div>')
        n = len(phs)
        summary = (f'{n:,} photo{"s" if n != 1 else ""} with {"all " if len(ids) > 2 else ("both " if len(ids) == 2 else "")}'
                   f'{who}{" and no one else" if only else ""}' if len(ids) > 1 else f'{n:,} photos of {who}. Add someone else to narrow it down.')
        sp, old = by_time(phs)
        pq = ",".join(map(str, ids))
        them = who if len(ids) == 1 else ("both of them" if len(ids) == 2 else "all of them")
        go = (f'<div class="bar"><div class="btngroup">'
              f'<a class="btn" href="/places?person={pq}" title="Where the photos with {them} were taken">{ic("map", 16)}Places</a>'
              f'<a class="btn" href="/calendar?person={pq}" title="The days with {them} in photos">{ic("calendar", 16)}Calendar</a>'
              f'</div></div>')
        body = (f'<h1>Photos together</h1>{pick}{sw}{go}<p class="muted">{summary}</p>'
                + (photo_grid(sp, pg, per, q(sort=""), old) if rows else '<p class="muted">No photos with all of them.</p>'))
        return page(" + ".join(names[i] or "Unnamed" for i in ids), body, "together")

    UTABS = (("worth", "Worth a look", "Clear faces in photos where people you named are: often relatives and friends."),
             ("other", "Other clear faces", "Clear faces in photos without anyone you named."),
             ("small", "Small or unclear", "Faces too small or blurry to group: mostly background and crowds."),
             ("all", "All", "Every face that isn't in a group."))

    def unsorted_sets(d):
        """Each Unsorted tab's faces (indexes into face_data, clearest first, side-on last)."""
        def make():
            fd, person = face_data(d), state(d)[0]
            st = get_settings(d)
            base = person < 0
            clear = (fd["score"] >= st["min_score"]) & (fd["px"] >= st["min_px"])
            named = np.array([r[0] for r in d.execute("SELECT id FROM persons WHERE name IS NOT NULL")], np.int64)
            withn = np.isin(fd["photo"], np.unique(fd["photo"][np.isin(person, named)]))
            order = np.lexsort((-(fd["score"] * np.minimum(fd["px"], 160)), side_faces(d, fd["ids"])))
            want = {"worth": base & clear & withn, "other": base & clear & ~withn, "small": base & ~clear,
                    "all": base}
            return {k: order[m[order]] for k, m in want.items()}
        return memo("unsorted_sets", make)

    @app.route("/unsorted")
    def unsorted():
        d = db()
        tab = request.args.get("show", "worth")
        tab = tab if tab in dict((k, 1) for k, *_ in UTABS) else "worth"
        byph = request.args.get("by") == "photo"
        sets = unsorted_sets(d)
        fd = face_data(d)
        idx = sets[tab]
        q = lambda **kw: "/unsorted?" + "&".join(f"{k}={v}" for k, v in {"show": tab, **({"by": "photo"} if byph else {}), **kw}.items() if v)
        tabs = ('<div class="tabs">' + "".join(
            f'<a href="/unsorted?show={k}{"&by=photo" if byph else ""}" class="{"on" if k == tab else ""}" title="{tip}">{t} '
            f'<span class="muted">{len(sets[k]):,}</span></a>' for k, t, tip in UTABS)
            + f'<a class="tright" href="{q(by="" if byph else "photo")}">{"Show faces" if byph else "Show by photo"}</a></div>')
        help_ = dict((k, tip) for k, _, tip in UTABS)[tab]
        if byph:  # one row per photo: its faces of this tab, and one button for all of them
            per = per_arg("groups")
            pg = pg_arg()
            ph = fd["photo"][idx]
            ups, first, cnt = np.unique(ph, return_index=True, return_counts=True)
            o = np.lexsort((first, -cnt))  # most faces first
            ups, cnt = ups[o], cnt[o]
            total = len(ups)
            rows = []
            for p, n in zip(ups[(pg - 1) * per: pg * per].tolist(), cnt[(pg - 1) * per: pg * per].tolist()):
                allf = fd["ids"][idx[ph == p]].tolist()
                fids = allf[:24]
                btn = (f'<button onclick="delRow({allf})" title="Strangers, a crowd, a poster: removes these faces from Whoto '
                       f'(the photo stays). Undo can bring them back">Delete{f" {n} faces" if n > 1 else ""}</button>')
                rows.append(f'<div class="urow"><a href="/photo/{p}" data-view="{p}" class="uph"><img loading="lazy" src="/thumb/{p}.jpg" alt=""></a>'
                            f'<div class="ufaces">' + "".join(f'<img loading="lazy" src="/face/{f}.jpg" alt="">' for f in fids)
                            + (f'<span class="muted">+{n - len(fids)}</span>' if n > len(fids) else "") + f'</div>{btn}</div>')
            body = (f'<h1>Unsorted faces</h1>{tabs}<p class="muted">{help_} {total:,} photos, the most faces first. '
                    f'Click a photo to open it.</p>' + ("".join(rows) or '<p class="muted">Nothing here.</p>')
                    + pager(pg, total, per, q(), "groups"))
            return page("Unsorted faces", body, "unsorted")
        pg, per = pg_arg(), per_arg("faces")
        total = len(idx)
        sl = idx[(pg - 1) * per: pg * per]
        rows = [{"id": int(i), "photo_id": int(p)} for i, p in zip(fd["ids"][sl], fd["photo"][sl])]
        body = (f'<h1>Unsorted faces</h1>{tabs}<p class="muted">{help_} {total:,} faces, clearest first. '
                f'Select faces (shift-click selects a range) and assign them to someone'
                f', or delete the ones that don\'t matter.</p>'
                f'<div class="bar sticky"><button onclick="selAll()">Select page</button><button data-needsel disabled onclick="selNone()">Clear</button><span id="selc" class="selc"></span><span class="selhint muted">Click faces to select them (shift-click: a range)</span>'
                f'<button data-needsel disabled class="pri" onclick="pickPerson(\'Assign the selected faces to…\').then(p=>p&&selAct(\'/api/faces/assign\',{{ids:[...sel],name:p.name}}))">Assign to…</button>'
                f'<button data-needsel disabled onclick="delSel()" title="Not a face, or a face that shouldn\'t be used at all: removes it from Whoto">Delete faces</button>'
                f'{per_select("faces", per, total)}</div>'
                + (faces_grid(rows) if rows else '<p class="muted">Nothing here.</p>') + pager(pg, total, per, q(), "faces"))
        return page("Unsorted faces", body, "unsorted")

    LEAFLET = '<link rel="stylesheet" href="/lib/leaflet.css"><script src="/lib/leaflet.js"></script>'
    LEAFLET_CLUSTER = '<link rel="stylesheet" href="/lib/MarkerCluster.css"><script src="/lib/leaflet.markercluster.js"></script>'

    def photo_strip(rows, cur=None):
        return '<div class="pstrip">' + "".join(
            f'<a href="/photo/{r[0]}" class="{"cur" if r[0] == cur else ""}" title="{escape(r[1] or "")}">'
            f'<img loading="lazy" src="/thumb/{r[0]}.jpg" alt=""></a>' for r in rows) + '</div>'

    BOX_TIP = {"named": "Named, confirmed by you", "guess": "Named by Whoto’s guess: confirm it if it’s right",
               "unnamed": "A group without a name", "none": "Not in any group yet"}

    @app.route("/photo/<int:phid>")
    def photo(phid):
        d = db()
        ph = d.execute("SELECT * FROM photos WHERE id=?", (phid,)).fetchone()
        if not ph:
            abort(404)
        faces = d.execute("SELECT f.*, p.name, p.hidden FROM faces f LEFT JOIN persons p ON p.id=f.person_id "
                          "WHERE photo_id=? ORDER BY f.x1", (phid,)).fetchall()
        boxes = ""
        for f in faces:
            lbl = escape(f["name"] or ("Unnamed" if f["person_id"] else "?")) + (" ✓" if f["pinned"] else "")
            href = f"/p/{f['person_id']}" if f["person_id"] else "/unsorted"
            kind = "none" if not f["person_id"] else "unnamed" if not f["name"] else "named" if f["pinned"] else "guess"
            boxes += (f'<a class="box {kind}" href="{href}" data-fid="{f["id"]}" data-pid="{f["person_id"] or ""}" '
                      f'data-name="{escape(f["name"] or "")}" data-conf="{f["pinned"]}" title="{BOX_TIP[kind]} · click to select · right-click for options" '
                      f'style="left:{f["x1"] * 100:.2f}%;top:{f["y1"] * 100:.2f}%;'
                      f'width:{(f["x2"] - f["x1"]) * 100:.2f}%;height:{(f["y2"] - f["y1"]) * 100:.2f}%"><span>{lbl}</span></a>')
        nf = len(faces)
        more = ('<details class="more"><summary class="btn" title="More: delete faces">' + ic("more", 16) + 'More</summary><div class="menu" style="left:auto;right:0">'
                + f'<button id="pdelb" class="mdanger" onclick="this.closest(\'details\').open=false;fdel({phid})" '
                f'data-all="For photos of people you don&#39;t know: removes {"every face" if nf > 1 else "the face"} in this photo from '
                f'Whoto. Undo can bring {"them" if nf > 1 else "it"} back."><b>Delete {"all " + str(nf) + " faces" if nf > 1 else "the face"}</b>'
                f'<span>For photos of people you don\'t know: removes {"every face" if nf > 1 else "the face"} in this photo from '
                f'Whoto. Undo can bring {"them" if nf > 1 else "it"} back.</span></button></div></details>' if nf else "")
        bar = (f'<div class="bar"><button onclick="history.back()">← Back</button>'
               f'<span class="pnav" id="pnav" hidden><button id="pprev" title="Previous photo (←)">‹</button>'
               f'<span class="muted" id="ppos"></span><button id="pnext" title="Next photo (→)">›</button></span>'
               f'<button onclick="findFaces({phid},this)" title="Look at this photo again, more closely, for faces the scan missed '
               f'(small or far away). Faces already here and their names are kept">{ic("scan", 16)}Find more faces</button>'
               f'<button onclick="drawFace(document.querySelector(\'.stage[data-zoom]\'))" title="Drag a box around a face Whoto '
               f'didn\'t find, then say who it is">{ic("addbox", 16)}Add a face</button>{more}'
               f'<span id="fselbar" class="fselbar"></span><span class="muted">Click faces to select them · right-click for more · scroll to zoom</span></div>')

        # --- people
        rows = []
        for f in faces:
            nm = f["name"]
            who = (f'<a href="/p/{f["person_id"]}">{escape(nm)}</a>' if nm else
                   f'<a href="/p/{f["person_id"]}" class="muted">Not named yet</a>' if f["person_id"] else '<span class="muted">Not in a group</span>')
            state_ = ('<span class="pok" title="You said this is them">✓ Confirmed</span>' if f["pinned"] and nm else
                      f'<button class="sm" onclick="faceAct(\'confirm\',{f["id"]},{f["person_id"]})" title="Yes, this is {escape(nm)}">✓ Yes</button>'
                      if nm else "")
            rows.append(f'<div class="pperson" data-fid="{f["id"]}"><img src="/face/{f["id"]}.jpg" alt="" loading="lazy">'
                        f'<div class="ppn">{who}{"" if f["pinned"] or not nm else "<span class=muted> · guessed by Whoto</span>"}</div>'
                        f'{state_}<button class="sm" onclick="faceAct(\'name\',{f["id"]},{f["person_id"] or "null"})" '
                        f'title="{"Someone else? " if nm else ""}Say who this is">{"Not them?" if nm else "Name…"}</button></div>')
        named = []
        for f in faces:
            if f["name"] and f["person_id"] not in [x[0] for x in named]:
                named.append((f["person_id"], f["name"]))
        tog = ""
        if len(named) >= 2:
            tog = (f'<a class="plink" href="/together?ids={",".join(str(x[0]) for x in named)}">{ic("venn", 15)}'
                   f'Other photos with {escape(", ".join(x[1] for x in named[:-1]))} and {escape(named[-1][1])} together</a>')
        people = (f'<section><h3>People <span class="muted">{nf}</span></h3>' + "".join(rows) + tog + '</section>' if nf else
                  '<section><h3>People</h3><p class="muted">No faces found. <b>Find more faces</b> looks again more closely, '
                  'or <b>Add a face</b> to draw one.</p></section>')

        # --- when
        taken = ph["taken"]
        day = taken[:10] if taken and re.match(r"\d{4}-\d\d-\d\d", taken) else None
        sameday = d.execute("SELECT id, taken FROM photos WHERE taken >= ? AND taken < ? ORDER BY taken, id",
                            (day, day + "~")).fetchall() if day else []
        when = (f'<section><h3>When</h3><p class="pbig">{escape(nice_date(taken))}</p>'
                + (f'<a class="plink" href="/calendar?d={day}">{ic("together", 15)}All {len(sameday):,} photos from that day</a>'
                   if len(sameday) > 1 else "") + '</section>')

        # --- where
        gp = d.execute("SELECT lat, lon, place FROM photo_gps WHERE photo_id=? AND lat IS NOT NULL", (phid,)).fetchone()
        where, near = "", []
        if gp:
            dl, dlo = 0.009, 0.009 / max(0.05, math.cos(math.radians(gp[0])))  # about 1 km
            cand = d.execute("SELECT g.photo_id, p.taken, g.lat, g.lon FROM photo_gps g JOIN photos p ON p.id=g.photo_id "
                             "WHERE g.lat BETWEEN ? AND ? AND g.lon BETWEEN ? AND ? AND g.photo_id != ?",
                             (gp[0] - dl, gp[0] + dl, gp[1] - dlo, gp[1] + dlo, phid)).fetchall()
            near = sorted((r for r in cand if not (day and (r[1] or "").startswith(day))),
                          key=lambda r: (r[2] - gp[0]) ** 2 + ((r[3] - gp[1]) * math.cos(math.radians(gp[0]))) ** 2)
            where = (f'<section><h3>Where</h3><p class="pbig">{escape(gp["place"] or f"{gp[0]:.4f}, {gp[1]:.4f}")}</p>'
                     f'<div id="mini" class="minimap" title="Show on the big map"></div>{LEAFLET}'
                     f'<script>miniMap({gp[0]},{gp[1]},{phid})</script>'
                     f'<a class="plink" href="/places?photo={phid}">{ic("map", 15)}Show on the map'
                     + (f' · {len(near):,} photos within 1 km on other days' if near else "") + '</a></section>')
        else:  # no location in the file: say so
            where = ('<section><h3>Where</h3><p class="muted">No location saved in this photo '
                     '(the camera or phone didn’t record one).</p></section>')

        # --- camera and file
        exif, real = photo_exif(ph["path"])
        if real:
            exif.append(("Size", f"{real[0]:,} × {real[1]:,} pixels ({real[0] * real[1] / 1e6:.1f} MP)"
                         + (f" · {ph['size'] / 1e6:.1f} MB" if ph["size"] else "")))
        cam = ('<section><h3>Camera</h3><dl class="pdl">' + "".join(f'<dt>{k}</dt><dd>{escape(v)}</dd>' for k, v in exif)
               + '</dl></section>' if exif else "")
        sp = shown_path(ph["path"])
        cut = max(sp.rfind("/"), sp.rfind(chr(92)))  # D:\Photos\a.jpg or /home/me/a.jpg
        folder, fname = sp[:cut], sp[cut + 1:]
        copies = ""
        if COPIES["state"] == "done" and COPIES["key"] == copies_key(d):
            skip = {tuple(r) for r in d.execute("SELECT a, b FROM not_copies")}
            for kind, ms in copy_sets(COPIES["pairs"], skip):
                if phid in ms:
                    others = _in(d, "SELECT id, path, width, height FROM photos WHERE id IN (?)", [m for m in ms if m != phid])
                    copies = (f'<div class="pcopies"><b>{"Copies" if kind == "same" else "Nearly the same shot"} elsewhere:</b>'
                              + "".join(f'<div class="pcopy"><a href="/photo/{o["id"]}"><img src="/thumb/{o["id"]}.jpg" alt=""></a>'
                                        f'<span class="path">{escape(shown_path(o["path"]))}</span>'
                                        f'<button class="sm" onclick="api(\'/api/copies/leaveout\',{{sets:[{{keep:{phid},drop:[{o["id"]}]}}]}})" '
                                        f'title="Keep this photo; leave that one out of Whoto (the file isn\'t touched; Undo brings it back)">'
                                        f'Leave out that one</button></div>' for o in others) + '</div>')
                    break
        filesec = (f'<section><h3>File</h3><p class="pfile"><b>{escape(fname)}</b><br><span class="path">{escape(folder)}</span></p>'
                   f'<button onclick="reveal({phid},this)" title="Open the folder with this photo selected">Show in folder</button>'
                   f'{copies}</section>')

        # --- strips under the photo
        under = ""
        if len(sameday) > 1:
            i = next((k for k, r in enumerate(sameday) if r[0] == phid), 0)
            lo = max(0, min(i - 12, len(sameday) - 30))
            under += (f'<div class="shead"><h3>Same day</h3><span class="muted">{len(sameday):,} photos</span>'
                      f'<a href="/calendar?d={day}">See all</a></div>' + photo_strip(sameday[lo:lo + 30], phid))
        if near:
            under += (f'<div class="shead"><h3>Nearby</h3><span class="muted">{len(near):,} photos within 1 km, other days</span>'
                      f'<a href="/places?photo={phid}">Show on the map</a></div>' + photo_strip(near[:30]))

        body = (bar + '<div class="pdet"><div class="pmain">'
                f'<div class="zwrap"><div class="stage" data-zoom data-id="{phid}"><img src="/img/{phid}.jpg" draggable="false">{boxes}</div></div>'
                + ('<div class="boxkey"><span><i class="k-named"></i>named</span><span><i class="k-guess"></i>guessed</span>'
                   '<span><i class="k-unnamed"></i>no name yet</span><span><i class="k-none"></i>no group</span></div>' if faces else '')
                + f'{under}</div><aside class="pinfo">{people}{when}{where}{cam}{filesec}</aside></div>'
                f'<script>photoNav({phid})</script>')
        return page(os.path.basename(ph["path"]), body)

    WEEK = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
    SHOW_WHAT = {"": "", "people": " with people", "named": " with people you named"}
    DAY_RE = r"\d{4}-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])"

    PEOPLE_MAX = 5  # people picked at once (Photos together, Calendar, Places)

    def people_arg(d, key="person"):
        """[(id, name)] from ?person=1,2,3: the people picked (up to PEOPLE_MAX, ones that exist)."""
        want = list(dict.fromkeys(int(x) for x in request.args.get(key, "").split(",") if x.strip().isdigit()))[:PEOPLE_MAX]
        names = {r["id"]: r["name"] for r in _in(d, "SELECT id, name FROM persons WHERE id IN (?)", want)} if want else {}
        return [(i, names[i] or "Unnamed group") for i in want if i in names]

    def who_text(ppl):
        nm = [n for _, n in ppl]
        return nm[0] if len(nm) == 1 else ", ".join(nm[:-1]) + " and " + nm[-1]

    def who_bar(d, param, ppl, label=""):
        """The people picked, like Photos together: a chip each (× takes them out), then a box to type the next
        name (↑↓ Enter; Backspace in the empty box takes out the last one). Up to PEOPLE_MAX."""
        covers = pick_covers(d, [i for i, _ in ppl])
        chips = "".join(f'<span class="chip">' + (f'<img src="/face/{covers[i]}.jpg" alt="">' if covers.get(i) else "")
                        + f'<a href="/p/{i}">{escape(n)}</a>'
                        f'<button class="x wx" title="Take {escape(n)} out" data-param="{param}" data-id="{i}" onclick="whoDel(this)">×</button></span>'
                        for i, n in ppl)
        box = (f'<input type="text" class="whoin" data-param="{param}" autocomplete="off" spellcheck="false" '
               f'placeholder="{"Add someone else…" if ppl else "Type a name to see only their photos…"}" '
               f'title="Only the photos all of them are in">' if len(ppl) < PEOPLE_MAX else
               f'<span class="muted wmax">Up to {PEOPLE_MAX} people</span>')
        return f'<div class="chips whochips">{chips}{box}</div>'

    def pick_covers(d, ids):
        """{person id: face shown next to their name} for a few people, without building the whole People summary."""
        if not ids:
            return {}
        hit = memos.get("people")  # already built (the People page was opened): use it
        if hit:
            return {r["id"]: r["cover"] for r in hit[1] if r["id"] in ids}
        out = {r["id"]: r["cover"] for r in memo("named", lambda: named_people(d)) if r["id"] in ids}
        for i in ids:
            if i not in out:  # an unnamed group
                r = d.execute("SELECT id FROM faces WHERE person_id=? ORDER BY IFNULL(turn,9)<?, pinned DESC, "
                              "score*MIN(px,160) DESC LIMIT 1", (i, SIDE_TURN)).fetchone()
                if r:
                    out[i] = r[0]
        return out

    def cal_sql(show, who):
        """SQL keeping only the photos (alias p) of the Show filter, and that all of these people (`who`) are in."""
        ids = (who,) if isinstance(who, int) else (who or ())
        return show_sql(show, "p") + "".join(f" AND EXISTS(SELECT 1 FROM faces cf{k} WHERE cf{k}.photo_id=p.id AND cf{k}.person_id={int(i)})"
                                             for k, i in enumerate(ids))

    def cal_photos(d, show, who=None):
        """The photos of the Show filter that all of these people (`who`) are in: a numpy array of ids, or None for all.
        From the face cache (in the database this is one subquery per photo: seconds on a big library)."""
        ids = (who,) if isinstance(who, int) else tuple(who or ())
        fd, person = face_data(d), state(d)[0]
        keep = None
        for i in ids:
            ph = np.unique(fd["photo"][person == i])
            keep = ph if keep is None else np.intersect1d(keep, ph, assume_unique=True)
        if not ids and show:
            if show == "people":
                ph = np.unique(fd["photo"])
            else:  # named: anyone with a name (hidden too, like show_sql)
                named = np.array([r[0] for r in d.execute("SELECT id FROM persons WHERE name IS NOT NULL")], np.int64)
                ph = np.unique(fd["photo"][np.isin(person, named)])
            keep = ph
        return keep

    def cal_info(d, show, who=None):
        """(days, photos without a readable date, candidates, faces). days: {'YYYY-MM-DD': (photos that day, its
        picture, picture has someone you named)} for every day with photos. The picture: the best photo with someone
        you named (if there is one that day), else the best of the day (see cal_best). candidates: {day: [(score,
        photo)]}, the 4 best by what's known without looking (cal_best then looks at their faces); faces: {photo:
        the biggest face of someone you named}."""
        def make():
            po, fd, person = photo_order(d), face_data(d), state(d)[0]
            nn = np.array([r[0] for r in d.execute("SELECT id FROM persons WHERE name IS NOT NULL AND hidden=0")], np.int64)
            ni = np.nonzero(np.isin(person, nn))[0]
            named = set(np.unique(fd["photo"][ni]).tolist())
            # how good a photo looks without opening it: its size (screenshots lose), and its biggest named face
            q = po.get("q")
            if q is None:  # photos change only in a scan
                q = po["q"] = {r[0]: 0.35 * min(max(math.log2(max(r[1], 1) / 3e5) / math.log2(8e6 / 3e5), 0), 1) - (0.3 if r[2] else 0)
                               for r in d.execute("SELECT id, IFNULL(width, 0) * IFNULL(height, 0), lower(path) LIKE '%.png' FROM photos")}
            o = ni[np.argsort(fd["px"][ni], kind="stable")]  # the biggest face of each photo last: it wins below
            bf = dict(zip(fd["photo"][o].tolist(), fd["ids"][o].tolist()))
            bpx = dict(zip(fd["photo"][o].tolist(), fd["px"][o].tolist()))
            bsc = dict(zip(fd["photo"][o].tolist(), fd["score"][o].tolist()))
            ph_, cnt_ = np.unique(fd["photo"][ni], return_counts=True)
            cnt = dict(zip(ph_.tolist(), cnt_.tolist()))
            lp300 = math.log2(300) - 5
            pre = lambda p: q.get(p, 0) + ((0.45 * min(max((math.log2(max(bpx[p], 1)) - 5) / lp300, 0), 1) + 0.2 * bsc[p]
                                           + 0.05 * min(cnt[p] - 1, 2)) if p in bpx else 0)
            keep = cal_photos(d, show, who)
            keep_s = None if keep is None else set(keep.tolist())
            out, ok = {}, {}
            for t, pid in po["bytime"]:
                if keep_s is not None and pid not in keep_s:
                    continue
                day = t[:10]
                if day not in ok:
                    ok[day] = bool(re.fullmatch(DAY_RE, day))
                if not ok[day]:
                    continue
                v = out.get(day)
                if v is None:
                    v = out[day] = [0, [], []]
                v[0] += 1
                v[1].append(pid)
                if pid in named:
                    v[2].append(pid)
            days, cands = {}, {}
            for k, (n, alls, ns) in out.items():
                c = cands[k] = sorted(((pre(p), p) for p in (ns or alls)), reverse=True)[:4]
                days[k] = (n, c[0][1], bool(ns))
            good = len(po["good"]) if keep is None else len(np.intersect1d(po["good"], keep, assume_unique=True))
            return days, max(good - sum(v[0] for v in days.values()), 0), cands, bf
        return memo(("cal", show, who), make)

    CAL_SEED = random.getrandbits(32)  # the Calendar's pictures: another of the best each time Whoto starts
    QFACE = {}  # face id -> (sharpness 0..1, too dark / bright: minus): face pictures never change

    def face_q(d, fids):
        need = [f for f in set(fids) if f not in QFACE]
        for fid, th in (_in(d, "SELECT id, thumb FROM face_blobs WHERE id IN (?)", need) if need else ()):
            sh, lt = 0.5, 0.0
            a = cv2.imdecode(np.frombuffer(th, np.uint8), cv2.IMREAD_GRAYSCALE) if th else None
            if a is not None and a.size:
                g = cv2.resize(a, (112, 112))
                v, br = cv2.Laplacian(g, cv2.CV_64F).var(), float(g.mean())
                sh = min(max(math.log(max(v, 1) / 30) / math.log(1000 / 30), 0), 1)
                lt = -0.3 * min(max((70 - br) / 40, 0), 1) - 0.2 * min(max((br - 190) / 40, 0), 1)
            QFACE[fid] = (sh, lt)
        return QFACE

    def cal_best(d, show, who, ks):
        """The best photo of these days: of their candidates (cal_info), the one that also has the sharpest, best lit
        face of someone you named (or one nearly as good, so the pictures change a little from start to start)."""
        _, _, cands, bf = cal_info(d, show, who)
        cs = [c for k in ks for c in cands.get(k, ())]
        if not cs:
            return None
        fq = face_q(d, [bf[p] for _, p in cs if p in bf])
        def score(c):
            sh, lt = fq.get(bf.get(c[1]), (0.5, 0.0))
            return c[0] + 0.5 * sh + lt
        sc = [(score(c), c[1]) for c in cs]
        top = max(x for x, _ in sc)
        # any of the ones nearly as good: a new pick each time Whoto starts, the same while it runs
        return random.Random(f"{CAL_SEED}/{ks[0]}/{len(ks)}").choice(sorted(p for x, p in sc if x >= top - 0.08))

    def cal_days(d, show, who=None):
        return cal_info(d, show, who)[0]

    @app.route("/calendar")
    def calendar_page():
        import calendar as _cal
        import bisect
        d = db()
        show = show_arg()
        ppl = people_arg(d)
        person = tuple(i for i, _ in ppl)  # only the photos all of them are in
        pname = who_text(ppl) if ppl else ""
        show = "" if person else show
        days = cal_days(d, show, person or None)
        sq = (f"&show={show}" if show else "") + (f"&person={','.join(map(str, person))}" if person else "")
        what = f" with {escape(pname)}" if person else SHOW_WHAT[show]
        today = time.strftime("%Y-%m-%d")
        plural = lambda n, w="photo": f"{n:,} {w}{'' if n == 1 else 's'}"
        url = lambda q: f"/calendar?{q}{sq}" if q else ("/calendar" + ("?" + sq[1:] if sq else ""))
        pbar = who_bar(d, "person", ppl, "Whose photos")

        def stabs(q):
            if person:
                return pbar
            return pbar + ('<div class="tabs"><span class="tlbl">Show</span>' + "".join(
                f'<a href="/calendar?{q + "&" if q else ""}{"show=" + k if k else ""}" class="{"on" if k == show else ""}">{t}</a>'
                for k, t in SHOWS) + '</div>')

        def crumb(*parts):
            return ('<div class="calcrumb">' + " › ".join(
                f'<a href="{u}">{escape(t)}</a>' if u else f'<b>{escape(t)}</b>' for t, u in parts) + '</div>')

        def keys(prev, nxt, what_):  # ← → go to the previous / next one
            return (f'<script>calKeys({json.dumps(prev)},{json.dumps(nxt)})</script>'
                    + (f'<span class="calhint">← → keys: {what_}</span>' if prev or nxt else ""))

        cands = cal_info(d, show, person or None)[2]
        best = lambda ks: cal_best(d, show, person or None, ks)

        def cover(ks):  # the best picture of these days (of the 8 days that look best, with someone you named)
            pool = [k for k in ks if days[k][2]] or ks
            return best(sorted(pool, key=lambda k: -cands[k][0][0])[:8])
        mname = lambda k: f"{_cal.month_name[int(k[5:7])]} {k[:4]}"
        dname = lambda k: f"{int(k[8:])} {_cal.month_name[int(k[5:7])]}"
        longname = lambda k: nice_date(k + " 00:00:00").split(",")[0]
        allk = sorted(days)
        years = sorted({k[:4] for k in days}, reverse=True)
        if not years:
            body = ('<h1>Calendar</h1>' + stabs("") + f'<p class="muted">No photos{what} with a date yet.</p>')
            return page("Calendar" + (f" · {pname}" if person else ""), body, "calendar")

        # ---- one day: all its photos, who's in them, and the same day in other years
        day = request.args.get("d", "")
        if re.fullmatch(DAY_RE, day):
            ppl = d.execute("SELECT q.id, q.name, COUNT(DISTINCT p.id) FROM photos p JOIN faces f ON f.photo_id=p.id "
                            "JOIN persons q ON q.id=f.person_id WHERE p.taken >= ? AND p.taken < ? AND q.name IS NOT NULL "
                            "AND q.hidden=0" + cal_sql(show, person) + " GROUP BY q.id ORDER BY 3 DESC, q.name", (day, day + "~")).fetchall()
            w = request.args.get("who", "")
            who = int(w) if w.isdigit() and int(w) in {r[0] for r in ppl} else None
            wq = f"&who={who}" if who else ""
            phs = [{"id": r[0], "taken": r[1]} for r in d.execute(
                "SELECT p.id, p.taken FROM photos p WHERE p.taken >= ? AND p.taken < ?" + cal_sql(show, person)
                + (" AND EXISTS(SELECT 1 FROM faces wf WHERE wf.photo_id=p.id AND wf.person_id=?)" if who else "")
                + " ORDER BY p.taken DESC, p.id DESC", (day, day + "~") + ((who,) if who else ()))]
            old = request.args.get("sort") == "old"
            if old:
                phs.reverse()
            i, j = bisect.bisect_left(allk, day), bisect.bisect_right(allk, day)
            prv = allk[i - 1] if i > 0 else None
            nxt = allk[j] if j < len(allk) else None
            nav = ('<div class="calnav">'
                   + (f'<a class="btn" href="{url("d=" + prv)}" title="The day before with photos">‹ {escape(longname(prv))}</a>' if prv else "")
                   + (f'<a class="btn" href="{url("d=" + nxt)}" title="The next day with photos">{escape(longname(nxt))} ›</a>' if nxt else "")
                   + keys(prv and url("d=" + prv), nxt and url("d=" + nxt), "the day before / after") + '</div>')
            mdays = [k for k in allk if k.startswith(day[:7])]
            strip = (f'<div class="cstrip"><span class="tlbl">{_cal.month_name[int(day[5:7])]}</span>' + "".join(
                f'<a class="cd{" on" if k == day else ""}{" today" if k == today else ""}" href="{url("d=" + k)}" '
                f'title="{escape(longname(k))}: {plural(days[k][0])}">{int(k[8:])}</a>' for k in mdays) + '</div>') if len(mdays) > 1 else ""
            covers = {r["id"]: r["cover"] for r in memo("people", lambda: people_summary(d))}
            chips = ""
            if ppl:
                chips = ('<div class="cppl"><span class="tlbl">Who</span>'
                         f'<a class="cpp all{"" if who else " on"}" href="{url("d=" + day)}">Everyone</a>'
                         + "".join(f'<a class="cpp{" on" if pid_ == who else ""}{" xtra" if ix >= 12 and pid_ != who else ""}" '
                                   f'href="{url(f"d={day}&who={pid_}")}" title="Only the photos with {escape(nm)}">'
                                   + (f'<img src="/face/{covers[pid_]}.jpg" alt="">' if covers.get(pid_) else "")
                                   + f'{escape(nm)} <span class="muted">{n_:,}</span></a>' for ix, (pid_, nm, n_) in enumerate(ppl))
                         + (f'<button class="cpp all cmore" onclick="this.parentNode.classList.add(\'open\')">+{len(ppl) - 12} more</button>'
                            if len(ppl) > 12 else "") + '</div>')
            other = [k for k in reversed(allk) if k[5:] == day[5:] and k != day]
            otd = ('<div class="cppl"><span class="tlbl">Same day in other years</span>' + "".join(
                f'<a class="cpp all" href="{url("d=" + k)}" title="{escape(longname(k))}">{k[:4]} <span class="muted">{days[k][0]:,}</span></a>'
                for k in other[:12]) + '</div>') if other else ""
            n_all = days.get(day, (0,))[0]
            whoname = next((nm for pid_, nm, _ in ppl if pid_ == who), "")
            title = longname(day)
            body = (crumb(("Calendar", url("")), (day[:4], url("y=" + day[:4])), (_cal.month_name[int(day[5:7])], url("m=" + day[:7])), (dname(day), ""))
                    + f'<h1>{escape(title)}{" · Today" if day == today else ""}</h1>{nav}{strip}{chips}{otd}{stabs("d=" + day + wq)}'
                    + (f'<p class="muted">{plural(len(phs))} with {escape(whoname)}, of {plural(n_all)}{what} that day.</p>' if who else
                       f'<p class="muted">{plural(len(phs))}{what} taken that day.</p>')
                    + (photo_grid(phs, pg_arg(), per_arg("photos"), url(f"d={day}{wq}"), old) if phs else ""))
            return page(title + (f" · {pname}" if person else ""), body, "calendar")

        # ---- one month: a picture for each day
        mm = request.args.get("m", "")
        if re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", mm):
            yy, mo = int(mm[:4]), int(mm[5:])
            first, nd = _cal.monthrange(yy, mo)
            mkeys = sorted({k[:7] for k in days})
            i, j = bisect.bisect_left(mkeys, mm), bisect.bisect_right(mkeys, mm)
            prv = mkeys[i - 1] if i > 0 else None
            nxt = mkeys[j] if j < len(mkeys) else None
            mdays = [k for k in allk if k.startswith(mm)]
            tot = sum(days[k][0] for k in mdays)
            cells = "".join(f'<div class="cw">{w_}</div>' for w_ in WEEK) + "<div></div>" * first
            for dd in range(1, nd + 1):
                k = f"{mm}-{dd:02d}"
                td = " today" if k == today else ""
                if k in days:
                    n, ph = days[k][0], best([k])
                    cells += (f'<a class="cday{td}" href="{url("d=" + k)}" title="{escape(longname(k))}: {plural(n)}">'
                              f'<img loading="lazy" src="/thumb/{ph}.jpg" alt=""><span class="dn">{dd}</span><span class="dc">{n:,}</span></a>')
                else:
                    cells += f'<div class="cday empty{td}"><span class="dn">{dd}</span></div>'
            nav = ('<div class="calnav">'
                   + (f'<a class="btn" href="{url("m=" + prv)}">‹ {mname(prv)}</a>' if prv else "")
                   + (f'<a class="btn" href="{url("m=" + nxt)}">{mname(nxt)} ›</a>' if nxt else "")
                   + keys(prv and url("m=" + prv), nxt and url("m=" + nxt), "the month before / after") + '</div>')
            body = (crumb(("Calendar", url("")), (mm[:4], url("y=" + mm[:4])), (_cal.month_name[mo], ""))
                    + f'<h1>{mname(mm)}</h1>{nav}{stabs("m=" + mm)}'
                    + (f'<p class="muted">{plural(tot)}{what} on {plural(len(mdays), "day")} this month. Click a day to see its photos.</p>'
                       if tot else f'<p class="muted">No photos{what} this month.</p>')
                    + f'<div class="cmonth">{cells}</div>')
            return page(mname(mm) + (f" · {pname}" if person else ""), body, "calendar")

        # no date, or one that can't be read
        nodate = cal_info(d, show, person or None)[1]
        nodate_txt = (f' {plural(nodate)} without a date {"isn&#39;t" if nodate == 1 else "aren&#39;t"} on the calendar.' if nodate else "")
        ycount = {}
        for k, v in days.items():
            ycount[k[:4]] = ycount.get(k[:4], 0) + v[0]

        # ---- one year: twelve small months, each day shaded by how many photos
        yr = request.args.get("y", "")
        if yr in years:
            yi = years.index(yr)
            older = years[yi + 1] if yi + 1 < len(years) else None
            newer = years[yi - 1] if yi > 0 else None
            sel = ('<select title="Go to a year" onchange="location.href=\'/calendar?y=\'+this.value+\'' + sq + '\'">'
                   + "".join(f'<option value="{y_}"{" selected" if y_ == yr else ""}>{y_} ({ycount[y_]:,})</option>' for y_ in years)
                   + '</select>')
            nav = ('<div class="calnav">'
                   + (f'<a class="btn" href="{url("y=" + older)}">‹ {older}</a>' if older else "")
                   + sel + (f'<a class="btn" href="{url("y=" + newer)}">{newer} ›</a>' if newer else "")
                   + keys(older and url("y=" + older), newer and url("y=" + newer), "the year before / after") + '</div>')
            months_ = []
            for mo in range(1, 13):
                mk = f"{yr}-{mo:02d}"
                first, nd = _cal.monthrange(int(yr), mo)
                g = "".join(f'<span class="cw">{w_[0]}</span>' for w_ in WEEK) + "<span></span>" * first
                mt = 0
                for dd in range(1, nd + 1):
                    k = f"{mk}-{dd:02d}"
                    td = " today" if k == today else ""
                    if k in days:
                        n = days[k][0]
                        mt += n
                        lv = 1 if n == 1 else 2 if n <= 5 else 3 if n <= 20 else 4 if n <= 60 else 5
                        g += f'<a class="cd l{lv}{td}" href="{url("d=" + k)}" title="{escape(longname(k))}: {plural(n)}">{dd}</a>'
                    else:
                        g += f'<span class="cd{td}">{dd}</span>'
                hd = (f'<a class="cmt" href="{url("m=" + mk)}" title="See the month">{_cal.month_name[mo]} <span class="muted">{mt:,}</span></a>'
                      if mt else f'<span class="cmt muted">{_cal.month_name[mo]}</span>')
                months_.append(f'<div class="cmon">{hd}<div class="cgrid">{g}</div></div>')
            legend = ('<div class="calleg">Fewer' + "".join(f'<span class="cd l{i}"></span>' for i in range(1, 6)) + 'More photos</div>')
            body = (crumb(("Calendar", url("")), (yr, ""))
                    + f'<h1>{yr}</h1>{nav}{stabs("y=" + yr)}'
                    f'<p class="muted">{plural(ycount[yr])}{what} in {yr}. Click a day to see its photos, '
                    f'or a month for a picture of each day.</p>{legend}<div class="calyear">{"".join(months_)}</div>')
            return page(f"Calendar {yr}" + (f" · {pname}" if person else ""), body, "calendar")

        # ---- every year, and the same day in earlier years
        otd = [k for k in reversed(allk) if k[5:] == today[5:]]
        otd_html = ""
        if otd:
            cards = []
            for k in otd[:12]:
                ago = int(today[:4]) - int(k[:4])
                lbl = "Today" if ago == 0 else ("1 year ago" if ago == 1 else f"{ago} years ago")
                cards.append(f'<a href="{url("d=" + k)}" title="{escape(longname(k))}"><img loading="lazy" src="/thumb/{best([k])}.jpg" alt="">'
                             f'<b>{k[:4]}</b><span>{lbl} · {plural(days[k][0])}</span></a>')
            otd_html = (f'<h2 class="calh2">On this day, {escape(dname(today))}</h2><div class="cotd">{"".join(cards)}</div>')
        ycards = []
        for y_ in years:
            yk = [k for k in allk if k.startswith(y_)]
            per_m = [0] * 12
            for k in yk:
                per_m[int(k[5:7]) - 1] += days[k][0]
            top = max(per_m) or 1
            bars = "".join(f'<i class="{"" if c_ else "z"}" style="height:{max(8, round(100 * c_ / top)) if c_ else 8}%" '
                           f'title="{_cal.month_name[m_ + 1]}: {plural(c_)}"></i>' for m_, c_ in enumerate(per_m))
            ycards.append(f'<a class="cyc" href="{url("y=" + y_)}"><img loading="lazy" src="/thumb/{cover(yk)}.jpg" alt="">'
                          f'<div class="cyb"><div class="cyy">{y_}</div><div class="cyn">{plural(ycount[y_])} · {plural(len(yk), "day")}</div>'
                          f'<div class="cbars">{bars}</div></div></a>')
        tot = sum(ycount.values())
        body = (f'<h1>Calendar{" · " + escape(pname) if person else ""}</h1>' + stabs("")
                + f'<p class="muted">{plural(tot)}{what} over {plural(len(years), "year")}. Click a year to see its days.{nodate_txt}</p>'
                + otd_html + '<h2 class="calh2">Years</h2>' + f'<div class="cyears">{"".join(ycards)}</div>')
        return page("Calendar" + (f" · {pname}" if person else ""), body, "calendar")

    @app.route("/api/search")
    def api_search():
        """The top search box, besides people: years, months and days (to the Calendar), and places (to Places)."""
        import calendar as _cal
        d = db()
        q = " ".join((request.args.get("q") or "").split())
        ql = q.lower()
        if not q:
            return jsonify([])
        days = cal_days(d, "")
        yc, mc = {}, {}
        for k, v in days.items():
            yc[k[:4]] = yc.get(k[:4], 0) + v[0]
            mc[k[:7]] = mc.get(k[:7], 0) + v[0]
        out = []
        months = {}
        for i in range(1, 13):
            months[_cal.month_name[i].lower()] = i
            months[_cal.month_abbr[i].lower()] = i

        def month_no(w):
            w = w.rstrip(".")
            if w.isdigit():
                return int(w) if 1 <= int(w) <= 12 else None
            hit = [i for nm, i in months.items() if len(w) >= 3 and nm.startswith(w)]
            return hit[0] if hit else None

        def add_month(y, mo):
            k = f"{y}-{mo:02d}"
            if mo and k in mc:
                out.append(dict(kind="date", label=f"{_cal.month_name[mo]} {y}", n=mc[k], url=f"/calendar?m={k}"))
        m_ = re.fullmatch(r"(\d{4})\s*[-/.年]\s*(\d{1,2})\s*[-/.月]\s*(\d{1,2})\s*日?", ql)
        if m_:
            k = f"{m_[1]}-{int(m_[2]):02d}-{int(m_[3]):02d}"
            if k in days:
                out.append(dict(kind="date", label=nice_date(k + " 00:00:00").split(",")[0], n=days[k][0], url=f"/calendar?d={k}"))
        for pat, yi, mi in ((r"(\d{4})\s*[-/.年]\s*(\d{1,2})\s*月?", 1, 2), (r"(\d{1,2})\s*[-/.]\s*(\d{4})", 2, 1),
                            (r"([a-z]+)\.?\s+(\d{4})", 2, 1), (r"(\d{4})\s+([a-z]+)", 1, 2)):
            m_ = re.fullmatch(pat, ql)
            if m_:
                mo = month_no(m_[mi])
                if mo:
                    add_month(m_[yi], mo)
        m_ = re.fullmatch(r"(\d{2,4})\s*年?", ql)
        if m_:
            for y in sorted((y for y in yc if y.startswith(m_[1])), reverse=True)[:5]:
                out.append(dict(kind="date", label=y, n=yc[y], url=f"/calendar?y={y}"))
        if len(ql) >= 2 and not ql.isdigit():
            plist = memo("place_list", lambda: d.execute(
                "SELECT place, COUNT(*), MIN(lat), MIN(lon), MAX(lat), MAX(lon) FROM photo_gps "
                "WHERE place IS NOT NULL AND lat IS NOT NULL GROUP BY place").fetchall())
            agg = {}
            for place, n, s_, w_, n_, e_ in plist:
                parts = place.split(", ")
                for i, part in enumerate(parts):
                    pl = part.lower()
                    if ql in pl:
                        a = agg.setdefault(", ".join(parts[i:]), [0, 90.0, 180.0, -90.0, -180.0, pl.startswith(ql) or pl.startswith("near " + ql)])
                        a[0] += n
                        a[1], a[2], a[3], a[4] = min(a[1], s_), min(a[2], w_), max(a[3], n_), max(a[4], e_)
                        break
            for key, (n, s_, w_, n_, e_, starts) in sorted(agg.items(), key=lambda kv: (not kv[1][5], -kv[1][0]))[:6]:
                out.append(dict(kind="place", label=key, n=n, url=f"/places?box={s_:.5f},{w_:.5f},{n_:.5f},{e_:.5f}"))
        return jsonify(out[:10])

    @app.route("/day/<day>")
    def day_page(day):
        show = show_arg()
        return redirect(f"/calendar?d={day}" + (f"&show={show}" if show else ""))

    NOPEOPLE = "p.nfaces=0 AND p.error IS NULL"

    @app.route("/photos")
    def all_photos():
        """Every photo in the library, newest first (duplicates too: they're only left out when you say so)."""
        d = db()
        po = photo_order(d)

        def make():
            ids = po["ids"][np.argsort(po["rank"], kind="stable")]  # rank: place when sorted newest first, undated last
            ids = ids[np.isin(ids, po["good"])]  # files that can't be opened (damaged, or not really photos) have nothing to show
            return [{"id": int(i), "taken": po["taken"].get(int(i))} for i in ids.tolist()]
        phs = memo(("allphotos", len(po["ids"])), make)
        phs, old = by_time(phs)
        nod = sum(1 for r in phs if not month_of(r))
        bad = len(po["ids"]) - len(phs)
        body = ('<h1>Photos</h1>'
                '<div class="chips whochips"><input type="text" id="tadd" data-ids="" data-go="/together" data-nofocus="1" '
                'placeholder="Who? Type names to see the photos they’re in together…" autocomplete="off" spellcheck="false"></div>'
                f'<p class="muted">All {len(phs):,} photos in your library, {"oldest" if old else "newest"} first, duplicates included'
                + (f' ({nod:,} without a date are at the end)' if nod else "") + '.'
                + (f' {bad:,} files that can’t be opened (damaged, or not really photos) aren’t shown.' if bad else "") + '</p>'
                + (photo_grid(phs, pg_arg(), per_arg("photos"), "/photos", old) if phs else
                   '<p class="muted">No photos yet: add a folder on <a href="/folders">Folders</a>.</p>'))
        return page("Photos", body, "photos")

    @app.route("/nopeople")
    def nopeople():
        d = db()
        phs = memo("nopeople", lambda: [{"id": r[0], "taken": r[1]} for r in d.execute(
            f"SELECT p.id, p.taken FROM photos p WHERE {NOPEOPLE} ORDER BY p.taken IS NULL, p.taken DESC, p.id DESC")])
        phs, old = by_time(phs)
        body = ('<h1>Photos without people</h1>'
                f'<p class="muted">{len(phs):,} photos where Whoto found no faces: places, things, screenshots … '
                'Some may have people it missed: small, far away, turned away or in the dark. '
                'To check one, open it and click <b>Find more faces</b>, or draw a box with <b>Add a face</b>. '
                'They still show on <a href="/places">Places</a> and on the day pages.</p>'
                + (photo_grid(phs, pg_arg(), per_arg("photos"), "/nopeople", old) if phs else ""))
        return page("Photos without people", body)

    @app.route("/todo")
    def todo():
        """Everything left to sort out, in a sensible order, with one button each. The two slow counts
        (questions and faces to check) are filled in by /api/todo/counts after the page shows."""
        d = db()
        people = memo("people", lambda: people_summary(d))
        small = sum(1 for r in people if not r["name"] and not r["hidden"] and is_stranger(r, 10))
        big = sum(1 for r in people if not r["name"] and not r["hidden"] and not is_stranger(r, 10))
        unsorted_n = len(unsorted_sets(d)["worth"])
        changes = d.execute("SELECT COUNT(*) FROM undo").fetchone()[0]
        lr = d.execute("SELECT v FROM meta WHERE k='last_regroup'").fetchone()
        last = json.loads(lr[0])["time"] if lr else None

        TICON = {"copies": "copy", "q": "merge", "check": "scan", "name": "pen", "strangers": "userx", "unsorted": "inbox", "update": "refresh"}

        def task(key, num, title, text, btn, href=None, onclick=None, done_text="Nothing to do here"):
            n = "…" if num is None else f"{num:,}"
            act = (f'<a class="btn pri" href="{href}">{btn}</a>' if href else f'<button class="pri" onclick="{onclick}">{btn}</button>')
            return (f'<div class="task{" done" if num == 0 else ""}" id="t-{key}"><div class="ticon">{ic(TICON[key], 22)}</div><div class="tnum">{n}</div>'
                    f'<div class="ttext"><div class="ttitle">{title}</div><div class="muted">{text}</div>'
                    f'<div class="tdone muted">✓ {done_text}</div></div><div class="tact">{act}</div></div>')
        tasks = [
            task("q", None, "Same person?", "Groups that look like someone you named. Say yes or no and they're merged "
                 "(or never asked again).", "Answer", "/suggest", done_text="No questions right now"),
            task("check", None, "Faces to check", "Faces in your named people that might be someone else, one at a time: "
                 "yes, no or someone else (keys Y, N, S).", "Start checking", "/check",
                 done_text="All faces of your named people look right"),
            task("name", big, "Groups to name", "Unnamed groups seen in more than 10 photos, on more than one day: probably people you know. "
                 "Open one and type a name.", "Name them", "/strangers?max=0&sort=most", done_text="Every big group has a name"),
            task("copies", None, "Duplicate photos", "The same photo in more than one folder counts everyone in it twice. "
                 "Leave out the extra copies (your files aren't touched).", "Check them", "/copies",
                 done_text="No copies found"),
            task("strangers", small, "Strangers to clean up", "Small unnamed groups (10 photos or fewer), or seen on one day only: mostly people in the "
                 "background. Hide them, or delete their faces.", "Clean up", "/strangers", done_text="No small groups left"),
            task("unsorted", unsorted_n, 'Unsorted faces <span class="tag opt">optional</span>',
                 "Clear faces not in any group, in photos where people you named are: often relatives and friends. "
                 "Assign the ones you care about; delete the rest.", "Sort them", "/unsorted",
                 done_text="Nothing worth a look left"),
            task("update", changes, "Update groups",
                 (f"{changes:,} change{'s' if changes != 1 else ''} since the last update"
                  + (f" ({escape(last)})" if last else "") + ". Sorts every face that isn't confirmed again, using "
                  "everything you've named and confirmed: faces can join the right people and new questions appear. "
                  "<b>Undo can't go back past an update.</b>"),
                 "Update groups", onclick="updateGroups()", done_text="Up to date"),
        ]
        body = ('<h1>To do</h1>' + new_photos_note(d) + '<p class="muted">Work from the top down. Every step can be undone with ↶ Undo '
                '(except updating groups).</p><div class="tasks">' + "".join(tasks) + '</div>'
                '<script>todoCounts();todoCopies()</script>')
        return page("To do", body, "todo")

    def check_queue(d):
        """Faces of named people you haven't confirmed, the least sure first: [(fit, face id, person id)]."""
        def make():
            fd = face_data(d)
            person, conf, _, auto = state(d)
            thr = get_settings(d)["threshold"]
            named = np.array([r[0] for r in d.execute("SELECT id FROM persons WHERE name IS NOT NULL AND hidden=0")], np.int64)
            mi = np.nonzero(np.isin(person, named))[0]
            if not len(mi):
                return []
            fit = person_fit(fd["E"][mi], person[mi], conf[mi], auto[mi], thr)[1]
            un = conf[mi] == 0
            q, f = mi[un], fit[un]
            o = np.argsort(f, kind="stable")
            return list(zip(f[o].tolist(), fd["ids"][q[o]].tolist(), person[q[o]].tolist()))
        return memo("check_queue", make)

    @app.post("/api/check")
    def api_check():
        """The next guesses to check: {total: how many are left (not counting `skip`), items}."""
        d, b = db(), body()
        skip = {int(x) for x in b.get("skip", []) if str(x).isdigit()}
        who = b.get("person")
        q = [x for x in check_queue(d) if x[1] not in skip and (not who or x[2] == int(who))]
        if b.get("sure"):  # the surest first
            q = q[::-1]
        items = q[:max(1, min(int(b.get("n", 20)), 50))]
        rows = {r["id"]: r for r in _in(d, "SELECT id, photo_id, x1, y1, x2, y2, person_id FROM faces WHERE id IN (?)", [f for _, f, _ in items])} if items else {}
        pids = sorted({p for _, _, p in items})
        names = {r[0]: r[1] for r in _in(d, "SELECT id, name FROM persons WHERE id IN (?)", pids)} if pids else {}
        refs = {}
        for p in pids:  # what they look like: their clearest confirmed faces
            refs[p] = [r[0] for r in d.execute("SELECT id FROM faces WHERE person_id=? ORDER BY pinned DESC, IFNULL(turn,9)<?, "
                                                "score*MIN(px,160) DESC LIMIT 5", (p, SIDE_TURN))]
        out = []
        for fit, fid, p in items:
            r = rows.get(fid)
            if not r or r["person_id"] != p:
                continue
            out.append({"fid": fid, "photo": r["photo_id"], "box": [r["x1"], r["y1"], r["x2"], r["y2"]], "pid": p,
                        "name": names.get(p, ""), "fit": round(fit, 3), "refs": [x for x in refs[p] if x != fid][:4]})
        return jsonify(total=len(q) - len(items), items=out)  # total: left besides these

    @app.route("/api/check/people")
    def api_check_people():
        """Named people with guesses to check, the most first: [[id, name, count]]."""
        d = db()
        cnt = {}
        for _, _, p in check_queue(d):
            cnt[p] = cnt.get(p, 0) + 1
        names = {r[0]: r[1] for r in _in(d, "SELECT id, name FROM persons WHERE id IN (?)", list(cnt))} if cnt else {}
        return jsonify(sorted(([p, names.get(p, "?"), n] for p, n in cnt.items()), key=lambda x: -x[2]))

    def named_centres(d):
        """{person id: the average of their confirmed faces} for the people you named (to suggest a name)."""
        def make():
            fd = face_data(d)
            person, conf = state(d)[:2]
            named = [r[0] for r in d.execute("SELECT id FROM persons WHERE name IS NOT NULL AND hidden=0")]
            out = {}
            for p in named:
                m = (person == p) & (conf == 1)
                if m.sum() < 2:
                    m = person == p
                if m.any():
                    c = fd["E"][m].mean(0)
                    out[p] = c / max(np.linalg.norm(c), 1e-9)
            return out
        return memo("named_centres", make)

    def whoto_names(d, ids):
        """What Whoto would call these faces: {face id: (person id, name, kind)}; kind: named (confirmed), guess (in a
        named person, not confirmed) or suggest (no name yet: the named person they look most like, if fairly sure)."""
        rows = _in(d, "SELECT f.id, f.person_id, f.pinned, f.not_person, p.name FROM faces f LEFT JOIN persons p ON p.id=f.person_id "
                      "WHERE f.id IN (?)", ids) if ids else []
        out, need = {}, []
        for r in rows:
            if r["person_id"] and r["name"]:
                out[r["id"]] = (r["person_id"], r["name"], "named" if r["pinned"] else "guess")
            else:
                need.append((r["id"], r["not_person"]))
        if need:
            fd, cen = face_data(d), named_centres(d)
            if cen:
                pids = list(cen)
                C = np.stack([cen[p] for p in pids])
                thr = get_settings(d)["threshold"] + 0.05  # a little stricter than grouping: it's a suggestion
                names = {r[0]: r[1] for r in _in(d, "SELECT id, name FROM persons WHERE id IN (?)", pids)}
                for fid, notp in need:
                    i = np.searchsorted(fd["ids"], fid)
                    if i >= len(fd["ids"]) or fd["ids"][i] != fid:
                        continue
                    sims = C @ fd["E"][i]
                    for j in np.argsort(-sims)[:2]:
                        if pids[j] != notp and sims[j] >= thr:  # never someone you said it isn't
                            out[fid] = (pids[j], names[pids[j]], "suggest")
                            break
        return out

    @app.post("/api/faces/names")
    def faces_names():
        """For the selection bar: what Accept would do with these faces."""
        d, b = db(), body()
        w = whoto_names(d, [int(i) for i in b.get("ids", [])])
        return jsonify({str(f): {"pid": p, "name": n, "kind": k} for f, (p, n, k) in w.items()})

    @app.post("/api/faces/accept")
    def faces_accept():
        """Accept Whoto's names for these faces: its guesses are confirmed, its suggestions given and confirmed."""
        d, b = db(), body()
        w = {f: v for f, v in whoto_names(d, [int(i) for i in b.get("ids", [])]).items() if v[2] != "named"}
        if not w:
            return jsonify(error="Whoto has no name for these faces. Use Name them… instead.")
        pids = sorted({p for p, _, _ in w.values()})
        snap = snapshot(d, pids, list(w))
        for p in pids:
            d.execute("UPDATE persons SET locked=1 WHERE id=?", (p,))
        d.executemany("UPDATE faces SET person_id=?, pinned=1, auto=0, not_person=NULL, ignored=0 WHERE id=?",
                      [(p, f) for f, (p, _, _) in w.items()])
        who = list(dict.fromkeys(n for _, n, _ in w.values()))
        return done(d, snap, f"Confirmed {nfaces(list(w))}: " + ", ".join(who[:4]) + (" …" if len(who) > 4 else ""))

    @app.post("/api/faces/review")
    def faces_review():
        """Checked in bulk: `yes` are this person (confirmed), `no` aren't (taken off them). One Undo step."""
        d, b = db(), body()
        pid = int(b["person"])
        yes, no = [int(i) for i in b.get("yes", [])], [int(i) for i in b.get("no", [])]
        if not d.execute("SELECT 1 FROM persons WHERE id=?", (pid,)).fetchone():
            return jsonify(error="This person no longer exists. Reload the page.")
        snap = snapshot(d, (pid,), yes + no)
        d.execute("UPDATE persons SET locked=1 WHERE id=?", (pid,))
        d.executemany("UPDATE faces SET pinned=1, auto=0 WHERE id=? AND person_id=?", [(i, pid) for i in yes])
        d.executemany("UPDATE faces SET person_id=NULL, pinned=0, auto=0, not_person=? WHERE id=? AND person_id=?",
                      [(pid, i, pid) for i in no])
        return done(d, snap, f"Confirmed {nfaces(yes)} of {pname(d, pid)}" + (f", took off {nfaces(no)}" if no else ""))

    @app.route("/check")
    def check_page():
        d = db()
        who = request.args.get("person", "")
        who = int(who) if who.isdigit() else None
        wname = d.execute("SELECT name FROM persons WHERE id=?", (who,)).fetchone() if who else None
        only = (f'<p class="muted">Only {escape(wname[0])}’s guesses · <a href="/check">everyone’s</a></p>' if wname and wname[0] else "")
        bulk = request.args.get("mode") == "bulk"
        pq = f"&person={who}" if who else ""
        modes = ('<div class="tabs"><span class="tlbl">Show</span>'
                 f'<a href="/check?mode=one{pq}" class="{"" if bulk else "on"}" title="The least sure first, one face at a time">One at a time</a>'
                 f'<a href="/check?mode=bulk{pq}" class="{"on" if bulk else ""}" title="The surest first, 30 faces of one person at a time">Sure ones, in bulk</a></div>')
        if bulk:
            body = ('<h1>Check guesses</h1>' + modes + '<p class="muted">The guesses Whoto is surest of, 30 faces of one person at a time. '
                    'Click the ones that <b>aren’t</b> them, then confirm the rest.</p>'
                    f'<div id="bkp" class="chips bkpeople"></div><div id="bk"></div><script>bulkInit({json.dumps(who)})</script>')
            return page("Check guesses", body, "todo")
        body = ('<h1>Check guesses</h1>' + modes + '<p class="muted">Whoto’s guesses for the people you named, the least sure first. '
                'Each answer teaches Whoto: confirmed faces make the next group update more accurate.</p>' + only
                + '<div id="ck"></div><p class="muted ckkeys">Keys: <kbd>Y</kbd> yes · <kbd>N</kbd> no · <kbd>S</kbd> someone else · '
                '<kbd>→</kbd> skip · <kbd>Z</kbd> undo</p>'
                f'<script>checkInit({json.dumps(who)})</script>')
        return page("Check guesses", body, "todo")

    @app.route("/api/todo/counts")
    def todo_counts():
        d = db()

        def questions():
            st = state(d)
            gr = _Groups(d, st)
            return gr, find_suggestions(d, gr)
        nq = len(memo("suggest", questions)[1])

        def check():  # unsure faces in each named person (as marked on Review faces)
            fd = face_data(d)
            person, conf, _, auto = state(d)
            thr = get_settings(d)["threshold"]
            named = np.array([r[0] for r in d.execute("SELECT id FROM persons WHERE locked=1 AND hidden=0")], np.int64)
            mi = np.nonzero(np.isin(person, named))[0]
            if not len(mi):
                return []
            fit = person_fit(fd["E"][mi], person[mi], conf[mi], auto[mi], thr)[1]
            bad = mi[(fit < thr) & (conf[mi] == 0)]
            pids, cnt = np.unique(person[bad], return_counts=True)
            names = {r[0]: r[1] for r in _in(d, "SELECT id, COALESCE(name, 'Unnamed group') FROM persons WHERE id IN (?)", pids.tolist())}
            return sorted(([int(p), names.get(int(p), "?"), int(c)] for p, c in zip(pids, cnt)), key=lambda x: -x[2])
        ck = memo("todo_check", check)
        return jsonify(questions=nq, check=sum(c for _, _, c in ck), people=ck[:12])

    # ---- Folders: what's scanned, add folders, scan for new photos (in the background, one at a time)
    JOB = {"state": "idle", "text": "", "done": 0, "total": 0, "stop": False, "folders": []}
    job_lock = threading.Lock()

    def run_scan(roots, full=False):
        con = open_db(db_path)
        try:
            def prog(text, done, total):
                JOB.update(text=text, done=done, total=total)

            def grp(msg):  # the steps of updating groups, on the page
                JOB.update(text=f"Updating groups · {msg}", done=0, total=0)
            if full:
                prog("Saving a backup first …", 0, 0)
                make_backup(db_path, "rescan")
            found, scanned, nf, removed = scan_folders(con, roots, models_dir, progress=prog, stop=lambda: JOB["stop"], full=full)
            if JOB["stop"]:
                if full and scanned:
                    JOB.update(text="Updating groups …", done=0, total=0)
                    recluster(con, progress=grp)
                JOB.update(state="stopped", text=(f"Stopped after {scanned:,} photos ({nf:,} new faces). A full rescan starts "
                                                  "from the beginning again." if full else
                                                  f"Stopped after {scanned:,} new photos ({nf:,} faces). "
                                                  "Scan again to carry on where it stopped."))
                return
            if full:
                JOB.update(text=f"Updating groups ({nf:,} new faces) …", done=0, total=0)
                recluster(con, progress=grp)
                JOB.update(state="done", text=f"Full rescan done: {scanned:,} photos read again, {nf:,} new faces"
                                              + (f", {removed:,} gone from disk" if removed else "") + ".")
                places_start()
                return
            if scanned or removed:
                JOB.update(text=f"Updating groups ({nf:,} new faces) …", done=0, total=0)
                recluster(con, progress=grp)
            JOB.update(state="done", text=(f"Done: {found:,} photos, {scanned:,} new or changed, {nf:,} new faces"
                                           + (f", {removed:,} gone from disk" if removed else "") + "."
                                           if scanned or removed else f"Done: {found:,} photos, nothing new."))
            places_start()
        except Exception as e:  # shown on the page
            JOB.update(state="error", text=f"The scan stopped: {type(e).__name__}: {e}")
        finally:
            con.close()

    @app.post("/api/folders/scan")
    def folders_scan():
        b = body()
        d = db()
        if b.get("path"):
            p = local_path(b["path"])
            if not os.path.isdir(p):
                return jsonify(error=f"Can't find the folder {b['path']}. Check the spelling (for example D:\\Photos).")
            roots = [p]
        else:
            roots = [p for p in (b.get("folders") or list(scan_roots(d))) if os.path.isdir(p)]
            if not roots:
                return jsonify(error="None of these folders can be found. Is the drive connected?")
        full = bool(b.get("full"))
        if full and int(b.get("expect", -1)) != d.execute("SELECT COUNT(*) FROM photos").fetchone()[0]:
            return jsonify(error="The library changed since the page loaded. Reload the page.")
        with job_lock:
            if JOB["state"] == "running":
                return jsonify(error="Whoto is busy (scanning or updating groups). Try again when it's done.")
            JOB.update(state="running", text="Starting …", done=0, total=0, stop=False, folders=[shown_path(r) for r in roots])
        threading.Thread(target=run_scan, args=(roots, full), daemon=True).start()
        return jsonify(ok=True)

    @app.post("/api/folders/pick")
    def folders_pick():
        """Show the system's "Choose a folder" window (on this computer: Whoto only listens to 127.0.0.1)."""
        if not can_pick_folder():
            return jsonify(error="Choosing a folder doesn't work here. Type the folder's path instead.")
        try:
            p = pick_folder()
        except Exception as e:
            return jsonify(error=str(e) if isinstance(e, RuntimeError) else f"Couldn't open the folder window: {e}")
        return jsonify(path=p) if p else jsonify(cancel=True)

    @app.route("/api/folders/status")
    def folders_status():
        return jsonify({k: v for k, v in JOB.items() if k != "stop"})

    @app.post("/api/folders/stop")
    def folders_stop():
        JOB["stop"] = True
        return jsonify(ok=True)

    @app.post("/api/folders/remove")
    def folders_remove():
        """Take a folder out of Whoto: its photos and their faces leave the library (the files stay)."""
        d = db()
        b = body()
        roots = scan_roots(d)
        p = b.get("path")
        if p not in roots:
            return jsonify(error="That folder isn't in the list any more. Reload the page.")
        if JOB["state"] == "running":
            return jsonify(error="Wait for the scan to finish first.")
        like = os.path.join(p, "").replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        n = d.execute("SELECT COUNT(*) FROM photos WHERE path LIKE ? ESCAPE '\\'", (like,)).fetchone()[0]
        if n != int(b.get("expect", -1)):
            return jsonify(error="The folder changed since the page loaded. Reload the page.")
        try:  # Undo can't bring a folder back: keep a backup from right before
            make_backup(db_path, "folder")
        except Exception as e:
            return jsonify(error=f"Couldn't save a backup first, so nothing was changed: {e}")
        bump_faces_version(d, photos=True)
        d.execute("DELETE FROM photos WHERE path LIKE ? ESCAPE '\\'", (like,))
        del roots[p]
        save_roots(d, roots)
        d.commit()
        return jsonify(ok=True, label=f"Took {shown_path(p)} out of Whoto ({n:,} photos)")

    def finder_html(d):
        cur = get_finder(d)
        n = d.execute("SELECT COUNT(*) FROM photos").fetchone()[0]
        rate = {"standard": 70, "accurate": 40}[cur]  # photos a second, measured on this computer's kind of setup
        mins = max(1, round(n / rate / 60))
        return (f'<div class="fcard finder"><div class="ftitle">Full rescan</div>'
                f'<div class="bar" style="margin:10px 0 0"><button onclick="fullRescan({n},{mins},\'{FINDERS[cur][0]}\')">{ic("scan", 16)}Full rescan…</button>'
                f'<span class="muted">Reads all {n:,} photos again with the face finder <b>{FINDERS[cur][0]}</b> '
                f'(<a href="/settings">Settings</a>; about {mins} minutes). Names are kept. Asks first.</span></div></div>')

    def addf_html():
        """Adding a photo folder: "Choose a folder…" (the system's folder window), or type its path."""
        pick = can_pick_folder()
        return ('<div class="addf">'
                + (f'<button class="pri" onclick="pickFolder(this)">{ic("folder", 16)}Choose a folder…</button>' if pick else "")
                + f'<input type="text" id="newfolder" placeholder="'
                + ("Or type its path, for example D:\\Photos" if pick else "Add a folder, for example D:\\Photos")
                + f'" autocomplete="off" spellcheck="false" onkeydown="if(event.key===\'Enter\')addFolder()">'
                f'<button{"" if pick else " class=pri"} onclick="addFolder()">{ic("plus", 16)}Add and scan</button></div>')

    @app.route("/folders")
    def folders():
        d = db()
        roots = scan_roots(d)
        if roots and not d.execute("SELECT 1 FROM meta WHERE k='folders'").fetchone():
            save_roots(d, roots)  # worked out from the photos once; kept from now on
            d.commit()

        def make():  # photos and faces per folder, and per folder just below it
            out = {}
            for path, nf in d.execute("SELECT path, nfaces FROM photos"):
                for r in roots:
                    if path.startswith(os.path.join(r, "")):
                        rest = path[len(r) + 1:]
                        sub = rest.split("/", 1)[0] if "/" in rest else ""
                        o = out.setdefault(r, {"n": 0, "f": 0, "subs": {}})
                        o["n"] += 1
                        o["f"] += nf or 0
                        s = o["subs"].setdefault(sub, [0, 0])
                        s[0] += 1
                        s[1] += nf or 0
                        break
            return out
        stats = memo(("folders", json.dumps(sorted(roots))), make)
        cards = []
        for r, info in sorted(roots.items()):
            st = stats.get(r, {"n": 0, "f": 0, "subs": {}})
            here = os.path.isdir(r)
            subs = sorted(st["subs"].items(), key=lambda kv: (kv[0] == "", kv[0].lower()))
            sub_rows = "".join(
                f'<div class="frow"><span class="fname">{ic("folder", 16)}{escape(s) if s else "<i>Photos directly in this folder</i>"}</span>'
                f'<span class="muted">{c[0]:,} photos · {c[1]:,} faces</span></div>' for s, c in subs)
            cards.append(
                f'<div class="fcard" data-path="{escape(r)}"><div class="fhead"><div class="ficon">{ic("folder", 22)}</div>'
                f'<div class="ftext"><div class="ftitle">{escape(shown_path(r))}</div>'
                f'<div class="muted">{st["n"]:,} photos · {st["f"]:,} faces · '
                + (f'last scanned {escape(info["scanned"])}' if info.get("scanned") else "scanned before Whoto kept track")
                + ("" if here else ' · <b class="warn">can\'t be found right now (drive not connected?)</b>') + '</div></div>'
                f'<div class="fact"><button class="pri" onclick="scanFolders([this.closest(\'.fcard\').dataset.path])" '
                f'title="Look for new, changed and deleted photos in this folder"{" disabled" if not here else ""}>{ic("refresh", 16)}Scan for new photos</button>'
                f'<details class="more"><summary class="btn">{ic("more", 16)}</summary><div class="menu" style="right:0;left:auto">'
                f'<button onclick="revealFolder(this.closest(\'.fcard\').dataset.path)"><b>Show in folder</b><span>Open it in File Explorer.</span></button>'
                f'<hr><button class="mdanger" onclick="removeFolder(this.closest(\'.fcard\').dataset.path,{st["n"]})"><b>Take out of Whoto…</b>'
                f'<span>Its photos and faces leave the library. The files on disk aren\'t touched. Asks first.</span></button>'
                f'</div></details></div></div>'
                + (f'<details class="fsubs"><summary>{len(subs):,} folder{"s" if len(subs) != 1 else ""} inside</summary>{sub_rows}</details>' if subs else "")
                + '</div>')
        body = (f'<a class="crumb" href="/settings">← Settings</a><h1>Folders</h1><p class="muted">The folders Whoto looks in for photos. Your photos are only read, '
                f'never changed or moved.</p>'
                f'<div id="scanjob" class="scanjob" style="display:none"><div class="sjtext"></div><div class="prog"><i></i></div>'
                f'<button class="sjstop" onclick="stopScan()">Stop</button></div>'
                + addf_html() +
                f'<div class="flist">{"".join(cards) or "<p class=muted>No folders yet. Add one above.</p>"}</div>'
                + (f'<div class="bar" style="margin-top:14px"><button onclick="scanFolders(null)">{ic("refresh", 16)}Scan all folders</button>'
                   f'<span class="muted">New photos are found and grouped; names and everything you sorted are kept.</span></div>' if len(roots) > 1 else "")
                + finder_html(d)
                + f'<p class="muted" style="margin-top:14px">Same photo in several folders? See <a href="/copies">Duplicate photos</a>.</p>'
                + backups_html() + '<script>scanPoll()</script>')
        return page("Folders", body, "folders")

    @app.post("/api/folder/reveal")
    def folder_reveal():
        p = body().get("path", "")
        if p not in scan_roots(db()):
            return jsonify(error="Unknown folder.")
        err = reveal_in_folder(p)
        return jsonify(error=err) if err else jsonify(ok=True)

    # ---- one photo: look again for faces, or add one by hand
    @app.post("/api/photo/<int:phid>/findfaces")
    def photo_findfaces(phid):
        d = db()
        try:
            ids, back, err = find_more_faces(d, phid, models_dir)
        except Exception as e:
            return jsonify(error=f"Couldn't check the photo: {e}")
        if err:
            return jsonify(error=err)
        d.commit()
        n = len(ids)
        was = ("" if not back else " (deleted before, now back)" if back == n else f" ({back} of them deleted before, now back)")
        return jsonify(ok=True, n=n, back=back, label=(f"Found {n} more face{'s' if n != 1 else ''}{was}. Right-click one to name it."
                                            if n else "No more faces found in this photo. You can draw one with Add a face."))

    @app.post("/api/photo/<int:phid>/addface")
    def photo_addface(phid):
        d = db()
        b = body()
        box = [float(x) for x in b.get("box", [])]
        if len(box) != 4:
            return jsonify(error="Drag a box around the face.")
        x1, y1, x2, y2 = min(box[0], box[2]), min(box[1], box[3]), max(box[0], box[2]), max(box[1], box[3])
        pid = person_by_name(d, b["name"]) if b.get("name") else None
        try:
            fid, err = add_face_by_hand(d, phid, [max(0, x1), max(0, y1), min(1, x2), min(1, y2)], models_dir, pid)
        except Exception as e:
            return jsonify(error=f"Couldn't add the face: {e}")
        if err:
            d.rollback()
            return jsonify(error=err)
        d.commit()
        return jsonify(ok=True, id=fid, label=f"Added a face of {b['name']}" if b.get("name") else "Added a face")

    STRANGER_MAX = (3, 5, 10, 25, 0)  # "seen in at most N photos" (0: any number)

    # Someone you know turns up on many days; a stranger at one event (a tour guide, wedding guests) only on that
    # day, however many photos. On this library: 9 of 138 named people were seen on one day only (all with 1-5
    # photos), but 64% of unnamed groups, and 308 of the 949 unnamed groups with more than 10 photos.
    def is_stranger(r, mx):
        return (bool(mx) and r["np"] <= mx) or r.get("nd") == 1

    @app.route("/settings")
    def settings_page():
        every, keep = backup_conf(db_path)
        seg = lambda name, cur, opts: (f'<div class="seg" data-set="{name}">' + "".join(
            f'<button class="{"on" if k == cur else ""}{" notr" if t in ("English", "中文") else ""}" data-v="{k}">{t}</button>'
            for k, t in opts) + '</div>')
        card = lambda icon, title, text, ctl: (f'<div class="fcard"><div class="fhead"><div class="ficon">{ic(icon, 22)}</div>'
                                               f'<div class="ftext"><div class="ftitle">{title}</div><div class="muted">{text}</div></div></div>'
                                               f'<div class="setrow">{ctl}</div></div>')
        bs = list_backups(db_path)
        roots = scan_roots(db())
        nfo = len(roots)
        body = ('<h1>Settings</h1>'
                + card("folder", "Photo folders", (f"Whoto looks for photos in {nfo:,} folder{'s' if nfo != 1 else ''}: "
                                                   + ", ".join(escape(shown_path(r)) for r in list(roots)[:3]) + (" …" if nfo > 3 else "") + "."
                                                   if nfo else "No folders yet."),
                       f'<a class="btn pri" href="/folders">{ic("folder", 16)}Folders and scanning</a>')
                + card("people", "Language", "The language of Whoto’s pages. Place names, file names and camera details stay as they are.",
                       seg("lang", lang(), (("en", "English"), ("zh", "中文"))))
                + card("eye", "Appearance", "Light or dark pages. Same as system follows your computer’s setting.",
                       seg("theme", theme(), (("light", "Light"), ("dark", "Dark"), ("auto", "Same as system"))))
                + card("scan", "Face finder", "Finds the faces in your photos (who they are is worked out the same way with either). "
                       "New photos are scanned with it; a Full rescan on Folders reads the photos you have again.",
                       seg("finder", get_finder(db()), [(k, v[0]) for k, v in FINDERS.items()])
                       + '<div class="setopts">' + "".join(f'<div><b>{t}</b> <span class="muted">{escape(tip)}</span></div>' for t, tip in FINDERS.values())
                       + '</div>')
                + card("scan", "New photos", "Whoto can look in your folders for new photos by itself: a minute after it starts, "
                       "then once a day. Their faces are sorted at the next Update groups.",
                       seg("autoscan", "off" if (db().execute("SELECT v FROM meta WHERE k='autoscan'").fetchone() or [""])[0] == "off" else "on",
                           (("on", "Look every day"), ("off", "Only when I press Scan"))))
                + card("map", "Map", "The map on Places and on each photo’s page.",
                       seg("map", "offline" if map_offline(db()) else "online", (("online", "Online (OpenStreetMap)"), ("offline", "Offline only")))
                       + '<div class="setopts"><div><b>Online</b> <span class="muted">Detailed map pictures from OpenStreetMap over the internet. '
                         'Your photos and their locations stay on this computer, but the map server sees which part of the map you look at.</span></div>'
                         '<div><b>Offline only</b> <span class="muted">A plainer map (countries, regions, towns) drawn on this computer. '
                         'Nothing goes over the internet.</span></div></div>')
                + card("shield", "Backups", "A copy of the library (names, confirmations, everything you sorted; not your photos). "
                       "A backup is also saved before big steps: taking a folder out, leaving out copies, deleting faces of groups, updating groups."
                       + (f' Each one is about {bs[0]["size"] / 1e9:.1f} GB.' if bs else ""),
                       '<div class="setl"><span class="tlbl">How often</span>'
                       + seg("backup_every", every, [(k, v[0]) for k, v in BACKUP_EVERY.items()]) + '</div>'
                       '<div class="setl"><span class="tlbl">Keep</span>'
                       + seg("backup_keep", str(keep), [(str(k), f"Newest {k}") for k in BACKUP_KEEPS]) + '</div>'
                       '<p class="muted setnote">Backups you make with Back up now are always kept. Keeping fewer removes '
                       f'the older ones at the next backup. <a href="/folders">See the backups</a></p>'))
        return page("Settings", body, "settings")

    @app.post("/api/autoscan/seen")
    def autoscan_seen():
        d = db()
        d.execute("DELETE FROM meta WHERE k='autoscan_new'")
        d.commit()
        return jsonify(ok=True)

    @app.post("/api/settings")
    def api_settings():
        b, d = body(), db()
        if b.get("autoscan") in ("on", "off"):
            d.execute("INSERT OR REPLACE INTO meta VALUES('autoscan', ?)", (b["autoscan"],))
        if "finder" in b:
            if b["finder"] not in FINDERS:
                return jsonify(error="Unknown face finder.")
            if JOB["state"] == "running":
                return jsonify(error="Wait for the scan to finish first.")
            d.execute("INSERT OR REPLACE INTO meta VALUES('finder', ?)", (b["finder"],))
        if b.get("map") in ("online", "offline"):
            d.execute("INSERT OR REPLACE INTO meta VALUES('map', ?)", (b["map"],))
        if b.get("backup_every") in BACKUP_EVERY:
            d.execute("INSERT OR REPLACE INTO meta VALUES('backup_every', ?)", (b["backup_every"],))
        if str(b.get("backup_keep", "")).isdigit() and int(b["backup_keep"]) in BACKUP_KEEPS:
            d.execute("INSERT OR REPLACE INTO meta VALUES('backup_keep', ?)", (str(int(b["backup_keep"])),))
        d.commit()
        return jsonify(ok=True, label="Saved")

    @app.route("/strangers")
    def strangers():
        """Clean up strangers: unnamed groups, fewest photos first, to hide or delete many at once."""
        d = db()
        try:
            mx = int(request.args.get("max", 10))
        except ValueError:
            mx = 10
        mx = mx if mx in STRANGER_MAX else 10
        most = request.args.get("sort") == "most"
        pg, per = pg_arg(), per_arg("groups")
        fd = face_data(d)
        person = state(d)[0]

        def make():
            m = person >= 0
            ids, cnt = np.unique(person[m], return_counts=True)
            return dict(zip(ids.tolist(), cnt.tolist()))
        nf = memo("nfaces_by_person", make)
        oneday = request.args.get("days") == "1"
        naming = not mx and most  # To do's "Groups to name": the big unnamed groups seen on more than one day
        groups = [r for r in memo("people", lambda: people_summary(d)) if not r["name"] and not r["hidden"]
                  and (r.get("nd") == 1 if oneday else not is_stranger(r, 10) if naming else (not mx or is_stranger(r, mx)))]
        groups.sort(key=lambda r: (-r["np"], r["id"]) if most else (r["np"], r["id"]))
        total, tfaces = len(groups), sum(nf.get(r["id"], 0) for r in groups)
        rows = groups[(pg - 1) * per: pg * per]
        # up to 4 of each group's clearest faces
        want = np.array([r["id"] for r in rows], np.int64)
        idx = np.nonzero(np.isin(person, want))[0]
        q = fd["score"][idx] * np.minimum(fd["px"][idx], 160)
        idx = idx[np.lexsort((-q, side_faces(d, fd["ids"][idx]), person[idx]))]  # side-on faces last
        samples = {}
        for i in idx.tolist():
            s = samples.setdefault(int(person[i]), [])
            if len(s) < 4:
                s.append(int(fd["ids"][i]))
        dq = "&days=1" if oneday else ""
        base = f"/strangers?max={mx}" + ("&sort=most" if most else "") + dq
        lim = lambda n: f"/strangers?max={n}" + ("&sort=most" if most else "")
        filt = ('<div class="tabs sortsw"><span class="tlbl">Seen in</span>'
                + "".join(f'<a href="{lim(n)}" class="{"on" if n == mx and not oneday else ""}">{f"≤ {n} photos" if n else "Any number"}</a>'
                          for n in STRANGER_MAX)
                + f'<a href="/strangers?max=0&days=1' + ("&sort=most" if most else "") + f'" class="{"on" if oneday else ""}" '
                f'title="Groups seen on one day only, however many photos: usually people at one event">One day only</a>'
                + f'<span class="tlbl" style="margin-left:18px">Sort</span>'
                f'<a href="/strangers?max={mx}{dq}" class="{"" if most else "on"}">Fewest photos first</a>'
                f'<a href="/strangers?max={mx}&sort=most{dq}" class="{"on" if most else ""}">Most photos first</a></div>')
        cards = []
        for r in rows:
            n = nf.get(r["id"], 0)
            imgs = "".join(f'<img loading="lazy" src="/face/{f}.jpg" alt="">' for f in samples.get(r["id"], []))
            cards.append(f'<div class="gcard scard" data-gid="{r["id"]}" data-nf="{n}" onclick="gtog(this,event)">'
                         f'<div class="qfaces">{imgs}</div><div class="c"><span>{r["np"]:,} photo{"s" if r["np"] != 1 else ""}'
                         + (' <span class="tag" title="All on the same day: usually someone at one event">one day</span>' if r.get("nd") == 1 and r["np"] > 1 else "")
                         + f'</span>'
                         f'<a href="/p/{r["id"]}" target="_blank" title="Open this group in a new tab (to name it, for example)" '
                         f'onclick="event.stopPropagation()">open ↗</a></div></div>')
        if rows:
            every = json.dumps([r["id"] for r in groups])  # the whole list, all pages: "Hide all"
            listing = (f'<div class="bar sticky"><button onclick="gall(\'.gcard\')">Select page <kbd class="kb">A</kbd></button>'
                       f'<button data-needg disabled onclick="gall(null)">Clear <kbd class="kb">C</kbd></button>'
                       f'<span id="gselc" class="selc"></span><span class="selhint muted">Click groups to select them (shift-click: a range)</span>'
                       f'<button data-needg disabled class="pri" onclick="hideGroups()" title="Keep them out of People; new photos of them stay hidden too">Hide selected <kbd class="kb">H</kbd></button>'
                       f'<button data-needg disabled class="danger" onclick="delGroups()" title="Delete every face of the selected groups from Whoto (asks first)">Delete their faces… <kbd class="kb">D</kbd></button>'
                       + ("" if naming or total <= len(rows) else
                          f'<button onclick="hideAll(this)" data-ids="{escape(every)}" data-nf="{tfaces}" '
                          f'title="Hide every group in this list, on all {-(-total // per):,} pages (asks first; Undo takes it back)">'
                          f'Hide all {total:,} in this list…</button>')
                       + f'{per_select("groups", per, total)}</div>'
                       f'<div class="ggrid sgrid">{"".join(cards)}</div>' + pager(pg, total, per, base, "groups")
                       + '<script>todoKeys({a:()=>gall(".gcard"),c:()=>gall(null),h:hideGroups,d:delGroups})</script>')
        else:
            listing = '<p class="muted">No unnamed groups here. 🎉</p>'
        body = (f'<h1>{"Groups to name" if naming else "Clean up strangers"}</h1>'
                f'<div class="stats"><span><b>{total:,}</b> unnamed group{"s" if total != 1 else ""} · {tfaces:,} faces</span></div>'
                '<details class="help"><summary>How this works</summary><p>These are groups you haven\'t named, smallest first: '
                'mostly people in the background of your photos. Groups seen on <b>one day only</b> are here too, however many '
                'photos: usually people at one event (a tour, a wedding). Click the groups you don\'t know (shift-click selects a range), '
                'then <b>Hide selected</b> to keep them out of People, or <b>Delete their faces…</b> to remove the faces from '
                'Whoto for good (rescans don\'t bring them back; your photos aren\'t touched). Someone you know? Click '
                '<b>open ↗</b> and give them a name. ↶ Undo takes back the last step.</p></details>'
                + filt + listing)
        return page("Clean up strangers", body, "strangers")

    @app.post("/api/photo/<int:phid>/reveal")
    def reveal(phid):
        r = db().execute("SELECT path FROM photos WHERE id=?", (phid,)).fetchone()
        if not r:
            abort(404)
        err = reveal_in_folder(r["path"])
        return jsonify(error=err) if err else jsonify(ok=True)

    def _photo_row(phid):
        r = db().execute("SELECT path, mtime, size FROM photos WHERE id=?", (phid,)).fetchone()
        if not r or not os.path.exists(r["path"]):
            abort(404)
        return r

    def _jpeg(path, side):
        im, _ = open_rgb(path, side)
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=85)
        return buf.getvalue()

    # Image URLs only carry a photo/face number, and numbers are reused when a library is rebuilt or another
    # library is opened. So the browser must check back each time (ETag -> a cheap "304 not changed")
    # instead of trusting a cached copy, which could show a different photo than the one that opens.
    def _tag(*parts):
        return "-".join(str(x) for x in (lib_tag, *parts))

    def _cached(tag, make):
        if request.if_none_match.contains(tag):
            r = Response(status=304)
        else:
            try:
                r = Response(make(), mimetype="image/jpeg")
            except Exception:
                abort(404)
        r.set_etag(tag)
        r.headers["Cache-Control"] = "no-cache"
        return r

    I18N_SCRIPT = {}

    @app.route("/i18n/zh.js")
    def i18n_js():
        if "js" not in I18N_SCRIPT:
            I18N_SCRIPT["js"] = "const I18N_D=" + json.dumps(I18N_ZH, ensure_ascii=False) + ";\n" + I18N_JS
        return Response(I18N_SCRIPT["js"], mimetype="application/javascript",
                        headers={"Cache-Control": "max-age=31536000, immutable"})

    I18N_V = hashlib.md5((json.dumps(I18N_ZH, sort_keys=True) + I18N_JS).encode()).hexdigest()[:10]

    def lang():
        return "zh" if request.cookies.get("lang") == "zh" else "en"

    def theme():
        t = request.cookies.get("theme")
        return t if t in ("light", "dark") else "auto"

    CSS_T = {"auto": CSS + ":root{color-scheme:light dark}",
             "dark": CSS.replace("@media (prefers-color-scheme:dark)", "@media all") + ":root{color-scheme:dark}",
             "light": CSS.replace("@media (prefers-color-scheme:dark)", "@media not all") + ":root{color-scheme:light}"}

    @app.route("/thumb/<int:phid>.jpg")
    def thumb(phid):
        r = _photo_row(phid)
        # named after the file itself (path, time, size), not the photo number, which another library reuses
        key = hashlib.sha1(f"{wsl_form(r['path'])}|{int(r['mtime'])}|{r['size']}".encode()).hexdigest()[:24]
        f = cache / f"{key}.jpg"
        def make():
            if not f.exists():
                f.write_bytes(_jpeg(r["path"], 400))
            return f.read_bytes()
        return _cached(_tag("t", phid, int(r["mtime"]), r["size"]), make)

    from collections import OrderedDict
    recent, rlock = OrderedDict(), threading.Lock()  # the last viewer photos, so going back is instant

    @app.route("/img/<int:phid>.jpg")
    def img(phid):
        """The photo for the viewer; ?full=1: at full size, for zooming in."""
        r = _photo_row(phid)
        full = request.args.get("full") == "1"
        tag = _tag("I" if full else "i", phid, int(r["mtime"]), r["size"])

        def make():
            with rlock:
                if tag in recent:
                    recent.move_to_end(tag)
                    return recent[tag]
            data = _jpeg(r["path"], 8000 if full else 1800)
            with rlock:
                recent[tag] = data
                while len(recent) > 30 or sum(len(v) for v in recent.values()) > 120_000_000:
                    recent.popitem(last=False)
            return data
        return _cached(tag, make)

    @app.route("/api/photo/<int:phid>")
    def photo_info(phid):
        """For the photo viewer: date, file and the people in the photo."""
        d = db()
        ph = d.execute("SELECT path, taken FROM photos WHERE id=?", (phid,)).fetchone()
        if not ph:
            abort(404)
        faces = [{"id": f["id"], "x1": f["x1"], "y1": f["y1"], "x2": f["x2"], "y2": f["y2"], "pid": f["person_id"],
                  "name": f["name"] or ("Unnamed" if f["person_id"] else None), "conf": f["pinned"]}
                 for f in d.execute("SELECT f.id, f.x1, f.y1, f.x2, f.y2, f.person_id, f.pinned, p.name FROM faces f "
                                    "LEFT JOIN persons p ON p.id=f.person_id WHERE photo_id=?", (phid,))]
        pl = d.execute("SELECT place FROM photo_gps WHERE photo_id=?", (phid,)).fetchone()
        return jsonify(path=ph["path"], file=os.path.basename(ph["path"]), taken=ph["taken"], faces=faces,
                       place=pl[0] if pl else None)

    @app.route("/face/<int:fid>.jpg")
    def face(fid):
        r = db().execute("SELECT photo_id, x1, y1 FROM faces WHERE id=?", (fid,)).fetchone()
        if not r:
            abort(404)
        def make():
            t = db().execute("SELECT thumb FROM face_blobs WHERE id=?", (fid,)).fetchone()
            t = t and t["thumb"]
            if not t:
                raise ValueError("no thumbnail")
            return t
        return _cached(_tag("f", fid, r["photo_id"], round(r["x1"], 4), round(r["y1"], 4)), make)

    # ---- actions
    def body():
        return request.get_json(force=True, silent=True) or {}

    # ---- undo: each action saves what it is about to change (the people it touches, their
    # faces and answers, and any other faces it touches); Undo puts that back.
    def _in(d, q, vals):
        vals = list(vals)
        for s in range(0, len(vals), 400):
            ch = vals[s:s + 400]
            yield from d.execute(q.replace("(?)", "(" + ",".join("?" * len(ch)) + ")"), ch)

    def snapshot(d, persons=(), faces=(), with_faces=True):
        ps = sorted({int(p) for p in persons if p is not None})
        fr = {}
        for q, vals in ((("person_id IN (?)", ps), ("not_person IN (?)", ps)) if with_faces else ()) + (("id IN (?)", {int(f) for f in faces}),):
            for r in _in(d, "SELECT id, person_id, pinned, not_person, auto FROM faces WHERE " + q, vals):
                fr[r[0]] = list(r)
        ns = {tuple(r) for r in _in(d, "SELECT a, b FROM not_same WHERE a IN (?)", ps)}
        ns |= {tuple(r) for r in _in(d, "SELECT a, b FROM not_same WHERE b IN (?)", ps)}
        return {"touched": ps,
                "persons": [list(r) for r in _in(d, "SELECT id, name, locked, hidden FROM persons WHERE id IN (?)", ps)],
                "faces": list(fr.values()), "not_same": sorted(ns),
                "relations": sorted({tuple(r) for q in ("a", "b") for r in _in(d, f"SELECT a, b, base FROM relations WHERE {q} IN (?)", ps)}),
                "relation_no": sorted({tuple(r) for q in ("a", "b") for r in _in(d, f"SELECT a, b, base FROM relation_no WHERE {q} IN (?)", ps)}),
                "max_pid": d.execute("SELECT IFNULL(MAX(id), 0) FROM persons").fetchone()[0]}

    def done(d, snap, label, **resp):
        """Save the undo step and commit the action."""
        snap["created"] = [r[0] for r in d.execute("SELECT id FROM persons WHERE id>?", (snap["max_pid"],))]
        d.execute("INSERT INTO undo(time, label, data) VALUES(?,?,?)",
                  (time.strftime("%Y-%m-%d %H:%M"), label, json.dumps(snap)))
        d.execute("DELETE FROM undo WHERE id <= (SELECT MAX(id) FROM undo) - 50")  # keep the last 50
        d.commit()
        return jsonify(ok=True, label=label, **resp)

    def pname(d, pid):
        r = d.execute("SELECT name FROM persons WHERE id=?", (pid,)).fetchone()
        return (r and r["name"]) or "a group"

    def nfaces(ids):
        return f"{len(ids)} face{'s' if len(ids) != 1 else ''}"

    @app.post("/api/undo")
    def undo():
        d = db()
        r = d.execute("SELECT id, label, data FROM undo ORDER BY id DESC LIMIT 1").fetchone()
        if not r:
            return jsonify(error="Nothing to undo.")
        s = json.loads(r["data"])
        touched = set(s["touched"])
        created = [p for p in s["created"] if p not in touched]
        for pid, name, locked, hidden in s["persons"]:
            if d.execute("SELECT 1 FROM persons WHERE id=?", (pid,)).fetchone():
                d.execute("UPDATE persons SET name=?, locked=?, hidden=? WHERE id=?", (name, locked, hidden, pid))
            else:
                d.execute("INSERT INTO persons(id, name, locked, hidden) VALUES(?,?,?,?)", (pid, name, locked, hidden))
        pc = s.get("photo_cols")
        for row in s.get("photos", []):  # photos left out as copies come back (their faces below)
            d.execute(f"INSERT OR IGNORE INTO photos({','.join(pc)}) VALUES({','.join('?' * len(pc))})", row)
            d.execute("DELETE FROM left_out WHERE path=?", (row[pc.index("path")],))
        if s.get("photos"):
            bump_faces_version(d, photos=True)
            COPIES["key"] = None  # look for copies again
        for f in s.get("deleted", []):  # deleted faces come back, with their thumbnails
            row = f["row"]
            if row[8] is not None and not d.execute("SELECT 1 FROM persons WHERE id=?", (row[8],)).fetchone():
                row[8] = None
            fcols = FACES_COLS_ALL if len(row) == len(FACES_COLS_ALL.split(",")) else FACES_COLS
            d.execute(f"INSERT OR REPLACE INTO faces({fcols}) VALUES({','.join('?' * len(row))})", row)
            d.execute("INSERT OR REPLACE INTO face_blobs(id, emb, thumb) VALUES(?,?,?)",
                      (row[0], base64.b64decode(f["emb"]), base64.b64decode(f["thumb"]) if f["thumb"] else None))
            d.execute("DELETE FROM removed_faces WHERE id=?", (row[0],))
            d.execute("UPDATE photos SET nfaces=nfaces+1 WHERE id=?", (row[1],))
        if s.get("deleted"):
            bump_faces_version(d)
        d.executemany("UPDATE faces SET person_id=NULL WHERE person_id=?", [(p,) for p in created])
        d.executemany("UPDATE faces SET person_id=?, pinned=?, not_person=?, auto=? WHERE id=?",
                      [(p, pin, notp, au, fid) for fid, p, pin, notp, au in s["faces"]])
        d.executemany("UPDATE faces SET ignored=? WHERE id=?", [(v, fid) for fid, v in s.get("ignored", [])])
        d.executemany("UPDATE faces SET not_person=NULL WHERE not_person=?", [(p,) for p in created])
        d.executemany("DELETE FROM persons WHERE id=?", [(p,) for p in created])
        both = list(touched) + created
        d.executemany("DELETE FROM not_same WHERE a=? OR b=?", [(p, p) for p in both])
        d.executemany("INSERT OR IGNORE INTO not_same SELECT ?, ? WHERE EXISTS (SELECT 1 FROM persons WHERE id=?) "
                      "AND EXISTS (SELECT 1 FROM persons WHERE id=?)", [(a, b, a, b) for a, b in s["not_same"]])
        if "relations" in s:  # undo steps saved before relations existed leave them alone
            for t in ("relations", "relation_no"):
                d.executemany(f"DELETE FROM {t} WHERE a=? OR b=?", [(p, p) for p in both])
                d.executemany(f"INSERT OR IGNORE INTO {t} SELECT ?, ?, ? WHERE EXISTS (SELECT 1 FROM persons WHERE id=?) "
                              "AND EXISTS (SELECT 1 FROM persons WHERE id=?)", [(a, b, base, a, b) for a, b, base in s[t]])
        d.execute("DELETE FROM undo WHERE id=?", (r["id"],))
        d.commit()
        nxt = d.execute("SELECT label FROM undo ORDER BY id DESC LIMIT 1").fetchone()  # what Undo would take back now
        return jsonify(ok=True, msg=f"Undone: {r['label']}", next=nxt[0] if nxt else None)

    def merge_into(d, src, dst, strays=True):
        if src == dst:
            return
        if strays:
            merge_strays(d, [src], dst)
        d.execute("UPDATE faces SET person_id=?, not_person=NULL WHERE person_id=?", (dst, src))
        d.execute("UPDATE faces SET not_person=? WHERE not_person=?", (dst, src))
        # "src is not X" now means "dst is not X"
        for r in d.execute("SELECT a, b FROM not_same WHERE a=? OR b=?", (src, src)).fetchall():
            o = r["b"] if r["a"] == src else r["a"]
            if o != dst:
                d.execute("INSERT OR IGNORE INTO not_same VALUES(?,?)", (min(o, dst), max(o, dst)))
        for r in d.execute("SELECT a, b, base FROM relations WHERE a=? OR b=?", (src, src)).fetchall():  # relations move too
            a, b = (dst if r["a"] == src else r["a"]), (dst if r["b"] == src else r["b"])
            if a != b:
                if r["base"] not in REL_GEN:
                    a, b = min(a, b), max(a, b)
                d.execute("INSERT OR IGNORE INTO relations VALUES(?,?,?)", (a, b, r["base"]))
        d.execute("DELETE FROM persons WHERE id=?", (src,))  # its not_same and relations rows go with it

    @app.post("/api/suggest/answer")
    def suggest_answer():
        d = db()
        b = body()
        a, t = int(b["a"]), int(b["b"])
        rows = {r["id"]: r for r in d.execute(
            "SELECT p.id, p.name, (SELECT COUNT(*) FROM faces WHERE person_id=p.id) n FROM persons p WHERE id IN (?,?)", (a, t))}
        if len(rows) < 2 or a == t:
            return jsonify(error="These groups changed since the page loaded. Reload the page.")
        snap = snapshot(d, (a, t))
        if b.get("same"):
            if rows[a]["name"] and not rows[t]["name"]:
                a, t = t, a
            elif not rows[a]["name"] and not rows[t]["name"] and rows[a]["n"] > rows[t]["n"]:
                a, t = t, a
            merge_into(d, a, t)
            d.execute("UPDATE persons SET locked=1 WHERE id=?", (t,))
            return done(d, snap, f"Same person: merged into {pname(d, t)}")
        # answering confirms both groups, so they keep their faces through a re-group
        d.execute("UPDATE persons SET locked=1 WHERE id IN (?,?)", (a, t))
        d.execute("INSERT OR IGNORE INTO not_same VALUES(?,?)", (min(a, t), max(a, t)))
        return done(d, snap, "Different people")

    @app.post("/api/suggest/batch")
    def suggest_batch():
        """Answer for one person at once: groups `yes` are them (merged in), groups `no` aren't."""
        d = db()
        b = body()
        t = int(b["target"])
        yes, no = [int(x) for x in b.get("yes", [])], [int(x) for x in b.get("no", [])]
        allg = [t] + yes + no
        rows = {r["id"]: r for r in _in(d, "SELECT id, name FROM persons WHERE id IN (?)", allg)}
        if len(set(allg)) != len(allg) or any(x not in rows for x in allg) or any(rows[y]["name"] for y in yes):
            return jsonify(error="These groups changed since the page loaded. Reload the page.")
        snap = snapshot(d, allg)
        merge_strays(d, yes, t)
        for y in yes:
            merge_into(d, y, t, strays=False)
        d.execute("UPDATE persons SET locked=1 WHERE id=?", (t,))
        for n in no:  # like answering No: both groups are kept, and never asked about again
            d.execute("UPDATE persons SET locked=1 WHERE id=?", (n,))
            d.execute("INSERT OR IGNORE INTO not_same VALUES(?,?)", (min(n, t), max(n, t)))
        who = rows[t]["name"] or "this group"
        label = f"{who}: {len(yes)} group{'s' if len(yes) != 1 else ''} merged in, {len(no)} not {who}"
        return done(d, snap, label, msg=label)

    @app.post("/api/person/<int:pid>/rename")
    def rename(pid):
        d = db()
        name = (body().get("name") or "").strip()
        old = pname(d, pid)
        if not name:
            snap = snapshot(d, (pid,))
            d.execute("UPDATE persons SET name=NULL WHERE id=?", (pid,))
            return done(d, snap, f"Removed the name {old}")
        other = person_by_name(d, name, create=False)
        snap = snapshot(d, (pid, other))
        if other and other != pid:  # same name as an existing person -> they're the same person
            merge_into(d, pid, other)
            return done(d, snap, f"Merged {old} into {name}", go=f"/p/{other}")
        d.execute("UPDATE persons SET name=?, locked=1 WHERE id=?", (name, pid))
        return done(d, snap, f"Named {old} {name}")

    @app.post("/api/person/<int:pid>/merge")
    def merge(pid):
        d = db()
        name = body()["name"]
        snap = snapshot(d, (pid, person_by_name(d, name, create=False)))
        old = pname(d, pid)
        dst = person_by_name(d, name)
        merge_into(d, pid, dst)
        return done(d, snap, f"Merged {old} into {name}", go=f"/p/{dst}")

    @app.post("/api/person/<int:pid>/cover")
    def new_cover(pid):
        """Use this face as the group's picture."""
        d = db()
        fid = int(body().get("face", -1))
        if not d.execute("SELECT 1 FROM faces WHERE id=? AND person_id=?", (fid, pid)).fetchone():
            return jsonify(error="That face isn't in this group any more. Reload the page.")
        d.execute("UPDATE persons SET cover=? WHERE id=?", (fid, pid))
        d.commit()
        return jsonify(ok=True, cover=fid, label=f"Changed the picture of {pname(d, pid)}")

    @app.route("/api/person/<int:pid>/faces")
    def cover_choices(pid):
        """Faces to pick the group's picture from: confirmed and clearest first, a page at a time."""
        d = db()
        n, off = min(int(request.args.get("n", 24)), 100), max(int(request.args.get("offset", 0)), 0)
        ids = [r[0] for r in d.execute("SELECT id FROM faces WHERE person_id=? ORDER BY IFNULL(turn,9)<?, pinned DESC, "
                                       "score*MIN(px,160) DESC, id LIMIT ? OFFSET ?", (pid, SIDE_TURN, n, off))]
        total = d.execute("SELECT COUNT(*) FROM faces WHERE person_id=?", (pid,)).fetchone()[0]
        cur = chosen_covers(d).get(pid)
        return jsonify(ids=ids, total=total, name=pname(d, pid), current=cur)

    @app.post("/api/person/<int:pid>/hide")
    def hide(pid):
        d = db()
        h = int(body().get("hidden", 1))
        snap = snapshot(d, (pid,))
        d.execute("UPDATE persons SET hidden=?, locked=1 WHERE id=?", (h, pid))
        return done(d, snap, f"{'Hid' if h else 'Unhid'} {pname(d, pid)}")

    @app.post("/api/persons/hide")
    def hide_many():
        """Clean up strangers: hide several groups at once."""
        d = db()
        ids = sorted({int(i) for i in body().get("ids", [])})
        ids = [r[0] for r in _in(d, "SELECT id FROM persons WHERE id IN (?)", ids)]
        if not ids:
            return jsonify(error="These groups are gone. Reload the page.")
        snap = snapshot(d, ids)
        d.executemany("UPDATE persons SET hidden=1, locked=1 WHERE id=?", [(i,) for i in ids])
        return done(d, snap, f"Hid {len(ids):,} group{'s' if len(ids) != 1 else ''}")

    @app.post("/api/person/<int:pid>/dissolve")
    def dissolve(pid):
        d = db()
        snap = snapshot(d, (pid,))
        label = f"Broke up {pname(d, pid)}"
        d.execute("UPDATE faces SET person_id=NULL, pinned=0, auto=0 WHERE person_id=?", (pid,))
        d.execute("UPDATE faces SET not_person=NULL WHERE not_person=?", (pid,))
        d.execute("DELETE FROM persons WHERE id=?", (pid,))
        return done(d, snap, label)

    @app.post("/api/faces/remove")
    def remove():
        d = db()
        b = body()
        pid = int(b["person"])
        snap = snapshot(d, (pid,), b["ids"])
        d.execute("UPDATE persons SET locked=1 WHERE id=?", (pid,))  # removing faces = confirming the rest
        d.executemany("UPDATE faces SET person_id=NULL, pinned=0, auto=0, not_person=? WHERE id=? AND person_id=?",
                      [(pid, int(i), pid) for i in b["ids"]])
        return done(d, snap, f"Removed {nfaces(b['ids'])} from {pname(d, pid)}")

    @app.post("/api/person/<int:pid>/fav")
    def person_fav(pid):
        """★: a favourite is shown first on the People page."""
        d = db()
        if not d.execute("SELECT 1 FROM persons WHERE id=? AND name IS NOT NULL", (pid,)).fetchone():
            return jsonify(error="Give this group a name first.")
        d.execute("UPDATE persons SET fav=? WHERE id=?", (1 if body().get("fav") else 0, pid))
        d.commit()
        return jsonify(ok=True)

    @app.post("/api/faces/assign")
    def assign():
        d = db()
        b = body()
        snap = snapshot(d, (person_by_name(d, b["name"], create=False),), b["ids"])
        dst = person_by_name(d, b["name"])
        d.executemany("UPDATE faces SET person_id=?, pinned=1, auto=0, not_person=NULL, ignored=0 WHERE id=?", [(dst, int(i)) for i in b["ids"]])
        return done(d, snap, f"Moved {nfaces(b['ids'])} to {b['name']}")

    @app.post("/api/faces/confirm")
    def confirm():
        """These faces are this person (add=1: also move them here)."""
        d = db()
        b = body()
        pid = int(b["person"])
        if not d.execute("SELECT 1 FROM persons WHERE id=?", (pid,)).fetchone():
            return jsonify(error="This person no longer exists. Reload the page.")
        snap = snapshot(d, (pid,), b["ids"])
        d.execute("UPDATE persons SET locked=1 WHERE id=?", (pid,))
        if b.get("add"):
            d.executemany("UPDATE faces SET person_id=?, pinned=1, auto=0, not_person=NULL, ignored=0 WHERE id=?",
                          [(pid, int(i)) for i in b["ids"]])
            return done(d, snap, f"Added {nfaces(b['ids'])} to {pname(d, pid)}")
        d.executemany("UPDATE faces SET pinned=1, auto=0 WHERE id=? AND person_id=?", [(int(i), pid) for i in b["ids"]])
        return done(d, snap, f"Confirmed {nfaces(b['ids'])} of {pname(d, pid)}")

    @app.post("/api/faces/delete")
    def delete_faces():
        """These aren't faces, or are wrong: remove them from the library for good (they aren't
        used for grouping, and rescanning the photo doesn't bring them back). Undo restores them."""
        d = db()
        b = body()
        ids = [int(i) for i in b.get("ids", [])]
        keep = {int(i) for i in b.get("keep", [])}
        kept = 0
        whole = b.get("persons") or ([b["person"]] if b.get("person") is not None else None)
        if whole is not None:  # every face of these groups (strangers): asked for with a typed confirmation
            whole = sorted({int(p) for p in whole})
            ids = [r[0] for r in _in(d, "SELECT id FROM faces WHERE person_id IN (?)", whole)]
            if len(ids) != int(b.get("expect", -1)):
                return jsonify(error="These faces changed since the page loaded. Reload the page and try again.")
            # no backup here: copying a 1 GB library took minutes for every delete; Undo brings the faces back
        if b.get("photo") is not None:  # every face in this photo (people you don't know), except any to keep
            allf = [r[0] for r in d.execute("SELECT id FROM faces WHERE photo_id=?", (int(b["photo"]),))]
            ids = [i for i in allf if i not in keep]
            kept = len(allf) - len(ids)
            if allf and not ids:
                return jsonify(error="There are no other faces in this photo to delete.")
        cols = ", ".join("f." + c.strip() for c in FACES_COLS_ALL.split(","))
        rows = list(_in(d, f"SELECT {cols}, b.emb, b.thumb FROM faces f JOIN face_blobs b ON b.id=f.id WHERE f.id IN (?)", ids))
        if not rows:
            return jsonify(error="These faces are already gone. Reload the page.")
        face_data(d)  # up to date now, so it can just drop these faces afterwards
        before = _face_key(d)
        snap = snapshot(d)
        n = len(FACES_COLS_ALL.split(","))
        snap["deleted"] = [{"row": list(r)[:n], "emb": base64.b64encode(r[n]).decode(),
                            "thumb": base64.b64encode(r[n + 1]).decode() if r[n + 1] else None} for r in rows]
        bump_faces_version(d)
        for r in rows:
            d.execute("INSERT OR REPLACE INTO removed_faces(id, photo_id, emb) VALUES(?,?,?)", (r[0], r[1], r[n]))
            d.execute("DELETE FROM faces WHERE id=?", (r[0],))  # its thumbnail and data go with it
            d.execute("UPDATE photos SET nfaces=MAX(nfaces-1, 0) WHERE id=?", (r[1],))
        n = len(rows)
        if whole is not None and len(whole) > 1:
            resp = done(d, snap, f"Deleted {n:,} face{'s' if n != 1 else ''} of {len(whole):,} groups")
        elif whole is not None:
            resp = done(d, snap, f"Deleted all {n:,} face{'s' if n != 1 else ''} of {pname(d, whole[0]).replace('a group', 'an unnamed group')}", go="/")
        elif b.get("photo") is not None and kept:
            resp = done(d, snap, f"Deleted {n} face{'s' if n != 1 else ''}, kept {kept}")
        elif b.get("photo") is not None:
            resp = done(d, snap, f"Deleted {'the face' if n == 1 else f'all {n} faces'} in this photo")
        else:
            resp = done(d, snap, f"Deleted {n} face{'s' if n != 1 else ''}")
        face_data_dropped(d, before, [r[0] for r in rows])
        return resp

    @app.post("/api/faces/reject")
    def reject():
        """These faces are not this person: never suggest or add them to it again."""
        d = db()
        b = body()
        pid = int(b["person"])
        snap = snapshot(d, (), b["ids"])
        d.executemany("UPDATE faces SET not_person=? WHERE id=? AND (person_id IS NULL OR person_id<>?)",
                      [(pid, int(i), pid) for i in b["ids"]])
        return done(d, snap, f"{nfaces(b['ids'])} not {pname(d, pid)}")

    # ---- Backups (listed on the Folders page)
    def backups_html():
        bs = list_backups(db_path)
        pend = pending_restore_file(db_path)
        pname = pend.read_text(encoding="utf-8").strip() if pend.exists() else ""
        rows = "".join(
            f'<div class="frow"><span class="fname">{escape(b["time"])} · {escape(BACKUP_WHY.get(b["why"], b["why"]))}</span>'
            f'<span class="muted">{b["size"] / 1e6:,.0f} MB</span>'
            f'<button class="sm" data-name="{escape(b["path"].name)}" data-time="{escape(b["time"])}" '
            f'onclick="putBack(this)" title="Go back to the library as it was then">Put back…</button></div>' for b in bs)
        pending = ('<div class="ftask" style="margin:0 0 10px"><b>A backup will be put back the next time Whoto starts</b> '
                   f'<code class="notr">{escape(pname)}</code> <span class="muted">Close Whoto and open it again to finish.</span> '
                   '<button class="sm" onclick="putBack(null)">Cancel</button></div>') if pname else ""
        return (f'<h2 class="fh2">Backups</h2>{pending}<div class="fcard"><div class="fhead"><div class="ficon">{ic("shield", 22)}</div>'
                f'<div class="ftext"><div class="ftitle">{len(bs):,} backup{"s" if len(bs) != 1 else ""} of your library</div>'
                f'<div class="muted">Whoto saves a copy of everything you sorted once a day and before big steps '
                f'(taking a folder out, leaving out copies, deleting faces of groups, updating groups). '
                f'The newest {backup_conf(db_path)[1]} are kept (<a href="/settings">Settings</a>), plus the ones you make yourself. Your photos aren\'t in them, only the library.</div></div>'
                f'<div class="fact"><button onclick="backupNow(this)">{ic("shield", 16)}Back up now</button>'
                + (f'<button onclick="apiq(\'/api/backup/reveal\',{{}})" title="Open the backups folder">{ic("folder", 16)}</button>' if bs else "")
                + '</div></div>'
                + (f'<details class="fsubs"{" open" if pname else ""}><summary>Show the backups</summary>{rows}'
                   f'<p class="muted" style="margin:10px 0 0">Put back: go back to the library as it was then. It happens the next '
                   f'time Whoto starts, and the library as it is now is saved as a backup first.</p></details>'
                   if bs else "") + '</div>')

    @app.post("/api/backup/putback")
    def backup_putback():
        """Choose a backup to put back at the next start (or cancel that). Not now: Whoto is using the library."""
        b = body()
        f = pending_restore_file(db_path)
        if b.get("cancel"):
            f.unlink(missing_ok=True)
            return jsonify(ok=True, msg="Cancelled: no backup will be put back.")
        names = {x["path"].name: x for x in list_backups(db_path)}
        name = b.get("name", "")
        if name not in names:
            return jsonify(error="That backup isn't there any more. Reload the page.")
        try:
            with closing(sqlite3.connect(f"file:{names[name]['path']}?mode=ro", uri=True)) as s:
                s.execute("SELECT COUNT(*) FROM photos").fetchone()
        except sqlite3.Error:
            return jsonify(error="That backup can't be read (damaged?). Choose another one.")
        f.write_text(name, encoding="utf-8")
        return jsonify(ok=True, msg="Close Whoto and open it again to put this backup back.")

    @app.post("/api/backup")
    def backup_now():
        try:
            p = make_backup(db_path, "hand")
        except Exception as e:
            return jsonify(error=f"Couldn't save the backup: {e}")
        return jsonify(ok=True, label=f"Saved a backup ({p.stat().st_size / 1e6:,.0f} MB)")

    @app.post("/api/backup/reveal")
    def backup_reveal():
        bs = list_backups(db_path)
        err = reveal_in_folder(str(bs[0]["path"])) if bs else "No backups yet."
        return jsonify(error=err) if err else jsonify(ok=True)

    def auto_scan():
        """New photos, found automatically: a little after the start, then once a day (Settings → New photos), the
        folders are searched for new or changed photos and their faces read. They're grouped at the next Update groups
        (so Undo keeps working); what was found is noted for People and To do."""
        time.sleep(60)
        while True:
            con = None
            try:
                con = open_db(db_path)
                m = dict(con.execute("SELECT k, v FROM meta WHERE k IN ('autoscan', 'autoscan_last')").fetchall())
                roots = [p for p in scan_roots(con) if os.path.isdir(p)]
                due = time.time() - float(m.get("autoscan_last") or 0) > 20 * 3600
                if m.get("autoscan") != "off" and due and roots:
                    with job_lock:
                        busy = JOB["state"] == "running"
                        if not busy:
                            JOB.update(state="running", text="Looking for new photos (every day) …", done=0, total=0, stop=False,
                                       folders=[shown_path(r) for r in roots])
                    if not busy:
                        def prog(text, done_, total):
                            JOB.update(text=text, done=done_, total=total)
                        found, scanned, nf, removed = scan_folders(con, roots, models_dir, progress=prog, stop=lambda: JOB["stop"])
                        con.execute("INSERT OR REPLACE INTO meta VALUES('autoscan_last', ?)", (str(time.time()),))
                        if scanned or removed:
                            old = con.execute("SELECT v FROM meta WHERE k='autoscan_new'").fetchone()
                            o = json.loads(old[0]) if old else {"photos": 0, "faces": 0, "removed": 0}
                            con.execute("INSERT OR REPLACE INTO meta VALUES('autoscan_new', ?)", (json.dumps(
                                {"time": time.strftime("%Y-%m-%d %H:%M"), "photos": o["photos"] + scanned,
                                 "faces": o["faces"] + nf, "removed": o.get("removed", 0) + removed}),))
                        con.commit()
                        JOB.update(state="done", text=(f"Looked for new photos: {scanned:,} new or changed, {nf:,} new faces"
                                                       + (f", {removed:,} gone from disk" if removed else "")
                                                       + ". Update groups (on To do) sorts the new faces." if scanned or removed
                                                       else f"Looked for new photos: nothing new in {found:,} photos."))
                        if scanned:
                            places_start()
            except Exception as e:
                print(f"Couldn't look for new photos: {e}", flush=True)
                if JOB["state"] == "running" and JOB["text"].startswith("Looking for new photos"):
                    JOB.update(state="error", text=f"Looking for new photos stopped: {type(e).__name__}: {e}")
            finally:
                if con:
                    con.close()
            time.sleep(3600)
    app.start_auto_scan = lambda: threading.Thread(target=auto_scan, daemon=True).start()  # by `serve` (not in tests)

    def new_photos_note(d):
        """What the daily look for new photos found (until you close the note)."""
        r = d.execute("SELECT v FROM meta WHERE k='autoscan_new'").fetchone()
        if not r:
            return ""
        n = json.loads(r[0])
        bits = [f"{n['photos']:,} new photo{'s' if n['photos'] != 1 else ''}"] if n["photos"] else []
        if n["faces"]:
            bits.append(f"{n['faces']:,} new face{'s' if n['faces'] != 1 else ''}")
        if n.get("removed"):
            bits.append(f"{n['removed']:,} gone from disk")
        return (f'<div class="newnote">{ic("image", 18)}<span><b>Found {", ".join(bits)}</b> <span class="muted">(last looked {escape(n["time"])})</span>. '
                + ('The new faces are sorted when you <a href="/todo">update groups</a>.' if n["faces"] else "")
                + '</span><a class="btn" href="/photos">See the newest</a><button class="x" title="Close" onclick="newSeen(this)">×</button></div>')

    def daily_backup():  # at the start, then checked every hour while Whoto runs
        while True:
            try:
                _, age, why = BACKUP_EVERY[backup_conf(db_path)[0]]
                if age:
                    backup_if_old(db_path, why, age)
            except Exception as e:
                print(f"Couldn't save the automatic backup: {e}", flush=True)
            time.sleep(3600)
    threading.Thread(target=daily_backup, daemon=True).start()

    # ---- Duplicate photos: found in the background (the first time reads the candidate photos)
    COPIES = {"state": "idle", "text": "", "done": 0, "total": 0, "stop": False, "key": None, "pairs": []}

    def copies_key(d):
        return [(d.execute("SELECT v FROM meta WHERE k=?", (k,)).fetchone() or [0])[0] for k in ("faces_version", "photos_version")]

    def run_copies(key):
        con = connect_db(db_path)
        try:
            def prog(text, done, total):
                COPIES.update(text=text, done=done, total=total)
            pairs = find_copies(con, prog, lambda: COPIES["stop"])
            if COPIES["stop"]:
                COPIES.update(state="stopped", text="Stopped. Open the page again to carry on.")
            else:
                COPIES.update(state="done", key=key, pairs=pairs, text="")
        except Exception as e:
            COPIES.update(state="error", text=f"Couldn't look for copies: {type(e).__name__}: {e}")
        finally:
            con.close()

    def copies_ready(d, start=True):
        """The pairs of copies if they're up to date; else None (and the search is started)."""
        key = copies_key(d)
        if COPIES["key"] == key and COPIES["state"] == "done":
            return COPIES["pairs"]
        if start:
            with job_lock:
                if COPIES["state"] != "running":
                    COPIES.update(state="running", text="Starting …", done=0, total=0, stop=False)
                    threading.Thread(target=run_copies, args=(key,), daemon=True).start()
        return None

    def copies_now(d):
        """Sets of copies: [(kind, [photo rows], suggested keeper id)], biggest groups of copies first."""
        pairs = copies_ready(d, start=False) or []
        skip = {tuple(r) for r in d.execute("SELECT a, b FROM not_copies")}
        sets = copy_sets(pairs, skip)
        ids = sorted({p for _, ms in sets for p in ms})
        info = {r["id"]: r for r in _in(d, "SELECT id, path, width, height, size, taken, nfaces FROM photos WHERE id IN (?)", ids)}
        out = []
        for kind, ms in sets:
            rows = [info[m] for m in ms if m in info]
            if len(rows) > 1:
                out.append((kind, rows, best_copy(rows)))
        out.sort(key=lambda s: (s[0] != "same", -len(s[1]), s[1][0]["path"]))
        return out

    @app.route("/api/copies/status")
    def copies_status():
        return jsonify({k: v for k, v in COPIES.items() if k not in ("stop", "pairs", "key")})

    @app.route("/copies")
    def copies_page():
        d = db()
        tab = request.args.get("tab", "same")
        nleft = d.execute("SELECT COUNT(*) FROM left_out").fetchone()[0]
        intro = ('<h1>Duplicate photos</h1><p class="muted">The same photo in more than one place: copied into another folder, '
                 'or saved again smaller. Each copy counts the people in it again (in photo counts, Together and the groups). '
                 '<b>Leave out</b> the extra copies: Whoto keeps the best one (the biggest), moves names and confirmations '
                 'to it, and won\'t scan the copies again. <b>Your files aren\'t touched.</b> ↶ Undo brings copies back.</p>')
        if tab == "left":
            rows = d.execute("SELECT path, kept, time FROM left_out ORDER BY time DESC, path").fetchall()
            items = "".join(
                f'<div class="frow" data-path="{escape(r["path"])}"><span class="fname">{escape(shown_path(r["path"]))}'
                f'<span class="muted"> · copy of {escape(shown_path(r["kept"] or ""))} · {escape(r["time"] or "")}</span></span>'
                f'<button onclick="unleave(this)">Bring back</button></div>' for r in rows)
            body = (intro + copies_tabs(tab, None, None, nleft)
                    + (f'<p class="muted">Bring back: the next scan of its folder adds the photo again (as new: its faces '
                       f'aren\'t named).</p><div class="fcard">{items}</div>' if rows else '<p class="muted">No copies left out yet.</p>'))
            return page("Duplicate photos", body, "copies")
        if copies_ready(d) is None:
            body = (intro + '<div id="cpjob" class="scanjob"><div class="sjtext">Looking for copies …</div><div class="prog"><i></i></div>'
                    '<button class="sjstop" onclick="apiq(\'/api/copies/stop\',{})">Stop</button></div>'
                    '<p class="muted">The first time this reads the photos that look alike (about a minute for every 10,000); '
                    'after that it\'s quick.</p><script>copiesPoll()</script>')
            return page("Duplicate photos", body, "copies")
        sets = copies_now(d)
        same = [s for s in sets if s[0] == "same"]
        near = [s for s in sets if s[0] == "near"]
        show = same if tab == "same" else near
        pg, per = pg_arg(), per_arg("groups")
        rows = show[(pg - 1) * per: pg * per]

        def card(kind, phs, keep):
            k0 = next(r for r in phs if r["id"] == keep)
            tiles = []
            for r in phs:
                same_file = r["id"] != keep and r["size"] == k0["size"] and r["width"] == k0["width"]
                what = ("Identical file" if same_file else
                        f'Smaller ({r["width"]}×{r["height"]})' if (r["width"] or 0) * (r["height"] or 0) < (k0["width"] or 0) * (k0["height"] or 0)
                        else "Same size" if (r["width"], r["height"]) == (k0["width"], k0["height"]) else f'Bigger ({r["width"]}×{r["height"]})')
                tiles.append(
                    f'<label class="ctile{" keep" if r["id"] == keep else ""}" data-id="{r["id"]}">'
                    f'<a class="cimg" href="/photo/{r["id"]}" data-view="{r["id"]}" title="View photo"><img loading="lazy" src="/thumb/{r["id"]}.jpg"></a>'
                    f'<span class="crad"><input type="radio" name="k{phs[0]["id"]}" value="{r["id"]}"{" checked" if r["id"] == keep else ""} '
                    f'onchange="ckeep(this)"><b>Keep</b><i class="cwhat" data-what="{escape(what)}">{"Keep this one" if r["id"] == keep else escape(what)}</i></span>'
                    f'<span class="cpath" title="{escape(shown_path(r["path"]))}">{escape(shown_path(os.path.dirname(r["path"])))}'
                    f'<b>{escape(os.path.basename(r["path"]))}</b></span>'
                    f'<span class="muted cmeta">{r["width"]}×{r["height"]} · {(r["size"] or 0) / 1e6:.1f} MB · {r["nfaces"]} face{"s" if r["nfaces"] != 1 else ""}</span></label>')
            return (f'<div class="cset" data-kind="{kind}">{"".join(tiles)}<div class="cact">'
                    f'<button class="pri" onclick="leaveOut([this.closest(\'.cset\')])">Leave out the other{"s" if len(phs) > 2 else ""}</button>'
                    f'<button onclick="notCopies(this.closest(\'.cset\'))" title="They\'re different photos: don\'t show them here again">Not copies</button></div></div>')
        cards = "".join(card(*s) for s in rows)
        nout = sum(len(s[1]) - 1 for s in rows)
        bar = ""
        if tab == "same" and rows:
            bar = (f'<div class="bar sticky"><button class="pri" onclick="leaveOut([...document.querySelectorAll(\'.cset\')])">'
                   f'Leave out all {nout:,} copies on this page</button><span class="muted">keeps the one marked <b>Keep</b> in each</span>'
                   f'{per_select("groups", per, len(show))}</div>')
        elif rows:
            bar = ('<p class="note">These look almost the same but may be different shots taken a second apart. '
                   'Look at each (click to see it big) and only leave out real copies.</p>')
        empty = ('<p class="muted">No copies found. 🎉</p>' if tab == "same" else '<p class="muted">Nothing here.</p>')
        body = (intro + copies_tabs(tab, len(same), len(near), nleft) + bar
                + (f'<div class="csets">{cards}</div>' if rows else empty)
                + pager(pg, len(show), per, f"/copies?tab={tab}", "groups"))
        return page("Duplicate photos", body, "copies")

    def copies_tabs(tab, ns, nn, nl):
        t = lambda k, label, n: f'<a href="/copies?tab={k}" class="{"on" if tab == k else ""}">{label}{f" <span class=muted>{n:,}</span>" if n is not None else ""}</a>'
        return '<div class="tabs">' + t("same", "Copies", ns) + t("near", "Nearly the same shot", nn) + t("left", "Left out", nl) + '</div><br>'

    @app.post("/api/copies/stop")
    def copies_stop():
        COPIES["stop"] = True
        return jsonify(ok=True)

    @app.post("/api/copies/notcopies")
    def not_copies():
        d = db()
        ids = sorted({int(i) for i in body().get("photos", [])})
        d.executemany("INSERT OR IGNORE INTO not_copies(a, b) VALUES(?,?)", [(a, b) for i, a in enumerate(ids) for b in ids[i + 1:]])
        d.commit()
        return jsonify(ok=True, label="Won't show these as copies again")

    @app.post("/api/copies/bringback")
    def copies_bringback():
        d = db()
        d.execute("DELETE FROM left_out WHERE path=?", (body().get("path", ""),))
        d.commit()
        return jsonify(ok=True, label="The next scan of its folder adds it again")

    @app.post("/api/copies/leaveout")
    def copies_leaveout():
        """Leave out copies: each set is {keep: photo, drop: [photos]}. Names and confirmations of the
        dropped copies' faces move to the matching faces of the photo kept; the copies leave the library
        and scans skip them. Undo puts them back."""
        d = db()
        fresh = COPIES["state"] == "done" and COPIES["key"] == copies_key(d)
        sets = []
        for s in body().get("sets", []):
            keep, drop = int(s["keep"]), sorted({int(x) for x in s.get("drop", [])} - {int(s["keep"])})
            if drop:
                sets.append((keep, drop))
        allp = [p for k, dr in sets for p in [k] + dr]
        have = {r[0]: r for r in _in(d, "SELECT * FROM photos WHERE id IN (?)", allp)}
        if not sets or any(p not in have for p in allp):
            return jsonify(error="Some of these photos are already gone. Reload the page.")
        ndrop = sum(len(dr) for _, dr in sets)
        if ndrop >= 20:
            try:
                backup_if_old(db_path, "copies", 3600)
            except Exception as e:
                return jsonify(error=f"Couldn't save a backup first, so nothing was changed: {e}")
        fd = face_data(d)
        pos = {int(f): i for i, f in enumerate(fd["ids"].tolist())}
        cols = [c.strip() for c in FACES_COLS_ALL.split(",")]
        fsel = ", ".join("f." + c for c in cols)
        faces = {}
        for r in _in(d, f"SELECT {fsel}, b.emb, b.thumb FROM faces f JOIN face_blobs b ON b.id=f.id WHERE f.photo_id IN (?)", allp):
            faces.setdefault(r[1], []).append(r)
        kept_faces = [r[0] for k, _ in sets for r in faces.get(k, [])]
        snap = snapshot(d, (), kept_faces)
        n = len(cols)
        snap["deleted"] = [{"row": list(r)[:n], "emb": base64.b64encode(r[n]).decode(),
                            "thumb": base64.b64encode(r[n + 1]).decode() if r[n + 1] else None}
                           for _, dr in sets for p in dr for r in faces.get(p, [])]
        pcols = [k for k in have[allp[0]].keys()]
        snap["photos"] = [[(0 if c == "nfaces" else have[p][c]) for c in pcols] for _, dr in sets for p in dr]
        snap["photo_cols"] = pcols
        rank = lambda r: 0 if r[8] is None else 3 if r[9] else 1 if r[11] else 2  # confirmed > came with the group > auto
        moved = 0
        now = time.strftime("%Y-%m-%d %H:%M")
        bump_faces_version(d, photos=True)
        for keep, drop in sets:
            kf = faces.get(keep, [])
            for p in drop:
                for r in faces.get(p, []):
                    if r[8] is None or r[0] not in pos or not kf:
                        continue
                    best = max(kf, key=lambda k: float(fd["E"][pos[r[0]]] @ fd["E"][pos[k[0]]]) if k[0] in pos else -2)
                    if best[0] in pos and float(fd["E"][pos[r[0]]] @ fd["E"][pos[best[0]]]) > 0.8 and rank(r) > rank(best):
                        d.execute("UPDATE faces SET person_id=?, pinned=?, auto=? WHERE id=?", (r[8], r[9], r[11], best[0]))
                        kf = [k if k[0] != best[0] else tuple(list(k[:8]) + [r[8], r[9], k[10], r[11]] + list(k[12:])) for k in kf]
                        moved += 1
                d.execute("INSERT OR REPLACE INTO left_out(path, kept, time) VALUES(?,?,?)", (have[p]["path"], have[keep]["path"], now))
                d.execute("DELETE FROM photos WHERE id=?", (p,))  # its faces go with it
        dropped = {p for _, dr in sets for p in dr}
        COPIES["pairs"] = [x for x in COPIES["pairs"] if x[0] not in dropped and x[1] not in dropped]
        label = (f"Left out {ndrop:,} cop{'ies' if ndrop != 1 else 'y'}" + (f", kept {len(sets):,} photos" if len(sets) > 1 else "")
                 + (f" ({moved:,} names moved to the photo kept)" if moved else ""))
        resp = done(d, snap, label)
        if fresh:
            COPIES["key"] = copies_key(d)  # the list above is already up to date: no need to look again
        return resp

    # ---- Export: one folder per person (in the background)
    EXP = {"state": "idle", "text": "", "done": 0, "total": 0, "stop": False, "out": ""}

    # ---- Places: where photos were taken (read in the background; the map itself comes from OpenStreetMap)
    PLACES = {"state": "idle", "text": "", "done": 0, "total": 0, "stop": False, "key": None}
    places_dir = APP_DIR / "places"

    def places_key(con):
        return list(con.execute("SELECT COUNT(*), IFNULL(MAX(id), 0) FROM photos").fetchone())

    def run_places(key):
        con = connect_db(db_path)
        try:
            def prog(text, done, total):
                PLACES.update(text=text, done=done, total=total)
            read_locations(con, places_dir, prog, lambda: PLACES["stop"])
            if PLACES["stop"]:
                PLACES.update(state="stopped", text="Stopped. Open Places again to carry on.")
            else:
                PLACES.update(state="done", key=key, text="")
        except Exception as e:
            PLACES.update(state="error", text=f"Couldn't finish reading the places ({type(e).__name__}: {e}). "
                                              "Open Places again to try again.")
        finally:
            con.close()

    def places_start(d=None):
        """Reads the locations of photos not read yet, in the background. True if it's running."""
        con = d or connect_db(db_path)
        try:
            with job_lock:
                if PLACES["state"] == "running":
                    return True
                key = places_key(con)
                if PLACES["key"] == key:
                    return False
                todo = con.execute("SELECT EXISTS(SELECT 1 FROM photos p LEFT JOIN photo_gps g ON g.photo_id=p.id "
                                   "WHERE g.photo_id IS NULL) OR EXISTS(SELECT 1 FROM photo_gps WHERE lat IS NOT NULL "
                                   "AND place IS NULL)").fetchone()[0]
                if not todo:
                    PLACES["key"] = key
                    return False
                PLACES.update(state="running", text="Starting …", done=0, total=0, stop=False)
            threading.Thread(target=run_places, args=(key,), daemon=True).start()
            return True
        finally:
            if d is None:
                con.close()

    def places_at_start():
        try:
            ensure_map_files(places_dir)
        except Exception:
            pass  # no internet now: tried again when a map is opened
        try:
            places_start()
        except Exception as e:
            print(f"Couldn't read where photos were taken: {e}", flush=True)
    threading.Thread(target=places_at_start, daemon=True).start()

    @app.route("/lib/<name>")
    def map_lib(name):
        """The map's code and world outline, from this computer."""
        if name not in MAP_LIB and name != "world.json":
            abort(404)
        f = places_dir / "lib" / name
        if not f.exists():
            try:
                ensure_map_files(places_dir)
            except Exception:
                abort(404)
        return send_file(f, max_age=7 * 86400)

    @app.route("/api/towns")
    def towns():
        """The biggest towns in this part of the map: [name, lat, lon], for names on the offline map."""
        try:
            s_, w, n, e = (float(request.args[k]) for k in ("s", "w", "n", "e"))
        except (KeyError, ValueError):
            abort(400)
        try:
            gz = gazetteer(places_dir)
        except Exception:
            return jsonify([])
        lat, lon = gz["lat"], gz["lon"]
        m = (lat >= s_) & (lat <= n)
        if e - w < 360:
            w0 = (w + 180) % 360 - 180  # the map may show the world more than once: compare on one copy
            x = (lon - w0) % 360
            m &= x <= e - w
        idx = np.nonzero(m)[0]
        idx = idx[np.argsort(-gz["pop"][idx], kind="stable")][:150]
        return jsonify([[gz["short"][i], float(lat[i]), float(w + (lon[i] - w) % 360) if e - w < 360 else float(lon[i])]
                        for i in idx])

    @app.route("/api/places/status")
    def places_status():
        return jsonify({k: v for k, v in PLACES.items() if k not in ("stop", "key")})

    @app.post("/api/places/stop")
    def places_stop():
        PLACES["stop"] = True
        return jsonify(ok=True)

    def places_who(pids, show):
        """SQL for Places: only photos that all these people are in (or the Show filter)."""
        pids = (pids,) if isinstance(pids, int) else tuple(pids or ())
        return ("".join(f" AND g.photo_id IN (SELECT photo_id FROM faces WHERE person_id={int(i)})" for i in pids)
                if pids else show_sql(show, "p"))

    def places_points(d, pids, show=""):
        """[photo, lat, lon] of every photo with a location (that these people are all in; or only with people), newest first."""
        def make():
            q = ("SELECT g.photo_id, g.lat, g.lon FROM photo_gps g JOIN photos p ON p.id=g.photo_id WHERE g.lat IS NOT NULL"
                 + places_who(pids, show) + " ORDER BY p.taken IS NULL, p.taken DESC, p.id DESC")
            return [[r[0], round(r[1], 5), round(r[2], 5)] for r in d.execute(q)]
        return memo(("places", pids, show), make)

    @app.route("/places")
    def places_page():
        d = db()
        try:
            focus = int(request.args.get("photo") or 0) or None
            box = [float(x) for x in request.args.get("box", "").split(",")] if request.args.get("box") else None
            if box and (len(box) != 4 or not all(math.isfinite(x) for x in box)):
                box = None
        except ValueError:
            abort(404)
        running = places_start(d)
        ppl = people_arg(d)
        pids = tuple(i for i, _ in ppl)  # only the photos all of them are in
        show = "" if pids else show_arg()
        pts = places_points(d, pids, show)
        whon = escape(who_text(ppl)) if ppl else ""
        fc = None
        if focus:
            r = d.execute("SELECT lat, lon FROM photo_gps WHERE photo_id=? AND lat IS NOT NULL", (focus,)).fetchone()
            fc = [r[0], r[1]] if r else None
        n = len(pts)
        what = {"": "", "people": " with people", "named": " with people you named"}[show]
        head = (f'<h1>Places{" · " + whon if ppl else ""}</h1>'
                f'<p class="muted">{n:,} photos{(" with " + whon) if ppl else what} have a location: where the phone or camera was when '
                'it took them. Click a bubble to zoom in, click a photo to open it. The photos in view are listed under the map.</p>'
                + who_bar(d, "person", ppl, "Whose photos")
                + ("" if ppl else show_tabs("/places", show, '<a href="/nopeople" class="tright">Photos without people →</a>')))
        job = ('<div id="pljob" class="scanjob"><div class="sjtext">Reading where photos were taken …</div><div class="prog"><i></i></div>'
               '<button class="sjstop" onclick="apiq(\'/api/places/stop\',{})">Stop</button></div>'
               '<p class="muted">The first time this reads every photo (only the few bytes where the location is kept, '
               'a few minutes for all of them). New photos are read after each scan.</p><script>placesPoll()</script>'
               if running else "")
        if PLACES["state"] == "error" and not running:
            job = f'<p class="note">{escape(PLACES["text"])}</p>'
        if not n:
            return page("Places", head + job + ("" if running else
                        '<p class="muted">None of these photos have a location. Phones save one when location is on '
                        'for the camera; most cameras don\'t.</p>'), "places")
        data = json.dumps({"pts": pts, "focus": fc, "box": box}).replace("</", "<\\/")
        body = (head + job + f'{LEAFLET}{LEAFLET_CLUSTER}<div id="map" class="map"></div>'
                + '<div class="mhead"><div class="month" id="mvis"></div></div><div class="photos" id="mphotos"></div>'
                '<p><button id="mmore" style="display:none">Show more</button></p>'
                + ('<p class="muted" style="font-size:13px">The map is drawn on this computer (offline map: <a href="/settings">Settings</a>). '
                   'Place names: GeoNames; country outlines: Natural Earth.</p>' if map_offline(d) else
                   '<p class="muted" style="font-size:13px">The map pictures come from OpenStreetMap over the internet; your photos '
                   'and their locations stay on this computer. Without internet, a plainer map drawn on this computer '
                   'is shown instead. Place names: GeoNames; country outlines: Natural Earth.</p>')
                + 
                f'<script>PLACESDATA={data};placesMap()</script>')
        return page("Places", body, "places")

    def export_target(d, b):
        if not (b.get("path") or "").strip():
            return None, "Type the folder to export to, for example D:\\People."
        out = local_path(b["path"])
        parent = os.path.dirname(out.rstrip("/\\")) or out
        if not os.path.isdir(out) and not os.path.isdir(parent):
            return None, f"Can't find {b['path']} or the folder it would go in. Check the spelling (for example D:\\People)."
        r = inside_roots(d, out)
        if r and b.get("mode") != "csv":
            return None, (f"That's inside a folder Whoto scans ({shown_path(r)}): the copies would be found as new photos. "
                          "Pick a folder outside it, for example D:\\People.")
        return out, None

    @app.route("/api/export/count")
    def export_count():
        d = db()
        ps = request.args.get("persons")
        rows = export_rows(d, [int(x) for x in ps.split(",") if x] if ps else None)
        return jsonify(people=len({r[0] for r in rows}), photos=len(rows), bytes=sum(r[4] or 0 for r in rows))

    @app.post("/api/export")
    def export_start():
        d = db()
        b = body()
        out, err = export_target(d, b)
        if err:
            return jsonify(error=err)
        mode = b.get("mode") if b.get("mode") in ("copy", "hardlink", "csv") else "copy"
        pids = [int(p) for p in b["persons"]] if b.get("persons") else None
        with job_lock:
            if EXP["state"] == "running":
                return jsonify(error="An export is already running.")
            EXP.update(state="running", text="Starting …", done=0, total=0, stop=False, out=out)

        def run():
            con = connect_db(db_path)
            try:
                people, wrote, there, missing = export_people(
                    con, out, mode, pids, lambda t, dn, n: EXP.update(text=t, done=dn, total=n), lambda: EXP["stop"])
                what = ("Wrote the list (people.csv)" if mode == "csv" else
                        f"{wrote:,} photo{'s' if wrote != 1 else ''} {'copied' if mode == 'copy' else 'linked'}"
                        + (f", {there:,} were already there" if there else "")
                        + (f", {missing:,} not found on disk" if missing else ""))
                EXP.update(state="stopped" if EXP["stop"] else "done",
                           text=("Stopped: " if EXP["stop"] else "Done: ") + f"{people:,} {'person' if people == 1 else 'people'}. {what}.")
            except Exception as e:
                EXP.update(state="error", text=str(e) if isinstance(e, ValueError) else f"The export stopped: {type(e).__name__}: {e}")
            finally:
                con.close()
        threading.Thread(target=run, daemon=True).start()
        return jsonify(ok=True)

    @app.route("/api/export/status")
    def export_status():
        return jsonify({k: v for k, v in EXP.items() if k != "stop"} | {"shown": shown_path(EXP["out"])})

    @app.post("/api/export/stop")
    def export_stop():
        EXP["stop"] = True
        return jsonify(ok=True)

    @app.post("/api/export/reveal")
    def export_reveal():
        p = os.path.join(EXP["out"], "people.csv") if EXP["out"] else ""
        err = reveal_in_folder(p) if p and os.path.exists(p) else "Nothing exported yet."
        return jsonify(error=err) if err else jsonify(ok=True)

    @app.route("/api/copies/count")
    def copies_count():
        d = db()
        if copies_ready(d) is None:
            return jsonify(n=None)
        return jsonify(n=sum(len(phs) - 1 for kind, phs, _ in copies_now(d) if kind == "same"))

    @app.post("/api/recluster")
    def api_recluster():
        """Update groups, in the background like a scan (it takes 20 s to a minute on a big library): the page
        shows its steps from /api/folders/status. Never two at once, nor during a scan (which updates them too)."""
        with job_lock:
            if JOB["state"] == "running":
                return jsonify(error="Whoto is busy (scanning or updating groups). Try again when it's done.")
            JOB.update(state="running", text="Updating groups …", done=0, total=0, stop=False, folders=[])

        def run():
            con = open_db(db_path)
            try:
                try:  # updating clears Undo, so keep a copy from before (unless there's a recent one)
                    JOB.update(text="Saving a backup first …")
                    backup_if_old(db_path, "update", 3600)
                except Exception as e:
                    print(f"Couldn't save a backup before updating groups: {e}", flush=True)
                recluster(con, progress=lambda m: JOB.update(text=f"Updating groups · {m}"))
                JOB.update(state="done", text="Groups updated.")
            except Exception as e:
                JOB.update(state="error", text=f"Updating groups stopped: {type(e).__name__}: {e}")
            finally:
                con.close()
        threading.Thread(target=run, daemon=True).start()
        return jsonify(ok=True)

    return app


def cmd_serve(args):
    put_back_pending(args.db)  # a backup chosen on the web page, put back now that nothing uses the library
    if not Path(args.db).exists():  # the first start: a new, empty library; folders are added on the Folders page
        Path(args.db).parent.mkdir(parents=True, exist_ok=True)
        open_db(args.db).close()
        print(f"A new library: {args.db}. Add your photo folders on the Folders page.")
    app = create_app(args.db, args.models)
    app.start_auto_scan()
    url = f"http://127.0.0.1:{args.port}/"
    print(f"Whoto is running at {url}  (Ctrl+C to stop)")
    if not args.no_browser:
        import threading
        import webbrowser
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    app.run(host="127.0.0.1", port=args.port, threaded=True)


# ----------------------------------------------------------------------------

def main():
    ap = argparse.ArgumentParser(prog="whoto.py", description="Group your photos by the people in them (offline).")
    ap.add_argument("--db", default=str(APP_DIR / "library.db"), help="library database file (default: %(default)s)")
    ap.add_argument("--models", default=str(APP_DIR / "models"), help=argparse.SUPPRESS)
    sub = ap.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("scan", help="find and group faces in one or more folders (incremental)")
    s.add_argument("folders", nargs="+")
    s.add_argument("--provider", default="auto", choices=["auto", "cuda", "directml", "coreml", "cpu"])
    s.add_argument("--det-size", type=int, default=640, help="detector resolution; 960 or 1280 finds smaller faces but is slower")
    s.add_argument("--workers", type=int, help="photos processed at once (default: number of CPU threads, max 32)")
    s.add_argument("--no-cluster", action="store_true", help="skip grouping after scanning")
    s.set_defaults(fn=cmd_scan)

    c = sub.add_parser("cluster", help="re-group faces (keeps named people)")
    c.add_argument("--threshold", type=float, help=f"similarity needed to link two faces (default {DEFAULTS['threshold']}); higher = stricter")
    c.add_argument("--min-faces", type=int, help=f"smallest group that becomes a person (default {DEFAULTS['min_faces']})")
    c.set_defaults(fn=cmd_cluster)

    r = sub.add_parser("reset", help="remove all groups, names and confirmations, then group again from scratch (backs up first)")
    r.add_argument("--yes", action="store_true", help="really do it")
    r.add_argument("--no-cluster", action="store_true", help="don't group again afterwards")
    r.set_defaults(fn=cmd_reset)

    v = sub.add_parser("serve", help="open the web UI")
    v.add_argument("--port", type=int, default=8765)
    v.add_argument("--no-browser", action="store_true")
    v.set_defaults(fn=cmd_serve)

    e = sub.add_parser("export", help="write people.csv and (optionally) one folder per named person")
    e.add_argument("out")
    e.add_argument("--mode", default="csv", choices=["csv", "copy", "hardlink", "symlink"])
    e.add_argument("--names", help="comma-separated names to export (default: everyone named)")
    e.set_defaults(fn=cmd_export)

    k = sub.add_parser("backup", help="save a copy of the library in backups/ (or put one back with --restore)")
    k.add_argument("--list", action="store_true", help="only list the backups")
    k.add_argument("--restore", metavar="NAME", help="put the library back to this backup (stop Whoto first)")
    k.add_argument("--yes", action="store_true", help="really restore")
    k.set_defaults(fn=cmd_backup)

    t = sub.add_parser("stats", help="show library statistics")
    t.set_defaults(fn=cmd_stats)

    args = ap.parse_args()
    if args.fn is not cmd_backup:  # (restoring a backup converts it at the next start)
        paths_here(args.db)
    try:
        args.fn(args)
    except KeyboardInterrupt:
        print("\nStopped. Progress is saved; run the same command again to continue.")


if __name__ == "__main__":
    main()
