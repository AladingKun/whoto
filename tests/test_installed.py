"""Whoto as an installed app: where its data goes, opening it twice, and NVIDIA's files."""
import hashlib
import http.server
import io
import json
import os
import subprocess
import sys
import threading
import zipfile
from pathlib import Path

import pytest

from conftest import client_for, get, post
from whoto import desktop, device, nvidia


def data_dir(**env):
    """Where the data goes, in a new process set up as the installed app."""
    code = "import sys; sys.frozen = True; from whoto.common import APP_DIR; print(APP_DIR)"
    e = {k: v for k, v in os.environ.items() if k not in ("WHOTO_HOME", "FACESORT_HOME")}
    r = subprocess.run([sys.executable, "-c", code], env={**e, **env, "PYTHONPATH": str(Path(__file__).parent.parent)}, capture_output=True, text=True)
    return r.stdout.strip()


def test_the_installed_app_keeps_its_data_apart_from_the_program(tmp_path):
    assert data_dir(LOCALAPPDATA=str(tmp_path)) == str(tmp_path / "Whoto")
    assert data_dir(LOCALAPPDATA=str(tmp_path), WHOTO_HOME=str(tmp_path / "mine")) == str(tmp_path / "mine")


@pytest.fixture
def serve():
    """serve(handler) -> its port."""
    servers = []

    def start(handler):
        s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=s.serve_forever, daemon=True).start()
        servers.append(s)
        return s.server_address[1]
    yield start
    for s in servers:
        s.shutdown()
        s.server_close()


class Quiet(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass


def test_opened_twice_it_finds_the_one_that_runs(serve, tmp_path, monkeypatch):
    answer = {"app": "whoto", "home": str(tmp_path)}

    class H(Quiet):
        def do_GET(self):
            b = json.dumps(answer).encode()
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b)
    port = serve(H)
    monkeypatch.setattr(desktop, "APP_DIR", tmp_path)
    monkeypatch.setattr(desktop, "PORTS", range(1, 2))
    monkeypatch.setattr(desktop, "RUNNING", tmp_path / "running.json")
    assert desktop.already_running() is None  # no file
    desktop.RUNNING.write_text("nonsense")
    assert desktop.already_running() is None
    desktop.RUNNING.write_text(json.dumps({"port": port}))
    assert desktop.already_running() == port
    answer["home"] = str(tmp_path / "other")  # a Whoto with another library
    assert desktop.already_running() is None
    answer.clear()  # another program
    assert desktop.already_running() is None
    desktop.RUNNING.write_text(json.dumps({"port": 1}))  # left from a crash
    assert desktop.already_running() is None


def test_started_from_the_folder_with_the_port_taken(serve, library, monkeypatch, capsys):
    """Start Whoto.bat: another program has the usual port, or Whoto itself is already running."""
    import types
    from whoto.web import app as web

    class Whoto(Quiet):
        home = "elsewhere"

        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps({"app": "whoto", "home": self.home}).encode())
    port, ran = serve(Whoto), []
    monkeypatch.setattr(desktop, "PORTS", range(port, port + 20))
    monkeypatch.setattr(desktop, "RUNNING", library[0].parent / "running.json")
    monkeypatch.setattr(desktop, "APP_DIR", library[0].parent)
    monkeypatch.setattr(web, "APP_DIR", library[0].parent)
    monkeypatch.setattr(web, "start_app", lambda *a: types.SimpleNamespace(run=lambda **k: ran.append(k["port"])))
    go = lambda p=port: web.cmd_serve(types.SimpleNamespace(db=str(library[0]), models=None, port=p, no_browser=True))
    go()
    assert len(ran) == 1 and port < ran[0] < port + 20 and "Another program uses port" in capsys.readouterr().out
    monkeypatch.setattr(desktop, "PORTS", range(port + 1, port + 20))
    with pytest.raises(SystemExit, match="--port"):  # a port asked for is never changed quietly
        go()
    monkeypatch.setattr(desktop, "PORTS", range(port, port + 20))
    Whoto.home = str(library[0].parent)
    go()
    assert len(ran) == 1 and "already running" in capsys.readouterr().out


def test_every_usual_port_taken(serve, monkeypatch):
    port = serve(Quiet)
    monkeypatch.setattr(desktop, "PORTS", range(port, port + 1))
    p = desktop.free_port()
    assert p != port and desktop.port_free(p)


def test_a_port_in_use_is_skipped(serve, monkeypatch):
    port = serve(Quiet)
    monkeypatch.setattr(desktop, "PORTS", range(port, port + 20))
    assert port < desktop.free_port() < port + 20


def test_the_self_test_passes_here(tmp_path):
    pytest.importorskip("tokenizers")
    assert desktop.self_test(tmp_path / "r.json") == []
    assert json.loads((tmp_path / "r.json").read_text())["ok"]


