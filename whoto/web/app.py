"""The web pages (python -m whoto serve). Each part of Whoto's pages is one file in this folder; this one makes the
app, adds every part, and starts it."""

from pathlib import Path

from ..backups import put_back_pending
from ..common import APP_DIR, VERSION
from ..db import open_db
from . import about, actions, browse, family, find, life, missing, people, photos, security, settings, shared, todo, year

PARTS = (security, people, actions, family, photos, browse, find, life, year, missing, todo, settings, about)


def create_app(db_path, models_dir=None):
    from flask import Flask, send_file

    models_dir = models_dir or str(APP_DIR / "models")
    app = Flask(__name__)
    S = shared.build(app, db_path, models_dir)
    app.whoto = S  # for the installed app's Quit

    @app.route("/api/running")
    def running():
        """Is this Whoto, and with which data? (For the installed app, when it's opened a second time.)"""
        return {"app": "whoto", "version": VERSION, "home": str(APP_DIR)}

    @app.post("/api/show")
    def show():
        """The installed app was opened again: bring its window up. window: False when it has none."""
        up = S.OWN_WINDOW["up"]
        return {"app": "whoto", "window": bool(up and up())}

    @app.route("/icon.png")
    def icon():
        return send_file(shared._STATIC / "icon.png", max_age=86400)
    for part in PARTS:
        part.register(app, S)
    return app


def start_app(db_path, models_dir=None):
    """Everything before the pages can be served: a backup to put back, a new library on the first start."""
    put_back_pending(db_path)  # a backup chosen on the web page, put back now that nothing uses the library
    if not Path(db_path).exists():  # the first start: a new, empty library; folders are added on the Folders page
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        open_db(db_path).close()
        print(f"A new library: {db_path}. Add your photo folders on the Folders page.")
    app = create_app(db_path, models_dir)
    app.start_auto_scan()
    return app


def cmd_serve(args):
    app = start_app(args.db, args.models)
    url = f"http://127.0.0.1:{args.port}/"
    print(f"Whoto is running at {url}  (Ctrl+C to stop)")
    if not args.no_browser:
        import threading
        import webbrowser
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    app.run(host="127.0.0.1", port=args.port, threaded=True)
