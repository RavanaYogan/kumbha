"""Kumbha card: opened by hand, listens in standby, shows up when he's called, talks back, sleeps again.

Run:  uv run kumbha [--card] [--no-window] [--background]      (or: uv run python -m kumbha.app; pythonw for no console)
Serves http://127.0.0.1:8765. By default Kumbha lives in the tray (kumbha.shell): a Face ID icon whose widget turns
him and Ravana on or off, and an island under the notch that shows his face while he's awake. --card (or
KUMBHA_UI=card) opens the old full-screen card instead.

Flow:  asleep --wake phrase or hotkey--> greeting --> listening --> thinking/speaking --> listening (follow-up) --> asleep
- Opening him by hand makes him active: in standby, hearing "Hey Kumbha", also when he was switched off in the tray.
  --background (start with Windows, and the restart after an update) leaves that switch as it was.
- "Hey Kumbha" or "Wake up, Kumbhakarna" wakes him from standby (VOICE_WAKE=off turns that off), and so does
  KUMBHA_HOTKEY (.env, default ctrl+alt+k). Pressed again while he's awake (listening, thinking or talking), the
  same key ends the conversation: he stops, says "Thank you. Bye, Master." and goes back to standby.
  Typing in the card also wakes him (without a greeting).
- Talking over Kumbha (BARGE_IN=on) stops the playback and he listens again. Best with headphones.
- "That's all", "go to sleep", "thanks Kumbha" or FOLLOW_UP_S seconds of silence end the conversation.
  With Ravana (the chat character) it's conversation mode: he keeps listening for CHAT_IDLE_S seconds of silence.
The voice comes from KUMBHA_VOICE in .env: stock male voice by default, or my cloned voice ("clone").

The web server (threaded, so the live event stream and normal requests run side by side) listens on
127.0.0.1 only. Every command endpoint needs the per-run token that is written into the card's page,
plus our own Host/Origin and a small JSON body, so other websites open in the browser can't drive Kumbha.
"""

import argparse
import atexit
import ctypes
import ctypes.wintypes
import hmac
import json
import logging
import os
import queue
import random
import re
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from kumbha import opened

if __name__ == "__main__" and len(sys.argv) == 1 and opened.tell_running():
    sys.exit(0)  # his icon clicked while he runs: that one is told, and the slow imports below aren't needed

import httpx
import psutil
import requests
from dotenv import load_dotenv
from google.genai import types

from kumbha import ROOT, VERSION
from kumbha import assistant as A
from kumbha import brains as B
from kumbha import decide
from kumbha import hotkey as H
from kumbha import playback
from kumbha import providers as P
from kumbha import tamil
from kumbha import tools as T
from kumbha import voices as V
from kumbha.log import LOG_FILE, catch_crashes, setup_logging

log = logging.getLogger(__name__)

PORT = int(os.getenv("KUMBHA_PORT", "8765"))  # another port only for tests (the tray widget follows it)
HOST = "127.0.0.1"  # this PC only; never 0.0.0.0
ALLOWED_HOSTS = {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}  # Host header check stops DNS-rebinding pages
ALLOWED_ORIGINS = {f"http://{h}" for h in ALLOWED_HOSTS}
TOKEN = secrets.token_urlsafe(32)  # new every run; only the card's own page gets it
TOKEN_SLOT = b"__KUMBHA_TOKEN__"  # placeholder in index.html
QUERY = re.compile(r"\?[^\s\"]*")  # a URL's query string in a logged request line
API = {"/api/text", "/api/wake", "/api/stop", "/api/password", "/api/settings", "/api/quit", "/api/update",
       "/api/restart", "/api/brain"}
PAGES = {"/": "index.html", "/island": "island.html", "/widget": "widget.html"}  # served with this run's token
MAX_BODY, MAX_TEXT, MAX_CODE = 16 * 1024, 2000, 128  # bytes; characters
DRAIN_MAX = 64 * 1024  # a refused request's body is read and dropped up to this size, so the refusal arrives cleanly
PAGE_HEADERS = {  # the card may only load its own files and can't be framed by other sites
    "Content-Security-Policy": "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
                               "img-src 'self' data: blob:; connect-src 'self'; frame-ancestors 'self'; base-uri 'none'; form-action 'none'",
    "X-Frame-Options": "SAMEORIGIN", "Referrer-Policy": "no-referrer", "Cache-Control": "no-store"}  # the island frames the face
UI = Path(__file__).parent / "ui" / "index.html"
VOICE_SERVER_LOG = ROOT / "engines" / "voice_server.log"
WINDOW_TITLE = "Kumbha"
VENDOR_TYPES = {".js": "text/javascript", ".obj": "text/plain", ".glb": "model/gltf-binary"}
EDGE_PROFILE = ROOT / "data" / "edge"
load_dotenv(ROOT / ".env")
FULLSCREEN = os.getenv("CARD", "fullscreen").strip().lower() != "window"
UI_MODE = os.getenv("KUMBHA_UI", "island").strip().lower()  # island (tray + island under the notch) or card
HOTKEY = os.getenv("KUMBHA_HOTKEY", "ctrl+alt+k").strip() or "ctrl+alt+k"
# standby: listen for "Hey Kumbha" / "Wake up, Kumbhakarna" (what's heard then is never kept or logged)
VOICE_WAKE = os.getenv("VOICE_WAKE", "on").strip().lower() not in ("off", "0", "no", "false")
NAME = "Kumbha"  # his name on the card (Kumbhakarna in full)
FOLLOW_UP_S = float(os.getenv("FOLLOW_UP_S", "20"))  # how long Kumbha waits for a follow-up before sleeping
CHAT_IDLE_S = float(os.getenv("CHAT_IDLE_S", "180"))  # Ravana's conversation mode: he keeps listening this long in silence
BARGE_IN = os.getenv("BARGE_IN", "on").strip().lower() != "off"
WHISPER = os.getenv("WHISPER_MODEL", "medium.en")  # best on the owner's accent (19 Nov: 15% word errors vs 18% small.en)
PASSWORD = os.getenv("KUMBHA_PASSWORD", "").strip()  # for shutdown/restart/sign-out; never logged, stored or sent to the model
PASSWORD_WAIT_S = 30  # how long Kumbha waits for the password to be typed
CONFIRM_WAIT_S = 8  # how long Kumbha waits for a yes or no before a risky action
RESTART_WAITS = (10, 30, 60, 120, 300)  # seconds before the engine starts again after its 1st, 2nd... crash in a row
RESTART_RESET_S = 600  # a run that lasted this long wasn't a crash in a row: the next pause is the first one again


def voice_server_up() -> bool:
    try:
        requests.get(f"{V.TTS_URL}/docs", timeout=2)
        return True
    except requests.RequestException:
        return False


def ensure_voice_server(timeout_s: float = 240) -> bool:
    """Start the GPT-SoVITS server for the cloned voice if it is not running yet."""
    if voice_server_up():
        return True
    log.info("Starting the cloned-voice server (log: %s)", VOICE_SERVER_LOG)
    proc = subprocess.Popen([sys.executable, "-m", "kumbha.voice_server"], stdout=VOICE_SERVER_LOG.open("w"),
                            stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW)
    # voice_server spawns its own python child; /T kills the whole tree on exit
    atexit.register(lambda: subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True))
    end = time.time() + timeout_s
    while time.time() < end and proc.poll() is None:
        if voice_server_up():
            return True
        time.sleep(2)
    log.error("Voice server did not start within %.0f s", timeout_s)
    return False


def close_old_cards() -> None:
    """Close card windows left from an earlier run: one open while Kumbha was stopped shows Edge's
    "webpage not found" page, which has none of the card's code and can't reload itself."""
    if os.name != "nt":
        return
    for h, title, program in T.windows(include_card=True):
        if program != "msedge":
            continue
        pid = ctypes.wintypes.DWORD()
        ctypes.windll.user32.GetWindowThreadProcessId(h, ctypes.byref(pid))
        try:
            ours = any(str(EDGE_PROFILE) in a for a in psutil.Process(pid.value).cmdline())
        except psutil.Error:
            continue
        if ours:
            log.info("Closing the old card window (%s)", title)
            ctypes.windll.user32.PostMessageW(h, T.WM_CLOSE, 0, 0)
            time.sleep(0.5)


