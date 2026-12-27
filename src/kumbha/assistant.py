"""Voice assistant: mic -> Whisper -> Gemini -> voice (stock male voice, or my cloned voice later).

Run:  uv run python -m kumbha.assistant          (talk)
      uv run python -m kumbha.assistant --text   (type instead of talking)
Needs GEMINI_API_KEY in the .env file in the Kumbha folder (see kumbha/brains.py). The voice is picked by KUMBHA_VOICE (see kumbha/voices.py).
"""

import argparse
import difflib
import getpass
import logging
import os
import queue
import random
import re
import threading
import time
from collections import deque
from contextlib import contextmanager
from datetime import datetime

import numpy as np
import sounddevice as sd
import soundfile as sf
from faster_whisper import WhisperModel

from kumbha import ROOT
from kumbha import decide
from kumbha.brains import LOCAL_ONLY, REMEMBER, Brain, Memory, chat_name, kumbha_brain, thought_title
from kumbha.log import setup_logging
from kumbha.record_voice import db
from kumbha.tools import Tools, password_ok
from kumbha.tamil import to_tanglish
from kumbha.voices import CloneVoice, EdgeVoice, StockVoice, make_voice

log = logging.getLogger(__name__)

SR = 16000
BLOCK = 480  # 30 ms
HEARD_DIR = ROOT / "data" / "heard"
HEARD_KEEP = int(os.getenv("HEARD_KEEP", "40") or 0)  # recent utterances kept for testing recognition; 0 = none
SENTENCE_END = re.compile(r"[.!?]+[\"')\]]*(?=\s|$)")
SENTENCE_MIN = 12  # characters; a shorter one ("Sure!") is said together with the next
ABBREVIATIONS = {"dr", "mr", "mrs", "ms", "prof", "st", "vs", "rs", "e.g", "i.e", "approx"}  # their dot ends no sentence
FILLER_AFTER_S = 2.0  # say a short "let me think" if the answer takes longer than this
FILLERS = ["One moment.", "On it.", "Working on it.", "Just a second."]
BARGE_IN_DB = 12  # how much louder than the playback echo the person must be to interrupt
MIC_BUFFER_S = 30  # audio kept while nobody reads the mic (the oldest is dropped)
MIC_SILENT_S = 4.0  # an open mic that sends nothing at all for this long is gone (the PC slept, it was unplugged)
CARRY_S = 0.6  # audio before a barge-in that starts the next turn (the words that cut Kumbha off)
SPEECH_FLOOR_DB = -48  # the mic must get at least this loud to count as talking, however quiet the room
SPEECH_CEILING_DB = -24  # ...and never needs to get louder than this, however noisy the room (else it goes deaf)
NOISE_WINDOW_S = 3  # the room's noise is measured over the last few seconds of not talking
NOISE_PERCENTILE = 30  # the quiet part of those seconds: clicks, voices and bangs don't count as the room
ECHO_TAIL_S = 1.0  # a turn that starts later than this after Kumbha stopped talking isn't his echo
ECHO_WINDOW_S = 6.0  # for this long after Kumbha spoke, a transcript that matches his words is his own echo
BYE_NO_SPEECH, BYE_LOGPROB = 0.1, -0.4  # "bye" this clear was said, not invented from noise
NO_SPEECH = 0.6  # Whisper's no-speech probability above which a turn is noise, not words
# One pass at temperature 0: by default Whisper decodes a doubtful clip again at higher temperatures, up to six
# times, and those are the clips thrown away as noise anyway. Each turn is one short clip, no earlier text to lean on.
# On the 40 saved turns (27 Dec 2026): 37% faster, 2 mumbles worded differently. without_timestamps=True was left
# out: it changed 11 of the 40 ("What do you know?" -> "Put it in there.", "205" -> "2 0 5").
DECODE = {"temperature": 0.0, "condition_on_previous_text": False}
# The Tamil ear: medium.en only knows English (Tamil comes out as "Volume Konjam Kami Pannu"), so during a
# conversation a multilingual Whisper checks each turn's language and writes Tamil speech in Tamil script.
# Tested 19 Dec 2026 on 16 Tamil clips and 40 of the owner's English ones: at 0.7, 11 Tamil found, no English taken
# for Tamil (English went up to 0.64). Short ones ("நீ யாரு?") get missed and stay English. ~0.2 s a turn, ~1 GB on the GPU.
TAMIL_EAR = os.getenv("TAMIL_EAR", "on").strip().lower() not in ("0", "off", "no", "false")
TAMIL_WHISPER = os.getenv("TAMIL_WHISPER", "large-v3-turbo").strip() or "large-v3-turbo"
TAMIL_SURE = 0.7  # how sure the language check must be that it's Tamil
HALLUCINATIONS = {"you", "thank you", "thanks", "thank you for watching", "thanks for watching", "bye", "okay", "so",
                  "subtitles by the amara org community", "please subscribe", "the end", "hmm", "mm", "uh", "um"}
