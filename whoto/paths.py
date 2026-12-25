"""Where photos live: the folders Whoto scans, Windows / WSL paths, and choosing or showing a folder."""

import json
import os
import re
import shutil
import sqlite3
import sys
import threading
import time
from pathlib import Path

from .upgrade import check
from .db import bump_faces_version, bump_photos_version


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


def change_paths(con, f):
    """Every path in the library becomes f(path): photos, folders, left-out copies and saved undo steps. Returns how many
    photos. (Not committed.)"""
    rows = [(f(p), i) for i, p in con.execute("SELECT id, path FROM photos").fetchall() if f(p) != p]
    con.executemany("UPDATE photos SET path=? WHERE id=?", rows)
    lo = con.execute("SELECT path, kept, time FROM left_out").fetchall()
    con.execute("DELETE FROM left_out")
    con.executemany("INSERT OR REPLACE INTO left_out(path, kept, time) VALUES(?, ?, ?)", [(f(p), f(k) if k else k, t) for p, k, t in lo])
    fo = con.execute("SELECT v FROM meta WHERE k='folders'").fetchone()
    if fo:
        con.execute("UPDATE meta SET v=? WHERE k='folders'", (json.dumps({f(k): v for k, v in json.loads(fo[0]).items()}),))

    def conv(x):  # paths inside saved undo steps
        if isinstance(x, str):
            return f(x)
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
    return len(rows)


def relocate_check(db, old, new, sample=300):
    """Is `new` where the photos of folder `old` are now? (how many of a sample are there, sample size)."""
    base, to = os.path.join(old, ""), os.path.join(new, "")
    rows = [r for r in db.execute("SELECT path, size FROM photos ORDER BY RANDOM()").fetchall() if r[0].startswith(base)][:sample]

    def there(r):
        try:
            return os.stat(to + r[0][len(base):]).st_size == r[1]
        except OSError:
            return False
    return sum(map(there, rows)), len(rows)


def relocate(db, old, new):
    """The photos of folder `old` are in `new` now (another drive letter, another place): their paths change, everything
    else stays. If the new place was already scanned as if it were new, those second entries go, unless names were given
    there: then both stay, the old one as missing. Returns (photos moved, second entries kept)."""
    base, to = os.path.join(old, ""), os.path.join(new, "")
    move = lambda p: new if p == old else to + p[len(base):] if p.startswith(base) else p
    try:
        ids = dict(db.execute("SELECT path, id FROM photos").fetchall())
        twins = {move(p): i for p, i in ids.items() if p.startswith(base) and move(p) in ids}
        sorted_there = {r[0] for r in db.execute("SELECT DISTINCT f.photo_id FROM faces f LEFT JOIN persons p ON p.id=f.person_id "
                                                 "WHERE f.pinned=1 OR (f.auto=0 AND p.name IS NOT NULL)")}
        kept = {p for p in twins if ids[p] in sorted_there}
        drop = [(ids[p],) for p in twins if p not in kept]
        if drop:
            bump_faces_version(db, photos=True)
            db.executemany("DELETE FROM photos WHERE id=?", drop)
        n = change_paths(db, lambda p: p if move(p) in kept else move(p))
        if kept:
            db.executemany("UPDATE photos SET missing_since=? WHERE id=?", [(time.strftime("%Y-%m-%d %H:%M"), twins[p]) for p in kept])
        bump_photos_version(db)
        roots = scan_roots(db)
        info = roots.pop(new, {"scanned": None})
        if not any(new.startswith(os.path.join(r, "")) for r in roots):  # not inside another folder of the list
            roots = {r: v for r, v in roots.items() if not r.startswith(to)}
            roots[new] = info
        save_roots(db, roots)
        db.commit()
        return n, len(kept)
    except BaseException:
        db.rollback()
        raise


def paths_here(db_path, backup=True):
    """A library used on the other system (WSL / Windows): its photo paths, folders and left-out copies are
    converted to this system's form (a backup first). Nothing happens when they're already right."""
    from .backups import make_backup  # here, not at the top: backups uses this module
    if not Path(db_path).exists():
        return
    check(db_path)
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
        n = change_paths(con, here_path)
        con.commit()
        print(f"Updated {n:,} photo paths.", flush=True)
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


_pick_lock = threading.Lock()  # one "Choose a folder" window at a time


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
