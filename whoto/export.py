"""Export: one folder per named person, or a list."""

import csv
import os
import shutil
import sys
import time
from pathlib import Path

from .common import EXPORT_MARK
from .db import open_db
from .paths import local_path, scan_roots, shown_path


_WIN_RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(10)), *(f"lpt{i}" for i in range(10))}


def _safe(name):
    """A person's name as a folder name that works on every system: no path characters, never "." or ".."
    (which would put the photos outside the export folder), no trailing dots or spaces (Windows drops them),
    and not a name Windows reserves (a person called Con or Aux gets "Con_")."""
    s = "".join(c if c.isalnum() or c in " -_.()" else "_" for c in name).strip().rstrip(". ")
    if not s.strip("._ "):
        return "unnamed"
    return s + "_" if s.split(".")[0].lower() in _WIN_RESERVED else s


def _is_copy(dst, src):
    """Is dst this photo, from an earlier export? (Copies keep the date of the file; some drives round it to 2 seconds.)"""
    a, b = dst.stat(), src.stat()
    return a.st_size == b.st_size and abs(a.st_mtime - b.st_mtime) <= 2.1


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
         "JOIN photos ph ON ph.id=f.photo_id WHERE p.name IS NOT NULL AND ph.missing_since IS NULL")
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
        if dst.exists() and not _is_copy(dst, src):  # another photo with the same file name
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


def export_photos(db, out, ids, mode="copy", progress=None, stop=None):
    """These photos into one folder (which scans then skip). Copying again only adds what's missing.
    Returns (written, already there, missing, the first one)."""
    progress = progress or (lambda *a: None)
    stop = stop or (lambda: False)
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    empty = not any(out.iterdir())
    if empty or (out / EXPORT_MARK).exists():  # a folder with other photos in it stays one that can be scanned
        (out / EXPORT_MARK).write_text("Made by Whoto export. Whoto doesn't scan folders holding this file.\n")
    wrote = there = missing = 0
    first = None
    paths = {}
    for i in range(0, len(ids), 500):
        part = [int(x) for x in ids[i:i + 500]]
        paths.update({r[0]: r[1] for r in db.execute(f"SELECT id, path FROM photos WHERE id IN ({','.join('?' * len(part))})", part)})
    for i, phid in enumerate(ids):
        if stop():
            break
        if i % 10 == 0:
            progress(f"{i:,} of {len(ids):,} photos", i, len(ids))
        src = Path(paths.get(int(phid), ""))
        if int(phid) not in paths or not src.is_file():
            missing += 1
            continue
        dst = out / src.name
        if dst.exists() and not _is_copy(dst, src):  # another photo with the same file name
            dst = out / f"{src.stem} ({int(phid)}){src.suffix}"
        first = first or dst
        if dst.exists():
            there += 1
            continue
        if mode == "hardlink":
            try:
                os.link(src, dst)
            except OSError:
                raise ValueError("Hard links only work on the same drive as the photos. Choose 'Copy the photos' instead.")
        else:
            shutil.copy2(src, dst)
        wrote += 1
    progress("Done", len(ids), len(ids))
    return wrote, there, missing, first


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
