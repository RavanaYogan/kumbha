"""Kumbha's desktop shell: a tray icon, the island under the notch and the tray widget.

- Tray icon (a Face ID glyph): white when Kumbha is on, red while he's awake (blue for Ravana), grey when off.
  Left click opens the widget; right click has the same switches as a menu.
- The island (ui/island.html): a black card at the top middle of the screen with his live face while he's awake.
  Typing, or his subtitles, turn it into a Dynamic-Island capsule. It never takes the keyboard focus by itself, so
  "minimise this" still means the window you were in.
- The widget (ui/widget.html): Kumbha on/off (on = the hotkey works), Ravana on/off, start with Windows, health.

Both windows are pywebview (WebView2) windows, frameless, transparent and always on top, loading their pages
from the app's own server (so they get the run's token). The pages draw the rounded shapes themselves, so the edges
are smooth; the windows are only as big as the shapes. Windows only.
"""

import ctypes
import ctypes.wintypes as W
import json
import logging
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pystray
import webview
from PIL import Image, ImageDraw

from kumbha import APP_DIR, INSTALLED, ROOT

log = logging.getLogger(__name__)

SETTINGS = ROOT / "data" / "settings.json"
STARTUP_LINK = Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / "Kumbha.lnk"
ISLAND_TOP = int(os.getenv("ISLAND_TOP", "10") or 10)  # logical pixels from the top of the screen (top middle)
ISLAND_ANIM_S = 0.32  # how long the island takes to change shape
ISLAND_TUCKED = (64, 20)  # the size it grows from and folds back into, at the top (logical px)
WIDGET_SIZE = (340, 504)  # logical pixels
WIDGET_REOPEN_S = 0.4  # a tray click this soon after the widget hid is the click that hid it (by taking the focus)
COLORS = {"on": (245, 245, 245), "kumbha": (255, 59, 59), "chat": (43, 140, 255), "off": (120, 120, 126)}

u32 = ctypes.windll.user32 if os.name == "nt" else None
HWND_TOPMOST, SWP_NOACTIVATE, SWP_NOMOVE, SWP_NOSIZE = -1, 0x10, 0x2, 0x1
SW_HIDE, SW_SHOWNOACTIVATE = 0, 4
GWL_EXSTYLE, WS_EX_TOOLWINDOW, WS_EX_APPWINDOW = -20, 0x80, 0x40000


# ---------- settings and autostart ----------

def load_settings(defaults: dict) -> dict:
    try:
        saved = json.loads(SETTINGS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        saved = {}
    return defaults | {k: v for k, v in saved.items() if k in defaults}


def save_settings(values: dict) -> None:
    SETTINGS.parent.mkdir(parents=True, exist_ok=True)
    SETTINGS.write_text(json.dumps(values, indent=2), encoding="utf-8")


def autostart_on() -> bool:
    return STARTUP_LINK.exists()


def set_autostart(on: bool) -> bool:
    """A shortcut in the Startup folder that starts Kumbha with pythonw (no console window). True if it worked."""
    if not on:
        STARTUP_LINK.unlink(missing_ok=True)
        log.info("Start with Windows: off")
        return True
    exe = Path(sys.executable).with_name("pythonw.exe")
    exe = exe if exe.exists() else Path(sys.executable)
    ps = ("$s = (New-Object -ComObject WScript.Shell).CreateShortcut($env:K_LINK); $s.TargetPath = $env:K_EXE; "
          "$s.Arguments = '-m kumbha.app --background'; $s.WorkingDirectory = $env:K_DIR; $s.Description = 'Kumbha voice assistant'; $s.Save()")
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], capture_output=True, text=True,
                       env=os.environ | {"K_LINK": str(STARTUP_LINK), "K_EXE": str(exe), "K_DIR": str(APP_DIR)},
                       creationflags=subprocess.CREATE_NO_WINDOW, timeout=30)
    ok = r.returncode == 0 and STARTUP_LINK.exists()
    log.info("Start with Windows: %s", "on" if ok else f"failed ({r.stderr.strip()[:200]})")
    return ok


# ---------- the tray glyph ----------

