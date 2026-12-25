"""NVIDIA's files for the graphics card, downloaded once from PyPI (where NVIDIA publishes them) into Whoto's folder, so nobody
has to install CUDA. Only on Windows, for the CUDA 13 version of onnxruntime; each file must be exactly the one tested."""

import hashlib
import os
import shutil
import sys
import threading
import urllib.request
import zipfile

from . import device
from .common import APP_DIR

LICENCE = "https://docs.nvidia.com/cuda/eula/index.html"
_PYPI = "https://files.pythonhosted.org/packages/"
FILES = (  # where, size, sha256: only what onnxruntime's graphics part really loads
    ("37/8c/a1a67a5279c74ee8c81645b7525f20fe9a7470015d5af6c6a0146a9b6977/nvidia_cuda_runtime-13.5.76-py3-none-win_amd64.whl",
     2799982, "424d690b162ede9cfca058fb9f48a195d34cd67a424040a75fceb467b5caf9c8"),
    ("9c/ee/fe8d7ad2c5b1622f468679ac61f2d45e046c93e9c53db5a22e8049ce1a02/nvidia_cuda_nvrtc-13.5.79-py3-none-win_amd64.whl",
     50215425, "2c0103d6359b7e4cc772545e61cc0e0c7eb2cc5c20065bd6439293f20eea969f"),
    ("a9/c8/1cffcc871945b15f841dc38b0667cc9c47581e355765f6a334e5718bdf5f/nvidia_cublas-13.11.0.59-py3-none-win_amd64.whl",
     382714188, "d588500dea1bbb55139862456cfb9d869c984ffd408a28f04351a47f19eec3b0"),
    ("72/1f/be49a32a69014d8fb1d11542928deb9bb23c187c8164a3b4d091d33986a4/nvidia_cudnn_cu13-9.29.0.40-py3-none-win_amd64.whl",
     408467699, "62d58751d449331dd064c94935a8c89b39c8812b27c10b793e1c457f7a87b0c5"))
TOTAL = sum(f[1] for f in FILES)
SPACE = 2_200_000_000  # needed while downloading and unpacking; about 1.3 GB stays

JOB = {"state": "idle", "done": 0, "total": TOTAL, "text": "", "stop": False}
_lock = threading.Lock()


def folder():
    return APP_DIR / "nvidia" / "cuda13"


def have():
    return (folder() / "ready").exists()


def can_download():
    """Would the download help here? (Windows, and the onnxruntime these files belong to.)"""
    return sys.platform == "win32" and device._cuda_major() == "13"


class Stopped(Exception):
    pass


def _fetch(url, part, size, sha, progress):
    """Download to `part`, carrying on where an earlier try stopped, and check it's the right file."""
    have_ = part.stat().st_size if part.exists() else 0
    if have_ > size:
        part.unlink()
        have_ = 0
    if have_ < size:
        rq = urllib.request.Request(url, headers={"Range": f"bytes={have_}-"} if have_ else {})
        with urllib.request.urlopen(rq, timeout=60) as r:
            if have_ and r.status != 206:  # the server starts from the beginning again
                have_ = 0
            with open(part, "ab" if have_ else "wb") as f:
                while b := r.read(1 << 20):
                    f.write(b)
                    have_ += len(b)
                    progress(have_)
                    if JOB["stop"]:
                        raise Stopped
    h = hashlib.sha256()
    with open(part, "rb") as f:
        while b := f.read(1 << 22):
            h.update(b)
    if h.hexdigest() != sha:
        whole = part.stat().st_size >= size
        if whole:
            part.unlink()
        raise RuntimeError("the download isn't complete. Try again" if not whole else "a downloaded file is damaged. Try again")


def download(progress=lambda done: None):
    """Get NVIDIA's files. Can be stopped and carried on."""
    out = folder()
    if have():
        return
    tmp = out.with_name(out.name + ".part")
    tmp.mkdir(parents=True, exist_ok=True)
    before = 0
    left = SPACE - sum(f.stat().st_size for f in tmp.iterdir())
    if shutil.disk_usage(tmp).free < left:
        raise RuntimeError(f"there isn't enough free space on this drive: about {max(left, 0) / 1e9:.1f} GB more is needed")
    for path, size, sha in FILES:
        name = path.rsplit("/", 1)[-1]
        done, part = tmp / (name + ".done"), tmp / (name + ".part")
        if not done.exists():
            _fetch(_PYPI + path, part, size, sha, lambda n, b=before: progress(b + n))
            with zipfile.ZipFile(part) as z:
                for i in z.infolist():
                    base = os.path.basename(i.filename)
                    licence = "/licenses/" in i.filename and base
                    if base.lower().endswith(".dll") or licence:
                        with z.open(i) as src, open(tmp / (f"{name.split('-')[0]}-{base}.txt" if licence else base), "wb") as dst:
                            shutil.copyfileobj(src, dst, 1 << 22)
            done.write_text("", encoding="utf-8")
            part.unlink()
        before += size
        progress(before)
    for f in tmp.glob("*.done"):
        f.unlink()
    (tmp / "ready").write_text("", encoding="utf-8")
    shutil.rmtree(out, ignore_errors=True)
    tmp.replace(out)


def _run():
    def prog(done):
        JOB["done"] = done
    try:
        download(prog)
        device.try_again()
        JOB["state"] = "done"
    except Stopped:
        JOB["state"] = "idle"
    except Exception as e:
        JOB.update(state="error", text=str(e) if isinstance(e, RuntimeError) else f"{type(e).__name__}: {e}")


def start():
    with _lock:
        if JOB["state"] == "running":
            return
        JOB.update(state="running", stop=False, text="", done=0)
    threading.Thread(target=_run, daemon=True).start()
