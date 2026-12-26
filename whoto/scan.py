"""Scanning folders: finding new and changed photos, their faces and what's in them."""

import os
import sys
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from . import device, models
from .common import MIN_FACE_PX
from .db import _FACE_CACHE, add_faces, bump_faces_version, bump_photos_version, emb_matrix, open_db
from .grouping import recluster
from .images import face_thumb, face_turn, list_images, load_for_scan, load_for_scan_fast
from .metadata import after_scan
from .places import is_date
from .models import (
    _iou, ARCFACE_DST, Detector, Embedder, FINDERS, get_finder, load_models, pick_providers, scan_models,
)
from .paths import add_roots, known_form, move_originals, scan_roots


def drop_face_cache(db):
    """After faces changed in place (a full rescan): the face cache is read again from the library."""
    dbfile = Path(db.execute("PRAGMA database_list").fetchone()[2])
    _FACE_CACHE.pop(dbfile, None)
    dbfile.with_name(dbfile.stem + ".faces.npz").unlink(missing_ok=True)


def _as_known(db, files):
    """files with each path as the library has it already, and each file once. On Windows the case of the letters makes no
    difference: D:\\Photos\\a.jpg and d:\\photos\\A.JPG are one photo."""
    known = {r[0] for r in db.execute("SELECT path FROM photos")}
    name, out = {os.path.normcase(p): p for p in known}, {}
    for p, m, s in files:
        if p not in known:
            p = name.setdefault(os.path.normcase(p), p)
        out.setdefault(p, (p, m, s))
    return list(out.values())


def _gone_photos(known, files, roots, unread):
    """Ids of the photos in the library (known: {path: (mtime, size, id, missing since)}) whose file isn't there: inside
    the scanned folders, but not among `files`. One in a folder that couldn't be read (unread) isn't known to be
    gone: a later scan that can read the folder decides."""
    seen = {p for p, _, _ in files}
    if unread:
        print(f"Couldn't read {len(unread):,} folders or files (their photos stay in the library): "
              + ", ".join(unread[:3]) + (" ..." if len(unread) > 3 else ""), flush=True)
    low = os.path.normcase
    bad, inside = {low(p) for p in unread}, tuple(low(os.path.join(r, "")) for r in roots)

    def unsure(p):  # the photo itself, or any folder it's in, couldn't be read
        while p not in bad:
            up = os.path.dirname(p)
            if up == p:
                return False
            p = up
        return True
    return [pid for p, (_, _, pid, _) in known.items()
            if p not in seen and low(p).startswith(inside) and not (bad and unsure(low(p)))]


def _moved_photos(db, known, files, roots, gone):
    """Photos whose file was moved or renamed with its folder: {photo id: (new path, mtime)}. A new file is a photo that
    isn't in its place any more if its name, size and date are the same (moving keeps them; no need to read the file).
    The old place may also be in one of the library's other folders, which isn't being scanned now."""
    new = {}
    for p, m, s in files:
        if p not in known and s:
            new.setdefault((os.path.basename(p), s), []).append((p, m))
    if not new:
        return {}
    low = os.path.normcase
    seen, gone, scanned = {p for p, _, _ in files}, set(gone), tuple(low(os.path.join(r, "")) for r in roots)
    others = tuple(low(os.path.join(r, "")) for r in scan_roots(db) if os.path.isdir(r))
    out = {}
    for p, (m, s, pid, missing) in sorted(known.items()):
        fits = [x for x in new.get((os.path.basename(p), s), ()) if abs(x[1] - m) <= 2]  # some drives round to 2 seconds
        if not fits or p in seen:
            continue
        if not (pid in gone if low(p).startswith(scanned) else missing or (low(p).startswith(others) and not os.path.exists(p))):
            continue  # still there, or on a drive that isn't connected: this one is a copy
        old = p.replace("\\", "/").split("/")

        def alike(x):  # how many folder names from the end are the same (for copies of one photo in several folders)
            n = 0
            for a, b in zip(reversed(old), reversed(x[0].replace("\\", "/").split("/"))):
                if a != b:
                    break
                n += 1
            return n
        best = max(fits, key=alike)
        new[(os.path.basename(p), s)].remove(best)
        out[pid] = best
    return out