WORDS = re.compile(r"[^a-z0-9'\u0b80-\u0bff ]+")  # what isn't an English or Tamil word
# his two names as Whisper may write them: "Kumbha" (Kumba, Koomba, Cumba, Gumba, Kumbh, Kumber) and
# "Kumbhakarna" (Kumbakarna, Kumbha Karna, Kumbhakaran, Kumbkaran)
KUMBHA_NAME = r"[kcg](?:u|oo|o)mb(?:ha?|aa?|ah|er)"  # never a bare "comb"
KUMBHA_HEARD = rf"(?:[kcg](?:u|oo|o)mbh?a?[\s-]?k[ae]ra?n(?:a|ah|an)?|{KUMBHA_NAME})(?!\s+mela\b)"  # not the Kumbh Mela
# the wake phrase, only at the very start of a turn: "Hey Kumbha", "Wake up, Kumbhakarna", "Kumbhakarna, wake up"
WAKE_PREFIX = re.compile(rf"^\s*(?:(?:hey|he|hi|hello|ok|okay|yo|hay|hai|a)[\s,]+|wake(?:[\s-]*up)?[\s,]+)?"
                         rf"{KUMBHA_HEARD}\b(?:[\s,]+wake(?:[\s-]*up)?\b)?[\s,.!?-]*", re.I)
NAME_VARIANTS = {"ravana": ["revana", "revane", "ravane", "ravanah", "ravanay", "rabana", "revvano", "revano", "ravano",
                            "ravanna", "raavana", "rawana", "ravan", "ravena", "ravenna"]}
MOUTH_DT = 0.04  # lip-sync frame length (s)
ROUND_FROM, WIDE_FROM = 0.8, 0.06  # spectrum shares where "oo" rounding and "ee" widening start
# a sleep phrase as the last thing said ("I'm done, go to sleep", "no, that's all, thanks"), not a sentence that only
# contains one: "never mind, open YouTube", "remind me to go to sleep at 11"
_POLITE = (rf"(?:ok|okay|alright|right|no|nope|yes|yeah|hey|well|so|and|now|then|just|please|for now|for today|today|tonight|"
           rf"thanks|thank you|you can|you may|see you(?: (?:later|soon|tomorrow))?|good ?night|bye|da|bro|master|"
           rf"{KUMBHA_HEARD}|r[ae]+v[ae]nn?a\w*)")
SLEEP_WORDS = re.compile(rf"^\W*(?:{_POLITE}\W+)*(?:go (?:back )?to sleep|that(?:'?s| is) all(?: i (?:need|want)(?:ed)?)?|good ?bye|"
                         rf"never ?mind|(?:thanks|thank you),? {KUMBHA_HEARD})(?:\W+{_POLITE})*\W*$", re.I)
ONLY_POLITE = re.compile(rf"^\W*{_POLITE}(?:\W+{_POLITE})*\W*$", re.I)
# "bye" as the whole turn ("Okay, bye", "Bye bye Ravana"), not inside a sentence ("she said bye")
BYE = re.compile(rf"^\W*(?:(?:ok|okay|alright|right|thanks|thank you)\W+)*(?:good\W*)?bye(?:\W+(?:bye|now|da|good night|"
                 rf"see you(?: later)?|{KUMBHA_HEARD}|r[ae]+v[ae]nn?a\w*))*\W*$", re.I)
GREETINGS = ["Yes, {title}."]
GOODBYES = ["Standing by, {title}.", "Okay, {title}. Call me when you need me.", "Going on standby, {title}."]


def title() -> str:
    """How Kumbha addresses the person (KUMBHA_TITLE in .env, "Master" by default)."""
    return os.getenv("KUMBHA_TITLE", "Master").strip() or "Master"


def greeting() -> str:
    h = datetime.now().hour
    part = "morning" if h < 12 else "afternoon" if h < 17 else "evening"
    return random.choice(GREETINGS).format(part=part, title=title())


def is_goodbye(text: str) -> bool:
    if SLEEP_WORDS.match(text) or BYE.match(text):
        return True
    parts = [p for p in re.split(r"[,.!?;]+", text) if p.strip()]
    while len(parts) > 1 and ONLY_POLITE.match(parts[-1]):  # "Go to sleep. Thanks."
        parts.pop()
    return len(parts) > 1 and bool(SLEEP_WORDS.match(parts[-1]))


# Said over him to make him stop: the barge-in already stopped him, so these words alone aren't a question.
STOP_WORDS = {"stop", "wait", "enough", "quiet", "shush", "shh", "shut", "hold", "hang", "cancel", "nevermind",
              "niruthu", "nirutthu", "niruthunga", "nirutthunga", "podhum", "pothum", "podum",
              "நிறுத்து", "நிறுத்துங்க", "போதும்", "சும்மா"}
STOP_FILLER = {"ok", "okay", "no", "hey", "please", "it", "that", "now", "just", "be", "up", "on", "a", "one", "second",
               "sec", "minute", "sorry", "da", "pa", "இரு", "இருங்க"}


def only_stop(text: str) -> bool:
    """"Stop", "wait, wait", "okay Kumbha, enough", "podhum": nothing but words that tell him to stop talking."""
    t = re.sub(KUMBHA_HEARD, " ", plain(text).replace("never mind", "nevermind"))  # plain() is lower case
    said = [w for w in t.split() if w != chat_name().lower()]
    return 0 < len(said) <= 6 and all(w in STOP_WORDS or w in STOP_FILLER for w in said) and any(w in STOP_WORDS for w in said)


def goodbye() -> str:
    return random.choice(GOODBYES).format(title=title())


TAMIL_SWITCH = re.compile(r"மாறு|மாற்று|மாத்து|மாத்த|மாறணும்|ஸ்விட்ச்|சுவிட்ச்|கூப்பிடு|பேசணும்|பேசனும்")  # change, call, want to talk


