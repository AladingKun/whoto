"""Writes the licences of everything the installed app comes with into one file:  python installer/licences.py build/licences.txt"""
import sys
from importlib.metadata import distributions
from pathlib import Path

SKIP = {"pip", "setuptools", "wheel", "pytest", "iniconfig", "pluggy", "pyinstaller", "pyinstaller-hooks-contrib", "altgraph", "pefile", "pywin32-ctypes"}
WORDS = ("licen", "copying", "notice")

out = ["Whoto comes with these. Their licences:\n"]
py = Path(sys.base_prefix) / "LICENSE.txt"
out.append(f"{'=' * 80}\nPython {sys.version.split()[0]}\n\n" + (py.read_text(encoding="utf-8", errors="replace") if py.exists() else "https://docs.python.org/3/license.html"))
for d in sorted(distributions(), key=lambda d: (d.metadata["Name"] or "").lower()):
    name = d.metadata["Name"] or ""
    if name.lower() in SKIP:
        continue
    lic = d.metadata.get("License-Expression") or (d.metadata.get("License") or "").splitlines()[:1] or [
        c.split(" :: ")[-1] for c in d.metadata.get_all("Classifier") or () if c.startswith("License")]
    texts = [Path(d.locate_file(f)).read_text(encoding="utf-8", errors="replace") for f in d.files or ()
             if any(w in f.name.lower() for w in WORDS) and f.suffix.lower() in ("", ".txt", ".md", ".rst", ".lesser") and Path(d.locate_file(f)).is_file()]
    out.append(f"{'=' * 80}\n{name} {d.version}  ({lic if isinstance(lic, str) else ', '.join(lic)})\n{d.metadata.get('Home-page') or ''}\n\n" + "\n\n".join(texts))
Path(sys.argv[1]).parent.mkdir(parents=True, exist_ok=True)
Path(sys.argv[1]).write_text("\n".join(out), encoding="utf-8")
print(f"{len(out) - 1} licences, {sum(map(len, out)):,} characters")
