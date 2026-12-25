"""Dates, places and captions you change: kept in the library first (table photo_edits), and written into the photo files only
when you ask for it, so that other programs see them too.

Writing never risks the picture: ExifTool makes a new file next to the old one, the picture data in both must be the same to the
last bit, and only then does the new one take the old one's place. What was different is kept (table file_originals), enough to put
the old file back exactly as it was."""

import datetime
import hashlib
import json
import os
import re
import sys
import zlib

from .db import bump_photos_version
from .exiftool import ExifTool

WRITABLE = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".heic", ".heif", ".webp"}
EDIT_COLS = ("photo_id", "taken", "prec", "place_set", "lat", "lon", "place", "caption", "orig_taken", "orig_lat", "orig_lon", "orig_place", "written", "time")
FMT = "%Y-%m-%d %H:%M:%S"
SET, REMOVED = 1, 2  # place_set


def edit_of(db, pid):
    r = db.execute(f"SELECT {', '.join(EDIT_COLS)} FROM photo_edits WHERE photo_id=?", (pid,)).fetchone()
    return dict(zip(EDIT_COLS, r)) if r else None


def _save(db, e):
    """Keep an edit; one that changes nothing any more goes (unless the file still has it)."""
    if e["taken"] is None and not e["place_set"] and e["caption"] is None and not e["written"]:
        db.execute("DELETE FROM photo_edits WHERE photo_id=?", (e["photo_id"],))
    else:
        db.execute(f"INSERT OR REPLACE INTO photo_edits({', '.join(EDIT_COLS)}) VALUES({', '.join('?' * len(EDIT_COLS))})", [e[c] for c in EDIT_COLS])


def _show(db, e):
    """The photo's date and place in the library, as the edit (or else the file) has them."""
    pid = e["photo_id"]
    db.execute("UPDATE photos SET taken=? WHERE id=?", (e["taken"] or e["orig_taken"], pid))
    lat, lon, place = ((e["lat"], e["lon"], e["place"]) if e["place_set"] == SET else (None, None, None) if e["place_set"] == REMOVED
                       else (e["orig_lat"], e["orig_lon"], e["orig_place"]))
    db.execute("INSERT OR REPLACE INTO photo_gps(photo_id, lat, lon, place) VALUES(?,?,?,?)", (pid, lat, lon, place))


def _start(db, pid):
    """The edit of a photo, or a new one that changes nothing yet."""
    e = edit_of(db, pid)
    if e:
        return e
    p = db.execute("SELECT taken, path FROM photos WHERE id=?", (pid,)).fetchone()
    if not p:
        return None
    g = db.execute("SELECT lat, lon, place FROM photo_gps WHERE photo_id=?", (pid,)).fetchone()
    if not g:  # not read from the file yet
        from .places import read_gps
        try:
            g = (*(read_gps(p[1]) or (None, None)), None)
        except OSError:
            g = (None, None, None)
    return dict.fromkeys(EDIT_COLS) | {"photo_id": pid, "prec": "", "place_set": 0, "orig_taken": p[0], "orig_lat": g[0], "orig_lon": g[1], "orig_place": g[2]}


def parse_date(text, prec=""):
    """'2019-07-04 12:30' -> the text the library keeps; prec "month" or "year": only that much is known. ValueError if it makes no sense."""
    text = str(text).strip().replace("T", " ")
    for f in {"": (FMT, "%Y-%m-%d %H:%M", "%Y-%m-%d"), "month": ("%Y-%m",), "year": ("%Y",)}[prec]:
        try:
            t = datetime.datetime.strptime(text, f)
        except ValueError:
            continue
        if 1800 <= t.year <= 2099:
            return t.strftime(FMT)
    raise ValueError("This date doesn't make sense.")