def face_icon(rgb: tuple[int, int, int], size: int = 64) -> Image.Image:
    """A Face ID-style glyph: four rounded corners, two eyes, a nose and a smile (drawn large, then scaled down)."""
    S = 256
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    c, w = rgb + (255,), 20
    m, arm, r = 16, 70, 46  # margin, corner arm length, corner radius
    for x0, y0, sx, sy in ((m, m, 1, 1), (S - m, m, -1, 1), (m, S - m, 1, -1), (S - m, S - m, -1, -1)):
        box = [min(x0, x0 + sx * 2 * r), min(y0, y0 + sy * 2 * r), max(x0, x0 + sx * 2 * r), max(y0, y0 + sy * 2 * r)]
        start = {(1, 1): 180, (-1, 1): 270, (1, -1): 90, (-1, -1): 0}[(sx, sy)]
        d.arc(box, start, start + 90, fill=c, width=w)
        d.line([(x0, y0 + sy * r), (x0, y0 + sy * arm)], fill=c, width=w)
        d.line([(x0 + sx * r, y0), (x0 + sx * arm, y0)], fill=c, width=w)
    for ex in (92, 164):  # eyes
        d.rounded_rectangle([ex - 10, 84, ex + 10, 120], radius=10, fill=c)
    d.line([(128, 92), (128, 146), (114, 146)], fill=c, width=w, joint="curve")  # nose
    d.arc([86, 128, 170, 190], 30, 150, fill=c, width=w)  # smile
    return img.resize((size, size), Image.LANCZOS)


# ---------- window helpers (Win32) ----------

def handle(window) -> int | None:
    try:
        return int(window.native.Handle.ToInt64())
    except Exception:
        return None


def as_tool_window(h: int) -> None:
    """Keep a window out of the taskbar and Alt+Tab, without what Windows 11 adds around it: the thin border, its own
    round corners and the system backdrop (a dark grey fill that showed in the corners of the rounded shapes)."""
    style = u32.GetWindowLongW(h, GWL_EXSTYLE)
    u32.SetWindowLongW(h, GWL_EXSTYLE, (style | WS_EX_TOOLWINDOW) & ~WS_EX_APPWINDOW)
    try:
        dwm = ctypes.windll.dwmapi
        none, square = ctypes.c_uint(0xFFFFFFFE), ctypes.c_uint(1)  # DWMWA_COLOR_NONE, DWMWCP_DONOTROUND
        dwm.DwmSetWindowAttribute(W.HWND(h), 34, ctypes.byref(none), 4)  # DWMWA_BORDER_COLOR
        dwm.DwmSetWindowAttribute(W.HWND(h), 33, ctypes.byref(square), 4)  # DWMWA_WINDOW_CORNER_PREFERENCE
        no_backdrop = ctypes.c_uint(1)  # DWMSBT_NONE
        dwm.DwmSetWindowAttribute(W.HWND(h), 38, ctypes.byref(no_backdrop), 4)  # DWMWA_SYSTEMBACKDROP_TYPE
    except (OSError, AttributeError):
        pass  # Windows 10: no such border


class MARGINS(ctypes.Structure):
    _fields_ = [("left", ctypes.c_int), ("right", ctypes.c_int), ("top", ctypes.c_int), ("bottom", ctypes.c_int)]


def see_through(window) -> None:
    """Make a transparent pywebview window really see-through: the page's transparent parts show the desktop and
    its rounded edges blend into it. pywebview only makes the page transparent; the form behind it still paints
    grey. Painted black and covered by the glass frame (with no backdrop, see as_tool_window), black is see-through."""
    try:
        from System import Action
        from System.Drawing import Color
        form = window.native
        form.Invoke(Action(lambda: setattr(form, "BackColor", Color.Black)))
        h = handle(window)
        ctypes.windll.dwmapi.DwmExtendFrameIntoClientArea(W.HWND(h), ctypes.byref(MARGINS(-1, -1, -1, -1)))
    except Exception as e:  # the window keeps a plain background: still works, the corners just aren't clear
        log.warning("Window transparency failed: %s", e)


def dress(window) -> int | None:
    """Tool window, no Windows 11 extras, see-through. Done again before every show: pywebview finishes making the
    window after the ready callback, and what's set too early is lost."""
    h = handle(window)
    if h:
        as_tool_window(h)
        see_through(window)
    return h


def scale_of(h: int) -> float:
    try:
        return u32.GetDpiForWindow(h) / 96 or 1.0
    except Exception:
        return 1.0


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", W.DWORD), ("rcMonitor", W.RECT), ("rcWork", W.RECT), ("dwFlags", W.DWORD)]


def primary_rect(work: bool = False) -> W.RECT:
    """The primary screen (where the notch is), in physical pixels; work=True leaves out the taskbar."""
    u32.MonitorFromPoint.restype = W.HMONITOR
    mon = u32.MonitorFromPoint(W.POINT(0, 0), 1)  # MONITOR_DEFAULTTOPRIMARY
    info = MONITORINFO(cbSize=ctypes.sizeof(MONITORINFO))
    u32.GetMonitorInfoW(mon, ctypes.byref(info))
    return info.rcWork if work else info.rcMonitor


def place(h: int, x: int, y: int, w: int, hh: int) -> None:
    u32.SetWindowPos(W.HWND(h), W.HWND(HWND_TOPMOST), x, y, w, hh, SWP_NOACTIVATE)