def parse_switch(text: str, current: str) -> tuple[str | None, str]:
    """Who the person wants to talk to, and what's left to answer.

    "hey Kumbha" / "switch to Kumbhakarna" / "switch back" / "command mode" -> "kumbha"; "switch to the other mode" /
    "switch to Ravana" / "to Ravana" / "Ravana" / "hey Ravana" / "chat mode" / "conversation mode" -> "chat";
    a bare "switch" swaps. "<any word> to Kumbha" as the whole turn counts too: Whisper wrote "such to Kumbha" for
    "switch to Kumbha". So does Tamil ("கும்பாவுக்கு மாறு"). (None, text) when it isn't a switch."""
    own = chat_name().lower()
    name = "(?:" + "|".join(re.escape(n) for n in [own, *NAME_VARIANTS.get(own, [])]) + ")"
    hey = r"(?:hey|hi|hello|ok|okay)[\s,]+"
    lead = rf"^(?:{hey}kumbha[\s,.!]*)?(?:can you\s+|please\s+)?"
    to = r"(?:sw[iy](?:sh|ss|st)(?:er|to|\s+to)|switchto)"  # "switch to" as Whisper hears it: Swister, Swishto, Swiss to
    ask = rf"(?:(?:{hey})?{name}[\s,.!]+)?(?:(?:can you|please|let me|i (?:want|need|wanna)(?: to)?)\s+)*"
    t = text.strip()
    if TAMIL_SWITCH.search(t) and len(t.split()) <= 6:
        for who, rx in (("kumbha", r"கும்ப"), ("chat", r"ரா?வ[ணன]")):
            if re.search(rx, t):
                return who, ""
    rules = [
        ("chat", rf"{lead}(?:switch|change|go)\s+(?:over\s+)?(?:to|the)\s+"  # Whisper sometimes writes "switch the ..."
                 rf"(?:the\s+)?(?:(?:other|second)(?:\s+(?:mode|person|one|assistant|character)\b|[\s.!?]*$)|"  # not "the other tab"
                 rf"(?:chat(?!\s*g\W?\s*p)|conversation|talk(?:ing)?)(?:\s+(?:mode|person|one|assistant|character))?\b)"),  # not "go to Chat GPT"
        ("chat", rf"{lead}(?:(?:(?:switch|change|go|talk)(?:\s+it)?\s+)?(?:over\s+)?(?:to|too|two|do|du)|{to})\s+{name}\b"),  # "(switch) to Ravana"
        ("chat", rf"^(?:{hey}{name}\b|(?:let me\s+)?talk\s+to\s+{name}\b|(?:chat|conversation|talk(?:ing)?)\s+mode\b|{name}[\s.!?]*$)"),
        ("kumbha", rf"^(?:{ask}(?:(?:switch|change|go|talk|speak)(?:\s+(?:it|me))?\s+(?:back\s+|over\s+)?(?:to|the|too|two|with)|back\s+to|to|{to})\s+"
                   rf"{KUMBHA_HEARD}\b|switch\s+back\b|"
                   rf"command[\s-]+mo(?:de|ve)\b|{hey}kumbha\b)"),
        ("chat", rf"^\w+\s+(?:to|too|two|tu|2)\s+{name}[\s.!?]*$"),
        ("kumbha", rf"^\w+\s+(?:to|too|two|tu|2)\s+{KUMBHA_HEARD}[\s.!?]*$"),
        ("toggle", r"^(?:switch|swap)(?:\s+(?:modes?|characters?|over))?[\s.!]*$"),
    ]
    for who, rx in rules:
        m = re.match(rx, t, re.I)
        if m:
            if who == "toggle":
                who = "chat" if current == "kumbha" else "kumbha"
            rest = re.sub(r"^[\s,.!?-]+", "", t[m.end():])
            return who, rest
    return None, text


def normalize_wake(text: str) -> str:
    """A wake phrase at the start ("Wake up, Kumbhakarna, open YouTube", "Hey Kumba, open YouTube") becomes
    "hey Kumbha, open YouTube", so it's treated as the wake/switch phrase instead of confusing the brain. Only
    known spellings count: a fuzzy match would also eat real words ("hey Davis", "hey what's")."""
    rest = wake_rest(text)
    return f"hey Kumbha{', ' if rest else ''}{rest}" if rest is not None else text


def wake_rest(text: str) -> str | None:
    """What follows the wake phrase ("" for the phrase alone), or None when the text doesn't start with it."""
    m = WAKE_PREFIX.match(text)
    return text[m.end():].strip() if m else None


# only as a request of its own: "talk to me in English, please", not "answer this English question"
LANGUAGE_ASK = re.compile(r"\b(?:talk|speak|reply|answer|switch)\b(?:\s+(?:to|back|over|with|me|us|in|into|only|just|again|now|please|always))*"
                          r"\s+(english|tanglish|tamil)\b(?=(?:\s+(?:please|now|only|again|instead|always|mode|language|from now(?: on)?|to me|"
                          r"with me|da|bro|kumbha\w*|ravana))*\s*(?:$|[,.!?;]|and\b|then\b|because\b))"
                          r"|\b(english|tanglish|tamil)[\s-]*(?:la|le|lae|il)\s+(?:pesu|pesunga|pesuda|pesu da|talk|speak)\b", re.I)
LANGUAGE_QUESTION = re.compile(r"^\s*(how|what|why|which|when)\b", re.I)


