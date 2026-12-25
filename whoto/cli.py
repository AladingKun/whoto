"""The command line: python -m whoto scan / serve / export / backup / ..."""

import argparse

from .backups import cmd_backup
from .common import APP_DIR, DEFAULTS
from .evaluate import cmd_evaluate, TESTS
from .export import cmd_export
from .grouping import cmd_cluster, cmd_reset
from .paths import paths_here
from .scan import cmd_scan
from .stats import cmd_stats
from .upgrade import LibraryTooNew
from .web.app import cmd_serve


def main():
    ap = argparse.ArgumentParser(prog="python -m whoto", description="Group your photos by the people in them (offline).")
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

    w = sub.add_parser("app", help="open Whoto in its own window, like the installed app (needs: pip install pywebview)")
    w.set_defaults(fn=lambda args: __import__("whoto.desktop", fromlist=["main"]).main([]))

    q = sub.add_parser("evaluate", help="test how well grouping works, on the faces you confirmed (your library is only read)")
    q.add_argument("--tests", default=",".join(TESTS), help="which tests, separated by commas (default: %(default)s)")
    q.add_argument("--trials", type=int, default=3, help="how many times to run each test, with other faces hidden (default: %(default)s)")
    q.add_argument("--seed", type=int, default=0, help="the same seed hides the same faces, to compare two versions (default: %(default)s)")
    q.add_argument("--threshold", type=float, help="try another threshold (default: this library's)")
    q.add_argument("--min-confirmed", type=int, default=10, help="only test people with this many confirmed faces (default: %(default)s)")
    q.add_argument("--names", action="store_true", help="also list who was mixed up with whom")
    q.add_argument("--json", metavar="FILE", help="save the results (numbers only) to this file")
    q.set_defaults(fn=cmd_evaluate)

    args = ap.parse_args()
    try:
        if args.fn not in (cmd_backup, cmd_evaluate):  # (restoring a backup converts it at the next start; evaluate only reads)
            paths_here(args.db)
        args.fn(args)
    except LibraryTooNew as e:
        raise SystemExit(str(e))
    except KeyboardInterrupt:
        print("\nStopped. Progress is saved; run the same command again to continue.")


if __name__ == "__main__":
    main()
