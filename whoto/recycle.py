"""Putting files into the system's Recycle Bin (Trash). Never deletes a file for good: when the bin can't take it, the file stays."""

import os
import shutil
import subprocess
import sys

NO_BIN = "There’s no Recycle Bin on this drive."


def _volume(path):
    """Windows: the drive a file is on, as "D:\\"."""
    import ctypes
    buf = ctypes.create_unicode_buffer(1024)
    if not ctypes.windll.kernel32.GetVolumePathNameW(ctypes.c_wchar_p(path), buf, 1024):
        raise ctypes.WinError()
    return buf.value


def _bin_limit(root):
    """Windows: the biggest file this drive's Recycle Bin takes, in bytes. 0: it has none (a USB stick, a network drive, or
    it's switched off): Windows would then delete files for good."""
    import ctypes
    import winreg
    if ctypes.windll.kernel32.GetDriveTypeW(ctypes.c_wchar_p(root)) != 3:  # 3: a fixed drive
        return 0

    class Info(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.c_uint32), ("i64Size", ctypes.c_int64), ("i64NumItems", ctypes.c_int64)]
        if ctypes.sizeof(ctypes.c_void_p) == 4:
            _pack_ = 1
    info = Info()
    info.cbSize = ctypes.sizeof(Info)
    if ctypes.windll.shell32.SHQueryRecycleBinW(ctypes.c_wchar_p(root), ctypes.byref(info)):
        return 0

    def setting(hive, key, name):
        try:
            with winreg.OpenKey(hive, key) as k:
                return int(winreg.QueryValueEx(k, name)[0])
        except (OSError, ValueError, TypeError):
            return None
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        if setting(hive, r"Software\Microsoft\Windows\CurrentVersion\Policies\Explorer", "NoRecycleFiles"):
            return 0
    guid = ctypes.create_unicode_buffer(64)
    if ctypes.windll.kernel32.GetVolumeNameForVolumeMountPointW(ctypes.c_wchar_p(root), guid, 64):
        key = r"Software\Microsoft\Windows\CurrentVersion\Explorer\BitBucket\Volume" + "\\" + guid.value[guid.value.find("{"):].rstrip("\\")
        if setting(winreg.HKEY_CURRENT_USER, key, "NukeOnDelete"):  # "Don't move files to the Recycle Bin"
            return 0
        most = setting(winreg.HKEY_CURRENT_USER, key, "MaxCapacity")  # in MB
        if most is not None:
            return most << 20
    return 1 << 62


class Bins:
    """Which files the Recycle Bin takes. Asks once for each drive."""

    def __init__(self):
        self.dirs, self.limits = {}, {}

    def takes(self, path, size=0):
        if sys.platform != "win32":
            return bool(sys.platform == "darwin" or shutil.which("gio")) and not path.startswith("/mnt/")
        try:
            folder = os.path.dirname(path)
            if folder not in self.dirs:
                self.dirs[folder] = _volume(path)
            root = self.dirs[folder]
            if root not in self.limits:
                self.limits[root] = _bin_limit(root)
            return self.limits[root] > (size or 0)
        except OSError:
            return False


def recycle(path):
    """Put one file into the Recycle Bin. Raises OSError when that didn't work: the file is then still where it was. Ask
    Bins.takes first: some drives have no bin."""
    path = os.path.abspath(path)
    if not os.path.isfile(path):
        raise OSError("It isn’t a file.")
    if sys.platform == "win32":
        _recycle_windows(path)
    elif sys.platform == "darwin":
        r = subprocess.run(["osascript", "-e", "on run a", "-e", 'tell application "Finder" to delete (POSIX file (item 1 of a) as alias)', "-e", "end run", path],
                           capture_output=True, text=True)
        if r.returncode:
            raise OSError(r.stderr.strip() or "The Trash didn’t take it.")
    else:
        r = subprocess.run(["gio", "trash", "--", path], capture_output=True, text=True)
        if r.returncode:
            raise OSError(r.stderr.strip() or "The Trash didn’t take it.")
    if os.path.lexists(path):
        raise OSError("The Recycle Bin didn’t take it.")


def _recycle_windows(path):
    import ctypes
    from ctypes import wintypes

    class Op(ctypes.Structure):
        _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT), ("pFrom", ctypes.c_void_p), ("pTo", ctypes.c_void_p), ("fFlags", ctypes.c_uint16),
                    ("fAnyOperationsAborted", wintypes.BOOL), ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", ctypes.c_void_p)]
        if ctypes.sizeof(ctypes.c_void_p) == 4:
            _pack_ = 1
    # to the bin, no questions, no windows; but do ask (WANTNUKEWARNING) if Windows would delete it for good after all
    ALLOWUNDO, NOCONFIRMATION, SILENT, NOERRORUI, WANTNUKEWARNING = 0x40, 0x10, 0x4, 0x400, 0x4000
    names = ctypes.create_unicode_buffer(path, len(path) + 2)  # a list of names ends with two zeros
    op = Op(None, 3, ctypes.addressof(names), None, ALLOWUNDO | NOCONFIRMATION | SILENT | NOERRORUI | WANTNUKEWARNING, False, None, None)  # 3: delete
    ctypes.windll.ole32.CoInitialize(None)
    try:
        code = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    finally:
        ctypes.windll.ole32.CoUninitialize()
    if code or op.fAnyOperationsAborted:
        raise OSError(f"Windows couldn’t move it to the Recycle Bin ({code:#x}).")