def parse_language(text: str) -> str | None:
    """"talk in English" / "Tanglish-la pesu" / "இங்கிலீஷ்ல பேசு" -> "english" or "tanglish"; anything else -> None."""
    if len(text.split()) > 9 or LANGUAGE_QUESTION.search(text):
        return None
    m = LANGUAGE_ASK.search(text)
    if m:
        return "english" if (m.group(1) or m.group(2)).lower() == "english" else "tanglish"
    if "பேசு" in text or "பேசுங்க" in text:
        if re.search(r"இங்கிலீஷ்|ஆங்கில", text):
            return "english"
        if re.search(r"தமிழ்|டாங்லிஷ்|தங்லிஷ்", text):
            return "tanglish"
    return None


def plain(text: str) -> str:
    """Lower-case words only, for comparing what was heard with what was said."""
    return re.sub(r"\s+", " ", WORDS.sub(" ", text.lower())).strip()


WAKE_NAME_P = 0.12  # standby: how sure Whisper must be of the name itself (a real "Kumbha" 0.15-0.8, a cough 0.0)
WAKE_NO_SPEECH = 0.5  # standby: stricter than NO_SPEECH
WAKE_LOGPROB = -0.8


def hotwords(chat: bool | None = None) -> str:
    """The names as Whisper hotwords: without them Whisper writes "Ravana" as "Rana", "Revana", "Rabana"... Names
    only: with app names too, Whisper wrote the whole list on a noise clip."""
    chat = not LOCAL_ONLY if chat is None else chat
    return f"Kumbha, Kumbhakarna, {chat_name()}" if chat else "Kumbha, Kumbhakarna"


def echoed_hotwords(text: str, hot: str) -> bool:
    """Whisper sometimes writes its hotwords back on noise ("23 Kumbha, Kumbhakarna, Ravana 23")."""
    names = [plain(n) for n in hot.split(",")]
    return len(names) > 1 and " ".join(names) in plain(text)


def wake_heard(stt: WhisperModel, audio: np.ndarray, chat: bool | None = None) -> str | None:
    """Standby: what follows the wake phrase ("" for the phrase alone), or None. Stricter than transcribe(): with the
    names as hotwords Whisper writes "Kumbha" for a cough or a mumble, so the name itself must be clearly heard
    (its word probability), and the clip must sound like speech."""
    hot = hotwords(chat)
    segs = list(stt.transcribe(audio, language="en", beam_size=5, vad_filter=True, hotwords=hot, word_timestamps=True,
                           **DECODE)[0])
    text = " ".join(s.text for s in segs).strip()
    rest = wake_rest(text)
    if rest is None or not segs:
        return None
    name_p = max((w.probability for s in segs for w in (s.words or []) if re.search(KUMBHA_HEARD, w.word, re.I)), default=0.0)
    quiet, logp = max(s.no_speech_prob for s in segs), min(s.avg_logprob for s in segs)
    if name_p < WAKE_NAME_P or quiet > WAKE_NO_SPEECH or logp < WAKE_LOGPROB or echoed_hotwords(text, hot):
        log.info("Not a wake phrase: %r (name %.2f, no-speech %.2f, logprob %.2f)", text, name_p, quiet, logp)
        return None
    log.debug("Wake phrase %r (name %.2f, no-speech %.2f, logprob %.2f)", text, name_p, quiet, logp)
    return rest


def transcribe(stt: WhisperModel, audio: np.ndarray, keep: bool = True, chat: bool | None = None, answer: bool = False) -> str:
    """Words in the audio, or "" when Whisper thinks it was noise (it invents phrases like "Thank you" then).
    keep=False: not kept in data/heard (standby, when the mic hears the room and not someone talking to him).
    chat: the chat character can be switched to (the tray's Ravana switch), so his name is a hotword too.
    answer: he has just asked a yes-or-no question, so a clear "okay" is an answer."""
    hot = hotwords(chat)
    segs = list(stt.transcribe(audio, language="en", beam_size=5, vad_filter=True, hotwords=hot, **DECODE)[0])
    text = " ".join(s.text for s in segs).strip()
    if not segs:
        return ""
    quiet, logp = max(s.no_speech_prob for s in segs), min(s.avg_logprob for s in segs)
    log.debug("Heard %r (no-speech %.2f, logprob %.2f)", text, quiet, logp)
    if keep:
        save_heard(audio, text)
    clear = quiet < BYE_NO_SPEECH and logp > BYE_LOGPROB
    meant = clear and (plain(text) == "bye" or answer and plain(text) == "okay")
    if quiet > NO_SPEECH or logp < -1.2 or (plain(text) in HALLUCINATIONS and not meant) or echoed_hotwords(text, hot):
        log.info("Ignored as noise: %r", text)
        return ""
    return text


class TamilEar:
    """A multilingual Whisper that hears Tamil (in Tamil script). Loaded in the background (load())."""

    def __init__(self) -> None:
        self.model: WhisperModel | None = None

    def load(self) -> None:
        try:
            self.model = WhisperModel(TAMIL_WHISPER, device="cuda", compute_type="int8_float16")
            log.info("Tamil ear ready (%s)", TAMIL_WHISPER)
        except Exception:
            log.exception("The Tamil ear couldn't load: English only")

    def hear(self, audio: np.ndarray) -> str | None:
        """The words in Tamil script when the turn was spoken in Tamil, else None (the English ear takes it)."""
        if self.model is None:
            return None
        _, _, probs = self.model.detect_language(audio)
        ta = dict(probs).get("ta", 0.0)
        if ta < TAMIL_SURE:
            return None
        segs = list(self.model.transcribe(audio, language="ta", beam_size=5, vad_filter=True, **DECODE)[0])
        if not segs or max(s.no_speech_prob for s in segs) > NO_SPEECH or min(s.avg_logprob for s in segs) < -1.2:
            return None
        text = " ".join(s.text for s in segs).strip()
        log.info("Heard Tamil (%.2f): %s", ta, to_tanglish(text))
        return text or None