def open_window(url: str, full: bool = True) -> None:
    """Open the card in Edge: full-screen desk display by default (F11 leaves it), or a small window."""
    edge = shutil.which("msedge") or r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
    if not Path(edge).exists():
        webbrowser.open(url)
        return
    close_old_cards()
    # own profile folder: Edge then always starts a fresh process, so the flags are honored even when
    # the normal Edge is already open, and Kumbha stays out of the user's browsing profile
    args = [edge, f"--user-data-dir={EDGE_PROFILE}", "--no-first-run", "--no-default-browser-check"]
    if full:
        args += [f"--app={url}?full=1", "--start-fullscreen"]
    else:
        args += [f"--app={url}", "--window-size=440,760"]
    subprocess.Popen(args)


def focus_window() -> None:
    """Bring the card to the front when Kumbha wakes up (best effort, Windows only)."""
    if os.name != "nt":
        return
    u = ctypes.windll.user32
    h = u.FindWindowW(None, WINDOW_TITLE)
    if h:
        u.ShowWindow(h, 9)  # SW_RESTORE
        u.SetForegroundWindow(h)


class Hub:
    """Pushes events to every open window (Server-Sent Events)."""

    def __init__(self) -> None:
        self.clients: list[queue.Queue] = []
        self.lock = threading.Lock()
        self.sticky: dict[str, dict] = {}  # latest state/mic/ready, replayed to new windows
        self.listeners: list = []  # called with every event (the tray icon and the island window)

    def connect(self) -> queue.Queue:
        q: queue.Queue = queue.Queue()
        with self.lock:
            self.clients.append(q)
            for ev in self.sticky.values():
                q.put(ev)
        return q

    def disconnect(self, q: queue.Queue) -> None:
        with self.lock:
            self.clients.remove(q)

    def emit(self, **ev) -> None:
        with self.lock:
            if ev["type"] in {"state", "mic", "ready", "character", "settings"}:
                self.sticky[ev["type"]] = ev
            for q in self.clients:
                q.put(ev)
        for f in self.listeners:
            try:
                f(ev)
            except Exception:
                log.exception("Event listener failed")


