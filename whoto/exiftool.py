"""ExifTool by Phil Harvey (https://exiftool.org), which writes dates, places and captions into photo files without touching the
picture. Downloaded once, when first needed: one fixed version, checked before it's used. One that is installed already is used too."""

import base64
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
import threading
import urllib.request

from .common import APP_DIR

VERSION = "13.69"
_NPM = "https://registry.npmjs.org/"
# the packages that carry ExifTool for Windows and for everything else (needs Perl): where, size, sha512
_WIN = ("exiftool-vendored.exe/-/exiftool-vendored.exe-13.69.0.tgz", 10999532,
        "grPgFOqR9pcwnuTNiokY2GNbK3hpxzkSRv4VB0EGngqpgn/6L+KweGHSz70fTsPYsbBsxyhz9GklMg1UKe/Z5g==")
_PERL = ("exiftool-vendored.pl/-/exiftool-vendored.pl-13.69.0.tgz", 5977850,
         "tCbhL4cDt2PcYOmuXb0QX+njNNALqKECpMe4o+HhtV6KY7aCSvOyeb3rGpglXi9BSJeuMb7dTkKeER4twShAnw==")
PACKAGE = _WIN if sys.platform == "win32" else _PERL
SIZE = PACKAGE[1]


def folder():
    return APP_DIR / "exiftool"


def find():
    """How to start ExifTool, as a list; None if it isn't here yet."""
    own = folder() / "bin" / ("exiftool.exe" if sys.platform == "win32" else "exiftool")
    if (folder() / "ready").exists() and own.exists():
        return [str(own)] if sys.platform == "win32" else ["perl", str(own)] if shutil.which("perl") else None
    there = os.environ.get("WHOTO_EXIFTOOL") or shutil.which("exiftool")
    return [there] if there else None


def download(progress=lambda done, total: None):
    """Get ExifTool into Whoto's folder."""
    path, size, sha = PACKAGE
    if sys.platform != "win32" and not shutil.which("perl"):
        raise RuntimeError("ExifTool needs Perl, which isn't on this computer")
    tmp = folder().with_name("exiftool.part")
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    pack = tmp / "pack.tgz"
    h, done = hashlib.sha512(), 0
    try:
        with urllib.request.urlopen(_NPM + path, timeout=60) as r, open(pack, "wb") as f:
            while b := r.read(1 << 18):
                f.write(b)
                h.update(b)
                done += len(b)
                progress(done, size)
    except OSError as e:
        raise RuntimeError(f"ExifTool couldn't be downloaded ({e}). Is there an internet connection?") from e
    if base64.b64encode(h.digest()).decode() != sha:
        raise RuntimeError("the ExifTool download is damaged. Try again")
    with tarfile.open(pack) as t:
        for m in t.getmembers():
            name = m.name.removeprefix("package/")
            if not m.isfile() or name.startswith(("/", "\\")) or ".." in name.replace("\\", "/").split("/"):
                continue
            out = tmp / name
            out.parent.mkdir(parents=True, exist_ok=True)
            with t.extractfile(m) as src, open(out, "wb") as dst:
                shutil.copyfileobj(src, dst)
    pack.unlink()
    (tmp / "ready").write_text(VERSION, encoding="utf-8")
    shutil.rmtree(folder(), ignore_errors=True)
    tmp.replace(folder())


class ExifTool:
    """One running ExifTool for many files (starting it takes a while)."""

    def __init__(self):
        cmd = find()
        if not cmd:
            raise RuntimeError("ExifTool isn't here yet")
        self.lock = threading.Lock()
        self.p = subprocess.Popen(cmd + ["-config", "", "-stay_open", "True", "-@", "-", "-common_args", "-charset", "filename=utf8", "-charset", "exif=utf8"],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

    def run(self, *args):
        """What it says. Each argument is one line; line breaks inside are written as \\n."""
        def line(a):
            a = str(a)
            if "\n" in a or "\r" in a:
                return "#[CSTR]" + a.replace("\\", "\\\\").replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\\n")
            return a
        with self.lock:
            self.p.stdin.write(("\n".join([line(a) for a in args] + ["-echo3", "{whoto}", "-execute"]) + "\n").encode("utf-8"))
            self.p.stdin.flush()
            out = []
            while True:
                b = self.p.stdout.readline()
                if not b:
                    raise RuntimeError("ExifTool stopped: " + b"".join(out).decode("utf-8", "replace")[-300:])
                if b.strip() == b"{whoto}":  # (its own {ready} doesn't come with -q)
                    return b"".join(out).decode("utf-8", "replace")
                if b.strip() != b"{ready}":
                    out.append(b)

    def read(self, path, *tags):
        """{Group:Tag: value} of a file."""
        s = self.run("-j", "-G1", "-n", "-q", "-q", "-api", "ImageHashType=SHA256", *["-" + t for t in tags], path)
        i = s.find("[{")
        if i < 0:
            raise RuntimeError(s.strip()[:300] or "ExifTool can't read this file")
        return json.JSONDecoder().raw_decode(s[i:])[0][0]

    def close(self):
        try:
            self.p.stdin.write(b"-stay_open\nFalse\n")
            self.p.stdin.flush()
            self.p.stdin.close()
            self.p.wait(5)
        except (OSError, subprocess.TimeoutExpired):
            self.p.kill()
        finally:
            self.p.stdout.close()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()
