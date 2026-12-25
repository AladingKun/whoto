"""Whoto as an app with its own window (what the installer installs, or `python -m whoto app`). The pages are the same as in
the browser (`python -m whoto serve`): the window shows them with WebView2, which comes with Windows. Without it, they open
in the browser, and an icon next to the clock has Quit. Opening Whoto again brings up the one that runs."""

import json
import os
import socket
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

from . import upgrade
from .common import APP_DIR, VERSION

PORTS = range(8765, 8785)
RUNNING = APP_DIR / "running.json"  # which port this library's Whoto uses
WINDOW = APP_DIR / "window.json"    # how big the window was
MUTEX = "WhotoRunning"              # the installer looks for this too, so it never replaces files in use


def _log():
    """There's no window to print to: what Whoto would say goes to whoto.log (started again when it gets big)."""
    if sys.stdout is not None and sys.stderr is not None:
        return
    p = APP_DIR / "whoto.log"
    f = open(p, "w" if p.exists() and p.stat().st_size > 1_000_000 else "a", encoding="utf-8", errors="replace", buffering=1)
    sys.stdout = sys.stderr = f
    print(f"---- Whoto {VERSION}, {time.strftime('%Y-%m-%d %H:%M:%S')}")


def _ask(port, what="running", data=None):
    """What answers on this port: Whoto's {app, version, home}, or None."""
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(f"http://127.0.0.1:{port}/api/{what}", data, timeout=3) as r:
            j = json.load(r)
        return j if j.get("app") == "whoto" else None
    except (OSError, ValueError, AttributeError):
        return None


def already_running():
    """The port of a Whoto that has this library open (in a window or in the browser), or None."""
    try:
        port = int(json.loads(RUNNING.read_text(encoding="utf-8"))["port"])
    except (OSError, ValueError, KeyError, TypeError):
        port = PORTS[0]
    for p in dict.fromkeys((port, PORTS[0])):
        j = _ask(p)
        if j and Path(j["home"]) == APP_DIR:
            return p
    return None


def port_free(p):
    """Asked both ways: on Windows two programs can listen on the same port, and then either may get the page."""
    with socket.socket() as s:
        s.settimeout(0.5)
        if s.connect_ex(("127.0.0.1", p)) == 0:
            return False
    try:
        with socket.socket() as s:
            s.bind(("127.0.0.1", p))
        return True
    except OSError:
        return False


def free_port():
    """The first port nothing answers on (another program, or Whoto run from its source folder, may use the usual one)."""
    for p in PORTS:
        if port_free(p):
            return p
    with socket.socket() as s:  # all taken: any port Windows has left
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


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


def bring_up(port):
    """Show the Whoto that already runs: its window, or its page in the browser."""
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.user32.AllowSetForegroundWindow(-1)  # let it come to the front
    if not (_ask(port, "show", b"") or {}).get("window"):
        webbrowser.open(f"http://127.0.0.1:{port}/")


def can_window():
    """Is there something to show the window with? (On Windows: WebView2. The old Internet Explorer can't show Whoto.)"""
    try:
        import webview
        webview.settings["ALLOW_FILE_URLS"] = False
        if sys.platform == "win32":
            from webview.platforms import winforms
            return bool(winforms.is_chromium)
        import qtpy  # noqa: F401
        return True
    except Exception as e:
        print(f"No window of its own ({type(e).__name__}: {e}): Whoto opens in the browser.", flush=True)
        return False


SPLASH = """<!doctype html><meta charset="utf-8"><style>html{height:100%;background:#f6f7f9}body{height:100%;margin:0;display:grid;place-items:center;
font:15px "Segoe UI",system-ui,sans-serif;color:#667}i{display:block;width:64px;height:64px;margin:0 auto 18px;border-radius:17px;animation:p 1.4s ease-in-out infinite;
background:conic-gradient(from 210deg,#ff8a5b,#f5c34b,#4fc58a,#4da3ff,#a57bff,#ff8a5b)}@keyframes p{50%{transform:scale(.9);opacity:.75}}
@media (prefers-color-scheme:dark){html{background:#0d0e12}body{color:#99a}}</style><div><i></i>Whoto</div>"""