def save_heard(audio: np.ndarray, text: str) -> None:
    """Keep the last HEARD_KEEP utterances (wav + what Whisper made of it) in data/heard, on this PC only, so
    speech recognition can be tested on the owner's real voice. HEARD_KEEP=0 in .env turns it off."""
    if HEARD_KEEP <= 0:
        return
    try:
        HEARD_DIR.mkdir(parents=True, exist_ok=True)
        stem = HEARD_DIR / f"{datetime.now():%Y%m%d-%H%M%S-%f}"[:-3]
        sf.write(stem.with_suffix(".wav"), audio, SR, subtype="PCM_16")
        stem.with_suffix(".txt").write_text(text, encoding="utf-8")
        for old in sorted(HEARD_DIR.glob("*.wav"))[:-HEARD_KEEP]:
            old.unlink(missing_ok=True)
            old.with_suffix(".txt").unlink(missing_ok=True)
    except OSError as e:
        log.debug("Couldn't keep the clip: %s", e)


def room_level(levels) -> float:
    """The room's noise from 30 ms slice levels (dBFS): their quiet part, so a voice or a click doesn't count.
    (An average over the same second read -27 dBFS in a -40 dBFS room on 13 Nov, and -16 once: deaf for a session.)"""
    return float(np.percentile(np.asarray(list(levels), dtype=np.float32), NOISE_PERCENTILE))


# ---------- listening ----------

class MicLost(RuntimeError):
    """The microphone stopped sending sound (not silence: nothing at all)."""


def find_devices() -> None:
    """Look at the sound devices again: PortAudio lists them once, when the program starts. Every stream must be closed."""
    sd.stop()
    sd._terminate()
    sd._initialize()