def change(db, ids, date=None, prec="", shift=None, place=None, caption=None):
    """Change photos in the library. date: parse_date's; shift: seconds to add; place: (lat, lon, name), or False to take it away;
    caption: text ("" to take it away). Returns (what to undo it with, how many changed)."""
    before, n, stamp = [], 0, datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    for pid in ids:
        e = _start(db, pid)
        if not e:
            continue
        old, b = dict(e), undo_row(db, pid)
        if date is not None:
            e.update(taken=date, prec=prec)
        elif shift:
            try:
                t = datetime.datetime.strptime((e["taken"] or e["orig_taken"] or "")[:19], FMT) + datetime.timedelta(seconds=shift)
            except (ValueError, OverflowError):
                t = None
            if t and 1800 <= t.year <= 2099:
                e.update(taken=t.strftime(FMT))
        if e["taken"] == e["orig_taken"] and not e["prec"]:
            e["taken"] = None  # as the file says: not an edit
        if place is False:
            e.update(place_set=REMOVED if e["orig_lat"] is not None else 0, lat=None, lon=None, place=None)
        elif place:
            e.update(place_set=SET, lat=round(float(place[0]), 6), lon=round(float(place[1]), 6), place=place[2])
        if caption is not None:
            e["caption"] = caption.strip()[:2000]
        if e != old:
            e["time"] = stamp
            _save(db, e)
            _show(db, e)
            before.append(b)
            n += 1
    if n:
        bump_photos_version(db)
    return before, n


def reset(db, ids):
    """Back to what the files said at first. (If the edit is in the file already, it's put back there by write.)"""
    before = []
    for pid in ids:
        e = edit_of(db, pid)
        if e and (e["taken"] is not None or e["place_set"] or e["caption"] is not None):
            before.append(undo_row(db, pid))
            e.update(taken=None, prec="", place_set=0, lat=None, lon=None, place=None, caption=None)
            _save(db, e)
            _show(db, e)
    if before:
        bump_photos_version(db)
    return before, len(before)


def undo_row(db, pid):
    e = edit_of(db, pid)
    p = db.execute("SELECT taken FROM photos WHERE id=?", (pid,)).fetchone()
    g = db.execute("SELECT lat, lon, place FROM photo_gps WHERE photo_id=?", (pid,)).fetchone()
    return [pid, p and p[0], list(g) if g else None, [e[c] for c in EDIT_COLS] if e else None]


def undo(db, rows):
    for pid, taken, gps, old in rows:
        if not db.execute("SELECT 1 FROM photos WHERE id=?", (pid,)).fetchone():
            continue
        now = edit_of(db, pid)
        e = dict(zip(EDIT_COLS, old)) if old else (now or _start(db, pid)) | {"taken": None, "prec": "", "place_set": 0, "lat": None, "lon": None, "place": None, "caption": None}
        e["written"] = now and now["written"]  # what the file has doesn't change with this
        _save(db, e)
        db.execute("UPDATE photos SET taken=? WHERE id=?", (taken, pid))
        if gps:
            db.execute("INSERT OR REPLACE INTO photo_gps(photo_id, lat, lon, place) VALUES(?,?,?,?)", (pid, *gps))
        else:
            db.execute("DELETE FROM photo_gps WHERE photo_id=?", (pid,))
    if rows:
        bump_photos_version(db)


def after_scan(db, pid, taken):
    """A photo with an edit was read again (its file changed): the edit stays. taken: the date in the file now."""
    e = edit_of(db, pid)
    if not e:
        return
    if not e["written"]:
        e["orig_taken"] = taken
        _save(db, e)
    db.execute("UPDATE photos SET taken=? WHERE id=?", (e["taken"] or taken, pid))
    if e["place_set"]:
        _show(db, e)


# ---- the files

def _values(e):
    """What the file should have: compared with `written`."""
    return {"taken": e["taken"], "prec": e["prec"] or "", "place_set": e["place_set"] or 0, "lat": e["lat"], "lon": e["lon"], "caption": e["caption"]}


NOTHING = {"taken": None, "prec": "", "place_set": 0, "lat": None, "lon": None, "caption": None}


def pending(e):
    """Is something of this edit not in the file yet (or still in it)?"""
    return _values(e) != (json.loads(e["written"]) if e["written"] else NOTHING)


def why_not(path, e=None):
    """Why this file can't be written, in words; None if it can."""
    if os.path.splitext(path)[1].lower() not in WRITABLE:
        return "This kind of file can’t hold these details."
    if not os.path.exists(path):
        return "The file can’t be found right now."
    if not os.access(path, os.W_OK):
        return "The file is read-only."
    return None


