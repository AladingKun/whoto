"""The web pages (python -m whoto serve). Each part of Whoto's pages is one file in this folder; this one makes the
app, adds every part, and starts it."""

from pathlib import Path

from ..backups import put_back_pending
from ..common import APP_DIR
from ..db import open_db
from . import about, actions, browse, family, find, life, missing, people, photos, security, settings, shared, todo, year

PARTS = (security, people, actions, family, photos, browse, find, life, year, missing, todo, settings, about)


def create_app(db_path, models_dir=None):
    from flask import Flask

    models_dir = models_dir or str(APP_DIR / "models")
    app = Flask(__name__)
    S = shared.build(app, db_path, models_dir)
    for part in PARTS:
        part.register(app, S)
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