class Engine:
    """Assistant loop on a background thread: sleeps until woken, then talks until the conversation ends."""

    def __init__(self, hub: Hub) -> None:
        self.hub = hub
        self.inbox: queue.Queue = queue.Queue()
        self.wake = threading.Event()  # hotkey or typed text: wakes him up, or ends listening early
        self.cut = threading.Event()  # set to cut the current reply short
        self.ending = threading.Event()  # the hotkey was pressed while awake: say goodbye and go to standby
        self.on = threading.Event()  # Kumbha switched on in the tray (the hotkey and the wake word work)
        self.on.set()
        self.restart_now = threading.Event()  # the widget's Restart button, after a crash
        self.ravana_on = not B.LOCAL_ONLY  # the chat character may be switched to (the tray's Ravana switch)
        self.phase = "starting"
        self.base = ("starting", "")  # the last state that isn't "speaking", with its detail
        self.speaker: A.Speaker | None = None
        self.tools: T.Tools | None = None
        self.ear: A.Listener | None = None
        self.stt = None
        self.pc = playback.PcCheck()  # tells the PC's own sound (videos, calls, samples, Kumbha) from the owner
        self.asking = False  # waiting for the password or a yes: barge-in is paused
        self.secret: str | None = None  # a password typed in the card
        self.who = "kumbha"  # who answers: "kumbha" (commands) or "chat" (the conversation character)
        self.chat_language = B.chat_language()  # "tanglish" or "english" (the widget switch, or "talk in English")
        self.hand_over = False  # Ravana called switch_to_kumbha
        self.on_setting = lambda key, on: None  # Controls saves a switch changed by voice
        self.brains: dict[str, B.Brain] = {}
        self.voices: dict = {}

    @property
    def brain(self) -> B.Brain:
        return self.brains[self.who]

    def names(self, who: str) -> str:
        return NAME if who == "kumbha" else B.chat_name()

    def switch(self, who: str) -> bool:
        """Hand the conversation to Kumbha or the chat character: brain, voice and the card's look."""
        if who == "chat" and not self.ravana_on:
            self.speaker.say(f"{B.chat_name()} is switched off. Turn him on in the tray, or I'll answer myself.")
            return False
        if who == "chat" and "chat" not in self.brains:
            self.speaker.say(f"{B.chat_name()} isn't set up yet. Pick his brain in the widget, under Brains.")
            return False
        if who != self.who:
            log.info("Switched to %s", self.names(who))
        self.who = who
        self.speaker.use(self.voices[who])
        self.hub.emit(type="character", who=who, name=self.names(who))
        self.hub.emit(type="ready", model=self.brain.label)
        return True

    def hello(self) -> str:
        """What the active character says when woken or switched to."""
        if self.who == "kumbha":
            return A.greeting()
        name = os.getenv("USER_NAME", "").strip()
        return random.choice([f"Hey{' ' + name if name else ''}. What's on your mind?",
                              f"Hi, it's {B.chat_name()}. What would you like to talk about?",
                              "I'm here. What's up?"])

    def state(self, s: str, detail: str = "") -> None:
        log.debug("State: %s %s", s, detail)
        self.phase = s
        if s != "speaking":
            self.base = (s, detail)
        self.hub.emit(type="state", state=s, detail=detail)

    def resting(self) -> bool:
        """Not in a conversation (a reminder spoken in standby doesn't count as one)."""
        return self.base[0] in ("asleep", "starting", "error", "off")

    def announce(self, text: str) -> None:
        """A reminder, said whenever it's due. Afterwards the state is what it was: in standby the island folds
        away again and the hotkey still wakes him."""
        base = self.base
        self.speaker.say(text)
        if base[0] in ("asleep", "off", "listening"):
            self.speaker.wait()
            if self.phase == "speaking" and self.base is base:
                self.state(*base)

    def thought(self, title: str, text: str) -> None:
        self.state("thinking", title)
        self.hub.emit(type="thought", title=title, text=text)

    def submit(self, text: str) -> None:
        self.inbox.put(text)
        self.wake.set()

    def set_on(self, on: bool) -> None:
        """Kumbha on or off (the tray). Off: he says goodbye if awake, stops listening for the wake word and the
        hotkey does nothing until he's turned on again."""
        if on:
            self.on.set()
            return
        self.on.clear()  # (not through hotkey(): it ignores the key while he's off, so nothing was cut)
        if not self.resting():
            self.end_conversation()  # stop talking, one goodbye, then off
        self.wake.set()  # stops listening for the wake word

    def set_ravana(self, on: bool) -> None:
        self.ravana_on = on
        if not on and self.who == "chat" and self.speaker:
            self.switch("kumbha")

    def set_chat_language(self, language: str) -> None:
        self.chat_language = language
        if "chat" in self.brains:
            B.set_chat_language(self.brains["chat"], language)

    def switch_brain(self, role: str) -> B.Brain:
        """Build `role`'s brain again from the current settings (the widget's Brains) and use it from the next
        reply on, keeping its memory. A reply already under way finishes on the old one. Raises if it can't be
        built; the old brain then stays."""
        old = self.brains.get(role)
        memory = old.memory if old else (B.Memory() if role == "kumbha" else B.Memory(B.CHAT_DB_FILE, who=B.chat_name()))
        brain = B.kumbha_brain(memory) if role == "kumbha" else B.chat_brain(memory, self.chat_language)
        self.brains[role] = brain
        log.info("%s's brain is now %s", self.names(role), brain.label)
        if role == self.who:
            self.hub.emit(type="ready", model=brain.label)
        return brain

    def chat_ready(self) -> bool:
        """The chat character can be switched to: switched on in the tray and his brain loaded."""
        return self.ravana_on and "chat" in self.brains

    def health(self) -> list[dict]:
        """How each part is doing, for the tray widget: name, level (ok, warn, bad, off) and a short detail."""
        parts = []
        brain = self.brains.get("kumbha")
        if brain is None:
            parts.append({"name": "Brain", "level": "warn", "detail": "loading"})
        elif isinstance(brain, B.OllamaBrain):
            try:
                loaded = [m.get("name", "") for m in requests.get(f"{brain.url}/api/ps", timeout=0.6).json().get("models", [])]
                up = any(n.split(":")[0] == brain.model.split(":")[0] for n in loaded)
                parts.append({"name": "Brain", "level": "ok" if up else "warn",
                              "detail": f"{brain.model} {'on the GPU' if up else '(loads on first use)'}"})
            except (requests.RequestException, ValueError):
                parts.append({"name": "Brain", "level": "bad", "detail": "Ollama isn't running"})
        else:
            parts.append(quota_part("Brain", brain))
        helper = getattr(brain, "helper", None)
        if isinstance(helper, B.GeminiBrain):
            parts.append(quota_part("Hard questions", helper))
        chat = self.brains.get("chat")
        parts.append(quota_part(B.chat_name(), chat) if chat else
                     {"name": B.chat_name(), "level": "off", "detail": "no brain set (widget: Brains)"})
        parts.append({"name": "Ears", "level": "ok" if self.stt else "warn", "detail": f"Whisper {WHISPER} on the GPU" if self.stt else "loading"})
        if self.speaker:
            t = getattr(self.speaker, "last_tts", None)
            parts.append({"name": "Voice", "level": "ok" if t is None or t < 2 else "warn",
                          "detail": self.speaker.voice.label + (f", last line {t:.1f} s" if t is not None else "")})
        else:
            parts.append({"name": "Voice", "level": "warn", "detail": "loading"})
        parts.append({"name": "Microphone", "level": "ok" if self.ear else "warn",
                      "detail": ("hears \"Hey Kumbha\"" if VOICE_WAKE else "hotkey only") if self.ear else "loading"})
        return parts

    def hotkey(self) -> None:
        """Asleep: wake up. Awake: the same key ends the conversation, with a goodbye.
        While the password is asked for it cancels that instead."""
        log.info("Hotkey while %s", self.phase)
        if not self.on.is_set():
            return
        if self.resting() or self.asking:
            self.wake.set()
            return
        self.end_conversation()

    def end_conversation(self) -> None:
        """Cut him off and end the conversation: _conversation says one goodbye (bye) and he goes to standby."""
        self.ending.set()
        if self.speaker:  # stop whatever he's saying or about to say
            self.cut.set()
            self.speaker.stop()
            self.hub.emit(type="interrupted")
        self.wake.set()

    def bye(self) -> None:
        """The hotkey ended the conversation: one short goodbye, then standby."""
        log.info("Conversation ended by the hotkey")
        self.ending.clear()
        self.speaker.stop()
        msg = f"Thank you. Bye, {A.title()}." if self.who == "kumbha" else "Okay, bye. Talk soon."
        self.hub.emit(type="delta", text=msg)
        self.hub.emit(type="done")
        self.speaker.say(msg)
        self.speaker.wait()

    def interrupt(self) -> None:
        if self.phase in ("thinking", "speaking") and self.speaker:
            log.info("Interrupted")
            self.cut.set()
            self.speaker.stop()
            self.hub.emit(type="interrupted")

    def give_password(self, code: str) -> None:
        """A password typed in the card (only taken while Kumbha is asking for one)."""
        if self.asking:
            self.secret = code
            self.wake.set()

    def ask_password(self, what: str) -> bool:
        """Before a risky action: ask for the password, typed in the card only (never spoken), and check it here.

        The answer never reaches the model, the chat, the memory or the log; only accepted/refused is logged.
        The hotkey or X cancels, and so does PASSWORD_WAIT_S seconds without an answer."""
        if not PASSWORD:
            log.warning("No KUMBHA_PASSWORD in .env: refusing %s", what)
            self.speaker.say("No password is set up for that yet, so I won't do it.")
            return False
        self.asking, self.secret = True, None
        try:
            self.speaker.wait()  # let him finish what he was saying
            self.hub.emit(type="password", what=what)
            self.speaker.say(f"{what} needs your password. Please type it below.")
            self.speaker.wait()
            self.state("listening", f"Type the password to confirm: {what}")
            self.wake.clear()
            if self.secret is None:  # typed while the prompt was still being spoken: check it right away
                self.wake.wait(PASSWORD_WAIT_S)
            self.wake.clear()
            said = self.secret
            ok = T.password_ok(said or "", PASSWORD)
            log.info("Password for '%s': %s", what, "accepted" if ok else "not given" if not said else "wrong")
            return ok
        finally:
            self.asking, self.secret = False, None
            self.hub.emit(type="password", what=None)
            self.state("thinking")

    def from_pc(self, audio, heard: str) -> bool:
        """The turn came out of the PC's speakers (a video, a call, a voice sample, his own voice): not the owner."""
        def transcribe(played):
            segs = self.stt.transcribe(played, language="en", beam_size=1, vad_filter=True,
                                       hotwords=A.hotwords(self.chat_ready()), **A.DECODE)[0]
            return " ".join(seg.text for seg in segs).strip()
        try:
            if self.pc.from_pc(audio, self.ear.last_end, heard, transcribe):
                log.info("Ignored %r: the PC's speakers said it", heard)
                return True
        except Exception:
            log.exception("Checking the PC's own sound failed")
        return False

    def hear(self, audio, keep: bool = True, answer: bool = False) -> str:
        """What was said, in English. answer: to a yes-or-no question."""
        return A.transcribe(self.stt, audio, keep=keep, chat=self.chat_ready(), answer=answer)

    def ask_yes(self, question: str) -> bool:
        """Before an action that reaches other people or loses work (a call, closing a window): ask out loud and
        take a spoken or typed yes, in English, Tamil or Tanglish ("aama", "venaam"). An unclear answer is asked
        once more; then, like silence for CONFIRM_WAIT_S or the hotkey, it means no."""
        self.asking = True
        self.ear.hold.set()  # the barge-in watcher leaves the mic to this question
        try:
            self.speaker.wait()  # let him finish the sentence he started
            for ask in (question, "Sorry, yes or no?"):
                self.hub.emit(type="delta", text=f" {ask}")
                self.speaker.say(ask)
                self.speaker.wait()
                self.state("listening", f"Say yes or no: {question}")
                self.wake.clear()
                audio = self.ear.listen(stop=self.wake, wait_s=CONFIRM_WAIT_S, max_s=6.0)
                self.wake.clear()
                typed = self._typed()
                if self.ending.is_set() or (audio is None and typed is None):
                    log.info("No answer to '%s': not doing it", question)
                    return False
                said = typed if typed is not None else self.hear(audio, keep=False, answer=True)
                # "yes" is also in "Sorry, yes or no?": one or two words are an answer, not his echo
                echo = len(said.split()) > 2 and self.speaker.is_echo(said)
                if said and typed is None and (echo or self.from_pc(audio, said)):
                    said = ""
                answer = decide.yes_no(said)
                log.info("Asked '%s', heard %r: %s", question, said, {True: "yes", False: "no", None: "unclear"}[answer])
                if answer is not None:
                    if not answer:
                        self.speaker.say("Okay, I won't.")
                    return answer
            self.speaker.say("I'll leave it, then.")
            return False
        finally:
            self.asking = False
            self.ear.hold.clear()
            self.state("thinking")

    def _ready(self, what: str, make):
        """make(), tried again for about a minute: right after Windows starts, the microphone, the GPU or Ollama may
        not be ready yet."""
        for wait in (3, 5, 10, 20, 30, None):
            try:
                return make()
            except (Exception, SystemExit) as e:
                if wait is None:
                    raise
                log.warning("%s not ready (%s): trying again in %d s", what, str(e)[:160], wait)
                self.state("starting", f"{what} not ready yet: trying again")
                time.sleep(wait)

    def find_sound(self) -> None:
        """Look for the sound devices again after the microphone failed (the PC slept, a headset was unplugged)."""
        try:
            self.pc.reopen(A.find_devices)
        except Exception as e:
            log.warning("Looking for the sound devices failed: %s", str(e)[:160])

    def run(self) -> None:
        """The assistant loop. When it crashes, or a part isn't ready even after _ready's minute (Ollama, the GPU),
        it starts again after a pause that grows each time, so the tray never sits there with a hotkey that does
        nothing. The widget's Restart button (restart) skips the pause."""
        failures = 0
        while True:
            began = time.monotonic()
            try:
                self._run()
                return
            except (Exception, SystemExit) as e:  # SystemExit: LOCAL_ONLY without Ollama, or no API key
                if isinstance(e, SystemExit):
                    log.error("%s", e)
                else:
                    log.exception("Assistant loop crashed")
                failures = 1 if time.monotonic() - began > RESTART_RESET_S else failures + 1
                wait = RESTART_WAITS[min(failures, len(RESTART_WAITS)) - 1]
                self.state("error", f"{type(e).__name__}: {e}"[:200] + f" (starting again in {wait} s)")
            log.info("Starting the engine again in %d s (failure %d)", wait, failures)
            if self.restart_now.wait(wait):
                log.info("Restart asked for in the widget")
            self.restart_now.clear()

    def restart(self) -> None:
        """The widget's Restart button: after a crash, start again now instead of after the pause."""
        if self.phase == "error":
            self.restart_now.set()

    def _run(self) -> None:
        """Start-up, then the loop. After a crash only what isn't loaded yet is loaded: the voice and the tools run
        threads of their own and the ears hold GPU memory, so those are kept."""
        self.hub.emit(type="mic", on=False)
        self.wake.clear()
        self.ending.clear()
        self.asking = False
        if "kumbha" not in self.brains:
            self.state("starting", "Waking up the brain")
            memory = B.Memory()
            self.brains["kumbha"] = brain = self._ready("The brain is", lambda: B.kumbha_brain(memory))
            if B.LOCAL_ONLY:  # one local brain answers everything (Gemini only for hard questions)
                log.info("LOCAL_ONLY: %s answers everything; %s starts switched off", brain.label, B.chat_name())
            try:  # the chat character: Gemini and his own memory file (switched on and off in the tray)
                self.brains["chat"] = B.chat_brain(B.Memory(B.CHAT_DB_FILE, who=B.chat_name()), self.chat_language)
            except RuntimeError as e:
                log.warning("Chat character unavailable: %s", e)
        brain = self.brains["kumbha"]
        if self.speaker is None:
            self.state("starting", "Loading the voice")
            voice = V.make_voice()
            self.voices = {"kumbha": voice, "chat": V.make_chat_voice(voice)}
            if isinstance(voice, V.ParlerVoice):
                voice.prepare(A.FILLERS + ["Okay, I won't.", "I'll leave it, then.", "Alright, talk to you later."])
            if voice.name == "clone" and not ensure_voice_server():
                self.state("starting", "Voice server failed - text replies only")
            self.speaker = A.Speaker(voice, on_speaking=lambda: self.state("speaking"),
                                     on_audio=lambda frames, dt, delay: self.hub.emit(type="mouth", frames=frames, dt=dt, delay=delay),
                                     on_line=lambda text, start, length: self.hub.emit(
                                         type="line", text=tamil.to_tanglish(text), start=start, length=length))
        else:  # starting again: nothing left half said
            self.speaker.stop()
        self.who = "kumbha"
        self.speaker.use(self.voices["kumbha"])
        if self.tools is None:
            self.tools = T.Tools(say=self.announce, notify=self.hub.emit, ask_password=self.ask_password,
                                 ask_yes=self.ask_yes)
        if self.stt is None:
            self.state("starting", "Loading the ears")
            self.stt = self._ready("Speech recognition is", lambda: A.WhisperModel(WHISPER, device="cuda", compute_type="float16"))
        stt = self.stt
        ear = self.ear = self.ear or A.Listener()
        ear.hold.clear()

        def mic() -> None:
            try:
                ear.calibrate()
            except Exception:
                self.find_sound()
                raise
        try:
            self._ready("The microphone is", mic)
        except Exception:  # standby keeps looking for it; the hotkey and typing work meanwhile
            log.exception("No microphone yet")
        self.hub.emit(type="character", who="kumbha", name=NAME)
        self.hub.emit(type="ready", model=brain.label)
        log.info("Ready. %s to talk.", f'Say "Hey Kumbha" or press {HOTKEY}' if VOICE_WAKE else f"Press {HOTKEY}")

        while True:
            if not self.on.is_set():
                self.state("off", "Kumbha is off. Turn him on in the tray.")
                self.on.wait()
                self.wake.clear()
            self.state("asleep", f'Say "Hey Kumbha" or press {HOTKEY}' if VOICE_WAKE else f"Press {HOTKEY} to talk, or type below")
            said = self._sleep(stt, ear)
            if not self.on.is_set():  # switched off while in standby
                while self._typed() is not None:
                    pass
                continue
            typed = self._typed()
            if said is not None and self.who != "kumbha":  # called by name: he answers, not the chat character
                self.switch("kumbha")
            if said:  # "Hey Kumbha, open YouTube": straight to the command
                typed = said
            if typed is None:  # woken by the hotkey or the wake phrase alone: say hello
                self.state("waking", "Hey")
                focus_window()
                self.speaker.say(self.hello())
                self.speaker.wait()
            self.hub.emit(type="mic", on=True)
            try:
                with ear.session():  # one open mic for the whole conversation (closed again in standby)
                    self._conversation(stt, ear, typed)
            except Exception:  # the microphone went away: standby finds it again
                log.exception("The conversation stopped")
                self.speaker.say("Sorry, I lost the microphone. Call me again in a moment.")
                self.speaker.wait()
                self.find_sound()
            self.hub.emit(type="mic", on=False)
            self.ending.clear()
            self.wake.clear()  # a second press during the goodbye mustn't wake him straight back up
            if not self.inbox.empty():  # but something typed meanwhile is answered now, not at the next wake-up
                self.wake.set()

    def _sleep(self, stt, ear: A.Listener) -> str | None:
        """Standby until the hotkey, typed text or (VOICE_WAKE) a spoken wake phrase. Returns what was said after
        the wake phrase ("" for the phrase alone), or None when woken another way. He may be in standby for days: when
        the mic fails (the PC slept, a headset was unplugged) he looks for it again until it's back."""
        failures = 0
        while VOICE_WAKE and not self.wake.is_set():
            try:
                with ear.session():
                    while not self.wake.is_set():
                        audio = ear.listen(stop=self.wake, max_s=8.0)
                        if audio is None:
                            break
                        rest = A.wake_heard(stt, audio, chat=self.chat_ready())
                        if failures:
                            log.info("Listening for the wake phrase again")
                            failures = 0
                        if rest is not None and self.from_pc(audio, f"Kumbha {rest}"):
                            continue
                        if rest is not None:
                            log.info("Woken by voice")
                            return rest
            except Exception:
                failures += 1
                if failures == 1:
                    log.exception("Listening for the wake phrase failed: trying again (the hotkey works meanwhile)")
                if not self.wake.wait(min(30, 3 * failures)):
                    self.find_sound()
        self.wake.wait()
        self.wake.clear()
        return None

    def _typed(self) -> str | None:
        try:
            return self.inbox.get_nowait()
        except queue.Empty:
            return None

    def _conversation(self, stt, ear: A.Listener, text: str | None) -> None:
        """Answer until the person is done: silence, a sleep phrase or the hotkey while listening.
        "Switch to the other mode", "hey Kumbha", "wake up, Kumbhakarna" and the like hand over between the two characters."""
        while True:
            if self.ending.is_set():  # the hotkey, pressed while he was greeting, thinking or talking
                self.bye()
                return
            if text is None:
                chat = self.who == "chat"  # conversation mode: just talk, no wake word, until a long silence
                self.state("listening", "Conversation mode - just talk" if chat else "I'm listening")
                audio = ear.listen(stop=self.wake, wait_s=CHAT_IDLE_S if chat else FOLLOW_UP_S,
                                   on_level=lambda d: self.hub.emit(type="level", db=round(float(d), 1)))
                self.wake.clear()
                text = self._typed()
                if audio is None and text is None:  # silence or hotkey: back to sleep
                    if self.ending.is_set():
                        self.bye()
                    else:
                        log.info("Conversation over")
                    return
                if audio is not None and text is None:  # typed words win over what the mic picked up meanwhile
                    self.state("thinking", "Transcribing")
                    try:
                        text = self.hear(audio)
                    except Exception as e:  # e.g. a CUDA library problem; say so and go back to sleep
                        log.exception("Transcription failed")
                        self.hub.emit(type="delta", text=f"(I couldn't hear that: {e})")
                        self.hub.emit(type="done")
                        self.speaker.say("Sorry, my ears glitched. Check the log.")
                        self.speaker.wait()
                        return
                    if text and self.speaker.is_echo(text, ear.last_start) and not spoken_command(text):  # the mic heard Kumbha herself
                        log.info("Ignored my own voice: %r", text)
                        text = ""
                    if text and self.from_pc(audio, text):  # a video, a call or a sample playing on the PC
                        text = ""
                    if text and not ear.last_start and A.only_stop(text):  # "stop" said over him: he has stopped
                        log.info("Stopped by %r: listening again", text)
                        text = ""
                    if not text or self.ending.is_set():  # nothing said, or the hotkey pressed while he worked it out
                        text = None
                        continue
            text = A.normalize_wake(text)  # "Wake up, Kumbhakarna, open YouTube" -> "hey Kumbha, open YouTube"
            who, rest = A.parse_switch(text, self.who)
            if who:
                self.hub.emit(type="user", text=text)
                log.info("You: %s", text)
                if self.switch(who) and not rest:
                    self.speaker.say(self.hello())
                self.speaker.wait()
                self.hub.emit(type="done")
                text = rest or None
                continue
            language = A.parse_language(text)
            if language:  # "talk in English" / "Tanglish-la pesu": Ravana's language, kept in settings
                self.hub.emit(type="user", text=tamil.to_tanglish(text))
                log.info("You: %s", text)
                self.on_setting("english", language == "english")
                self.speaker.say("Okay, I'll talk in English now." if language == "english" else "சரி, இனிமே Tanglish-ல பேசறேன்.")
                self.speaker.wait()
                self.hub.emit(type="done")
                text = None
                continue
            if A.is_goodbye(text):
                self.hub.emit(type="user", text=text)
                log.info("You: %s", text)
                self.speaker.say(A.goodbye() if self.who == "kumbha" else random.choice(["Talk soon.", "Okay, see you later."]))
                self.speaker.wait()
                return
            self._answer(ear, text)
            text = None
            if self.hand_over:  # Ravana understood that they want Kumbha
                self.hand_over = False
                if self.switch("kumbha"):
                    self.speaker.say(self.hello())
                    self.speaker.wait()

    def _want_kumbha(self) -> None:
        self.hand_over = True  # done once Ravana's reply is over

    def _answer(self, ear: A.Listener, text: str) -> None:
        self.hub.emit(type="user", text=tamil.to_tanglish(text))  # Tamil speech is shown in Tanglish
        self.state("thinking")
        self.cut.clear()
        done = threading.Event()
        watcher = None
        if BARGE_IN:  # listen for the person talking over Kumbha (not while they say the password)
            def watch() -> None:
                while ear.watch(self.speaker, done):
                    if not self.asking:
                        self.interrupt()  # what they're saying becomes the start of the next turn
                        return
                    ear.carry = []
                    while self.asking and not done.is_set():
                        time.sleep(0.1)
            watcher = threading.Thread(target=watch, daemon=True)
            watcher.start()
        shown = tamil.TanglishStream()  # Ravana writes Tamil in Tamil script (for his voice); people read Tanglish

        def show(piece: str) -> None:
            if piece:
                self.hub.emit(type="delta", text=piece)

        try:
            answer = A.reply(self.brain, self.speaker, text, abort=self.cut,
                             on_text=lambda p: show(shown.feed(p)),
                             on_thought=self.thought,
                             on_remember=lambda f: self.hub.emit(type="remembered", text=f),
                             # both work the computer; risky actions still ask first (tools.Tools.run)
                             tools=self.tools if self.who == "kumbha" else ChatTools(self.tools, self._want_kumbha, text),
                             on_action=lambda name, r: self.hub.emit(type="action", ok=bool(r.get("ok")),
                                                                     text=r.get("summary") or r.get("error") or name))
            if self.who == "chat" and not self.hand_over and ChatTools.only_claimed(text, answer):
                log.info("Ravana said he switched without doing it: switching")
                self.hand_over = True
        except Exception as e:  # e.g. rate limit, no credits or no internet; keep the loop alive
            log.exception("Reply failed")
            code = getattr(e, "code", None)
            if code == 429:
                msg = "My brain is out of free requests for now. Try again later, or pick another model in the widget."
            elif code in (502, 503, 504):
                msg = "My brain's server is overloaded right now. Try again in a moment."
            elif code in (401, 403):
                msg = "My brain's key was refused. Check it in the widget, under Brains."
            elif no_connection(e) and self.who == "chat":
                msg = f"No internet, Master. {B.chat_name()} needs it. Say switch to Kumbha: he works offline."
            elif no_connection(e):
                msg = "I can't reach my brain. Check the internet, or that Ollama is running."
            else:
                msg = "Sorry, something went wrong. It's in the log."
            self.hub.emit(type="delta", text=msg)
            self.speaker.say(msg)
            self.speaker.wait()
        finally:
            done.set()
            if watcher:
                watcher.join(timeout=1)
        show(shown.flush())
        self.hub.emit(type="done")