class Listener:
    """The microphone.

    During a conversation (see session) one stream stays open and feeds a queue that listening and barge-in
    watching read in turn, so nothing said in between is lost: the words that cut Kumbha off become the start
    of the next turn. In standby the mic is closed."""

    def __init__(self) -> None:
        self.noise_db = -60.0
        self.echo_db = -120.0  # how loud Kumbha's own voice is in the mic, learnt while he talks (per conversation)
        self.q: queue.Queue = queue.Queue(maxsize=int(MIC_BUFFER_S * SR / BLOCK))
        self.carry: list[np.ndarray] = []  # audio of the person talking over Kumbha
        self.stream: sd.InputStream | None = None
        self.hold = threading.Event()  # set while a question has the mic: watch() doesn't read it
        self.last_start = 0.0  # monotonic time that turn began (0: it began while Kumbha was talking)
        self.last_end = 0.0  # monotonic time the last turn returned by listen() ended (see playback.py)

    def _on_audio(self, data, frames, t, status) -> None:
        block = data[:, 0].copy()
        while True:
            try:
                self.q.put_nowait(block)
                return
            except queue.Full:  # nobody is reading: forget the oldest audio
                try:
                    self.q.get_nowait()
                except queue.Empty:
                    pass

    def _drain(self) -> None:
        while True:
            try:
                self.q.get_nowait()
            except queue.Empty:
                return

    @contextmanager
    def session(self):
        """Keep the mic open for a whole conversation (nested and parallel uses share it)."""
        if self.stream is not None:
            yield
            return
        stream = sd.InputStream(samplerate=SR, channels=1, blocksize=BLOCK, dtype="float32", callback=self._on_audio)
        try:
            stream.start()
        except Exception:
            stream.close()
            raise
        self.stream = stream
        try:
            yield
        finally:
            self.stream = None
            try:
                stream.stop()
                stream.close()
            except Exception as e:  # the device is gone already
                log.debug("Closing the microphone: %s", e)
            self._drain()
            self.carry = []
            self.echo_db = -120.0

    def calibrate(self) -> None:
        got, end = [], time.monotonic() + 4
        with self.session():
            self._drain()
            while len(got) * BLOCK < 1.5 * SR and time.monotonic() < end:
                try:
                    got.append(self.q.get(timeout=0.5))
                except queue.Empty:
                    pass
        if not got:
            raise MicLost("the microphone sends nothing")
        levels = [db(c) for c in got[int(0.5 * SR / BLOCK):]] or [db(c) for c in got]  # skip mic warm-up
        self.noise_db = room_level(levels)
        log.info("Room noise %.0f dBFS", self.noise_db)

    def start_level(self) -> float:
        """How loud the mic must get to count as talking: well above the room, but never out of reach."""
        return min(max(self.noise_db + 14, SPEECH_FLOOR_DB), SPEECH_CEILING_DB)

    def listen(self, max_s: float = 20.0, stop: threading.Event | None = None,
               on_level=None, wait_s: float | None = None) -> np.ndarray | None:
        """Wait for speech, return it once you pause for ~0.8 s.

        None as soon as `stop` is set (even in the middle of a noise), or if nobody starts talking within `wait_s` seconds. If the person
        just talked over Kumbha, that speech is the start of this turn."""
        start_th = self.start_level()
        stop_frames = int(0.8 * SR / BLOCK)
        pre = int(0.8 * SR / BLOCK)  # kept from before the start: a soft "switch" in a noisy room
        ring, voiced, quiet, n = [], 0, 0, 0
        idle = deque(maxlen=int(NOISE_WINDOW_S * SR / BLOCK))  # levels while nobody talks: the room, kept up to date
        deadline = time.monotonic() + wait_s if wait_s else None
        came = time.monotonic()  # when the mic last sent anything
        with self.session():
            if self.carry:
                buf, self.carry, self.last_start = self.carry, [], 0.0
                log.debug("Turn starts with %.1f s said over Kumbha", len(buf) * BLOCK / SR)
            else:
                self._drain()  # older audio isn't part of this turn
                buf = []
            while True:
                if (stop is not None and stop.is_set()) or (not buf and deadline and time.monotonic() > deadline):
                    return None
                try:
                    c = self.q.get(timeout=0.1)
                except queue.Empty:
                    if time.monotonic() - came > MIC_SILENT_S:
                        raise MicLost("the microphone stopped sending sound") from None
                    continue
                came = time.monotonic()
                lv = db(c)
                n += 1
                if on_level and n % 3 == 0:  # ~10 updates/s for the UI
                    on_level(lv - self.noise_db)
                if not buf:
                    ring = (ring + [c])[-pre:]
                    idle.append(lv)
                    if len(idle) == idle.maxlen and n % 33 == 0:  # about once a second: follow the room's noise
                        was, self.noise_db = self.noise_db, room_level(idle)
                        start_th = self.start_level()
                        if abs(self.noise_db - was) >= 6:
                            log.info("Room noise now %.0f dBFS (was %.0f)", self.noise_db, was)
                    voiced = voiced + 1 if lv > start_th else 0
                    if voiced >= 5:  # 150 ms of speech starts a turn (a click or a cough doesn't)
                        buf, self.last_start = list(ring), time.monotonic()
                    continue
                buf.append(c)
                quiet = quiet + 1 if lv < start_th else 0
                if quiet >= stop_frames or len(buf) * BLOCK > max_s * SR:
                    self.last_end = time.monotonic()
                    return np.concatenate(buf)

    def watch(self, speaker: "Speaker", stop: threading.Event, hold_s: float = 0.4) -> bool:
        """While Kumbha talks, return True as soon as the person talks over him (False once `stop` is set).

        The mic also hears Kumbha through the speakers. The loud part of what it hears while he talks is
        the echo level (kept for the whole conversation, so short sentences can't fool it) and only sound
        well above that counts. Works best with headphones. The speech that interrupted is kept in
        `carry` for the next listen()."""
        hist: deque = deque(maxlen=int(1.5 * SR / BLOCK))  # levels heard while audio was playing
        recent: deque = deque(maxlen=int(CARRY_S * SR / BLOCK))
        need, run = int(hold_s * SR / BLOCK), 0
        with self.session():
            self._drain()
            while not stop.is_set():
                if self.hold.is_set():
                    time.sleep(0.05)
                    continue
                try:
                    c = self.q.get(timeout=0.1)
                except queue.Empty:
                    continue
                recent.append(c)
                lv = db(c)
                if speaker.playing:
                    hist.append(lv)
                    if len(hist) >= hist.maxlen // 3:
                        self.echo_db = max(self.echo_db, float(np.percentile(hist, 80)))
                if self.echo_db < -100:  # still learning how loud the playback sounds
                    continue
                th = max(self.echo_db + BARGE_IN_DB, self.noise_db + 15)
                run = run + 1 if lv > th else 0
                if run >= need:
                    log.info("Talked over Kumbha (%.0f dB, his echo ~%.0f dB)", lv, self.echo_db)
                    self.carry = list(recent)  # the queue keeps filling until listen() takes over
                    return True
        return False


# ---------- speaking ----------

def next_sentence(text: str) -> tuple[str, str] | None:
    """The first whole sentence of streamed text and what follows it; None while there isn't one yet."""
    for m in SENTENCE_END.finditer(text):
        if m.end() <= SENTENCE_MIN:
            continue
        if text[m.start()] == ".":
            word = re.search(r"\S*$", text[:m.start()]).group().lower().lstrip("(\"'")
            if word in ABBREVIATIONS or len(word) == 1 and word.isalpha() and word not in "ivx":  # "Dr. Kumar", "A. R. Rahman", but "Chola I."
                continue
            if word.isdigit() and (m.end() == len(text) or re.search(r"(?:^|\n)\s*\d+$", text[:m.start()])):
                continue  # "83." may go on with "5"; "2." at the start of a line numbers a list
        return text[:m.end()], text[m.end():].lstrip()
    return None


def clean_for_speech(t: str) -> str:
    t = re.sub(r"[*_#`>\[\]]", "", t)
    return re.sub(r"\s+", " ", t).strip()


def voiced(audio: np.ndarray, sr: int) -> tuple[float, float]:
    """When the voice starts in this audio and how long it goes on, in seconds (without the silence around it)."""
    level = np.abs(audio if audio.ndim == 1 else audio.mean(axis=1))
    loud = np.flatnonzero(level > 0.03 * (level.max() if len(level) else 0))
    return (float(loud[0] / sr), float((loud[-1] - loud[0]) / sr)) if len(loud) else (0.0, len(level) / sr)