def _sort_out(db, files, roots, unread, info=None):
    """Before new photos are read: which photos came back, moved, or aren't there any more. A photo that isn't there is
    only marked (missing_since) and hidden: its faces, names and confirmations stay until the user removes it for good
    (web/missing.py). Photos in Whoto's Trash stay there. Returns the photos in the library, by path. info: a dict to fill with the counts."""
    known = {r["path"]: (r["mtime"], r["size"], r["id"], r["missing_since"])
             for r in db.execute("SELECT id, path, mtime, size, missing_since FROM photos")}
    seen = {p for p, _, _ in files}
    gone = _gone_photos(known, files, roots, unread)
    moved = _moved_photos(db, known, files, roots, gone)
    trash = {r[0] for r in db.execute("SELECT id FROM photos WHERE trashed IS NOT NULL")}
    back = [k[2] for p, k in known.items() if k[3] and p in seen and k[2] not in trash]
    was_missing = {k[2] for k in known.values() if k[3]}
    lost = [g for g in gone if g not in moved and g not in was_missing]
    if back or moved or lost:
        try:  # all of it or nothing
            db.executemany("UPDATE photos SET missing_since=NULL WHERE id=?", [(i,) for i in back])
            db.executemany("UPDATE photos SET path=?, mtime=?, missing_since=CASE WHEN trashed IS NULL THEN NULL ELSE missing_since END WHERE id=?", [(p, m, i) for i, (p, m) in moved.items()])
            move_originals(db, {p: moved[k[2]][0] for p, k in known.items() if k[2] in moved}, replace=True)
            now = time.strftime("%Y-%m-%d %H:%M")
            db.executemany("UPDATE photos SET missing_since=? WHERE id=?", [(now, i) for i in lost])
            bump_photos_version(db)
            db.commit()
        except BaseException:
            db.rollback()
            raise
    if moved:  # at their new place they're known: nothing to read again
        size = {p: s for p, _, s in files}
        known = {p: k for p, k in known.items() if k[2] not in moved}
        known.update({p: (m, size[p], i, None) for i, (p, m) in moved.items()})
    if info is not None:
        info.update(missing=len(lost), moved=len(moved), back=len(back))
    return known


def scan_folders(db, roots, models_dir, workers=None, det_size=640, provider="auto", progress=None, stop=None,
                 full=False, finder=None, info=None):
    """Find new or changed photos under `roots` and the faces in them (the scan without grouping).
    full: read every photo again, also ones scanned before (see _rescan_photo). finder: the face finder
    (default: the one chosen for this library).
    progress(text, done, total): called now and then. stop(): True to stop early (progress is kept).
    Returns (photos found, photos scanned, faces found, photos that went missing). info: a dict to fill with how many
    went missing, moved and came back."""
    progress = progress or (lambda *a: None)
    stop = stop or (lambda: False)
    workers = workers or min(32, os.cpu_count() or 4)
    progress("Listing photos …", 0, 0)
    unread = []
    roots = list(dict.fromkeys(known_form(db, r) for r in roots))
    files = _as_known(db, list_images(roots, workers, unread))
    info = {} if info is None else info
    known = _sort_out(db, files, roots, unread, info)
    trash = {r[0] for r in db.execute("SELECT path FROM photos WHERE trashed IS NOT NULL")}  # not read again, even if changed
    todo = [(p, m, s) for p, m, s in files if p not in trash and (
            full or (k := known.get(p)) is None or abs(k[0] - m) > 1e-3 or k[1] != s)]
    finder = finder or get_finder(db)
    what = "Full rescan" if full else "Scanning photos"
    nfaces = kept = 0  # kept: changed photos that can't be read now, left as they were
    if todo:
        device.load(db)
        broke = device.failed()
        progress("Loading the face models …", 0, len(todo))
        # the first scan downloads them (~280 MB): show how far it got
        models.MODEL_PROGRESS = lambda pct: progress(f"Downloading the face models (one time, about 280 MB): {pct}%", pct, 100)
        try:
            det, rec = scan_models(models_dir, finder, provider)
        finally:
            models.MODEL_PROGRESS = None
        used = det.sess.get_providers()[0]  # what onnxruntime really loaded, not what was asked for
        print(f"Running on: {used.replace('ExecutionProvider', '')}, {FINDERS[finder][0]} face finder, {workers} threads", flush=True)
        if used != (asked := pick_providers(provider)[0]):
            print(f"  ({asked.replace('ExecutionProvider', '')} could not start, so this scan uses the CPU. "
                  "See the GPU notes in README.md.)", flush=True)
        progress(f"{what} …", 0, len(todo))
        if det_size != 640 and isinstance(det, Detector):
            import copy
            det = copy.copy(det)
            det.size, det._centers = int(det_size) // 32 * 32, {}
        bump_faces_version(db, photos=True)
        gate = getattr(det, "gate", None)
        on = lambda: "on the graphics card" if gate and gate.gpu else "on the processor"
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
                    n = _process_photo(db, path, mtime, size, fut.result())
                    nfaces += n or 0
                    kept += n is None
                done += 1
                if done % 25 == 0 or not queue:
                    bump_faces_version(db, photos=True)  # a page opened during the scan keeps what it read until this changes
                    db.commit()
                    progress(f"{what}: {done:,} of {len(todo):,} · {nfaces:,} {'new ' if full else ''}faces · {on()}", done, len(todo))
        bump_faces_version(db, photos=True)
        db.commit()
        info["gpu_failed"] = bool(device.failed() and not broke)
        if full:
            drop_face_cache(db)
        todo = todo[:done]
    if not stop():
        add_roots(db, roots)
    return len(files), len(todo) - kept, nfaces, info["missing"]


