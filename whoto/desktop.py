"""Whoto as an installed app: no black window, an icon next to the clock (Open, Quit), and opening it again just shows
the page. The installer starts this; from the source folder, `python -m whoto serve` does the same in a terminal."""

import json
import os
import socket
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

from .common import APP_DIR, VERSION

PORTS = range(8765, 8785)
RUNNING = APP_DIR / "running.json"  # which port this library's Whoto uses
MUTEX = "WhotoRunning"              # the installer looks for this too, so it never replaces files in use


def _log():
    """There's no window to print to: what Whoto would say goes to whoto.log (started again when it gets big)."""
    if sys.stdout is not None and sys.stderr is not None:
        return
    p = APP_DIR / "whoto.log"
    f = open(p, "w" if p.exists() and p.stat().st_size > 1_000_000 else "a", encoding="utf-8", errors="replace", buffering=1)
    sys.stdout = sys.stderr = f
    print(f"---- Whoto {VERSION}, {time.strftime('%Y-%m-%d %H:%M:%S')}")


def _ask(port):
    """What answers on this port: Whoto's {app, version, home}, or None."""
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(f"http://127.0.0.1:{port}/api/running", timeout=2) as r:
            j = json.load(r)
        return j if j.get("app") == "whoto" else None
    except (OSError, ValueError, AttributeError):
        return None


def already_running():
    """The port of a Whoto that has this library open, or None."""
    try:
        port = int(json.loads(RUNNING.read_text(encoding="utf-8"))["port"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    j = _ask(port)
    return port if j and Path(j["home"]) == APP_DIR else None


def free_port():
    """The first port nothing answers on (another program, or Whoto run from its source folder, may use the usual one)."""
    for p in PORTS:
        with socket.socket() as s:
            s.settimeout(0.5)
            if s.connect_ex(("127.0.0.1", p)) == 0:
                continue
        try:
            with socket.socket() as s:
                s.bind(("127.0.0.1", p))
            return p
        except OSError:
            continue
    raise RuntimeError(f"Ports {PORTS[0]} to {PORTS[-1]} are all in use.")


def _only_one():
    """Windows: hold the mark that Whoto is running. False when another one holds it (it may still be starting)."""
    if sys.platform != "win32":
        return True
    import ctypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateMutexW.restype = ctypes.c_void_p
    _only_one.handle = k.CreateMutexW(None, False, MUTEX)
    return ctypes.get_last_error() != 183  # ERROR_ALREADY_EXISTS


def _say(text):
    """A message box (there's no window to print to)."""
    print(text, flush=True)
    if sys.platform == "win32" and not os.environ.get("WHOTO_NO_BROWSER"):
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, text, "Whoto", 0x10)


def _tray(url, quit_):
    """The icon next to the clock. Returns when Whoto is quit."""
    import pystray
    from PIL import Image
    img = Image.open(Path(__file__).resolve().parent / "web" / "static" / "icon.png")

    def stop(icon, _):
        icon.visible = False
        quit_()
        icon.stop()
    pystray.Icon("whoto", img, "Whoto", pystray.Menu(
        pystray.MenuItem("Open Whoto", lambda *_: webbrowser.open(url), default=True), pystray.MenuItem("Quit", stop))).run()


def self_test(out):
    """Whoto.exe --self-test FILE: is everything it needs in the package? The build runs this. Returns the problems."""
    bad, info = [], {"version": VERSION, "home": str(APP_DIR), "python": sys.version}

    def look(name, f):
        try:
            info[name] = f()
        except Exception as e:
            bad.append(f"{name}: {type(e).__name__}: {e}")

    def runtime():
        import numpy as np
        import onnxruntime as ort
        from . import device
        s = ort.InferenceSession(device._TEST, providers=[device.CPU])
        assert np.allclose(s.run(None, {"x": np.ones((1, 1, 4, 4), np.float32)})[0], 9)
        return [ort.__version__, ort.get_available_providers(), device._cuda_major()]

    def heic():
        from .common import pillow_heif
        return pillow_heif.__name__

    def pages():
        import tempfile
        from .db import open_db
        from .web.app import create_app
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as t:
            db = os.path.join(t, "library.db")
            open_db(db).close()
            c = create_app(db).test_client()
            got = {u: c.get(u, base_url="http://127.0.0.1:8765").status_code for u in ("/", "/settings", "/about", "/icon.png", "/i18n/zh.js", "/calendar")}
        assert set(got.values()) == {200}, got
        return len(got)
    look("runtime", runtime)
    look("opencv", lambda: __import__("cv2").__version__)
    look("heic", heic)
    look("onnx", lambda: __import__("onnx.helper").__version__)
    look("tokenizers", lambda: __import__("tokenizers").__version__)
    if sys.platform == "win32":
        look("folder window", lambda: __import__("tkinter").TkVersion)
        look("tray", lambda: __import__("pystray").Icon.__module__)
    look("pages", pages)
    Path(out).write_text(json.dumps({"ok": not bad, "problems": bad, **info}, indent=1), encoding="utf-8")
    return bad


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    APP_DIR.mkdir(parents=True, exist_ok=True)
    _log()
    if argv[:1] == ["--self-test"]:
        sys.exit(1 if self_test(argv[1]) else 0)
    show = (lambda u: None) if os.environ.get("WHOTO_NO_BROWSER") else webbrowser.open
    first = _only_one()
    for _ in range(1 if first else 40):  # another one is starting: wait for its page
        port = already_running()
        if port:
            show(f"http://127.0.0.1:{port}/")
            return
        if not first:
            time.sleep(0.5)
    if not first:
        _say("Whoto is already running, but it doesn't answer. Quit it (right-click its icon next to the clock), or restart the computer.")
        sys.exit(1)
    try:
        from werkzeug.serving import make_server
        from .paths import paths_here
        from .web.app import start_app
        db = APP_DIR / "library.db"
        paths_here(str(db))
        app = start_app(str(db), str(APP_DIR / "models"))
        port = free_port()
        server = make_server("127.0.0.1", port, app, threaded=True)
        RUNNING.write_text(json.dumps({"port": port}), encoding="utf-8")
    except Exception as e:
        import traceback
        traceback.print_exc()
        _say(f"Whoto couldn't start.\n\n{type(e).__name__}: {e}\n\nMore about it is in {APP_DIR / 'whoto.log'}")
        sys.exit(1)
    url = f"http://127.0.0.1:{port}/"
    print(f"Whoto is running at {url}", flush=True)
    serving = threading.Thread(target=server.serve_forever, daemon=True)
    serving.start()
    show(url)

    def quit_():
        job = app.whoto.JOB
        job["stop"] = True  # a scan stops after the photo it's at; what it found is saved
        for _ in range(100):
            if job["state"] != "running":
                break
            time.sleep(0.1)
        server.shutdown()
        RUNNING.unlink(missing_ok=True)
    try:
        _tray(url, quit_)
    except Exception as e:  # no place for an icon: keep serving
        print(f"No icon next to the clock ({type(e).__name__}: {e})", flush=True)
        serving.join()
    print("Whoto has stopped.", flush=True)
    os._exit(0)  # background jobs may still be waiting on something


if __name__ == "__main__":
    main()