def mouth_frames(audio: np.ndarray, sr: int, dt: float = MOUTH_DT) -> list[list[float]]:
    """Mouth shape per 40 ms frame, each 0..1: [open, round, wide].

    open  = loudness (drives the jaw)
    round = energy low in the spectrum, as in "oo"/"oh" (lips push forward, corners come in)
    wide  = energy high in the spectrum, as in "ee"/"s" (corners pull out, upper lip lifts)"""
    if audio.ndim == 2:
        audio = audio.mean(axis=1)
    n = int(sr * dt)
    frames = len(audio) // n
    if frames == 0:
        return []
    x = audio[:frames * n].reshape(frames, n)
    rms = np.sqrt(np.mean(x ** 2, axis=1))
    opened = np.sqrt(rms / (rms.max() or 1.0))  # square root: quieter syllables still move the lips
    opened[rms < (rms.max() or 1.0) * 0.03] = 0  # silence: mouth closed
    spec = np.abs(np.fft.rfft(x * np.hanning(n), axis=1)) ** 2
    f = np.fft.rfftfreq(n, 1 / sr)
    low = spec[:, (f >= 150) & (f < 900)].sum(axis=1)
    high = spec[:, (f >= 2500) & (f < 7000)].sum(axis=1)
    tot = spec[:, (f >= 150) & (f < 7000)].sum(axis=1) + 1e-12
    rounded = np.clip((low / tot - ROUND_FROM) / (1 - ROUND_FROM), 0, 1) * (opened > 0.15)
    wide = np.clip((high / tot - WIDE_FROM) / 0.4, 0, 1) * (opened > 0.1)
    return [[round(float(a), 2), round(float(b), 2), round(float(c), 2)] for a, b, c in zip(opened, rounded, wide)]


def output_delay() -> float:
    """Seconds between starting playback and hearing it (sounddevice plays with 'high' latency by default)."""
    try:
        return float(sd.query_devices(kind="output")["default_high_output_latency"])
    except Exception:
        return 0.1


class Speaker:
    """Turns sentences into speech on a background thread and plays them in order."""

    def __init__(self, voice: EdgeVoice | StockVoice | CloneVoice, on_speaking=None, on_audio=None, on_line=None) -> None:
        self.voice = voice
        self.q: queue.Queue = queue.Queue()
        self.on_speaking = on_speaking
        self.on_audio = on_audio  # called with (mouth frames, dt, delay) right before each sentence plays
        self.on_line = on_line  # called with (sentence, seconds until its first word, seconds it's spoken for)
        self.delay = output_delay()
        self.gen = 0  # bumped by stop() so in-flight sentences are dropped
        self.playing = False  # True while audio is coming out of the speakers
        self.recent: deque = deque(maxlen=8)  # sentences played lately, to recognise his own echo in the mic
        self.last_played = 0.0  # when the last sentence finished playing
        self.last_tts: float | None = None  # seconds the last sentence took to make (the tray widget shows it)
        self.online = voice.ready()
        self.made: queue.Queue = queue.Queue(maxsize=2)  # audio made and waiting to play
        threading.Thread(target=self._worker, daemon=True).start()
        threading.Thread(target=self._player, daemon=True).start()

    def use(self, voice: EdgeVoice | StockVoice | CloneVoice) -> None:
        """Speak with another voice from the next sentence on (switching characters)."""
        self.voice = voice
        self.online = voice.ready()

    def say(self, text: str) -> None:
        text = clean_for_speech(text)
        if text:
            self.q.put(text)

    def is_echo(self, heard: str, started: float = 0.0) -> bool:
        """True if `heard` is (the start of) something Kumbha just said: the mic picked up his own voice.
        started: when the turn began (Listener.last_start), 0 if unknown. "Open YouTube" said a moment after "Shall I
        play music or open YouTube?" is an answer."""
        if not self.playing and (time.monotonic() - self.last_played > ECHO_WINDOW_S
                                 or started - self.last_played > ECHO_TAIL_S):
            return False
        h = plain(heard)
        if not h:
            return True
        for said in list(self.recent):
            s = plain(said)
            if h in s or difflib.SequenceMatcher(None, h, s[:len(h) + 4]).ratio() > 0.72:
                return True
        return False

    def wait(self) -> None:
        self.q.join()

    def stop(self) -> None:
        """Cut the current reply short."""
        self.gen += 1
        while True:
            try:
                self.q.get_nowait()
                self.q.task_done()
            except queue.Empty:
                break
        sd.stop()

    def _worker(self) -> None:
        """Makes each sentence's audio; the player thread plays it, so the next sentence is made while one plays."""
        while True:
            text = self.q.get()
            gen, out = self.gen, None
            try:
                if self.online and gen == self.gen:
                    t0 = time.perf_counter()
                    out = self.voice.synth(text)
                    if out is not None:
                        self.last_tts = time.perf_counter() - t0
                        log.debug("TTS %.1fs for %.1fs audio: %s", self.last_tts, len(out[0]) / out[1], text)
            except Exception:  # keep the assistant alive if TTS hiccups
                log.exception("Voice error while speaking: %s", text)
            self.made.put((gen, text, out))

    def _player(self) -> None:
        while True:
            gen, text, out = self.made.get()
            try:
                if self.on_line and gen == self.gen:  # a sentence without audio is still shown
                    first, length = voiced(*out) if out is not None else (0.0, 0.07 * len(text))
                    self.on_line(text, round(first + self.delay, 3), round(length, 3))
                if out is not None and gen == self.gen:
                    if self.on_speaking:
                        self.on_speaking()
                    if self.on_audio:
                        self.on_audio(mouth_frames(out[0], out[1]), MOUTH_DT, self.delay)
                    if gen == self.gen:  # not stopped meanwhile
                        self.recent.append(text)
                        self.playing = True
                        sd.play(*out)
                        sd.wait()
            except Exception:
                log.exception("Voice error while playing: %s", text)
            finally:
                if self.playing:
                    self.last_played = time.monotonic()
                self.playing = False
                self.q.task_done()  # wait() returns once every sentence said has been played or dropped


