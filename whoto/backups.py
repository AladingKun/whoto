"""Backups: a copy of the library before risky steps, kept in backups/ next to it."""

import re
import sqlite3
import sys
import threading
import time
from contextlib import closing
from pathlib import Path

from .db import bump_faces_version
from .paths import paths_here
from .upgrade import check, LibraryTooNew


BACKUPS_KEEP = 2  # automatic backups kept (ones made by hand are never deleted automatically)
BACKUP_WHY = {"daily": "Daily backup", "weekly": "Weekly backup", "folder": "Before taking a folder out", "trash": "Before deleting photos",
              "delete": "Before deleting faces of groups", "rescan": "Before a full rescan", "missing": "Before removing missing photos",
              "relocate": "Before relocating a folder", "update": "Before updating groups", "upgrade": "Before updating the library", "hand": "Made by hand",
              "restore": "Before restoring a backup", "reset": "Before starting over",
              "paths": "Before updating photo paths (WSL / Windows)"}


BACKUP_EVERY = {"day": ("Every day", 20 * 3600, "daily"), "week": ("Every week", 6.5 * 86400, "weekly"),
                "off": ("Only before big steps", None, None)}
BACKUP_KEEPS = (1, 2, 3, 5, 10)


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
    print('\nTo go back to one: stop Whoto, then run  python -m whoto backup --restore "NAME"')


def restore_backup(args):
    src = Path(args.restore)
    if not src.exists():
        src = backup_dir(args.db) / args.restore
    if not src.exists():
        sys.exit(f"Can't find the backup {args.restore}. Run 'python -m whoto backup --list' to see them.")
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
    print(f"Restored {src.name}. Start Whoto again with: python -m whoto serve")


def put_back(db_path, src):
    """Replace the library with the backup `src` (Whoto must not be using the library). Saves the library as it
    is now first."""
    if Path(db_path).exists():
        print("Backing up the library as it is now ...", flush=True)
        print("  saved", make_backup(db_path, "restore"), flush=True)
    with closing(sqlite3.connect(str(src))) as s, closing(sqlite3.connect(str(db_path), timeout=60)) as dst:
        s.backup(dst)
        bump_faces_version(dst, photos=True)  # anything cached about the faces is out of date
        dst.execute("INSERT OR REPLACE INTO meta VALUES('put_back', ?)", (str(time.time_ns()),))  # what a browser remembers of Clean up is too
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
    try:
        check(src)
    except LibraryTooNew:
        print(f"Couldn't put back the backup {name}: it was made by a newer version of Whoto. Your library wasn't changed.", flush=True)
        return
    print(f"Putting back the backup {src.name} ...", flush=True)
    put_back(db_path, src)
    paths_here(db_path)
    print("Done.", flush=True)