def wheel(**files):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        for n, data in files.items():
            z.writestr(n.replace("__", "/"), data)
    return b.getvalue()


@pytest.fixture
def pypi(serve, tmp_path, monkeypatch):
    """Two little packages in place of NVIDIA's; `sent` counts the bytes asked for, `cut` stops the answer early."""
    data = {"/a.whl": wheel(**{"nvidia__bin__one.dll": b"1" * 3_000_000, "nvidia__readme.txt": b"x", "a.dist-info__licenses__LICENSE": b"terms"}),
            "/b.whl": wheel(**{"nvidia__bin__two.dll": b"2" * 1000})}
    box = {"asked": [], "cut": None, "data": data}

    class H(Quiet):
        def do_GET(self):
            d, r = box["data"][self.path], self.headers.get("Range")
            i = int(r[6:-1]) if r else 0
            box["asked"].append((self.path, i))
            self.send_response(206 if r else 200)
            self.send_header("Content-Length", str(len(d) - i))
            self.end_headers()
            self.wfile.write(d[i:box["cut"]])
    port = serve(H)
    monkeypatch.setattr(nvidia, "_PYPI", f"http://127.0.0.1:{port}/")
    monkeypatch.setattr(nvidia, "FILES", tuple((k[1:], len(v), hashlib.sha256(v).hexdigest()) for k, v in data.items()))
    monkeypatch.setattr(nvidia, "APP_DIR", tmp_path)
    monkeypatch.setattr(nvidia, "SPACE", 1)
    nvidia.JOB.update(state="idle", done=0, text="", stop=False)
    yield box
    nvidia.JOB.update(state="idle", done=0, text="", stop=False)


def test_nvidias_files_are_downloaded_checked_and_carried_on(pypi):
    pypi["cut"] = 1_500_000
    with pytest.raises(Exception):
        nvidia.download()
    assert not nvidia.have()
    pypi["cut"] = None
    nvidia.download()
    assert pypi["asked"][1][1] > 0  # carried on, not from the beginning
    assert nvidia.have() and sorted(f.name for f in nvidia.folder().iterdir()) == ["a.whl-LICENSE.txt", "one.dll", "ready", "two.dll"]
    n = len(pypi["asked"])
    nvidia.download()
    assert len(pypi["asked"]) == n  # once is enough


def test_a_changed_file_is_never_used(pypi):
    d = pypi["data"]["/a.whl"]
    pypi["data"]["/a.whl"] = d[:-10] + b"0123456789"
    with pytest.raises(RuntimeError, match="damaged"):
        nvidia.download()
    assert not nvidia.have() and not list(nvidia.folder().parent.rglob("*.dll"))
    pypi["data"]["/a.whl"] = d
    nvidia.download()
    assert nvidia.have()


def test_no_room_on_the_drive(pypi, monkeypatch):
    monkeypatch.setattr(nvidia, "SPACE", 10 ** 18)
    with pytest.raises(RuntimeError, match="free space"):
        nvidia.download()


def test_settings_offer_the_download(library, pypi, monkeypatch):
    monkeypatch.setattr(nvidia, "can_download", lambda: True)
    monkeypatch.setattr(device, "check", lambda: dict(state="broken", card="NVIDIA X", driver="591", need=580, why="no files", choice="auto", failed=None))
    c = client_for(library[0])
    page = lambda q="": get(c, "/api/device" + q).get_json()["html"]
    assert "Download NVIDIA’s files" in page() and page("?offer=1")
    post(c, "/api/nvidia/start")
    for _ in range(100):
        if nvidia.JOB["state"] != "running":
            break
        threading.Event().wait(0.05)
    assert nvidia.JOB["state"] == "done" and nvidia.have()
    assert "Restart Whoto" in page() and page("?offer=1") == ""


def test_opened_again_the_window_comes_up(library):
    app = __import__("whoto").create_app(str(library[0]))
    c, up = app.test_client(), []
    assert post(c, "/api/show").get_json() == {"app": "whoto", "window": False}
    assert "hback" not in get(c, "/").get_data(as_text=True).split("</head>")[1]
    app.whoto.OWN_WINDOW["up"] = lambda: up.append(1) or True
    assert post(c, "/api/show").get_json()["window"] and up
    assert 'class="hback"' in get(c, "/").get_data(as_text=True)


def test_messages_outside_the_pages_follow_the_language(library):
    app = __import__("whoto").create_app(str(library[0]))
    c = app.test_client()
    t = "Whoto is still working on your photos. Stop and quit? What it found so far is kept."
    get(c, "/")
    assert app.whoto.say(t) == t
    c.set_cookie("lang", "de", domain="127.0.0.1")
    get(c, "/")
    assert "beenden" in app.whoto.say(t)