# ---------- thinking ----------

def visible(text: str) -> str:
    """The streamed answer without [remember: ...] notes; an unfinished note at the end is held back."""
    text = REMEMBER.sub("", text)
    i = text.rfind("[")
    return text[:i] if i != -1 and "]" not in text[i:] else text


def reply(brain: Brain, speaker: Speaker, user_text: str, on_text=None, on_thought=None,
          abort: threading.Event | None = None, on_remember=None, tools: Tools | None = None, on_action=None) -> str:
    """Stream the brain's thinking and answer; speak the answer sentence by sentence. Returns the answer.

    Set `abort` to cut the reply short (the person interrupted). Memory notes go to `on_remember`.
    With `tools` the brain can act on the PC; each result goes to on_action(name, result)."""
    log.info("You: %s", to_tanglish(user_text))
    t0, full, shown, pending, acted = time.perf_counter(), "", "", "", False
    def fill() -> None:
        if abort is None or not abort.is_set():  # not after he was told to stop
            speaker.say(random.choice(FILLERS))
    filler = threading.Timer(FILLER_AFTER_S, fill)
    filler.start()

    def run_tool(name: str, args: dict) -> dict:
        nonlocal pending, acted
        acted = True
        filler.cancel()  # an action is an answer in itself
        if pending.strip():  # finish the sentence he started before acting
            speaker.say(pending)
            pending = ""
        if abort is not None and abort.is_set():
            return {"ok": False, "error": "The person interrupted; nothing was done."}
        result = tools.run(name, args)
        if on_action:
            on_action(name, result)
        return result

    try:
        for kind, text in brain.stream(user_text, tools.declarations if tools else None, run_tool if tools else None):
            if abort is not None and abort.is_set():
                log.info("Reply cut short")
                break
            if kind == "thought":
                log.debug("Thinking: %s", text)
                if on_thought:
                    on_thought(thought_title(text), text)
                continue
            if not full:
                filler.cancel()
                log.debug("First words after %.1fs", time.perf_counter() - t0)
            full += text
            vis = visible(full)
            new, shown = vis[len(shown):], vis
            if new and on_text:
                on_text(new)
            pending += new
            while found := next_sentence(pending):
                sentence, pending = found
                speaker.say(sentence)
    finally:
        filler.cancel()
    answer = REMEMBER.sub("", full).rstrip()
    tail = answer[len(shown):]
    cut = abort is not None and abort.is_set()
    if not answer.strip() and not acted and not cut:
        if REMEMBER.search(full):  # only a memory note came back: still confirm out loud
            tail = answer = "Noted."
        else:  # the model sent nothing back (it happens when it's busy)
            tail = answer = "Sorry, I didn't get an answer that time. Say it again?"
    if tail and on_text:
        on_text(tail)
    if not cut:
        speaker.say(pending + tail)
    log.info("Kumbha: %s", to_tanglish(answer.strip()))
    log.debug("Brain finished in %.1fs", time.perf_counter() - t0)
    if full.strip():
        for fact in brain.finish(user_text, full):
            if on_remember:
                on_remember(fact)
    speaker.wait()
    return answer


def voice_loop(brain: Brain, speaker: Speaker, stt: WhisperModel, ear: Listener, tools: Tools) -> None:
    """Command-line voice mode: listen, answer, repeat until 'goodbye'."""
    while True:
        audio = ear.listen()
        t0 = time.time()
        text = transcribe(stt, audio)
        if not text or speaker.is_echo(text):
            continue
        log.debug("Transcribed in %.1fs", time.time() - t0)
        if re.search(r"\b(goodbye|good bye|stop listening)\b", text.lower()):
            speaker.say("Alright, talk to you later.")
            speaker.wait()
            break
        reply(brain, speaker, text, tools=tools)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--text", action="store_true", help="type questions instead of speaking")
    ap.add_argument("--whisper", default="small.en")
    a = ap.parse_args()
    setup_logging()

    brain = kumbha_brain(Memory())
    speaker = Speaker(make_voice())
    secret = os.getenv("KUMBHA_PASSWORD", "").strip()
    # the password can only be typed here (hidden); in voice mode risky actions are refused
    tools = Tools(say=speaker.say, ask_password=(lambda what: password_ok(getpass.getpass(f"{what} - password: "), secret))
                  if a.text else None, ask_yes=(lambda q: decide.yes_no(input(f"{q} ")) is True) if a.text else None)

    if a.text:
        while (q := input("\nYou: ").strip()).lower() not in {"exit", "quit", "bye"}:
            if q:
                reply(brain, speaker, q, tools=tools)
        return

    log.info("Loading speech recognizer (%s)", a.whisper)
    stt = WhisperModel(a.whisper, device="cuda", compute_type="float16")
    ear = Listener()
    ear.calibrate()
    speaker.say("Hey, I'm here.")
    speaker.wait()
    log.info("Listening... say 'goodbye' to stop, Ctrl+C to quit")
    with ear.session():
        voice_loop(brain, speaker, stt, ear, tools)


if __name__ == "__main__":
    main()
