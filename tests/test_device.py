"""The graphics card: chosen in Settings, tried for real, and the processor takes over when it fails."""
import re

import numpy as np
import pytest

from conftest import client_for, get, post
from whoto import device, models, nvidia


@pytest.fixture(autouse=True)
def fresh():
    device.choose("auto")
    device.try_again()
    yield
    device.choose("auto")
    device.try_again()


class Sess:
    """Stands in for a loaded model on some device; fails when told to."""

    def __init__(self, provider, error=None):
        self.provider, self.error, self.runs = provider, error, 0

    def get_providers(self):
        return [self.provider]

    def run(self, *a):
        self.runs += 1
        if self.error:
            raise self.error
        return self.provider


def test_the_processor_takes_over_when_the_card_fails(monkeypatch):
    cpu = Sess(device.CPU)
    monkeypatch.setattr(models, "_session", lambda path, providers, threads=0: cpu)
    bad = Sess(device.CUDA, RuntimeError("out of memory"))
    gate = models._Gate(bad, 4, "model.onnx")
    assert gate.gpu and gate.run() == device.CPU and gate.run() == device.CPU  # no photo is lost
    assert bad.runs == 1 and not gate.gpu
    assert "out of memory" in device.failed() and device.mode() == "cpu"
    assert models.pick_providers("auto") == [device.CPU]
    device.try_again()
    assert device.mode() == "auto"


def test_a_bad_photo_isnt_blamed_on_the_card(monkeypatch):
    monkeypatch.setattr(models, "_session", lambda *a, **k: Sess(device.CPU, ValueError("bad input")))
    gate = models._Gate(Sess(device.CUDA, ValueError("bad input")), 4, "model.onnx")
    with pytest.raises(ValueError):
        gate.run()
    assert gate.gpu and device.failed() is None


def test_many_photos_at_once_while_the_card_fails(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    monkeypatch.setattr(models, "_session", lambda *a, **k: Sess(device.CPU))
    gate = models._Gate(Sess(device.CUDA, RuntimeError("gone")), 4, "model.onnx")
    with ThreadPoolExecutor(16) as pool:
        assert set(pool.map(lambda _: gate.run(), range(200))) == {device.CPU}


def test_directml_runs_one_at_a_time():
    g = models._Gate(Sess(device.DML), 4, "m")
    assert g.sem.acquire(blocking=False) and not g.sem.acquire(blocking=False)


def test_the_tiny_model_really_runs():
    s = device.ort.InferenceSession(device._TEST, device.options([device.CPU]), providers=[device.CPU])
    assert np.allclose(s.run(None, {"x": np.ones((1, 1, 4, 4), np.float32)})[0], 9)


CARD = ("NVIDIA GeForce RTX 4070", "591.44")


@pytest.mark.parametrize("avail, card, why, cuda, state, says", [
    ([device.CUDA, device.CPU], CARD, None, "13", "works", "Using your graphics card"),
    ([device.CUDA, device.CPU], CARD, "it couldn't start", "13", "broken", "couldn’t start"),
    ([device.CUDA, device.CPU], ("NVIDIA GeForce RTX 4070", "551.86"), "it couldn't start", "13", "driver", "at least 580 is needed"),
    ([device.CUDA, device.CPU], ("NVIDIA GeForce RTX 4070", "551.86"), "it couldn't start", "12", "broken", "couldn’t start"),
    ([device.CPU], CARD, None, "", "package", "pip uninstall -y onnxruntime"),
    ([device.CPU], (None, None), None, "", "none", "No NVIDIA graphics card was found"),
    ([device.CUDA, device.CPU], (None, None), "it couldn't start", "13", "none", "No NVIDIA graphics card was found")])
def test_settings_say_what_it_runs_on(library, monkeypatch, avail, card, why, cuda, state, says):
    monkeypatch.setattr(device.ort, "get_available_providers", lambda: avail)
    monkeypatch.setattr(device, "_nvidia", lambda: card)
    monkeypatch.setattr(device, "_works", lambda p: why)
    monkeypatch.setattr(device, "_cuda_major", lambda: cuda)
    monkeypatch.setattr(nvidia, "can_download", lambda: False)  # on Windows it's offered instead (see test_installed.py)
    c = client_for(library[0])
    html = get(c, "/api/device").get_json()["html"]
    assert device.check()["state"] == state and says in html
    assert ("onnxruntime-gpu[cuda,cudnn]" in html) == (state in ("broken", "package"))


def test_processor_only_is_kept_and_used(library, monkeypatch):
    monkeypatch.setattr(models.ort, "get_available_providers", lambda: [device.CUDA, device.CPU])
    c = client_for(library[0])
    assert models.pick_providers("auto")[0] == device.CUDA
    assert post(c, "/api/settings", {"device": "cpu"}).get_json()["ok"]
    assert models.pick_providers("auto") == [device.CPU]
    assert models.pick_providers("cuda")[0] == device.CUDA  # asked for in the terminal: that counts
    assert re.search(r'class="on" data-v="cpu"', get(c, "/settings").get_data(as_text=True))
    device.choose("auto")
    client_for(library[0])  # Whoto starts again
    assert device.mode() == "cpu"


def test_nvidia_smi_that_says_nonsense(monkeypatch):
    monkeypatch.setattr(device.shutil, "which", lambda n: "nvidia-smi")
    for out in ("", "no devices found", "\n"):
        monkeypatch.setattr(device.subprocess, "run", lambda *a, o=out, **k: device.subprocess.CompletedProcess(a, 0, o, ""))
        assert device._nvidia() == (None, None)
    monkeypatch.setattr(device.subprocess, "run", lambda *a, **k: device.subprocess.CompletedProcess(a, 0, "NVIDIA GeForce RTX 4070, 591.44\n", ""))
    assert device._nvidia() == CARD