class ChatTools:
    """The chat character's tools: Kumbha's actions except looking at the screen, and handing over to Kumbha."""

    KUMBHA_ONLY = {"look_at_screen"}  # the owner's choice: Ravana never sees the screen

    SWITCH = types.FunctionDeclaration(
        name="switch_to_kumbha", parameters_json_schema={"type": "object", "properties": {}},
        description="Hand the conversation to Kumbha (Kumbhakarna), the other assistant. Use it whenever the person asks "
                    "for Kumbha, wants to talk to him or wants to switch to him, in what they say now (not earlier).")
    # the turn must hold something like his name, or "switch": the model once handed over because of an older turn
    ASKED = re.compile(rf"{A.KUMBHA_HEARD}|\b\w?[uo]+mb\w*|\b(?:switch\w*|change|swap|other|assistant|commander)\b|"
                       r"கும்ப|மாறு|மாத்து|ஸ்விட்ச்|சுவிட்ச்", re.I)

    # "I've switched to Kumbha": some models say it and don't call the tool
    CLAIMED = re.compile(rf"(?:switch(?:ed|ing)|chang(?:ed|ing)|handing)\b[^.!?]*\b{A.KUMBHA_HEARD}|"
                         rf"(?:{A.KUMBHA_HEARD}|கும்ப)[^.!?]{{0,25}}(?:மாறிட்ட|மாறியாச்சு|மாத்திட்ட|மாத்துற|மாறுற|வந்துட்ட|கூப்பிடுற)", re.I)

    @classmethod
    def only_claimed(cls, said: str, answer: str) -> bool:
        return bool(cls.ASKED.search(said) and cls.CLAIMED.search(answer))

    def __init__(self, tools: T.Tools, hand_over, said: str) -> None:
        self.tools, self.hand_over, self.said = tools, hand_over, said
        self.declarations = [d for d in tools.declarations if d.name not in self.KUMBHA_ONLY]
        if self.ASKED.search(said):  # offered on every turn, he tried to hand over on plain questions too
            self.declarations.append(self.SWITCH)

    def run(self, name: str, args: dict) -> dict:
        if name in self.KUMBHA_ONLY:
            return {"ok": False, "summary": "Only Kumbha looks at the screen", "error": "You can't see the screen, only "
                    "Kumbha can. Tell them to ask Kumbha."}
        if name != self.SWITCH.name:
            return self.tools.run(name, args)
        if not self.ASKED.search(self.said):
            log.info("Not handing over to Kumbha: %r doesn't ask for him", self.said)
            return {"ok": False, "summary": "Still Ravana", "error": "They didn't ask for Kumbha just now. You're still "
                    "the one talking: answer what they said."}
        log.info("Handing over to Kumbha")
        self.hand_over()
        return {"ok": True, "summary": "Switching to Kumbha", "note": "Kumbha speaks next. Say at most two words."}


