"""The graphics card: whether Whoto uses it, whether it really works here, and what to do if it doesn't."""

import base64
import os
import shutil
import subprocess
import sys
import threading

import numpy as np
import onnxruntime as ort

from .common import APP_DIR, INSTALLED

CPU, CUDA, DML = "CPUExecutionProvider", "CUDAExecutionProvider", "DmlExecutionProvider"
MIN_DRIVER = {"13": 580, "12": 528, "11": 453}  # the oldest NVIDIA driver (on Windows) for each CUDA version

_now = {"choice": "auto", "failed": None}  # choice: from Settings; failed: why the card stopped working (until tried again)
_lock, _check = threading.Lock(), {}

# a tiny model (one 3x3 convolution, all ones), to try the card with: every NVIDIA file the face models need is needed for this
_TEST = base64.b64decode(
    "CAg6gwEKDwoBeAoBdxIBeSIEQ29udhIBdCozCAEIAQgDCAMQAUIBd0okAACAPwAAgD8AAIA/AACAPwAAgD8AAIA/AACAPwAAgD8A"
    "AIA/WhsKAXgSFgoUCAESEAoCCAEKAggBCgIIBAoCCARiGwoBeRIWChQIARIQCgIIAQoCCAEKAggCCgIIAkIECgAQEQ==")


def choose(choice):
    """'auto': the graphics card if it works; 'cpu': never."""
    _now.update(choice="cpu" if choice == "cpu" else "auto", failed=None)


def load(db):
    """The choice made in Settings for this library."""
    r = db.execute("SELECT v FROM meta WHERE k='device'").fetchone()
    want = "cpu" if r and r[0] == "cpu" else "auto"
    if want != _now["choice"]:
        choose(want)


def check_choice(db):
    """The choice, for the Settings page."""
    load(db)
    return _now["choice"]


def mode():
    """'auto', or 'cpu' when the graphics card isn't to be used (chosen, or it stopped working)."""
    return "cpu" if _now["choice"] == "cpu" or _now["failed"] else "auto"


def failed(error=None):
    """Remember that the card stopped working (error given), or say why it did (None: it didn't)."""
    if error is not None:
        _now["failed"] = f"{type(error).__name__}: {error}".splitlines()[0][:300]
        print(f"\nThe graphics card stopped working ({_now['failed']}): using the processor.", flush=True)
    return _now["failed"]


def preload():
    """Load NVIDIA's files, from Whoto's own folder if they were downloaded there (see nvidia.py), else from the nvidia-*
    pip packages, if installed."""
    if not hasattr(ort, "preload_dlls"):
        return
    own = APP_DIR / "nvidia" / f"cuda{_cuda_major()}"
    try:
        if (own / "ready").exists():
            if hasattr(os, "add_dll_directory") and str(own) not in os.environ.get("PATH", ""):
                os.add_dll_directory(str(own))
                os.environ["PATH"] = f"{own}{os.pathsep}{os.environ.get('PATH', '')}"  # cuDNN looks for its parts here
            ort.preload_dlls(directory=str(own))
        else:
            ort.preload_dlls()
    except Exception as e:
        print(f"NVIDIA's files couldn't be loaded: {type(e).__name__}: {e}", flush=True)


def options(providers, threads=0):
    so = ort.SessionOptions()
    so.log_severity_level = 3
    so.intra_op_num_threads = threads  # 0 = all cores
    if providers[0] == DML:  # DirectML needs these two
        so.enable_mem_pattern = False
        so.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    return so


def _nvidia():
    """(card, driver version) of the first NVIDIA card, or (None, None)."""
    exe = shutil.which("nvidia-smi") or next((p for p in (r"C:\Windows\System32\nvidia-smi.exe", "/usr/lib/wsl/lib/nvidia-smi")
                                              if os.path.exists(p)), None)
    if not exe:
        return None, None
    try:
        r = subprocess.run([exe, "--query-gpu=name,driver_version", "--format=csv,noheader"], capture_output=True, text=True, timeout=10,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        name, driver = r.stdout.strip().splitlines()[0].rsplit(",", 1)
        return (name.strip(), driver.strip()) if r.returncode == 0 else (None, None)
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return None, None


def _works(provider):
    """Try the card with the tiny model. None if it works, else why not."""
    try:
        if provider == CUDA:
            preload()
        s = ort.InferenceSession(_TEST, options([provider]), providers=[provider, CPU])
        if s.get_providers()[0] != provider:
            return "it couldn't start"
        y = s.run(None, {"x": np.ones((1, 1, 4, 4), np.float32)})[0]
        return None if np.allclose(y, 9) else "it gives wrong results"
    except Exception as e:
        return f"{type(e).__name__}: {e}".splitlines()[0][:300]


def _cuda_major():
    try:
        from onnxruntime.capi import build_and_package_info as b
        return str(b.cuda_version).split(".")[0]
    except (ImportError, AttributeError):
        return ""


def check():
    """What is this computer's graphics card, and does it work? Tried once (it takes a few seconds), then remembered."""
    with _lock:
        if not _check:
            avail = ort.get_available_providers()
            card, driver = _nvidia()
            prov = CUDA if CUDA in avail else DML if DML in avail else None
            why = _works(prov) if prov else None
            need = MIN_DRIVER.get(_cuda_major()) if prov == CUDA else None
            if prov and not why:
                state = "works"
            elif not card:
                state = "none"
            elif not prov:
                state = "package"
            elif need and driver.split(".")[0].isdigit() and int(driver.split(".")[0]) < need:
                state = "driver"
            else:
                state = "broken"
            _check.update(state=state, card=card, driver=driver, need=need, why=why)
        return dict(_check, choice=_now["choice"], failed=_now["failed"])


def try_again():
    _now["failed"] = None
    with _lock:
        _check.clear()


def fix_commands(state):
    """What to run (in Whoto's Python) to make the card work. Nothing for the installed app: it has no Python to add to."""
    if INSTALLED:
        return []
    py = f'"{sys.executable}"' if " " in sys.executable else sys.executable
    out = [f"{py} -m pip uninstall -y onnxruntime"] if state == "package" else []
    return out + [f'{py} -m pip install "onnxruntime-gpu[cuda,cudnn]"']
