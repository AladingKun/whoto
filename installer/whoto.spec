# How PyInstaller packs Whoto into a folder with Whoto.exe:  pyinstaller installer/whoto.spec
import sys
from pathlib import Path
from PyInstaller.utils.hooks import collect_dynamic_libs, collect_submodules

root = Path(SPECPATH).parent
sys.path.insert(0, str(root))
web = root / "whoto" / "web"
libs = [b for b in collect_dynamic_libs("onnxruntime") if "tensorrt" not in b[0]]
licences = root / "build" / "licences.txt"

a = Analysis(
    [str(root / "installer" / "start.py")],
    pathex=[str(root)],
    binaries=libs,
    datas=[(str(web / "static"), "whoto/web/static"), (str(web / "lang"), "whoto/web/lang")]
    + ([(str(licences), ".")] if licences.exists() else []),
    hiddenimports=collect_submodules("whoto") + ["webview.platforms.winforms", "webview.platforms.edgechromium", "clr", "pystray._win32",  # whoto/__init__.py loads its parts by name
                    "pi_heif", "tkinter.filedialog", "onnx.helper", "tokenizers"],
    excludes=["qtpy", "PyQt6", "gi", "pytest", "matplotlib", "scipy", "pandas", "torch", "tensorflow", "IPython", "sympy",
              "onnxruntime.transformers", "onnxruntime.quantization", "onnxruntime.tools", "onnx.reference", "onnx.backend.test"],
)
exe = EXE(PYZ(a.pure), a.scripts, exclude_binaries=True, name="Whoto", console=False, icon=str(root / "installer" / "whoto.ico"))
COLLECT(exe, a.binaries, a.datas, name="Whoto")