# details that say the same as an edited one: changed too if the file has them, so that no program shows the old one
_DATES = ("XMP-exif:DateTimeOriginal", "XMP-exif:DateTimeDigitized", "XMP-xmp:CreateDate")
_STALE_DATES = ("ExifIFD:OffsetTimeOriginal", "ExifIFD:OffsetTimeDigitized", "ExifIFD:SubSecTimeOriginal", "ExifIFD:SubSecTimeDigitized", "GPS:GPSDateStamp", "GPS:GPSTimeStamp",
                "IPTC:DateCreated", "IPTC:TimeCreated", "IPTC:DigitalCreationDate", "IPTC:DigitalCreationTime", "XMP-exif:GPSDateTime")
_STALE_PLACES = ("XMP-photoshop:City", "XMP-photoshop:State", "XMP-photoshop:Country", "XMP-iptcCore:Location", "XMP-iptcCore:CountryCode", "IPTC:City",
                 "IPTC:Province-State", "IPTC:Country-PrimaryLocationName", "IPTC:Country-PrimaryLocationCode", "IPTC:Sub-location")
_READ = ("ImageDataHash", "DateTimeOriginal", "CreateDate", "DateCreated", "GPS:all", "XMP:all", "IPTC:all", "ImageDescription", "Description", "OffsetTime*", "SubSecTime*", "Orientation", "Make", "Model")


def write_args(v, has):
    """ExifTool's arguments for the values v. has: the details the file has now."""
    a = []
    drop = lambda tags: [f"-{t}=" for t in tags if t in has]
    if v["taken"]:
        t = v["taken"].replace("-", ":", 2)
        part = {"year": t[:4], "month": t[:7]}.get(v["prec"], t)
        a += [f"-ExifIFD:DateTimeOriginal={t}", f"-ExifIFD:CreateDate={t}", f"-XMP-photoshop:DateCreated={part}"]
        a += [f"-{x}={part}" for x in _DATES if x in has] + drop(_STALE_DATES)
    if v["place_set"] == SET:
        la, lo = v["lat"], v["lon"]
        a += ["-GPS:all=", f"-GPS:GPSLatitude={abs(la)}", f"-GPS:GPSLatitudeRef={'S' if la < 0 else 'N'}", f"-GPS:GPSLongitude={abs(lo)}", f"-GPS:GPSLongitudeRef={'W' if lo < 0 else 'E'}"]
        a += [f"-{x}={y}" for x, y in (("XMP-exif:GPSLatitude", la), ("XMP-exif:GPSLongitude", lo)) if x in has] + drop(_STALE_PLACES)
        a += drop(x for x in has if x.startswith("XMP-exif:GPS") and x not in ("XMP-exif:GPSLatitude", "XMP-exif:GPSLongitude"))
    elif v["place_set"] == REMOVED:
        a += ["-GPS:all="] + drop(x for x in has if x.startswith("XMP-exif:GPS")) + drop(_STALE_PLACES)
    if v["caption"] is not None:
        a += [f"-IFD0:ImageDescription={v['caption']}", f"-XMP-dc:Description={v['caption']}"] + drop(("IPTC:Caption-Abstract",))
    return a


BLOCK = 32


def make_delta(old, new):
    """How to get `old` back from `new`: [[from, length] in new, or bytes, …], packed. Most of both is the same."""
    n = min(len(old), len(new))
    a = next((i for i in range(0, n, 4096) if old[i:i + 4096] != new[i:i + 4096]), n)
    while a < n and old[a] == new[a]:
        a += 1
    z = 0
    while z + 4096 <= n - a and old[len(old) - z - 4096:len(old) - z] == new[len(new) - z - 4096:len(new) - z]:
        z += 4096
    ops, mid, where = [[0, a]], old[a:len(old) - z], {}
    for i in range(a, len(new) - z - BLOCK + 1, BLOCK):
        where.setdefault(new[i:i + BLOCK], i)
    i = lit = 0
    while i < len(mid):
        j = where.get(mid[i:i + BLOCK]) if i + BLOCK <= len(mid) else None
        if j is None:
            i += 1
            continue
        k = BLOCK
        while i + k < len(mid) and j + k < len(new) and mid[i + k] == new[j + k]:
            k += 1
        while i > lit and j > 0 and mid[i - 1] == new[j - 1]:
            i, j, k = i - 1, j - 1, k + 1
        ops += [mid[lit:i], [j, k]]
        i += k
        lit = i
    ops += [mid[lit:], [len(new) - z, z]]
    return zlib.compress(json.dumps([o if isinstance(o, list) else o.hex() for o in ops if isinstance(o, list) or o]).encode())