def scan_notes(info):
    """What a scan says about photos that moved, came back or went missing."""
    out = ""
    for k, one, many in (("moved", "photo was moved: its names came along.", "photos were moved: their names came along."),
                         ("back", "missing photo is back, with its names.", "missing photos are back, with their names."),
                         ("missing", "photo is missing: its names are kept.", "photos are missing: their names are kept.")):
        if info.get(k):
            out += f" {info[k]:,} {one if info[k] == 1 else many}"
    if info.get("gpu_failed"):
        out += " The graphics card stopped working partway, so the processor did the rest."
    return out


def cmd_scan(args):
    """The scan command: scan_folders() with its progress in the terminal, then grouping."""
    db = open_db(args.db)
    roots = [os.path.abspath(r) for r in args.folders]
    for r in roots:
        if not os.path.isdir(r):
            sys.exit(f"Not a folder: {r}")
    finder = get_finder(db)  # the one chosen in Settings
    if args.det_size != 640 and finder == "accurate":
        print(f"The Accurate face finder only works at size 640, so this scan uses Standard for --det-size {args.det_size}.")
        finder = "standard"
    print("Listing photos ...", flush=True)
    t0 = started = time.time()

    def progress(text, done, total):
        nonlocal started
        if text.endswith("…") and total:  # loading the models, then starting on the photos
            started = time.time()
        elif text.startswith("Scanning photos:"):
            rate = done / max(time.time() - started, 1e-6)
            print(f"\r  {text}  {rate:.1f} photos/s  ETA {(total - done) / rate / 60:.0f} min   ", end="", flush=True)

    info = {}
    found, scanned, nfaces, _ = scan_folders(db, roots, Path(args.models), workers=args.workers, det_size=args.det_size,
                                             provider=args.provider, progress=progress, finder=finder, info=info)
    print(f"\nScan done in {(time.time() - t0) / 60:.1f} min: {found:,} photos, {scanned:,} new or changed, {nfaces:,} faces"
          + "." + scan_notes(info))
    if not args.no_cluster:
        recluster(db, verbose=True)


def _rescan_photo(db, pid, mtime, size, result, changed):
    """A full rescan of a photo scanned before. Each face found is matched with the face already in that spot:
    a face of a named (or merged) person or one you confirmed is kept exactly as it is, also if the finder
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
    keep = lambda o: o[5] or o[6]  # confirmed, or in a named / merged person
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
    db.execute("UPDATE photos SET mtime=?, size=?, width=?, height=?, taken=COALESCE(?, taken), own_date=?, error=NULL, "
               "nfaces=(SELECT COUNT(*) FROM faces WHERE photo_id=?) WHERE id=?", (mtime, size, w, h, taken, int(is_date(taken)), pid, pid))
    if changed:  # the file itself changed
        db.execute("DELETE FROM copy_pairs WHERE a=? OR b=?", (pid, pid))
        db.execute("DELETE FROM moments WHERE photo_id=?", (pid,))
        db.execute("DELETE FROM photo_gps WHERE photo_id=?", (pid,))
    if taken:
        after_scan(db, pid, taken)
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
    """Save what a scan found in a new or changed photo. Returns how many faces, or None if it can't be read now
    and was left as it was."""
    h, w, taken, err, boxes, scores, embs, thumbs = result
    old = db.execute("SELECT id FROM photos WHERE path=?", (path,)).fetchone()
    if old and not h and db.execute("SELECT 1 FROM faces WHERE photo_id=?", (old["id"],)).fetchone():
        # changed, but can't be read now (half copied, locked): keep its faces and names. Its old date and size
        # stay too, so the next scan tries it again.
        print(f"\nCouldn't read {path} ({err}): its faces are kept as they were.", flush=True)
        return None
    own = int(is_date(taken))
    if taken is None:
        taken = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(mtime))

    if old:
        pid = old["id"]
        # keep the user's labels if the file was only edited/re-saved
        prev = db.execute("SELECT b.emb, f.person_id, f.pinned, f.not_person, f.auto FROM faces f "
                          "JOIN face_blobs b ON b.id=f.id WHERE f.photo_id=?", (pid,)).fetchall()
        db.execute("UPDATE photos SET mtime=?, size=?, width=?, height=?, taken=?, own_date=?, nfaces=?, error=? WHERE id=?",
                   (mtime, size, w, h, taken, own, len(boxes), err, pid))
        db.execute("DELETE FROM faces WHERE photo_id=?", (pid,))
        db.execute("DELETE FROM copy_pairs WHERE a=? OR b=?", (pid, pid))
        db.execute("DELETE FROM moments WHERE photo_id=?", (pid,))
        db.execute("DELETE FROM photo_gps WHERE photo_id=?", (pid,))
        after_scan(db, pid, taken)  # a date or place you changed stays
    else:
        prev = []
        pid = db.execute("INSERT INTO photos(path, mtime, size, width, height, taken, own_date, nfaces, error) VALUES(?,?,?,?,?,?,?,?,?)",
                         (path, mtime, size, w, h, taken, own, len(boxes), err)).lastrowid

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
                     c["auto"] if c else 0, thumbs[i][1]))
    add_faces(db, rows)
    if len(rows) != len(boxes):
        db.execute("UPDATE photos SET nfaces=? WHERE id=?", (len(rows), pid))
    return len(rows)
