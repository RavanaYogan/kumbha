"""Kumbha voice assistant package."""

import ctypes
import importlib.util
import os
import shutil
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

APP_DIR = Path(__file__).resolve().parents[2]  # the code: a git checkout, or the installed app
INSTALLED = (APP_DIR / "installed.txt").exists()  # written by the installer (packaging/kumbha.nsi)

try:
    VERSION = version("kumbha")
except PackageNotFoundError:
    VERSION = "0"


def _documents() -> Path:
    """The user's Documents folder, wherever Windows keeps it (it can be moved, for example to OneDrive)."""
    try:
        buf = ctypes.create_unicode_buffer(260)
        if ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, buf) == 0:  # CSIDL_PERSONAL
            return Path(buf.value)
    except (AttributeError, OSError):
        pass
    return Path.home() / "Documents"


def _home() -> Path:
    """Where his settings, keys (.env), memory, models (engines/) and logs live. From a git checkout: the checkout,
    as before. Installed: KUMBHA_HOME, or the Kumbha folder in Documents. Installing, updating or uninstalling the
    app never touches it, like Nyabagam's diary folder."""
    if os.getenv("KUMBHA_HOME"):
        return Path(os.environ["KUMBHA_HOME"]).expanduser().resolve()
    if not INSTALLED:
        return APP_DIR
    return _documents() / "Kumbha"


ROOT = _home()
if INSTALLED and not (ROOT / ".env").exists() and (APP_DIR / ".env.example").exists():
    ROOT.mkdir(parents=True, exist_ok=True)  # first start on a new PC: the settings to fill in
    shutil.copyfile(APP_DIR / ".env.example", ROOT / ".env")

# faster-whisper (ctranslate2) loads cuBLAS/cuDNN from torch's bundled DLLs; find them without importing torch
_torch = importlib.util.find_spec("torch")
if os.name == "nt" and _torch and _torch.origin:
    _lib = os.path.join(os.path.dirname(_torch.origin), "lib")
    os.add_dll_directory(_lib)
    # ctranslate2 loads cublas64_12.dll itself at the first transcription via the plain search path, which
    # ignores add_dll_directory, so the folder must be on PATH too
    os.environ["PATH"] = _lib + os.pathsep + os.environ.get("PATH", "")
