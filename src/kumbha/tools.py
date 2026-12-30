"""Computer actions Kumbha can take, offered to the model as function calls.

Simple actions run at once: apps, websites, searches, volume, brightness, media keys, windows, screenshots,
lock, timers, system status and phone calls through the paired mobile (Phone Link; contacts in data/contacts.json). Shutdown, restart and sign-out first ask for the password (KUMBHA_PASSWORD in
.env), typed in the card only, never spoken. The check happens here on the PC: the model never sees the
password, and it is never logged or stored.
Nothing here deletes or removes anything, and there is no terminal access yet.
"""

import ctypes
import difflib
import hmac
import json
import logging
import os
import re
import subprocess
import threading
import time
import webbrowser
from ctypes import wintypes
from datetime import datetime, timedelta
from urllib.parse import quote_plus

import comtypes
import keyboard
import psutil
import screen_brightness_control as sbc
from google.genai import types
from pycaw.pycaw import AudioUtilities

from kumbha import ROOT
from kumbha import decide
from kumbha import knowledge as K
from kumbha import screen as S

log = logging.getLogger(__name__)

CONTACTS_FILE = ROOT / "data" / "contacts.json"  # {"Amma": "+91 98765 43210", ...}; only names ever go to the model
PHONE_NUMBER = re.compile(r"^\+?[0-9][0-9 ()-]{5,18}[0-9]$")

