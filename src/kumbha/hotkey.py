"""A system-wide hotkey through Windows' own RegisterHotKey.

The keyboard library's low-level hook stopped working at random: Windows drops a hook silently when it answers
too slowly, it sees no keys while a window running as administrator is in front, and a Ctrl or Alt it missed
being let go of (after Win+L or Ctrl+Alt+Del) left the combination dead. A registered hotkey has none of these:
Windows itself watches for the combination and posts a message to this thread.
"""

import ctypes
import ctypes.wintypes as wt
import logging
import threading

log = logging.getLogger("kumbha")
user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32

WM_HOTKEY, WM_QUIT = 0x0312, 0x0012
MODS = {"alt": 0x1, "ctrl": 0x2, "control": 0x2, "shift": 0x4, "win": 0x8, "windows": 0x8}
MOD_NOREPEAT = 0x4000  # holding the keys down fires once
KEYS = {"space": 0x20, "enter": 0x0D, "tab": 0x09, "esc": 0x1B, "escape": 0x1B, "backspace": 0x08, "insert": 0x2D,
        "delete": 0x2E, "home": 0x24, "end": 0x23, "page up": 0x21, "page down": 0x22, "pause": 0x13,
        "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
        **{f"f{n}": 0x6F + n for n in range(1, 25)}}


def parse(combo: str) -> tuple[int, int]:
    """"ctrl+alt+k" -> (modifier flags, virtual key). ValueError for a combination Windows can't register."""
    mods, vk = 0, None
    for part in (p.strip().lower() for p in combo.split("+")):
        if part in MODS:
            mods |= MODS[part]
        elif len(part) == 1 and part.isalnum():
            vk = ord(part.upper())
        elif part in KEYS:
            vk = KEYS[part]
        else:
            raise ValueError(f"unknown key {part!r} in {combo!r}")
    if vk is None or not mods:
        raise ValueError(f"{combo!r} needs a key and at least one of ctrl, alt, shift or win")
    return mods, vk


class GlobalHotkey:
    """Calls `callback` (on its own thread, so a slow callback can't hold up the next press) each time the
    combination is pressed, until stop()."""

    def __init__(self, combo: str, callback) -> None:
        self.combo, self.callback = combo, callback
        self.mods, self.vk = parse(combo)
        self.thread: threading.Thread | None = None
        self.thread_id = 0
        self.ok = threading.Event()
        self.error = ""

    def start(self) -> bool:
        """Register it. False when Windows refuses (another program already uses the combination)."""
        self.ok.clear()
        self.thread = threading.Thread(target=self._loop, name="hotkey", daemon=True)
        self.thread.start()
        self.ok.wait(2)
        return self.ok.is_set()

    def stop(self) -> None:
        if self.thread and self.thread.is_alive():
            user32.PostThreadMessageW(self.thread_id, WM_QUIT, 0, 0)
            self.thread.join(timeout=2)
        self.thread = None

    def _loop(self) -> None:
        self.thread_id = kernel32.GetCurrentThreadId()
        if not user32.RegisterHotKey(None, 1, self.mods | MOD_NOREPEAT, self.vk):
            self.error = f"Windows refused {self.combo} (error {ctypes.get_last_error() or kernel32.GetLastError()}): " \
                         "another program may use it"
            log.error("Hotkey %s", self.error)
            return
        self.ok.set()
        msg = wt.MSG()
        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == WM_HOTKEY:
                    threading.Thread(target=self._fire, daemon=True).start()
        finally:
            user32.UnregisterHotKey(None, 1)

    def _fire(self) -> None:
        try:
            self.callback()
        except Exception:
            log.exception("The hotkey's action failed")