def show_quietly(h: int) -> None:
    """Show a window on top without taking the focus from the one you're working in."""
    u32.ShowWindow(W.HWND(h), SW_SHOWNOACTIVATE)
    u32.SetWindowPos(W.HWND(h), W.HWND(HWND_TOPMOST), 0, 0, 0, 0, SWP_NOACTIVATE | SWP_NOMOVE | SWP_NOSIZE)


def bring_forward(h: int) -> None:
    u32.ShowWindow(W.HWND(h), 5)  # SW_SHOW
    u32.SetForegroundWindow(W.HWND(h))


# ---------- the island ----------

class _IslandApi:  # what island.html may call (pywebview exposes public methods only)
    def __init__(self, island: "Island") -> None:
        self._island = island

    def fit(self, width, height) -> None:
        self._island.fit(int(width), int(height))

    def activate(self) -> None:
        self._island.activate()


class Island:
    """The black card or capsule at the top middle of the screen: shown while Kumbha is awake, hidden in standby.

    The window is transparent and exactly as big as the island; the page draws the rounded black shape (smooth,
    anti-aliased edges) and asks for a size (fit), and the window springs to it. It grows out of the top of the
    screen and folds back into it."""

    AWAKE = {"waking", "listening", "thinking", "speaking"}

    def __init__(self, url: str) -> None:
        self.want = (104, 104)  # the size the page asked for (logical px)
        self.now = ISLAND_TUCKED  # the size on screen
        self.shown = False
        self.gen = 0  # bumped on every new animation: an older one stops
        self.lock = threading.Lock()
        self.window = webview.create_window("Kumbha island", url, js_api=_IslandApi(self), width=220, height=220,
                                            frameless=True, on_top=True, x=-4000, y=-4000, resizable=False,
                                            easy_drag=False, transparent=True, min_size=(1, 1),
                                            shadow=False)  # no Windows frame behind the rounded shape
        self.window.events.loaded += self._loaded

    def setup(self) -> None:
        h = handle(self.window)
        if h:  # created off screen; hidden until Kumbha wakes
            u32.ShowWindow(W.HWND(h), SW_HIDE)

    def _loaded(self) -> None:
        """pywebview shows a transparent window whenever its page loads: keep it hidden while Kumbha sleeps."""
        h = handle(self.window)
        if h and not self.shown:
            u32.ShowWindow(W.HWND(h), SW_HIDE)

    def _apply(self, hwnd: int, w: float, hh: float) -> None:
        s, mon = scale_of(hwnd), primary_rect()
        pw, ph = round(w * s), round(hh * s)
        place(hwnd, mon.left + (mon.right - mon.left - pw) // 2, mon.top + round(ISLAND_TOP * s), pw, ph)

    def _animate(self, to: tuple, then=None) -> None:
        """Spring from the current shape to `to` (with a little overshoot), on its own thread."""
        with self.lock:
            self.gen += 1
            gen, start = self.gen, self.now
        hwnd = handle(self.window)
        if not hwnd:
            return

        def run() -> None:
            import time
            t0 = time.perf_counter()
            while True:
                k = min(1.0, (time.perf_counter() - t0) / ISLAND_ANIM_S)
                e = 1 + 2.2 * (k - 1) ** 3 + 1.2 * (k - 1) ** 2  # ease out with a small overshoot (back-out)
                cur = tuple(a + (b - a) * e for a, b in zip(start, to))
                with self.lock:
                    if gen != self.gen:
                        return
                    self.now = cur
                    self._apply(hwnd, *cur)
                if k >= 1:
                    break
                time.sleep(1 / 90)
            if then:
                then(hwnd)

        threading.Thread(target=run, daemon=True).start()

    def fit(self, w: int, h: int) -> None:
        self.want = (w, h)
        if self.shown:
            self._animate(self.want)

    def activate(self) -> None:
        hwnd = handle(self.window)
        if hwnd:
            bring_forward(hwnd)

    def on_event(self, ev: dict) -> None:
        if ev.get("type") != "state":
            return
        awake = ev.get("state") in self.AWAKE
        hwnd = handle(self.window)
        if awake == self.shown:
            if awake and hwnd:  # stay above windows that came on top meanwhile
                u32.SetWindowPos(W.HWND(hwnd), W.HWND(HWND_TOPMOST), 0, 0, 0, 0, SWP_NOACTIVATE | SWP_NOMOVE | SWP_NOSIZE)
            return
        self.shown = awake
        if not hwnd:
            return
        if awake:  # grow out of the top of the screen
            dress(self.window)
            with self.lock:
                self.gen += 1
                self.now = ISLAND_TUCKED
                self._apply(hwnd, *self.now)
            show_quietly(hwnd)
            self._animate(self.want)
        else:  # fold back into the notch, then hide
            self._animate(ISLAND_TUCKED, then=lambda h: u32.ShowWindow(W.HWND(h), SW_HIDE))


# ---------- the widget ----------

class _WidgetApi:
    def __init__(self, widget: "Widget") -> None:
        self._widget = widget

    def hide(self) -> None:
        self._widget.hide()


class Widget:
    """The tray flyout: switches and health. Opens above the tray, closes when you click elsewhere."""

    def __init__(self, url: str) -> None:
        self.window = webview.create_window("Kumbha widget", url, js_api=_WidgetApi(self), width=WIDGET_SIZE[0],
                                            height=WIDGET_SIZE[1], frameless=True, on_top=True, x=-4000, y=-4000,
                                            resizable=False, easy_drag=False, transparent=True, shadow=False)
        self.window.events.loaded += self._loaded
        self.visible = False
        self.hidden_at = 0.0  # monotonic time it last hid

    def _loaded(self) -> None:  # pywebview shows a transparent window when its page loads
        h = handle(self.window)
        if h and not self.visible:
            u32.ShowWindow(W.HWND(h), SW_HIDE)

    def setup(self) -> None:
        h = handle(self.window)
        if h:
            u32.ShowWindow(W.HWND(h), SW_HIDE)

    def toggle(self) -> None:
        """The tray icon's click. Clicking the icon takes the focus from the open widget first, so its blur has
        already hidden it: that same click must not show it again."""
        if self.visible:
            self.hide()
        elif time.monotonic() - self.hidden_at > WIDGET_REOPEN_S:
            self.show()

    def show(self) -> None:
        h = dress(self.window)
        if not h:
            return
        s, work = scale_of(h), primary_rect(work=True)
        w, hh = round(WIDGET_SIZE[0] * s), round(WIDGET_SIZE[1] * s)
        place(h, work.right - w - round(12 * s), work.bottom - hh - round(12 * s), w, hh)
        bring_forward(h)
        self.visible = True

    def hide(self) -> None:
        h = handle(self.window)
        if h:
            u32.ShowWindow(W.HWND(h), SW_HIDE)
        if self.visible:
            self.hidden_at = time.monotonic()
        self.visible = False


# ---------- the tray icon ----------

class Tray:
    def __init__(self, controls, widget: Widget) -> None:
        self.controls, self.widget = controls, widget
        self.images = {k: face_icon(v) for k, v in COLORS.items()}
        self.look = "on"
        item = pystray.MenuItem
        menu = pystray.Menu(
            item("Kumbha widget", lambda: self.widget.toggle(), default=True),
            pystray.Menu.SEPARATOR,
            item("Kumbha on", lambda: self.controls.set("kumbha", not self.controls.get("kumbha")),
                 checked=lambda _: self.controls.get("kumbha")),
            item("Ravana", lambda: self.controls.set("ravana", not self.controls.get("ravana")),
                 checked=lambda _: self.controls.get("ravana"), enabled=lambda _: self.controls.ravana_possible()),
            item("Ravana in English", lambda: self.controls.set("english", not self.controls.get("english")),
                 checked=lambda _: self.controls.get("english"), enabled=lambda _: self.controls.ravana_possible()),
            item("Start with Windows", lambda: self.controls.set("autostart", not self.controls.get("autostart")),
                 checked=lambda _: self.controls.get("autostart")),
            pystray.Menu.SEPARATOR,
            item(lambda _: self.controls.update_label(),
                 lambda: self.controls.update("install" if self.controls.updater.state == "ready" else "check"),
                 enabled=lambda _: self.controls.updater.state not in ("source", "checking", "downloading", "installing")),
            item("Quit Kumbha", lambda: self.controls.quit()),
        )
        self.icon = pystray.Icon("Kumbha", self.images["on"], "Kumbha", menu)

    def run(self) -> None:
        threading.Thread(target=self.icon.run, name="tray", daemon=True).start()

    def show_look(self, look: str, tip: str) -> None:
        if look != self.look:
            self.look = look
            self.icon.icon = self.images[look]
        self.icon.title = tip[:120]

    def stop(self) -> None:
        try:
            self.icon.stop()
        except Exception:
            pass


def start(base_url: str, controls) -> None:
    """Create the island and the widget, start the tray icon and run the window loop (blocks until Quit)."""
    island = Island(f"{base_url}/island")
    widget = Widget(f"{base_url}/widget")
    tray = Tray(controls, widget)

    def ready() -> None:
        island.setup()
        widget.setup()
        tray.run()
        controls.attach(island=island, widget=widget, tray=tray)
        log.info("Tray, island and widget ready")
        if INSTALLED and autostart_on():  # the shortcut may still start a git checkout: make it start this copy
            threading.Thread(target=set_autostart, args=(True,), name="autostart", daemon=True).start()

    webview.start(ready, gui="edgechromium", private_mode=False, storage_path=str(ROOT / "data" / "webview"))
    tray.stop()