CARD_TITLE = "Kumbha"  # the card's window title; window actions never touch it
SHUTDOWN_DELAY_S = 15  # time to say "cancel the shutdown"
VOLUME_STEP, BRIGHTNESS_STEP = 10, 15
SPECIAL_APPS = {"settings": "ms-settings:", "task manager": "taskmgr"}
BROWSER = os.getenv("KUMBHA_BROWSER", "brave").strip().lower() or "brave"  # "the browser" means this one
BROWSER_EXES = {"brave": [r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe",
                          r"%LOCALAPPDATA%\BraveSoftware\Brave-Browser\Application\brave.exe"],
                "chrome": [r"C:\Program Files\Google\Chrome\Application\chrome.exe", r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"],
                "firefox": [r"C:\Program Files\Mozilla Firefox\firefox.exe"],
                "edge": [r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"]}
APP_ALIASES = {"chrome": "google chrome", "vs code": "visual studio code", "vscode": "visual studio code",
               "edge": "microsoft edge", "files": "file explorer", "explorer": "file explorer", "calc": "calculator",
               "browser": BROWSER, "web browser": BROWSER, "the browser": BROWSER, "internet": BROWSER}
BROWSERS = {"brave", "chrome", "msedge", "firefox", "opera", "vivaldi"}  # browser program names
BROWSER_NAMES = {"brave", "chrome", "google chrome", "edge", "microsoft edge", "firefox", "opera", "vivaldi", "", "web", "internet"}
GENERIC_WORDS = re.compile(r"\b(the|browser|app|application|program|software|window)\b")
WEBSITES = {"youtube": "youtube.com", "gmail": "mail.google.com", "google": "google.com", "instagram": "instagram.com",
            "facebook": "facebook.com", "twitter": "x.com", "x": "x.com", "netflix": "netflix.com", "amazon": "amazon.in",
            "flipkart": "flipkart.com", "github": "github.com", "linkedin": "linkedin.com", "wikipedia": "wikipedia.org",
            "chatgpt": "chatgpt.com", "google maps": "maps.google.com", "maps": "maps.google.com", "hotstar": "hotstar.com",
            "prime video": "primevideo.com", "spotify": "open.spotify.com", "reddit": "reddit.com", "gemini": "gemini.google.com",
            "google drive": "drive.google.com", "drive": "drive.google.com", "youtube music": "music.youtube.com"}
SEARCH_URLS = {"google": "https://www.google.com/search?q=", "youtube": "https://www.youtube.com/results?search_query="}
MEDIA_KEYS = {"play_pause": "play/pause media", "next": "next track", "previous": "previous track"}
POWER = {"shutdown": (["shutdown", "/s", "/t", str(SHUTDOWN_DELAY_S)], "Shutting down the computer"),
         "restart": (["shutdown", "/r", "/t", str(SHUTDOWN_DELAY_S)], "Restarting the computer"),
         "sign_out": (["shutdown", "/l"], "Signing out of Windows"),
         "cancel": (["shutdown", "/a"], "Cancelled the shutdown")}
SW_MINIMIZE, SW_MAXIMIZE, SW_RESTORE, WM_CLOSE, GW_OWNER, DWMWA_CLOAKED = 6, 3, 9, 0x0010, 4, 14
GWL_EXSTYLE, WS_EX_TOOLWINDOW, WS_EX_NOACTIVATE = -20, 0x80, 0x08000000
SW_SHOW, HWND_TOPMOST, HWND_NOTOPMOST, SWP_NOMOVE, SWP_NOSIZE, SWP_SHOWWINDOW = 5, -1, -2, 0x2, 0x1, 0x40
VK_MENU, KEYEVENTF_EXTENDEDKEY, KEYEVENTF_KEYUP = 0x12, 0x1, 0x2

user32, kernel32, dwmapi = ctypes.windll.user32, ctypes.windll.kernel32, ctypes.windll.dwmapi
ENUM_PROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT]
user32.SetWindowPos.restype = wintypes.BOOL


def password_ok(typed: str, password: str) -> bool:
    """True if the typed answer is the password (typed only, never spoken). Constant-time compare."""
    if not password or not typed:
        return False
    return hmac.compare_digest(typed.strip().encode(), password.encode())


def start_apps() -> dict[str, tuple[str, str]]:
    """Every app in the Start menu (desktop and Store apps): lowercase name -> (name, AppID)."""
    cmd = "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-StartApps | Select-Object Name, AppID | ConvertTo-Json -Compress"
    out = subprocess.run(["powershell", "-NoProfile", "-Command", cmd], capture_output=True, text=True, encoding="utf-8",
                         errors="replace", timeout=60, creationflags=subprocess.CREATE_NO_WINDOW).stdout
    items = json.loads(out or "[]")
    items = [items] if isinstance(items, dict) else items
    return {i["Name"].lower(): (i["Name"], i["AppID"]) for i in items if i.get("Name") and i.get("AppID")}


def website_for(name: str) -> str | None:
    """'youtube' -> 'youtube.com' for well-known sites people call apps; None otherwise."""
    key = GENERIC_WORDS.sub("", name.lower()).strip()
    return WEBSITES.get(key) or (key if re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+)*\.(com|in|org|net|io|ai|dev|co)", key) else None)


def match_app(name: str, apps: dict) -> str | None:
    q = APP_ALIASES.get(name, name)
    if q in apps:
        return q
    for test in (lambda n: n.startswith(q), lambda n: q in n):
        hits = [n for n in apps if test(n) and not n.startswith("uninstall")]
        if hits:
            return min(hits, key=len)
    close = difflib.get_close_matches(q, list(apps), n=1, cutoff=0.85)  # typos only: 0.6 opened Photos for "photoshop"
    if close:
        return close[0]
    bare = GENERIC_WORDS.sub("", q).strip()  # "brave browser" -> "brave", "calculator app" -> "calculator"
    return match_app(bare, apps) if bare and bare != q else None


def browser_exe() -> str | None:
    """The chosen browser's program, if it's installed (otherwise pages go to the Windows default)."""
    for p in BROWSER_EXES.get(BROWSER, []):
        p = os.path.expandvars(p)
        if os.path.exists(p):
            return p
    return None


def open_url(url: str) -> None:
    exe = browser_exe()
    if exe:
        subprocess.Popen([exe, url])
    else:
        webbrowser.open(url)


OPEN_WAIT_S = 15.0  # how long an app gets to show its window before Kumbha says it didn't open (cold starts are slow)
SPLASH_S = 2.5  # a new window that doesn't carry the app's name counts after this long (splash screens, odd titles)


def show_new_window(before: set[int], hint: str = "", wait_s: float | None = None) -> tuple[int, str, str] | None:
    """Wait for the app's window to appear, bring it to the front and return it; None if none showed up.

    This is the check behind "Done": an app counts as open only when a window for it is really there.
    - a new window whose title or program mentions `hint` counts at once;
    - any other new window counts after SPLASH_S (splash screens, titles without the app's name), except File
      Explorer's, which is what a failed launch opens ("Windows can't find...");
    - a single-instance app that was already running shows the window it had: that counts too."""
    words = [w for w in re.split(r"\W+", hint.lower()) if len(w) > 2]
    named = lambda w: any(x in w[1].lower() or x in w[2] for x in words)
    wait_s = OPEN_WAIT_S if wait_s is None else wait_s
    start = time.monotonic()
    end, first_new = start + wait_s, None
    pick = None
    while time.monotonic() < end:
        wins = windows()
        new = [w for w in wins if w[0] not in before and (w[2] != "explorer" or "explorer" in hint.lower())]
        pick = next((w for w in new if named(w)), None)
        if not pick and new:
            first_new = first_new or time.monotonic()
            if time.monotonic() - first_new > SPLASH_S:
                pick = new[0]
        if not pick and time.monotonic() - start > 2 and words and wins and wins[0][0] in before and named(wins[0]):
            pick = wins[0]  # it was running already and came to the front
        if pick:
            time.sleep(0.4)  # a splash screen may hand over to the real window
            later = [w for w in windows() if w[0] not in before and named(w)]
            pick = later[0] if later else pick
            bring_front(pick[0])
            if pick[2] not in BROWSERS:
                keep_front(pick[0])
            log.debug("Opened and in front after %.1fs: %s (%s)", time.monotonic() - start, pick[1], pick[2])
            return pick
        time.sleep(0.25)
    log.warning("No window for %r after %.0f s", hint, wait_s)
    return None


def windows(include_card: bool = False) -> list[tuple[int, str, str]]:
    """Open app windows, front to back: (handle, title, program), without the Kumbha card unless asked."""
    found = []

    def visit(h, _):
        n = user32.GetWindowTextLengthW(h)
        if not n or not user32.IsWindowVisible(h) or user32.GetWindow(h, GW_OWNER):
            return True
        cloaked = wintypes.DWORD()  # hidden Store apps still count as "visible"
        dwmapi.DwmGetWindowAttribute(h, DWMWA_CLOAKED, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
        if cloaked.value or user32.GetWindowLongW(h, GWL_EXSTYLE) & (WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE):  # overlays, tray tools
            return True
        title = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(h, title, n + 1)
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(h, ctypes.byref(pid))
        try:
            program = psutil.Process(pid.value).name().lower().removesuffix(".exe")
        except psutil.Error:
            program = ""
        if title.value == "Program Manager" or (not include_card and title.value.startswith(CARD_TITLE) and program == "msedge"):
            return True
        found.append((h, title.value, program))
        return True

    user32.EnumWindows(ENUM_PROC(visit), 0)
    return found


def window_pid(h: int) -> int:
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(h, ctypes.byref(pid))
    return pid.value


def own_pids() -> set[int]:
    """Kumbha's process and the programs he runs inside (a terminal, VS Code): closing one of their windows closes
    him too ("close Terminal" once closed the terminal he was running in). Explorer is left out: closing a folder
    window doesn't end the Explorer process, so it can't take him with it."""
    pids = {os.getpid()}
    try:
        pids |= {p.pid for p in psutil.Process().parents() if p.name().lower() != "explorer.exe"}
    except psutil.Error:
        pass
    return pids


def find_window(app: str | None, avoid: set[int] | None = None) -> tuple[int, str, str] | None:
    """The window of `app` (by title or program name), or the front-most window when no app is named. Windows of
    the processes in `avoid` are skipped."""
    wins = [w for w in windows() if window_pid(w[0]) not in avoid] if avoid else windows()
    if not app:
        return wins[0] if wins else None
    q = app.lower().strip()
    if APP_ALIASES.get(q) == BROWSER:  # "the browser"
        q = BROWSER
    for w in wins:  # the program first: "close chrome" isn't the note called "chrome settings"
        if w[2] and (q in w[2] or w[2] in q.replace(" ", "")):
            return w
    for w in wins:
        if q in w[1].lower():
            return w
    close = difflib.get_close_matches(q, [w[2] for w in wins], n=1, cutoff=0.6)
    return next((w for w in wins if close and w[2] == close[0]), None)


def _raise(h: int) -> bool:
    """One attempt to put window `h` in front with focus. Windows only lets the program the person is using hand
    over focus, so: a tap of Alt (counts as input from us), borrow the front window's input queue, and lift the
    window above everything for a moment (a full-screen window like the card otherwise stays on top)."""
    if user32.IsIconic(h):
        user32.ShowWindow(h, SW_RESTORE)
    else:
        user32.ShowWindow(h, SW_SHOW)
    user32.keybd_event(VK_MENU, 0, KEYEVENTF_EXTENDEDKEY, 0)
    user32.keybd_event(VK_MENU, 0, KEYEVENTF_EXTENDEDKEY | KEYEVENTF_KEYUP, 0)
    fg = user32.GetWindowThreadProcessId(user32.GetForegroundWindow(), None)
    me = kernel32.GetCurrentThreadId()
    attached = fg and fg != me and user32.AttachThreadInput(me, fg, True)
    try:
        user32.SetWindowPos(h, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW)
        user32.SetWindowPos(h, HWND_NOTOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW)
        user32.BringWindowToTop(h)
        user32.SetForegroundWindow(h)
        user32.SetActiveWindow(h)
    finally:
        if attached:
            user32.AttachThreadInput(me, fg, False)
    time.sleep(0.15)
    return user32.GetForegroundWindow() == h


def app_window(title: str) -> tuple[int, str, str] | None:
    """A window that clearly belongs to the Start-menu app `title` (strict: no guessing), front-most first.
    Store apps like Calculator live in ApplicationFrameHost, so the window title decides for them."""
    name = title.lower().strip()
    exe = re.sub(r"[^a-z0-9]", "", name)
    for w in windows():
        if w[2] == exe or w[1].lower() == name or w[1].lower().endswith(" - " + name):
            return w
    return None


def card_window() -> int | None:
    """The Kumbha card (its Edge window), if it's open."""
    return next((h for h, title, program in windows(include_card=True)
                 if program == "msedge" and title.startswith(CARD_TITLE)), None)


def keep_front(h: int, checks=(0.5, 1.0)) -> None:
    """Re-raise `h` if another window grabs the focus right after (a browser finishing a page load does).
    Runs in the background; stops as soon as the person clicks elsewhere themselves (we can't tell, so only
    two quick checks)."""
    def watch():
        start = time.monotonic()
        for at in checks:
            time.sleep(max(0.0, at - (time.monotonic() - start)))
            fg = user32.GetForegroundWindow()
            if fg != h and user32.IsWindow(h):
                prog = next((w[2] for w in windows(include_card=True) if w[0] == fg), "")
                if prog in BROWSERS:  # only a browser stealing it back; any other window may be the person's own choice
                    log.debug("Focus taken by %s: bringing the app back", prog)
                    _raise(h)
    threading.Thread(target=watch, daemon=True).start()


def bring_front(h: int) -> bool:
    """Put window `h` in front of everything, the card included. If Windows still refuses, the card steps aside
    (minimizes) so the app is visible; the hotkey brings the card back. True if `h` ended up in front."""
    if _raise(h) or _raise(h):
        return True
    card = card_window()
    if card and card != h:
        log.info("Minimizing the card so the app can be seen")
        user32.ShowWindow(card, SW_MINIMIZE)
        time.sleep(0.2)
    ok = _raise(h)
    if not ok:
        log.warning("Couldn't bring the window to the front")
    return ok


def load_contacts() -> dict[str, str]:
    try:
        data = json.loads(CONTACTS_FILE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}


def find_contact(who: str, contacts: dict[str, str]) -> str | None:
    """A saved name matching `who` closely; a wrong guess would call the wrong person, so matching is strict."""
    q = who.lower().strip()
    names = {n.lower(): n for n in contacts}
    if q in names:
        return names[q]
    close = difflib.get_close_matches(q, list(names), n=1, cutoff=0.8)
    return names[close[0]] if close else None


def speakers():
    try:
        comtypes.CoInitialize()  # pycaw talks to Windows audio through COM, once per thread
    except OSError:
        pass
    return AudioUtilities.GetSpeakers().EndpointVolume


def short(title: str) -> str:
    return title if len(title) <= 40 else title[:37] + "..."


def not_opened(name: str) -> dict:
    """An app was started but no window appeared: say so, never "done"."""
    return failed(f"{name} didn't open: no window appeared after {OPEN_WAIT_S:.0f} seconds. Say it didn't open; "
                  f"don't say it's open.", summary=f"{name} didn't open")


def done(summary: str, **extra) -> dict:
    return {"ok": True, "summary": summary, **extra}


def failed(error: str, **extra) -> dict:
    return {"ok": False, "error": error, **extra}


DECLARATIONS = [types.FunctionDeclaration(name=n, description=d, parameters_json_schema=p) for n, d, p in [
    ("open_app", f"Open an app installed on this PC by its name, e.g. Spotify, Notepad, Settings, Calculator. "
                f"'The browser' or 'a browser' means {BROWSER.title()}.",
     {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]}),
    ("open_website", "Open a website in the browser.",
     {"type": "object", "properties": {"url": {"type": "string", "description": "e.g. youtube.com or a full https URL"}}, "required": ["url"]}),
    ("web_search", "Show a Google search, or YouTube results for videos and music, on screen in the browser (it opens "
                   "the browser itself; don't open it first). To find out an answer to say aloud, use web_lookup instead.",
     {"type": "object", "properties": {"query": {"type": "string"}, "site": {"type": "string", "enum": ["google", "youtube"]}},
      "required": ["query"]}),
    ("set_volume", "Set the speaker volume to a level, or turn it up, down, mute or unmute.",
     {"type": "object", "properties": {"level": {"type": "integer", "description": "0 to 100"},
                                       "change": {"type": "string", "enum": ["up", "down", "mute", "unmute"]}}}),
    ("set_brightness", "Set the screen brightness to a level, or turn it up or down.",
     {"type": "object", "properties": {"level": {"type": "integer", "description": "0 to 100"},
                                       "change": {"type": "string", "enum": ["up", "down"]}}}),
    ("media", "Control music or video playing on the PC.",
     {"type": "object", "properties": {"action": {"type": "string", "enum": list(MEDIA_KEYS)}}, "required": ["action"]}),
    ("window", "Minimize, maximize, restore, switch to (focus) or close an app's window, or show the desktop. "
               "Without an app it acts on the window the person was just using.",
     {"type": "object", "properties": {"action": {"type": "string", "enum": ["minimize", "maximize", "restore", "focus", "close", "show_desktop"]},
                                       "app": {"type": "string", "description": "app or window name, e.g. chrome, spotify"}},
      "required": ["action"]}),
    ("screenshot", "Take a screenshot of the screen (saved in Pictures > Screenshots).", {"type": "object", "properties": {}}),
    ("look_at_screen", "Look at what is on the screen right now and answer a question about it: what's open, what a "
                       "page, message or error says, what something is. Use it whenever the person asks about "
                       "something they see or says 'this', 'here' or 'on my screen'.",
     {"type": "object", "properties": {"question": {"type": "string", "description": "what they want to know, e.g. 'What does this error say?'"}},
      "required": ["question"]}),
    ("lock_pc", "Lock the computer.", {"type": "object", "properties": {}}),
    ("system_status", "Battery, CPU, memory and disk space of this PC.", {"type": "object", "properties": {}}),
    ("set_timer", "Set a timer or reminder; when it ends Kumbha says the message aloud. Give minutes for a duration, "
                  "or at for a clock time.",
     {"type": "object", "properties": {"minutes": {"type": "number", "description": "a duration from now, e.g. 10"},
                                       "at": {"type": "string", "description": "a clock time instead, e.g. '6 PM' or '18:30'"},
                                       "message": {"type": "string", "description": "what to say when it ends, e.g. 'Time to call Mum.'"}},
      "required": ["message"]}),
    ("cancel_timers", "Cancel all timers and reminders.", {"type": "object", "properties": {}}),
    ("phone_call", "Call someone through the person's mobile phone (Windows Phone Link).",
     {"type": "object", "properties": {"who": {"type": "string", "description": "a saved contact's name, or a phone number"}},
      "required": ["who"]}),
    ("save_contact", "Save a contact's phone number for calling later.",
     {"type": "object", "properties": {"name": {"type": "string"}, "number": {"type": "string"}}, "required": ["name", "number"]}),
    ("power", f"Shut down, restart or sign out of the PC (the app asks the person for a password first), or cancel a "
              f"shutdown or restart (within {SHUTDOWN_DELAY_S} seconds).",
     {"type": "object", "properties": {"action": {"type": "string", "enum": list(POWER)}}, "required": ["action"]}),
    # answers, not actions: these only fetch or work something out
    ("calculate", "Work out maths exactly: sums, percentages, multiplication, division, powers, roots, and unit "
                  "conversions written with their factor (5 km in miles: 5*0.621371; 100 F in Celsius: (100-32)*5/9). "
                  "Use it for any arithmetic instead of doing it in your head.",
     {"type": "object", "properties": {"expression": {"type": "string", "description": "e.g. 0.18*2500 or sqrt(144)"}},
      "required": ["expression"]}),
    ("date_info", "The day of the week of any date, how many days until or since it, or the date a number of days "
                  "from today.",
     {"type": "object", "properties": {"date_text": {"type": "string", "description": "e.g. 2026-12-02, 2 December, 15 August 1947, new year"},
                                       "days_from_today": {"type": "integer", "description": "instead of a date: e.g. 10 for ten days from now"}}}),
    ("get_weather", "Live weather now, or the forecast up to 6 days ahead, for a place.",
     {"type": "object", "properties": {"place": {"type": "string", "description": "city; leave empty for the person's home city"},
                                       "days_ahead": {"type": "integer", "description": "0 now/today, 1 tomorrow, up to 6"}}}),
    ("get_news", "Latest news headlines from the internet, overall or about a topic.",
     {"type": "object", "properties": {"topic": {"type": "string", "description": "e.g. cricket, technology, Chennai; empty for top news"}}}),
    ("web_lookup", "Look something up on the internet and get the answer back to say aloud (nothing opens on screen). "
                   "Use it for anything live or recent, or that you aren't sure of: prices, exchange rates, gold rate, "
                   "scores and results, who currently holds a job, latest releases, events and dates after 2024. "
                   "Never for this PC, the person's contacts or anything they told you.",
     {"type": "object", "properties": {"query": {"type": "string", "description": "a short search, e.g. IPL 2026 winner"}},
      "required": ["query"]}),
]]
ANSWER_TOOLS = set(K.PURE)  # the ones that only look something up or work it out


class Tools:
    """The actions, and the password guard for the risky ones.

    say(text) speaks (timers), notify(**event) updates the card, ask_password(what) -> bool asks for the password,
    ask_yes(question) -> bool asks out loud before an action that reaches other people or loses work (decide.risk)."""

    def __init__(self, say=None, notify=None, ask_password=None, ask_yes=None) -> None:
        self.say = say or (lambda text: None)
        self.notify = notify or (lambda **ev: None)
        self.ask_password = ask_password or (lambda what: False)
        self.ask_yes = ask_yes or (lambda question: False)  # nobody to ask: risky actions don't run
        self.declarations = DECLARATIONS
        self.timers: list[threading.Timer] = []
        self.screen_reader: S.ScreenReader | None = None
        self.apps: dict[str, tuple[str, str]] = {}
        self.apps_ready = threading.Event()
        threading.Thread(target=self._load_apps, daemon=True).start()
        self.actions = {"open_app": self.open_app, "open_website": self.open_website, "web_search": self.web_search,
                        "set_volume": self.set_volume, "set_brightness": self.set_brightness, "media": self.media,
                        "window": self.window, "screenshot": self.screenshot, "look_at_screen": self.look_at_screen, "lock_pc": self.lock_pc,
                        "system_status": self.system_status, "set_timer": self.set_timer,
                        "cancel_timers": self.cancel_timers, "phone_call": self.phone_call,
                        "save_contact": self.save_contact, "power": self.power, **K.PURE}

    def _load_apps(self) -> None:
        try:
            self.apps = start_apps()
            log.info("Found %d apps in the Start menu", len(self.apps))
        except Exception:
            log.exception("Could not list the Start menu apps")
        finally:
            self.apps_ready.set()

    @staticmethod
    def guarded(name: str, args: dict) -> str | None:
        """What the person must approve with the password, or None for safe actions."""
        if name == "power" and args.get("action") in POWER and args.get("action") != "cancel":
            return POWER[args["action"]][1]
        return None

    def would_act(self, name: str, args: dict) -> bool:
        """Only ask when the action would really happen: no question for a contact or window that isn't there."""
        if name == "phone_call":
            who = str(args.get("who", "")).strip()
            return bool(PHONE_NUMBER.match(who) or find_contact(who, load_contacts()))
        if name == "window" and args.get("action") == "close":
            return find_window(args.get("app")) is not None
        return True

    def run(self, name: str, args: dict) -> dict:
        fn = self.actions.get(name)
        if fn is None:
            return failed(f"There is no action called {name}.")
        what = self.guarded(name, args)
        if what and not self.ask_password(what):
            log.warning("Action %s refused: no correct password", name)
            return failed("Cancelled: the password was not given or was wrong. Don't retry unless the person asks again.",
                          summary=f"{what}: cancelled")
        if not what and decide.risk(name, args) >= decide.ASK_AT and self.would_act(name, args):
            ask = decide.question(name, args)
            if not self.ask_yes(ask):
                log.info("Action %s %s not confirmed", name, args)
                return failed("Cancelled: the person didn't say yes. Don't retry unless they ask again.",
                              summary=f"{ask.rstrip('?')}: cancelled")
        try:
            result = fn(**args)
        except TypeError as e:  # the model sent arguments this action doesn't take
            result = failed(f"Wrong arguments: {e}")
        except Exception as e:
            log.exception("Action %s failed", name)
            result = failed(f"{type(e).__name__}: {e}")
        log.info("Action %s %s -> %s", name, args, result.get("summary") or result.get("error"))
        return result

    # ---------- apps and the web ----------

    def open_app(self, name: str) -> dict:
        key = name.lower().strip()
        before = {w[0] for w in windows()}
        if key in SPECIAL_APPS:
            os.startfile(SPECIAL_APPS[key])
            if not show_new_window(before, name):
                return not_opened(name)
            return done(f"Opened {name}")
        self.apps_ready.wait(30)
        hit = match_app(key, self.apps)
        if not hit and GENERIC_WORDS.sub("", key).strip() in BROWSER_NAMES and BROWSER != key:  # another browser isn't installed
            log.info("No %s here: opening %s instead", name, BROWSER)
            hit = match_app(BROWSER, self.apps)
        if not hit and website_for(key):  # "open YouTube": a website, not an installed app
            return self.open_website(website_for(key))
        if not hit:
            return failed(f"No app called {name} in the Start menu.", similar=difflib.get_close_matches(key, list(self.apps), n=3, cutoff=0.4))
        title, app_id = self.apps[hit]
        running = app_window(title)
        if running:  # already open (maybe minimized or behind the card): show that window, don't start another
            bring_front(running[0])
            keep_front(running[0])
            return done(f"Opened {title}")
        subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{app_id}"])
        if show_new_window(before, title):
            return done(f"Opened {title}")
        w = app_window(title)  # it may have opened a window that doesn't say so straight away
        if w:
            bring_front(w[0])
            return done(f"Opened {title}")
        return not_opened(title)

    def open_website(self, url: str) -> dict:
        url = url.strip()
        if not re.match(r"https?://", url, re.I):
            url = "https://" + url
        before = {w[0] for w in windows()}
        open_url(url)
        site = re.sub(r"^https?://(www\.)?", "", url, flags=re.I).rstrip("/")  # Python 3.11: no backslash inside f-strings
        self._show_browser(before, site)
        return done(f"Opened {site}")

    def web_search(self, query: str, site: str = "google") -> dict:
        site = site if site in SEARCH_URLS else "google"
        before = {w[0] for w in windows()}
        open_url(SEARCH_URLS[site] + quote_plus(query))
        self._show_browser(before, query)
        return done(f"Searched {site.title()} for {query}")

    def _show_browser(self, before: set[int], hint: str) -> None:
        """A page opened in the browser: bring that browser in front of the card (new window or the running one)."""
        # A new browser window, or (browser already open) a new tab: the browser's title changes to the page.
        # Whichever shows first is brought in front; no fixed waiting.
        words = [w for w in re.split(r"\W+", hint.lower()) if len(w) > 2]
        end = time.monotonic() + 4
        while time.monotonic() < end:
            wins = windows()
            new = [w for w in wins if w[0] not in before]
            tab = next((w for w in wins if w[2] in BROWSERS and any(x in w[1].lower() for x in words)), None)
            if new or tab:
                time.sleep(0.2)  # let the page title settle
                pick = next((w for w in new if any(x in w[1].lower() or x in w[2] for x in words)), None) or tab or new[0]
                bring_front(pick[0])
                return
            time.sleep(0.15)
        w = find_window(BROWSER) or next((w for w in windows() if w[2] in BROWSERS), None)
        if w:
            bring_front(w[0])

    # ---------- sound, screen, media ----------

    def set_volume(self, level: int | None = None, change: str | None = None) -> dict:
        ep = speakers()
        if change in ("mute", "unmute"):
            ep.SetMute(int(change == "mute"), None)
            return done("Muted" if change == "mute" else "Unmuted")
        now = round(ep.GetMasterVolumeLevelScalar() * 100)
        new = int(level) if level is not None else now + {"up": VOLUME_STEP, "down": -VOLUME_STEP}.get(change, 0)
        new = max(0, min(100, new))
        ep.SetMute(0, None)
        ep.SetMasterVolumeLevelScalar(new / 100, None)
        return done(f"Volume {new}%", volume=new)

    def set_brightness(self, level: int | None = None, change: str | None = None) -> dict:
        now = sbc.get_brightness()[0]
        new = int(level) if level is not None else now + {"up": BRIGHTNESS_STEP, "down": -BRIGHTNESS_STEP}.get(change, 0)
        new = max(0, min(100, new))
        sbc.set_brightness(new)
        return done(f"Brightness {new}%", brightness=new)

    def media(self, action: str) -> dict:
        if action not in MEDIA_KEYS:
            return failed(f"Unknown media action {action}.")
        keyboard.send(MEDIA_KEYS[action])
        return done({"play_pause": "Play / pause", "next": "Next track", "previous": "Previous track"}[action])

    # ---------- windows ----------

    def window(self, action: str, app: str | None = None) -> dict:
        if action == "show_desktop":
            keyboard.send("windows+d")
            return done("Showed the desktop")
        hit = find_window(app)
        if hit and action == "close" and window_pid(hit[0]) in (mine := own_pids()):
            # Never close the window Kumbha runs in: another window of that app if one is open, else refuse.
            # With no app named ("close this window") nothing else is picked: that could close the wrong window.
            other = find_window(app, avoid=mine) if app else None
            if not other:
                log.warning("Not closing %r: Kumbha runs in it", hit[1])
                return failed(f"{short(hit[1])} is the window I'm running in: closing it would switch me off. "
                              "Tell the person to use Quit in the tray if they want me off. Don't retry.")
            hit = other
        if not hit:
            return failed(f"No open window for {app}." if app else "No other window is open.")
        h, title, _ = hit
        if action == "minimize":
            user32.ShowWindow(h, SW_MINIMIZE)
        elif action in ("maximize", "restore"):
            user32.ShowWindow(h, SW_MAXIMIZE if action == "maximize" else SW_RESTORE)
            bring_front(h)
        elif action == "focus":
            bring_front(h)
        elif action == "close":  # a normal close: apps still ask about unsaved work
            user32.PostMessageW(h, WM_CLOSE, 0, 0)
        else:
            return failed(f"Unknown window action {action}.")
        verb = {"minimize": "Minimized", "maximize": "Maximized", "restore": "Restored", "focus": "Switched to", "close": "Closed"}[action]
        return done(f"{verb} {short(title)}")

    def screenshot(self) -> dict:
        card = user32.FindWindowW(None, CARD_TITLE)
        if card:  # step the full-screen card aside so the shot shows the screen behind it
            user32.ShowWindow(card, SW_MINIMIZE)
            time.sleep(0.6)
        keyboard.send("windows+print screen")
        time.sleep(1.0)
        if card:
            user32.ShowWindow(card, SW_RESTORE)
        return done("Screenshot saved in Pictures > Screenshots")

    def look_at_screen(self, question: str = "") -> dict:
        if not S.enabled():
            return failed("Looking at the screen is turned off (KUMBHA_SCREEN=off).")
        card = user32.FindWindowW(None, CARD_TITLE)
        if card:  # the full-screen card steps aside so the picture shows what the person sees behind it
            user32.ShowWindow(card, SW_MINIMIZE)
            time.sleep(0.6)
        try:
            jpeg = S.grab()
        finally:
            if card:
                user32.ShowWindow(card, SW_RESTORE)
        if self.screen_reader is None:
            self.screen_reader = S.ScreenReader()
        answer = self.screen_reader.ask(jpeg, question)
        if not answer:
            return failed("Couldn't look at the screen: Gemini couldn't be reached or has no key.")
        return done("Looked at the screen", answer=answer)

    def lock_pc(self) -> dict:
        user32.LockWorkStation()
        return done("Locked the PC")

    def system_status(self) -> dict:
        drive = os.environ.get("SystemDrive", "C:") + "\\"
        info = {"cpu_percent": psutil.cpu_percent(interval=0.3), "memory_percent": psutil.virtual_memory().percent,
                "disk_free_gb": round(psutil.disk_usage(drive).free / 1e9)}
        battery = psutil.sensors_battery()
        if battery:
            info |= {"battery_percent": round(battery.percent), "plugged_in": battery.power_plugged}
        return done("Checked the system", **info)

    # ---------- timers ----------

    def set_timer(self, message: str, minutes: float | None = None, at: str = "") -> dict:
        if at:  # a clock time is worked out here: small models get "minutes until 6 PM" wrong
            minutes = K.minutes_until(at)
            if minutes is None:
                return failed(f"Couldn't read the time {at!r}. Say it like 6:30 PM.")
        if minutes in (None, ""):
            return failed("Give either minutes from now or a clock time.")
        minutes = float(minutes)
        if not 0 < minutes <= 24 * 60:
            return failed("Timers can be from a few seconds up to 24 hours.")
        due = datetime.now() + timedelta(minutes=minutes)
        t = threading.Timer(minutes * 60, self._ring, args=(message,))
        t.daemon = True
        t.start()
        self.timers = [x for x in self.timers if x.is_alive()] + [t]
        return done(f"Reminder at {due:%I:%M %p}".replace(" 0", " "), due=f"{due:%I:%M %p}")

    def _ring(self, message: str) -> None:
        log.info("Timer: %s", message)
        self.notify(type="action", ok=True, text="⏰ " + message)
        self.say(message)

    def cancel_timers(self) -> dict:
        live = [t for t in self.timers if t.is_alive()]
        for t in live:
            t.cancel()
        self.timers = []
        return done(f"Cancelled {len(live)} timer{'s' if len(live) != 1 else ''}")

    # ---------- phone (through Phone Link and the paired mobile) ----------

    def phone_call(self, who: str) -> dict:
        who = who.strip()
        if PHONE_NUMBER.match(who):
            name, number = who, who
        else:
            contacts = load_contacts()
            name = find_contact(who, contacts)
            if not name:
                similar = difflib.get_close_matches(who.lower(), [n.lower() for n in contacts], n=3, cutoff=0.5)
                return failed(f"No saved contact called {who}. They can say: save <name>'s number.", similar=similar)
            number = contacts[name]
        os.startfile("tel:" + re.sub(r"[^\d+]", "", number))  # Phone Link places the call on the paired phone
        return done(f"Calling {name} on your phone")  # the number itself isn't sent back to the model

    def save_contact(self, name: str, number: str) -> dict:
        name, number = name.strip(), number.strip()
        if not name or len(name) > 40:
            return failed("The contact needs a short name.")
        if not PHONE_NUMBER.match(number):
            return failed("That doesn't look like a phone number.")
        contacts = load_contacts()
        contacts[find_contact(name, contacts) or name] = number
        CONTACTS_FILE.parent.mkdir(parents=True, exist_ok=True)
        CONTACTS_FILE.write_text(json.dumps(contacts, indent=2, ensure_ascii=False), encoding="utf-8")
        return done(f"Saved {name}'s number")

    # ---------- power (password first, see guarded) ----------

    def power(self, action: str) -> dict:
        if action not in POWER:
            return failed(f"Unknown power action {action}.")
        cmd, summary = POWER[action]
        r = subprocess.run(cmd, capture_output=True, text=True, creationflags=subprocess.CREATE_NO_WINDOW)
        if r.returncode != 0:
            return failed((r.stderr or r.stdout).strip() or f"shutdown exited with {r.returncode}")
        when = f" in {SHUTDOWN_DELAY_S} seconds" if action in ("shutdown", "restart") else ""
        return done(summary + when)
