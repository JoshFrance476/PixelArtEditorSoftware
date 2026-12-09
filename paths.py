"""Where the app keeps files, outside the project/build folders so a
PyInstaller rebuild (which wipes dist/) can never delete your work.

    Saves and exports:  Pictures/Pixel Art      (Windows: your real Pictures folder,
                                                 including when OneDrive manages it)
    Settings (brushes): %APPDATA%/Pixel Art     (Windows)
                        ~/.config/pixel-art     (macOS/Linux)
"""

import os
import shutil
import sys

APP_FOLDER = "Pixel Art"
FOLDERID_PICTURES = "33E28130-4E1E-4676-835A-98395C3BC3BB"


def _windows_known_folder(guid_text):
    """Ask Windows where a known folder (e.g. Pictures) really is. None on failure."""
    try:
        import ctypes
        import uuid

        class GUID(ctypes.Structure):   # explicit sizes: 4 + 2 + 2 + 8 bytes
            _fields_ = [("Data1", ctypes.c_uint32), ("Data2", ctypes.c_uint16),
                        ("Data3", ctypes.c_uint16), ("Data4", ctypes.c_ubyte * 8)]

        u = uuid.UUID(guid_text)
        guid = GUID(u.time_low, u.time_mid, u.time_hi_version,
                    (ctypes.c_ubyte * 8).from_buffer_copy(u.bytes[8:]))
        out = ctypes.c_wchar_p()
        if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(out)) != 0:
            return None
        path = out.value
        ctypes.windll.ole32.CoTaskMemFree(out)
        return path
    except Exception:
        return None


def pictures_dir():
    if sys.platform == "win32":
        path = _windows_known_folder(FOLDERID_PICTURES)
        if path and os.path.isdir(path):
            return path
    path = os.path.join(os.path.expanduser("~"), "Pictures")
    return path if os.path.isdir(path) else os.path.expanduser("~")


def _ensure(path, fallback):
    try:
        os.makedirs(path, exist_ok=True)
        return path
    except OSError:
        os.makedirs(fallback, exist_ok=True)
        return fallback


def save_dir():
    """Default folder for saving projects and exporting PNGs."""
    return _ensure(os.path.join(pictures_dir(), APP_FOLDER), os.path.abspath("pixel_art_output"))


def config_dir():
    if sys.platform == "win32" and os.environ.get("APPDATA"):
        path = os.path.join(os.environ["APPDATA"], APP_FOLDER)
    else:
        path = os.path.join(os.path.expanduser("~"), ".config", "pixel-art")
    return _ensure(path, os.path.abspath("."))


def settings_path():
    """Small JSON file for remembered UI settings (e.g. panel width)."""
    return os.path.join(config_dir(), "settings.json")


def brushes_path():
    """Custom brush file. Copies an old brushes.json from the working folder
    (where earlier versions saved it) the first time."""
    path = os.path.join(config_dir(), "brushes.json")
    old = os.path.abspath("brushes.json")
    if not os.path.exists(path) and os.path.isfile(old) and os.path.abspath(old) != path:
        try:
            shutil.copy2(old, path)
        except OSError:
            pass
    return path
