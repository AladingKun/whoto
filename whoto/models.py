"""The face models: downloading them, the face finder (SCRFD) and the face reader (ArcFace)."""

import os
import shutil
import urllib.request
import zipfile
from pathlib import Path

import cv2
import numpy as np
import onnxruntime as ort

from . import device
from .common import MODEL_URL


MODEL_PROGRESS = None  # set during a scan from the web UI: called with the download's percent, shown on the page


def ensure_models(model_dir: Path):
    det, rec = model_dir / "det_10g.onnx", model_dir / "w600k_r50.onnx"
    if det.exists() and rec.exists():
        return det, rec
    model_dir.mkdir(parents=True, exist_ok=True)
    zpath = model_dir / "buffalo_l.zip.part"
    print(f"Downloading face models (~280 MB, one time) to {model_dir} ...")
    last = [-1]

    def hook(n, bs, total):
        if total > 0:
            pct = min(100, n * bs * 100 // total)
            print(f"\r  {pct:3d}%", end="", flush=True)
            if MODEL_PROGRESS and pct != last[0]:
                last[0] = pct
                MODEL_PROGRESS(pct)

    urllib.request.urlretrieve(MODEL_URL, zpath, hook)
    print()
    with zipfile.ZipFile(zpath) as z:
        for name in z.namelist():
            base = os.path.basename(name)
            if base in (det.name, rec.name):
                with z.open(name) as src, open(model_dir / base, "wb") as dst:
                    shutil.copyfileobj(src, dst)
    zpath.unlink()
    return det, rec


def pick_providers(pref: str):
    """What to run the models on, best first. "auto" follows the choice in Settings (see device.py)."""
    if pref == "auto":
        pref = "cpu" if device.mode() == "cpu" else pref
    avail = ort.get_available_providers()
    wanted = {
        "auto": ["CUDAExecutionProvider", "DmlExecutionProvider", "CPUExecutionProvider"],
        "cuda": ["CUDAExecutionProvider", "CPUExecutionProvider"],
        "directml": ["DmlExecutionProvider", "CPUExecutionProvider"],
        "coreml": ["CoreMLExecutionProvider", "CPUExecutionProvider"],
        "cpu": ["CPUExecutionProvider"],
    }[pref]
    chosen = [p for p in wanted if p in avail] or ["CPUExecutionProvider"]
    if "CUDAExecutionProvider" in chosen:
        device.preload()
    return chosen


def _session(path, providers, threads=0):
    return ort.InferenceSession(str(path), device.options(providers, threads), providers=providers)


class _Gate:
    """Lets only a few threads run the model at once. On a GPU every thread that runs
    the model at the same time needs its own working memory; 3-4 already keep it busy
    (DirectML only allows one). If the GPU stops working, the processor carries on."""

    def __init__(self, sess, slots, path):
        import threading
        used = sess.get_providers()[0]
        self.gpu = used != device.CPU
        self.sem = threading.BoundedSemaphore(1 if used == device.DML else slots) if self.gpu else None
        self.lock, self.sess, self.path = threading.Lock(), sess, path

    def run(self, *a):
        sess, sem = self.sess, self.sem
        if sem is None:
            return sess.run(*a)
        try:
            with sem:
                return sess.run(*a)
        except Exception as e:
            with self.lock:
                if self.gpu:
                    cpu = _session(self.path, [device.CPU], 1)  # a scan runs many photos at once: one core each
                    out = cpu.run(*a)  # fails too: it wasn't the graphics card
                    device.failed(e)
                    self.sem, self.sess, self.gpu = None, cpu, False
                    return out
            return self.sess.run(*a)


class Detector:
    """SCRFD-10G (det_10g.onnx) with 5-point landmarks."""

    def __init__(self, path, providers, size=640, thresh=0.5, nms=0.4, threads=0, gpu_slots=4):
        self.sess = _session(path, providers, threads)
        self.inp = self.sess.get_inputs()[0].name
        self.gate = _Gate(self.sess, gpu_slots, path)
        self.size = int(size) // 32 * 32
        self.thresh, self.nms = thresh, nms
        self._centers = {}

    def _anchor_centers(self, stride):
        if stride not in self._centers:
            f = self.size // stride
            c = np.stack(np.mgrid[:f, :f][::-1], axis=-1).astype(np.float32).reshape(-1, 2) * stride
            self._centers[stride] = np.repeat(c, 2, axis=0)  # 2 anchors per location
        return self._centers[stride]

    def detect(self, img):
        S = self.size
        h, w = img.shape[:2]
        scale = min(S / h, S / w)
        nh, nw = max(1, int(round(h * scale))), max(1, int(round(w * scale)))
        canvas = np.zeros((S, S, 3), np.uint8)
        canvas[:nh, :nw] = cv2.resize(img, (nw, nh), interpolation=cv2.INTER_AREA if scale < 1 else cv2.INTER_LINEAR)
        blob = cv2.dnn.blobFromImage(canvas, 1 / 128.0, (S, S), (127.5, 127.5, 127.5), swapRB=True)
        outs = self.gate.run(None, {self.inp: blob})
        if outs[0].ndim == 3:
            outs = [o[0] for o in outs]
        all_s, all_b, all_k = [], [], []
        for i, stride in enumerate((8, 16, 32)):
            sc = outs[i].reshape(-1)
            pos = np.where(sc >= self.thresh)[0]
            if not len(pos):
                continue
            c = self._anchor_centers(stride)[pos]
            b = outs[i + 3][pos] * stride
            k = outs[i + 6][pos] * stride
            all_b.append(np.stack([c[:, 0] - b[:, 0], c[:, 1] - b[:, 1], c[:, 0] + b[:, 2], c[:, 1] + b[:, 3]], 1))
            kp = np.empty((len(pos), 5, 2), np.float32)
            kp[:, :, 0] = c[:, :1] + k[:, 0::2]
            kp[:, :, 1] = c[:, 1:2] + k[:, 1::2]
            all_k.append(kp)
            all_s.append(sc[pos])
        if not all_s:
            return np.zeros((0, 4)), np.zeros((0, 5, 2)), np.zeros(0)
        s = np.concatenate(all_s)
        b = np.concatenate(all_b) / scale
        k = np.concatenate(all_k) / scale
        keep = _nms(b, s, self.nms)
        return b[keep], k[keep], s[keep]

    # A face that fills most of the photo (a close-up, often with the chin or forehead cut off) is bigger than
    # anything the detector learned: measured on crops of confirmed faces, a face filling 75% of the photo was
    # found 13% of the time, at 95% or cut off never. Shrunk with a black border around it, it's an ordinary
    # face again (found 100%). So every photo gets a second, small look like that: about a quarter of the work.
    CLOSE_SIZE, CLOSE_PAD = 320, 0.25

    def detect_all(self, img):
        """detect(), plus the close-up look. Boxes are kept inside the photo."""
        return self.add_close(img, *self.detect(img))

    def add_close(self, img, b, k, s):
        """Add what the close-up look finds (faces not found already), and keep boxes inside the photo."""
        small = self.__dict__.get("_small")
        if small is None:
            import copy
            small = copy.copy(self)
            small.size, small._centers, small._small = self.CLOSE_SIZE, {}, None
            self._small = small
        h, w = img.shape[:2]
        p = int(max(h, w) * self.CLOSE_PAD)
        cb, ck, cs = small.detect(cv2.copyMakeBorder(img, p, p, p, p, cv2.BORDER_CONSTANT, value=(0, 0, 0)))
        new = [i for i in range(len(cs)) if all(_iou(cb[i] - p, x) < 0.3 for x in b)]  # only faces the first look missed
        if new:
            b, k, s = np.concatenate([b, cb[new] - p]), np.concatenate([k, ck[new] - p]), np.concatenate([s, cs[new]])
        if len(b):
            b = np.stack([np.clip(b[:, 0], 0, w), np.clip(b[:, 1], 0, h), np.clip(b[:, 2], 0, w), np.clip(b[:, 3], 0, h)], 1)
        return b, k, s


def _nms(boxes, scores, thr):
    x1, y1, x2, y2 = boxes.T
    areas = (x2 - x1) * (y2 - y1)
    order = scores.argsort()[::-1]
    keep = []
    while order.size:
        i = order[0]
        keep.append(i)
        xx1 = np.maximum(x1[i], x1[order[1:]]); yy1 = np.maximum(y1[i], y1[order[1:]])
        xx2 = np.minimum(x2[i], x2[order[1:]]); yy2 = np.minimum(y2[i], y2[order[1:]])
        inter = np.maximum(0, xx2 - xx1) * np.maximum(0, yy2 - yy1)
        iou = inter / (areas[i] + areas[order[1:]] - inter + 1e-9)
        order = order[1:][iou <= thr]
    return np.array(keep, dtype=int)


ARCFACE_DST = np.array([[38.2946, 51.6963], [73.5318, 51.5014], [56.0252, 71.7366],
                        [41.5493, 92.3655], [70.7299, 92.2041]], np.float32)


def _similarity_transform(src, dst):
    """Least-squares similarity transform (Umeyama), src->dst, returns 2x3."""
    mu_s, mu_d = src.mean(0), dst.mean(0)
    sc, dc = src - mu_s, dst - mu_d
    A = dc.T @ sc / len(src)
    U, S, Vt = np.linalg.svd(A)
    d = np.array([1.0, -1.0 if np.linalg.det(A) < 0 else 1.0])
    R = U @ np.diag(d) @ Vt
    scale = (S * d).sum() / ((sc ** 2).sum() / len(src))
    t = mu_d - scale * R @ mu_s
    return np.hstack([scale * R, t[:, None]]).astype(np.float32)


class Embedder:
    """ArcFace R50 trained on WebFace600K (w600k_r50.onnx) -> 512-d unit vectors."""

    def __init__(self, path, providers, threads=0, gpu_slots=4):
        self.sess = _session(path, providers, threads)
        self.inp = self.sess.get_inputs()[0].name
        self.gate = _Gate(self.sess, gpu_slots, path)

    @staticmethod
    def align(img, kps):
        M = _similarity_transform(kps.astype(np.float32), ARCFACE_DST)
        return cv2.warpAffine(img, M, (112, 112), borderValue=0)

    def embed(self, crops):
        if not crops:
            return np.zeros((0, 512), np.float32)
        out = []
        for i in range(0, len(crops), 32):
            blob = cv2.dnn.blobFromImages(crops[i:i + 32], 1 / 127.5, (112, 112), (127.5,) * 3, swapRB=True)
            out.append(self.gate.run(None, {self.inp: blob})[0])
        e = np.concatenate(out).astype(np.float32)
        return e / np.linalg.norm(e, axis=1, keepdims=True)


_MODELS = {}

# The face finder scans use. Standard: SCRFD-10G (comes with the face models). Accurate: SCRFD-34G with face
# points (a community build hosted by the Immich photo app; InsightFace's own 34G has no face points), downloaded
# on first use. On 597 of this library's photos 34G found 6% more faces (sideways and upside-down ones in turned
# photos, small ones in the background, a few non-faces), 10G found 32 that 34G didn't, and both found 99.7% of
# the confirmed faces with equally good readings. 34G takes 4 times the work.
FINDERS = {"standard": ("Standard", "SCRFD-10G. The fastest."),
           "accurate": ("Accurate", "SCRFD-34G: finds more faces in turned photos and small ones in the background. "
                                    "About half as fast. Downloads 39 MB once.")}
FINDER_34G = ("scrfd_34g_gnkps.onnx", "https://huggingface.co/immich-app/scrfd_34g_gnkps/resolve/main/detection/model.onnx",
              39424525)


def get_finder(db):
    r = db.execute("SELECT v FROM meta WHERE k='finder'").fetchone()
    if r and r[0] == "both":  # an option there used to be: every face either finder found
        return "accurate"
    return r[0] if r and r[0] in FINDERS else "standard"


def _ensure_34g(models_dir):
    name, url, size = FINDER_34G
    path = Path(models_dir) / name
    if path.exists() and path.stat().st_size == size:
        return path
    part = path.with_name(name + ".part")
    print(f"Downloading the accurate face finder (39 MB, one time) to {models_dir} ...", flush=True)
    urllib.request.urlretrieve(url, part)
    if part.stat().st_size != size:
        part.unlink()
        raise RuntimeError("the accurate face finder didn't download completely; try again")
    part.replace(path)
    return path


class Finder:
    """A scan's face finder when it isn't the standard one: SCRFD-34G's look, plus the standard close-up look. (34G only takes 640-pixel images, so
    the close-up look and Find more faces always use the standard finder.)"""

    def __init__(self, std, big):
        self.std, self.big = std, big
        self.sess, self.gate = std.sess, big.gate

    def detect_all(self, img):
        b, k, s = self.big.detect(img)
        return self.std.add_close(img, b, k, s)


def scan_models(models_dir, finder="standard", provider="auto"):
    """(face finder, face reader) for a scan."""
    det, rec = load_models(models_dir, provider, cpu_threads=1)
    if finder == "both":
        finder = "accurate"
    if finder != "accurate":
        return det, rec
    key = (str(models_dir), "34g", provider, device.mode())
    if key not in _MODELS:
        _MODELS[key] = Detector(str(_ensure_34g(models_dir)), pick_providers(provider))
    return Finder(det, _MODELS[key]), rec


def load_models(models_dir, provider="auto", cpu_threads=0):
    """Detector and embedder, loaded once per process (the web UI scans and checks single photos)."""
    key = (str(models_dir), provider, cpu_threads, device.mode())
    if key not in _MODELS:
        providers = pick_providers(provider)
        det_path, rec_path = ensure_models(Path(models_dir))
        det = Detector(det_path, providers)
        rec = Embedder(rec_path, providers)
        if det.sess.get_providers()[0] == "CPUExecutionProvider" and cpu_threads:
            det = Detector(det_path, ["CPUExecutionProvider"], threads=cpu_threads)
            rec = Embedder(rec_path, ["CPUExecutionProvider"], threads=cpu_threads)
        _MODELS[key] = (det, rec)
    return _MODELS[key]


def _iou(a, b):
    """Overlap of two boxes (x1, y1, x2, y2): 0 = apart, 1 = the same."""
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    return inter / ((a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter + 1e-9)
