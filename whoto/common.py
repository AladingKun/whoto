"""Settings and paths every part of Whoto shares, and the photo libraries' set-up (Pillow, HEIC)."""

import os
import sys
import warnings
from pathlib import Path

from PIL import Image

VERSION = "1.1.0"  # shown on the About page and by the installer


# Big panoramas and scans (100-400 megapixels) are real photos, not "decompression bombs": Pillow's default
# refuses images over 179 MP, so their faces were never found. Every photo is shrunk to MAX_SIDE when read
# (JPEGs are even decoded small), so allow up to 400 MP, and without the warning for each one.
Image.MAX_IMAGE_PIXELS = 200_000_000  # Pillow refuses twice this
warnings.simplefilter("ignore", Image.DecompressionBombWarning)

try:
    try:
        import pillow_heif  # iPhone .HEIC support
    except ImportError:
        import pi_heif as pillow_heif  # the same, only for reading: what the installed app comes with

    pillow_heif.register_heif_opener()
except Exception:  # pragma: no cover
    pillow_heif = None

INSTALLED = bool(getattr(sys, "frozen", False))  # the app made by the installer, not run from the source folder


def _data_dir():
    """Where the data (library.db, models/, cache/) lives: the folder that holds this package, so it can be moved as a
    whole. The installed app keeps it in the user's own folder: an update or uninstall replaces the program's."""
    if INSTALLED:
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local" / "share") / "Whoto"
    return Path(__file__).resolve().parent.parent


APP_DIR = Path(os.environ.get("WHOTO_HOME") or os.environ.get("FACESORT_HOME") or _data_dir())
MODEL_URL = "https://github.com/deepinsight/insightface/releases/download/v0.7/buffalo_l.zip"
EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff", ".heic", ".heif"}
MAX_SIDE = 2048          # images are decoded at most this big (plenty for faces)
MIN_FACE_PX = 20         # ignore detections smaller than this (in decoded pixels)
DEFAULTS = {"threshold": 0.50, "min_faces": 3, "min_score": 0.65, "min_px": 40}
# Side-on faces (turn below SIDE_TURN) are 10% of confirmed faces, 20% of those Whoto added itself and 40%
# of Unsorted. They are shown last and never picked as a group's picture, but grouping treats them like any
# face: a test that forgot 15% of the confirmed faces and re-grouped found no side face put with the wrong
# person; not using them to recognise others left 6.5% of side faces unplaced instead of 2.6%, for nothing.
SIDE_TURN = 0.2


EXPORT_MARK = ".whoto-export"  # in every export folder: scans skip folders holding it
EXPORT_MARKS = (EXPORT_MARK, ".facesort-export")  # and exports made when Whoto was called facesort