def apply_delta(new, packed):
    return b"".join(new[o[0]:o[0] + o[1]] if isinstance(o, list) else bytes.fromhex(o) for o in json.loads(zlib.decompress(packed)))


def _replace(tmp, path, st):
    """The new file takes the old one's place; on Windows it keeps the old one's creation date and permissions."""
    os.utime(tmp, ns=(st.st_atime_ns, st.st_mtime_ns))
    if sys.platform == "win32":
        import ctypes
        f = ctypes.windll.kernel32.ReplaceFileW
        f.argtypes = [ctypes.c_wchar_p] * 3 + [ctypes.c_uint32, ctypes.c_void_p, ctypes.c_void_p]
        if f(str(path), str(tmp), None, 0x2 | 0x4, None, None):  # (ignore what can't be merged)
            os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))
            return
    else:
        os.chmod(tmp, st.st_mode & 0o7777)
    os.replace(tmp, path)


def _sha(b):
    return hashlib.sha256(b).hexdigest()


def _same_picture(a, b):
    from .images import open_rgb
    (x, _), (y, _) = open_rgb(a, 10 ** 6), open_rgb(b, 10 ** 6)
    return x.size == y.size and x.tobytes() == y.tobytes()


def write(db, tool, pid):
    """Bring a photo's file up to date with its edit. Returns None, or what went wrong. The library is only changed once the file is."""
    e = edit_of(db, pid)
    ph = db.execute("SELECT path FROM photos WHERE id=?", (pid,)).fetchone()
    if not e or not ph or not pending(e):
        return None
    path, v = ph[0], _values(e)
    no = why_not(path)
    if no:
        return no
    folder, name = os.path.split(path)
    ext = os.path.splitext(name)[1]
    src, tmp = (os.path.join(folder, f"._whoto-{pid}-{k}{ext}") for k in "ab")  # ("._": a scan passes these over)
    try:
        st = os.stat(path)
        with open(path, "rb") as f:
            now = f.read()
        kept = db.execute("SELECT sha, sha_new, delta FROM file_originals WHERE path=?", (path,)).fetchone()
        first = now
        if kept and kept[1] == _sha(now):  # as Whoto left it: start again from the file as it was at first
            first = apply_delta(now, kept[2])
            if _sha(first) != kept[0]:
                return "What Whoto kept of the first file is damaged. The file was left as it is."
        elif v == NOTHING:
            return "Another program changed this file since, so it can’t be put back exactly. It was left as it is."
        if v == NOTHING:
            data = first
            with open(tmp, "wb") as f:
                f.write(data)
        else:
            with open(src, "wb") as f:
                f.write(first)
            has = tool.read(src, *_READ)
            said = tool.run(*write_args(v, has), "-o", tmp, src)
            if not os.path.exists(tmp):
                err = next((x for x in said.splitlines() if x.startswith("Error")), said.strip().splitlines()[-1] if said.strip() else "")
                return "ExifTool can’t write this file: " + err.removeprefix("Error: ").split(" - ")[0][:200]
            is_ = tool.read(tmp, *_READ)
            hash_ = lambda t: next((x for k, x in t.items() if k.endswith(":ImageDataHash")), None)
            if (hash_(has) != hash_(is_)) if hash_(has) and hash_(is_) else not _same_picture(src, tmp):
                return "The picture would have changed, so the file was left as it is."
            if any(has.get(k) != is_.get(k) for k in ("IFD0:Orientation", "IFD0:Make", "IFD0:Model")):
                return "Other details would have been lost, so the file was left as it is."
            if v["taken"] and is_.get("ExifIFD:DateTimeOriginal") != v["taken"].replace("-", ":", 2):
                return "The date didn’t arrive in the file, so it was left as it is."
            with open(tmp, "rb") as f:
                data = f.read()
        delta = make_delta(first, data)
        if apply_delta(data, delta) != first:
            return "Whoto couldn’t keep the first file safely, so it was left as it is."
        s2 = os.stat(path)
        if (s2.st_mtime_ns, s2.st_size) != (st.st_mtime_ns, st.st_size):
            return "The file changed just now. Try again."
        if v != NOTHING:  # first what's needed to go back, then the file
            db.execute("INSERT OR REPLACE INTO file_originals(path, sha, sha_new, delta) VALUES(?,?,?,?)", (path, _sha(first), _sha(data), delta))
            db.commit()
        _replace(tmp, path, st)
        with open(path, "rb") as f:
            if f.read() != data:
                return "The file didn’t arrive whole. What’s needed to put it back is kept."
        if v == NOTHING:
            db.execute("DELETE FROM file_originals WHERE path=?", (path,))
        n = os.stat(path)
        db.execute("UPDATE photos SET mtime=?, size=? WHERE id=?", (n.st_mtime, n.st_size, pid))
        e = edit_of(db, pid) or e
        e["written"] = None if v == NOTHING else json.dumps(v)
        _save(db, e)
        db.commit()
        return None
    except (OSError, RuntimeError, zlib.error, ValueError) as x:
        db.rollback()
        return f"{x.strerror if isinstance(x, OSError) and x.strerror else x}"[:300]
    finally:
        for f in (src, tmp):
            try:
                os.remove(f)
            except OSError:
                pass