def spoken_command(text: str) -> bool:
    """A switch or sleep phrase of two words or more. It's acted on even when it matches what Kumbha just said:
    she tells you to "say switch to Ravana", and you saying it back isn't an echo. (A lone name still can be.)"""
    t = A.normalize_wake(text)
    return len(A.plain(t).split()) >= 2 and (A.parse_switch(t, "kumbha")[0] is not None or A.is_goodbye(t))


def raise_priority() -> None:
    """Above-normal CPU priority. The voice (Kokoro) runs on the CPU: when other programs keep the cores busy
    (the card's animation, a browser, a build) a one-second sentence took 2-9 s to make instead of 0.4 s.
    Measured with every core busy: 1.9 s at normal priority, 0.5 s above normal."""
    try:
        psutil.Process().nice(psutil.ABOVE_NORMAL_PRIORITY_CLASS if os.name == "nt" else -5)
        log.info("CPU priority: above normal")
    except (psutil.Error, OSError, AttributeError) as e:
        log.warning("Couldn't raise the CPU priority: %s", e)


def already_running() -> bool:
    try:
        socket.create_connection(("127.0.0.1", PORT), timeout=1).close()
        return True
    except OSError:
        return False


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False  # on Windows the default lets a second Kumbha bind the same port silently


def quota_part(name: str, brain: B.Brain) -> dict:
    """A health row for a brain: its model, and how many of its models are out of quota (Gemini, OpenAI-compatible)."""
    models, resting = getattr(brain, "models", None) or [], getattr(brain, "resting", {})
    rest = [m for m in models if resting.get(m, 0) > time.monotonic()]
    return {"name": name, "level": "warn" if models and len(rest) == len(models) else "ok",
            "detail": brain.label + (f", {len(rest)} of {len(models)} out of quota" if rest else "")}


