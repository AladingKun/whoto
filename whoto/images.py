"""Opening photos: turned the right way up, shrunk, and small face pictures."""

import math
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import cv2
import numpy as np
from PIL import Image, ImageOps

from .common import APP_DIR, EXPORT_MARKS, EXTS, MAX_SIDE
from .models import load_models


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
    """(folders in it, photos in it, what couldn't be read)."""
    subs, found, bad = [], [], []
    try:
        with os.scandir(d) as it:
            ents = list(it)
            if any(e.name in EXPORT_MARKS for e in ents):  # a Whoto export: copies of photos already scanned
                return [], [], []
            for e in ents:
                try:
                    if e.is_dir(follow_symlinks=False):
                        if not e.name.startswith(".") and e.name != "@eaDir":
                            subs.append(e.path)
                    elif os.path.splitext(e.name)[1].lower() in EXTS and not e.name.startswith("._"):
                        found.append(e.path)
                except OSError:
                    bad.append(e.path)
    except OSError:
        bad.append(d)
    return subs, found, bad


def _stat_many(paths):
    """([(path, mtime, size)], paths that couldn't be read)."""
    out, bad = [], []
    for p in paths:
        try:
            st = os.stat(p)
            out.append((p, st.st_mtime, st.st_size))
        except OSError:
            bad.append(p)
    return out, bad


def list_images(roots, workers=32, unread=None):
    """All images under `roots` as [(path, mtime, size)], sorted by path.
    unread: a list that gets the folders and files that couldn't be read (a drive that dropped out, no
    permission): photos missing from the result because of those aren't known to be deleted.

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
                    subs, found, bad = f.result()
                    if unread is not None:
                        unread += bad
                    for s in subs:
                        pending[pool.submit(_scan_dir, s)] = "dir"
                    for i in range(0, len(found), 200):
                        pending[pool.submit(_stat_many, found[i:i + 200])] = "stat"
                else:
                    got, bad = f.result()
                    out += got
                    if unread is not None:
                        unread += bad
            print(f"\r  {ndirs:,} folders, {len(out):,} photos ", end="", flush=True)
    print()
    out.sort()
    return out
