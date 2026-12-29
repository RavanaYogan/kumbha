"""Shared logging: short lines on the console, full detail in logs/kumbha.log.

Every script calls setup_logging() once in main(), then uses log = logging.getLogger(__name__).
The app also calls catch_crashes(): under pythonw nothing sees stderr, so errors nobody catches are logged too (any
thread), and a native crash (a CUDA or audio driver taking Python down) writes its stack to logs/crash.log.
"""

import faulthandler
import logging
import os
import sys
import threading
import time
from logging.handlers import RotatingFileHandler

from kumbha import ROOT

LOG_FILE = ROOT / "logs" / "kumbha.log"
CRASH_FILE = ROOT / "logs" / "crash.log"
CRASH_MAX = 1_000_000  # bytes: a bigger crash.log starts again
QUIET = ("huggingface_hub","httpx", "httpcore", "httpx2", "httpcore2", "urllib3", "google_genai", "faster_whisper", "phonemizer", "kokoro_onnx")

_crash_file = None  # kept open: faulthandler writes to it while Python dies


def setup_logging(level: int = logging.INFO) -> None:
    root = logging.getLogger()
    if root.handlers:  # already set up
        return
    LOG_FILE.parent.mkdir(exist_ok=True)
    console = logging.StreamHandler(sys.stdout)
    console.setLevel(level)
    console.setFormatter(logging.Formatter("%(asctime)s %(levelname)-5s %(message)s", "%H:%M:%S"))
    file = RotatingFileHandler(LOG_FILE, maxBytes=2_000_000, backupCount=3, encoding="utf-8")
    file.setLevel(logging.DEBUG)
    file.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(name)s:%(lineno)d  %(message)s"))
    root.setLevel(logging.DEBUG)
    root.addHandler(console)
    root.addHandler(file)
    for name in QUIET:
        logging.getLogger(name).setLevel(logging.WARNING)


def catch_crashes() -> None:
    """The app (not the helper scripts): log every error that nobody catches, on any thread, and write native
    crashes to logs/crash.log."""
    global _crash_file
    log = logging.getLogger("kumbha")

    def on_error(kind, value, tb) -> None:
        if issubclass(kind, KeyboardInterrupt):
            sys.__excepthook__(kind, value, tb)
            return
        log.critical("Uncaught error", exc_info=(kind, value, tb))

    def on_thread_error(args: threading.ExceptHookArgs) -> None:
        if args.exc_type is SystemExit:
            return
        name = args.thread.name if args.thread else "?"
        log.critical("Uncaught error in thread %s", name, exc_info=(args.exc_type, args.exc_value, args.exc_traceback))

    sys.excepthook = on_error
    threading.excepthook = on_thread_error
    try:
        big = CRASH_FILE.exists() and CRASH_FILE.stat().st_size > CRASH_MAX
        _crash_file = open(CRASH_FILE, "w" if big else "a", encoding="utf-8")  # noqa: SIM115 (open for the whole run)
        _crash_file.write(f"--- {time.strftime('%Y-%m-%d %H:%M:%S')} Kumbha started (pid {os.getpid()}): "
                          f"a native crash in this run is written below ---\n")
        _crash_file.flush()
        faulthandler.enable(_crash_file, all_threads=True)
    except OSError as e:
        log.warning("Native crashes won't be recorded: %s", e)