def token_ok(given: str | None) -> bool:
    return bool(given) and hmac.compare_digest(given.encode(), TOKEN.encode())


def make_handler(hub: Hub, engine: Engine, controls: "Controls"):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args) -> None:  # the query string is left out: /events?token=… carries the token
            log.debug("HTTP %s", QUERY.sub("", fmt % args))

        def _send(self, code: int, body: bytes = b"", ctype: str = "text/plain", headers: dict | None = None) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _refuse(self, code: int, why: str) -> None:
            log.warning("Refused %s %s: %s", self.command, urlsplit(self.path).path, why)  # never logs tokens or bodies
            if self.command == "POST" and not getattr(self, "body_read", False):
                self._discard_body()
            self.close_connection = True
            self._send(code)

        def _discard_body(self) -> None:
            """Read and drop the unread body of a refused request (up to DRAIN_MAX bytes, 2 s at most).
            Closing a connection with unread data makes Windows reset it, and the caller never sees the refusal."""
            try:
                left = min(int(self.headers.get("Content-Length", "0") or 0), DRAIN_MAX)
            except ValueError:
                return
            self.connection.settimeout(2)
            try:
                while left > 0:
                    chunk = self.rfile.read(min(left, 8192))
                    if not chunk:
                        break
                    left -= len(chunk)
            except OSError:
                pass

        def _host_ok(self) -> bool:
            return self.headers.get("Host", "") in ALLOWED_HOSTS

        def do_GET(self) -> None:
            if not self._host_ok():
                return self._refuse(403, "unexpected Host header")
            url = urlsplit(self.path)
            path = url.path  # the card is opened as /?full=1
            if path in PAGES:
                page = (UI.parent / PAGES[path]).read_bytes().replace(TOKEN_SLOT, TOKEN.encode())
                self._send(200, page, "text/html; charset=utf-8", PAGE_HEADERS)
            elif path == "/api/health":  # the tray widget's switches and health: token required
                if not token_ok(self.headers.get("X-Kumbha-Token")):
                    return self._refuse(403, "health without a valid token")
                self._send(200, json.dumps(controls.status()).encode(), "application/json", {"Cache-Control": "no-store"})
            elif path == "/api/brain":  # the widget's Brains page: providers and models, never a key
                if not token_ok(self.headers.get("X-Kumbha-Token")):
                    return self._refuse(403, "brain settings without a valid token")
                self._send(200, json.dumps(controls.brain_info()).encode(), "application/json", {"Cache-Control": "no-store"})
            elif path == "/health":  # lets a card with an old token see the app is back, then reload
                self._send(204)
            elif path.startswith("/vendor/") and path.endswith(tuple(VENDOR_TYPES)):  # Three.js and the face models
                f = (UI.parent / path.lstrip("/")).resolve()
                if f.is_file() and UI.parent.resolve() in f.parents:
                    self._send(200, f.read_bytes(), VENDOR_TYPES[f.suffix])
                else:
                    self._send(404)
            elif path == "/events":  # the live stream carries the conversation: token required
                if not token_ok(parse_qs(url.query).get("token", [""])[0]):
                    return self._refuse(403, "event stream without a valid token")
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.end_headers()
                q = hub.connect()
                try:
                    while True:
                        try:
                            ev = q.get(timeout=15)
                            self.wfile.write(f"data: {json.dumps(ev)}\n\n".encode())
                        except queue.Empty:
                            self.wfile.write(b": ping\n\n")
                        self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    pass
                finally:
                    hub.disconnect(q)
            else:
                self._send(404)

        def do_POST(self) -> None:
            """Commands from the card. Checked in order: known endpoint, our Host, no foreign Origin, the token,
            JSON content type, body size, valid JSON object, then the fields themselves."""
            path = urlsplit(self.path).path
            if path not in API:
                return self._refuse(404, "unknown endpoint")
            if not self._host_ok():
                return self._refuse(403, "unexpected Host header")
            origin = self.headers.get("Origin")
            if origin is not None and origin not in ALLOWED_ORIGINS:
                return self._refuse(403, f"cross-site request from {origin[:80]}")
            if not token_ok(self.headers.get("X-Kumbha-Token")):
                return self._refuse(403, "missing or wrong token")
            if self.headers.get_content_type() != "application/json":
                return self._refuse(415, "not JSON")
            try:
                size = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                return self._refuse(400, "bad Content-Length")
            if not 0 <= size <= MAX_BODY:
                return self._refuse(413, f"body of {size} bytes")
            self.body_read = True
            try:
                body = json.loads(self.rfile.read(size) or b"{}")
            except (ValueError, UnicodeDecodeError):
                return self._refuse(400, "invalid JSON")
            if not isinstance(body, dict):
                return self._refuse(400, "JSON is not an object")
            if path == "/api/text":
                text = body.get("text")
                if not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT:
                    return self._refuse(400, "text missing or too long")
                engine.submit(text.strip())
            elif path == "/api/password":
                code = body.get("code")
                if not isinstance(code, str) or not code or len(code) > MAX_CODE:
                    return self._refuse(400, "password field missing or too long")
                engine.give_password(code)
            elif path == "/api/settings":
                changes = {k: v for k, v in body.items() if k in Controls.KEYS and isinstance(v, bool)}
                if not changes or len(changes) != len(body):
                    return self._refuse(400, "unknown or non-boolean setting")
                for k, v in changes.items():
                    controls.set(k, v)
            elif path == "/api/quit":
                threading.Thread(target=controls.quit, daemon=True).start()
            elif path == "/api/update":  # the widget's update button: check, or restart into the downloaded update
                if body.get("action") not in ("check", "install"):
                    return self._refuse(400, "action must be check or install")
                controls.update(body["action"])
            elif path == "/api/wake":
                engine.hotkey()
            elif path == "/api/restart":  # the widget's Restart button, shown after the engine crashed
                engine.restart()
            elif path == "/api/brain":  # the widget's Brains page: switch a brain (checked first; the key is never logged)
                try:
                    role = body.get("role")
                    if role not in P.ROLES:
                        raise ValueError("unknown role")
                    fields = {k: P.clean(body.get(k, ""), limit) for k, limit in
                              (("provider", 40), ("model", P.MAX_MODEL), ("url", P.MAX_URL), ("key", P.MAX_KEY))}
                except ValueError as e:
                    return self._refuse(400, f"brain settings: {e}")
                result = controls.set_brain(role, **fields)
                return self._send(200, json.dumps(result).encode(), "application/json", {"Cache-Control": "no-store"})
            else:
                engine.interrupt()
            self._send(204)

    return Handler