class Window:
    """Whoto's window. show(start): opens at once with the logo, then start() returns (page, app); returns when it's closed."""

    def __init__(self):
        import webview
        self.webview, self.app, self.big, self.error = webview, None, False, None
        try:
            v = json.loads(WINDOW.read_text(encoding="utf-8"))
            size, self.big = (max(900, min(int(v["w"]), 4000)), max(600, min(int(v["h"]), 3000))), bool(v["max"])
        except (OSError, ValueError, KeyError, TypeError):
            size = (1280, 860)
        self.size = size
        self.win = w = webview.create_window("Whoto", html=SPLASH, width=size[0], height=size[1], min_size=(720, 520), maximized=self.big, text_select=True)
        w.events.maximized += lambda: setattr(self, "big", True)
        w.events.restored += lambda: setattr(self, "big", False)
        w.events.resized += self._resized
        w.events.closing += self._closing

    def _resized(self, width, height):
        if not self.big and width >= 720 and height >= 520:
            self.size = (int(width), int(height))

    def _closing(self):
        """A scan is running: ask first. False keeps the window open."""
        try:
            WINDOW.write_text(json.dumps({"w": self.size[0], "h": self.size[1], "max": self.big}), encoding="utf-8")
        except OSError:
            pass
        if self.app is None or self.app.whoto.JOB["state"] != "running" or sys.platform != "win32" or os.environ.get("WHOTO_WINDOW_TEST"):
            return True
        import ctypes
        text = self.app.whoto.say("Whoto is still working on your photos. Stop and quit? What it found so far is kept.")
        return ctypes.windll.user32.MessageBoxW(None, text, "Whoto", 0x04 | 0x20 | 0x10000 | 0x40000) == 6  # Yes/No, ?, in front; 6: Yes

    def up(self):
        """To the front (it was opened again)."""
        try:
            if sys.platform == "win32":
                import ctypes
                u, h = ctypes.windll.user32, ctypes.c_void_p(self.win.native.Handle.ToInt64())
                if u.IsIconic(h):
                    u.ShowWindow(h, 9)  # as it was before it was minimised
                u.SetForegroundWindow(h)
            else:
                self.win.restore()
            return True
        except Exception as e:
            print(f"The window couldn't be shown: {type(e).__name__}: {e}", flush=True)
            return False

    def show(self, start):
        def go():
            def tell(text):
                """What takes a while, under the logo. In the language of the computer: the pages aren't there yet."""
                try:
                    from .web.langs import LANGS
                    say = {k: v["text"].get(text, text) for k, v in LANGS.items()}
                    self.win.evaluate_js(f"(t=>{{const l=navigator.language;document.querySelector('div').lastChild.textContent="
                                         f"(/^zh-(tw|hk|mo|hant)/i.test(l)?t['zh-TW']:t[l.slice(0,2)])||{json.dumps(text)}}})({json.dumps(say)})")
                except Exception as e:
                    print(f"The window couldn't show it: {type(e).__name__}: {e}", flush=True)
            upgrade.SAY.append(tell)
            try:
                url, self.app = start()
                self.app.whoto.OWN_WINDOW["up"] = self.up
                self.win.load_url(url)
                if os.environ.get("WHOTO_WINDOW_TEST"):
                    self._test(os.environ["WHOTO_WINDOW_TEST"])
            except Exception as e:
                self.error = e
                self.win.destroy()
        # its own folder for cookies: the language, the folded groups ... are kept
        self.webview.start(go, private_mode=False, storage_path=str(APP_DIR / "webview"))
        if self.error:
            raise self.error

    def _test(self, out):
        """The build looks whether the window really shows Whoto: what's on the page goes to a file, then it closes."""
        got = None
        for _ in range(120):
            got = self.win.evaluate_js("document.querySelector('.side .logo')&&document.readyState==='complete'?[document.title,document.querySelector('h1').textContent,"
                                       "innerWidth,innerHeight,!!document.querySelector('.hback'),navigator.userAgent].join('|'):''")
            if got:
                break
            time.sleep(0.5)
        self.win.evaluate_js("document.cookie='lang=zh;path=/;max-age=31536000;samesite=lax'")
        Path(out).write_text(str(got or "nothing"), encoding="utf-8")
        time.sleep(1)
        self.win.destroy()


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
            got = {u: c.get(u, base_url="http://127.0.0.1:8765").status_code for u in ("/", "/settings", "/about", "/icon.png", "/i18n/zh.js", "/photos")}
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
        look("window", lambda: __import__("webview.platforms.winforms", fromlist=["x"]).renderer)
    look("pages", pages)
    Path(out).write_text(json.dumps({"ok": not bad, "problems": bad, **info}, indent=1), encoding="utf-8")
    return bad


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    APP_DIR.mkdir(parents=True, exist_ok=True)
    _log()
    if argv[:1] == ["--self-test"]:
        sys.exit(1 if self_test(argv[1]) else 0)
    quiet = bool(os.environ.get("WHOTO_NO_BROWSER"))
    first = _only_one()
    for _ in range(1 if first else 40):  # another one is starting: wait for its page
        port = already_running()
        if port:
            if not quiet:
                bring_up(port)
            return
        if not first:
            time.sleep(0.5)
    if not first:
        _say("Whoto is already running, but it doesn't answer. Close it, or restart the computer.")
        sys.exit(1)
    server = app = None

    def start():
        nonlocal server, app
        from werkzeug.serving import make_server
        from .paths import paths_here
        from .web.app import start_app
        db = APP_DIR / "library.db"
        paths_here(str(db))
        app = start_app(str(db), str(APP_DIR / "models"))
        port = free_port()
        server = make_server("127.0.0.1", port, app, threaded=True)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        RUNNING.write_text(json.dumps({"port": port}), encoding="utf-8")
        url = f"http://127.0.0.1:{port}/"
        print(f"Whoto is running at {url}", flush=True)
        return url, app

    def quit_():
        if app is None:
            return
        job = app.whoto.JOB
        job["stop"] = True  # a scan stops after the photo it's at; what it found is saved
        for _ in range(100):
            if job["state"] != "running":
                break
            time.sleep(0.1)
        server.shutdown()
        RUNNING.unlink(missing_ok=True)
    try:
        if not quiet and can_window():
            Window().show(start)
            quit_()
        else:
            url, _ = start()
            if not quiet:
                webbrowser.open(url)
            try:
                _tray(url, quit_)
            except Exception as e:  # no place for an icon: keep serving
                print(f"No icon next to the clock ({type(e).__name__}: {e})", flush=True)
                threading.Event().wait()
    except upgrade.LibraryTooNew as e:
        print(e, flush=True)
        _say(str(e))
        os._exit(1)
    except Exception as e:
        import traceback
        traceback.print_exc()
        _say(f"Whoto couldn't start.\n\n{type(e).__name__}: {e}\n\nMore about it is in {APP_DIR / 'whoto.log'}")
        sys.stdout.flush()
        os._exit(1)
    print("Whoto has stopped.", flush=True)
    os._exit(0)  # background jobs may still be waiting on something


if __name__ == "__main__":
    main()