def write_all(db, ids, progress=lambda i, n: None, stop=lambda: False):
    """Write these photos' edits. Returns (how many went well, [(photo, what went wrong)])."""
    ok, bad = 0, []
    with ExifTool() as tool:
        for i, pid in enumerate(ids):
            if stop():
                break
            progress(i, len(ids))
            err = write(db, tool, pid)
            if err:
                bad.append((pid, err))
            else:
                ok += 1
    return ok, bad


def caption_in(path):
    """The caption the file has ("" for none, or what some cameras put in every photo)."""
    from PIL import Image
    try:
        with Image.open(path) as im:
            t = im.getexif().get(0x010E)
        t = t.encode("latin-1", "ignore").decode("utf-8", "strict") if isinstance(t, str) and not t.isascii() else t
    except Exception:
        return ""
    t = (t.decode("utf-8", "ignore") if isinstance(t, bytes) else str(t or "")).strip(" \x00")
    return "" if re.fullmatch(r"(?i)[A-Z ]*DIGITAL CAMERA *|DCIM.*|SONY DSC *|default|screenshot", t) else t


def find_place(db, q, data_dir, limit=20):
    """Places for a search box: [[name, lat, lon, photos there]]: yours first, then towns; also "48.85, 2.35"."""
    from .places import gazetteer, town_words
    q = q.strip().lower()
    m = re.fullmatch(r"(-?\d+(?:\.\d+)?)\s*[,;\s]\s*(-?\d+(?:\.\d+)?)", q)
    if m and abs(float(m[1])) <= 90 and abs(float(m[2])) <= 180:
        return [[f"{float(m[1]):.5f}, {float(m[2]):.5f}", float(m[1]), float(m[2]), 0]]
    if not q:
        return []
    out, seen = [], set()
    for p, la, lo, n in db.execute("SELECT place, AVG(lat), AVG(lon), COUNT(*) FROM photo_gps WHERE lat IS NOT NULL AND place IS NOT NULL AND place NOT LIKE 'Near %' "
                                   "GROUP BY place ORDER BY COUNT(*) DESC"):
        if q in p.lower() and len(out) < 6:
            out.append([p, la, lo, n])
            seen.add(p)
    try:
        g, words = gazetteer(data_dir), town_words(data_dir)
    except OSError:  # no internet and never fetched
        return out
    hits = [i for i, w in enumerate(words) if q in w]
    start = lambda i: words[i].startswith(q) or ("," + q) in words[i]
    for i in sorted(hits, key=lambda i: (not start(i), -g["pop"][i]))[:limit * 2]:
        if g["names"][i] not in seen and len(out) < limit:
            seen.add(g["names"][i])
            out.append([g["names"][i], float(g["lat"][i]), float(g["lon"][i]), 0])
    return out