class Controls:
    """The tray's switches and what the widget shows: Kumbha on/off (the hotkey with it), subtitles, Ravana, and
    start with Windows. Switches are kept in data/settings.json."""

    KEYS = ("kumbha", "subtitles", "ravana", "english", "autostart")
    LABEL = {"off": "Off", "starting": "Starting up", "waking": "Awake", "listening": "Listening", "thinking": "Thinking",
             "speaking": "Speaking", "error": "Stopped by an error: starting again soon"}

    def __init__(self, hub: Hub, engine: Engine) -> None:
        from kumbha import shell
        self.shell, self.hub, self.engine = shell, hub, engine
        self.values = shell.load_settings({"kumbha": True, "subtitles": True, "ravana": not B.LOCAL_ONLY,
                                           "english": B.chat_language() == "english"})
        engine.chat_language = "english" if self.values["english"] else "tanglish"
        engine.on_setting = self.set
        self.island = self.widget = self.tray = self.server = None
        self.hotkey_id: H.GlobalHotkey | None = None
        self.brain_lock = threading.Lock()  # one brain switch at a time
        engine.ravana_on = self.values["ravana"]
        if not self.values["kumbha"]:
            engine.on.clear()
        hub.emit(type="settings", subtitles=self.values["subtitles"])
        hub.listeners.append(self._on_event)
        from kumbha.update import Updater
        self.updater = Updater(on_change=self._update_changed)
        self.updater.start()

    def attach(self, island=None, widget=None, tray=None) -> None:
        self.island, self.widget, self.tray = island, widget, tray
        if island:
            self.hub.listeners.append(island.on_event)
        self._show_tray()

    def get(self, key: str) -> bool:
        return self.shell.autostart_on() if key == "autostart" else bool(self.values.get(key))

    def ravana_possible(self) -> bool:
        return "chat" in self.engine.brains

    def set(self, key: str, on: bool) -> None:
        log.info("Setting %s: %s", key, "on" if on else "off")
        if key == "autostart":
            self.shell.set_autostart(on)
        else:
            if key == "ravana" and on and not self.ravana_possible():
                return
            self.values[key] = on
            self.shell.save_settings(self.values)
            if key == "kumbha":
                self.engine.set_on(on)
                self.apply_hotkey()
            elif key == "ravana":
                self.engine.set_ravana(on)
            elif key == "subtitles":
                self.hub.emit(type="settings", subtitles=on)
            elif key == "english":
                self.engine.set_chat_language("english" if on else "tanglish")
        self._show_tray()
        if self.tray:
            self.tray.icon.update_menu()

    def open_up(self) -> None:
        """He was opened by hand, or his icon was clicked while he runs: he's active, so he hears "Hey Kumbha"."""
        log.info("Opened by hand while %s", self.engine.phase)
        if not self.values["kumbha"]:
            self.set("kumbha", True)
        self.engine.restart()  # after a crash: start again now, not after the pause

    def apply_hotkey(self) -> None:
        """The hotkey works only while Kumbha is switched on."""
        try:
            if self.values["kumbha"] and self.hotkey_id is None:
                key = H.GlobalHotkey(HOTKEY, self.engine.hotkey)
                if key.start():
                    self.hotkey_id = key
                    log.info("Hotkey on: %s", HOTKEY)
            elif not self.values["kumbha"] and self.hotkey_id is not None:
                self.hotkey_id.stop()
                self.hotkey_id = None
                log.info("Hotkey off")
        except Exception:
            log.exception("Could not change the hotkey %s", HOTKEY)

    def status(self) -> dict:
        phase = self.engine.phase
        if phase == "asleep":
            text = f'Standby: say "Hey Kumbha" or press {pretty_key(HOTKEY)}' if VOICE_WAKE else f"Standby: press {pretty_key(HOTKEY)}"
        else:
            text = self.LABEL.get(phase, phase.capitalize())
            if phase in ("listening", "thinking", "speaking") and self.engine.who == "chat":
                text += f" ({B.chat_name()})"
        return {"kumbha": self.values["kumbha"], "subtitles": self.values["subtitles"], "ravana": self.values["ravana"],
                "english": self.values["english"], "ravana_possible": self.ravana_possible(), "autostart": self.get("autostart"), "hotkey": pretty_key(HOTKEY),
                "chat_name": B.chat_name(), "status": text, "parts": self.engine.health(), "version": f"Kumbha {VERSION}",
                "update": self.updater.info(), "engine_error": self.engine.phase == "error"}

    def brain_info(self) -> dict:
        """The widget's Brains page: what each brain runs on (provider, model, address, whether a key is set; never
        the key itself) and the providers to pick from."""
        roles = {}
        for role, pre in P.ROLES.items():
            try:
                roles[role] = P.config(role).public()
            except ValueError as e:
                roles[role] = {"provider": "", "model": "", "url": "", "key_set": False, "describe": str(e)}
            if role == "chat" and os.getenv("CHAT_BRAIN", "").strip().lower() == "same":
                roles[role].update(provider="same", describe="Same as Kumbha")
            brain = self.engine.brains.get(role)
            roles[role]["running"] = brain.label if brain else ""
        return {"roles": roles, "names": {"kumbha": NAME, "chat": B.chat_name()}, "local_only": B.LOCAL_ONLY,
                "providers": [{"name": p.name, "title": p.title, "kind": p.kind, "url": p.url, "local": p.local,
                               "hint": p.hint, "key_env": p.key_env} for p in P.PRESETS]}

    def set_brain(self, role: str, provider: str, model: str = "", url: str = "", key: str = "") -> dict:
        """Switch `role`'s brain: check the new settings (server, key, model), build the brain, then keep the
        settings in .env. If anything fails, nothing changes and the reason comes back. An empty key keeps the saved
        one, unless the provider changed: another provider's key is never sent to this one."""
        pre, name = P.ROLES[role], provider.lower()
        allowed = set(P.PROVIDERS) | ({"auto"} if role == "kumbha" else {"same"})
        if name not in allowed:
            return {"ok": False, "detail": f"Unknown provider {provider[:40]}"}
        if B.LOCAL_ONLY and role == "kumbha":
            return {"ok": False, "detail": "LOCAL_ONLY is on in .env: Kumbha stays on the local model"}
        if url and (why := P.check_url(url, key or "x")):
            return {"ok": False, "detail": why}
        keys = [f"{pre}_BRAIN", f"{pre}_MODEL", f"{pre}_URL", f"{pre}_API_KEY"]
        new = {f"{pre}_BRAIN": name, f"{pre}_MODEL": model, f"{pre}_URL": url}
        if key:
            new[f"{pre}_API_KEY"] = key
        elif (os.getenv(f"{pre}_BRAIN", "").strip().lower() or ("auto" if role == "kumbha" else "gemini")) != name:
            new[f"{pre}_API_KEY"] = ""
        with self.brain_lock:
            before = {k: os.environ.get(k) for k in keys}
            for k, v in new.items():  # tried in the running app first; .env only once it works
                if v:
                    os.environ[k] = v
                else:
                    os.environ.pop(k, None)
            try:
                cfg = P.config(role)
                found = B.check_brain(cfg) if name not in ("auto", "same") else ""
                brain = self.engine.switch_brain(role)
            except (Exception, SystemExit) as e:
                for k, v in before.items():
                    if v is None:
                        os.environ.pop(k, None)
                    else:
                        os.environ[k] = v
                log.warning("%s's brain unchanged: %s", self.engine.names(role), str(e)[:200])
                return {"ok": False, "detail": str(e)[:240] or type(e).__name__}
            P.save_env(new)
            if role == "kumbha" and os.getenv("CHAT_BRAIN", "").strip().lower() == "same" and "chat" in self.engine.brains:
                try:
                    self.engine.switch_brain("chat")
                except (Exception, SystemExit) as e:
                    log.warning("%s keeps his brain: %s", B.chat_name(), str(e)[:200])
        self._show_tray()
        return {"ok": True, "detail": (f"{found}. " if found else "") + f"{self.engine.names(role)} now runs on {brain.label}."}

    def update(self, action: str) -> None:
        """'check': look for a newer release now. 'install': quit and let the downloaded installer update and restart
        him (only once it is ready)."""
        if action == "check":
            self.updater.check_soon()
        elif self.updater.install(restart=True):
            threading.Thread(target=self.quit, daemon=True).start()

    def update_label(self) -> str:
        """The tray menu's update item."""
        u = self.updater
        return {"source": "Updates: git pull (run from source)", "checking": "Checking for updates…",
                "downloading": f"Downloading update {u.progress}%", "ready": f"Restart to update to {u.latest}",
                "latest": f"Up to date ({u.current}): check again",
                "installing": "Installing the update…"}.get(u.state, "Check for updates")

    def _update_changed(self) -> None:
        if self.tray:
            self.tray.icon.update_menu()

    def _on_event(self, ev: dict) -> None:
        if ev.get("type") in ("state", "character"):
            self._show_tray()

    def _show_tray(self) -> None:
        if not self.tray:
            return
        phase = self.engine.phase
        if not self.values["kumbha"] or phase == "off":
            look = "off"
        elif phase in ("waking", "listening", "thinking", "speaking"):
            look = "chat" if self.engine.who == "chat" else "kumbha"
        else:
            look = "on"
        self.tray.show_look(look, f"Kumbha: {self.status_text_short()}")

    def status_text_short(self) -> str:
        return "off" if not self.values["kumbha"] else self.LABEL.get(self.engine.phase, "standby").lower() \
            if self.engine.phase != "asleep" else f"standby ({pretty_key(HOTKEY)})"

    def quit(self) -> None:
        log.info("Quit")
        if self.updater.install(restart=False):  # nothing to do unless an update is ready and not yet installing
            log.info("A downloaded update installs now that Kumbha quits")  # like Nyabagam: installs on quit
        if self.tray:
            self.tray.stop()
        try:
            import webview
            for w in list(webview.windows):
                w.destroy()
        except Exception:
            log.exception("Closing the windows failed")
        if self.server and not self.island:
            threading.Thread(target=self.server.shutdown, daemon=True).start()


try:  # google-genai talks through httpx2, its own copy of httpx: its errors are not httpx's
    import httpx2
    NET_ERRORS = (requests.ConnectionError, requests.Timeout, httpx.TransportError, httpx2.TransportError)
except ImportError:
    NET_ERRORS = (requests.ConnectionError, requests.Timeout, httpx.TransportError)
NET_ERRORS += (ConnectionError, TimeoutError, socket.gaierror)


def no_connection(e: BaseException | None) -> bool:
    """True when a reply failed for want of a network: the error or anything that caused it is a connection error."""
    seen = set()
    while e is not None and id(e) not in seen:
        if isinstance(e, NET_ERRORS):
            return True
        seen.add(id(e))
        e = e.__cause__ or e.__context__
    return False


def pretty_key(combo: str) -> str:
    return "+".join(k.capitalize() if len(k) > 1 else k.upper() for k in combo.split("+"))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-window", action="store_true", help="only the server: no tray, no island, no card")
    ap.add_argument("--card", action="store_true", help="the old full-screen card instead of the tray and island")
    ap.add_argument("--background", action="store_true", help="not opened by hand: stay off if switched off in the tray")
    a = ap.parse_args()
    for name in ("stdout", "stderr"):  # pythonw has no console: libraries that print must not crash
        if getattr(sys, name) is None:
            setattr(sys, name, open(os.devnull, "w"))
    setup_logging()
    catch_crashes()
    try:
        run_app(a)
    except Exception as e:
        log.critical("Kumbha stopped: %s", e, exc_info=True)
        tell_failure(e)
        raise SystemExit(1) from e


def tell_failure(e: BaseException) -> None:
    """Kumbha couldn't start, or the window loop died: say so in a message box, since under pythonw (the Startup
    shortcut) nobody sees a console."""
    if os.name != "nt" or ctypes.windll.kernel32.GetConsoleWindow():
        return
    try:
        ctypes.windll.user32.MessageBoxW(None, f"Kumbha stopped because of an error:\n\n{type(e).__name__}: "
                                               f"{str(e)[:300]}\n\nThe details are in {LOG_FILE}", "Kumbha",
                                         0x10 | 0x40000)  # MB_ICONERROR | MB_TOPMOST
    except Exception:
        log.exception("Couldn't show the error message")


def run_app(a: argparse.Namespace) -> None:
    url = f"http://{HOST}:{PORT}"
    island = not a.card and not a.no_window and UI_MODE != "card" and os.name == "nt"
    by_hand = not a.background and not a.no_window
    if already_running():
        told = by_hand and opened.tell_running()
        log.warning("Kumbha is already running at %s%s", url, ": told him he was opened" if told else "")
        if not told and not a.no_window and not island:
            open_window(url, full=FULLSCREEN)
        return

    raise_priority()
    hub = Hub()
    engine = Engine(hub)
    controls = Controls(hub, engine)
    server = controls.server = Server((HOST, PORT), make_handler(hub, engine, controls))
    if by_hand:
        controls.open_up()

    def opened_again() -> None:
        if not island:  # the card may have been closed meanwhile
            open_window(url, full=FULLSCREEN)
        controls.open_up()
    if not a.no_window:
        opened.when_opened_again(opened_again)
    threading.Thread(target=engine.run, name="engine", daemon=True).start()
    controls.apply_hotkey()
    if island:  # the tray icon, the island under the notch and the widget; the window loop runs here until Quit
        threading.Thread(target=server.serve_forever, name="server", daemon=True).start()
        log.info("Kumbha is in the tray (server %s)", url)
        from kumbha import shell
        shell.start(url, controls)
        log.info("Bye")
        return
    log.info("Kumbha UI at %s  (Ctrl+C to quit)", url)
    if not a.no_window:
        open_window(url, full=FULLSCREEN)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        log.info("Bye")


if __name__ == "__main__":
    main()
