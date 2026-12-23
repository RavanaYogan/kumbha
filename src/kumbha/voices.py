"""Text-to-speech voices. KUMBHA_VOICE in .env picks one:

  parler            AI4Bharat's Indic Parler-TTS on the GPU (local, Apache-2.0): Kumbha is "Jaya", Ravana a warm male
                    voice; Tamil, Tanglish and English in one voice. Its server (kumbha/parler_server.py) runs with
                    engines/parler/.venv and starts with the app; the Microsoft voices below speak while it warms up
                    (under a minute) or if it fails. It needs about 3.3 GB of VRAM on top of the brain and the ears:
                    on an 8 GB card (20 Dec) the overflow went to system RAM and the brain's first words took 13 s
                    instead of 1 s, so it needs a bigger GPU (or a smaller brain) to be the default.
  bulbul            Sarvam AI's Bulbul (online, needs SARVAM_API_KEY): Indian voices that speak Tamil, Tanglish and
                    English natively, about a second a sentence. BULBUL_VOICE for Kumbha (kavitha), CHAT_BULBUL_VOICE
                    for Ravana (gokul_ta_narration); voices named *_ta_* use bulbul:v4-flash, the rest bulbul:v3.
                    The reply text goes to Sarvam; the Microsoft voices speak if it fails.
  edge   (default)  Microsoft's neural Indian-English voices (online, the same voices as Edge's Read Aloud):
                    EDGE_VOICE for Kumbha (en-IN-NeerjaNeural, Indian English), CHAT_EDGE_VOICE for Ravana
                    (ta-IN-ValluvarNeural: native Tamil, reads his Tamil words from Tamil script, English as Indian English). The reply text goes to Microsoft's voice service;
                    without internet the offline Kokoro voice below speaks instead.
  stock             open-source voice (Kokoro), runs locally on the CPU, no server needed
  clone             my cloned voice through the GPT-SoVITS server (python -m kumbha.voice_server)

Stock voice options: KOKORO_VOICE (hf_alpha, hf_beta, hm_omega, hm_psi, am_michael, am_onyx, bm_george ...;
hf_/hm_ = Indian (Hindi-trained) woman/man, am_ = American, bm_ = British) and VOICE_SPEED (1.0 = normal).
KUMBHA_ACCENT=names (default) says Indian names and Tanglish words with Tamil sounds (Ravana = RAA-va-na),
indian also gives English the Indian sounds (rough), off keeps espeak's pronunciation (see kumbha/accent.py).
VOICE_FX=ultron (default) runs the voice through an "Ultron" effect: pitched down, a metallic double
and a touch of room, so it sounds like a powerful machine. VOICE_FX=off gives the plain voice.
"""

import asyncio
import atexit
import base64
import io
import logging
import os
import re
import subprocess
import threading
import time
from pathlib import Path

import numpy as np
import requests
import soundfile as sf
from dotenv import load_dotenv
from kokoro_onnx import Kokoro

from kumbha import ROOT
from kumbha import accent, tamil

log = logging.getLogger(__name__)

KOKORO_DIR = ROOT / "engines" / "kokoro"
TTS_URL = "http://127.0.0.1:9880"
PARLER_URL = f"http://127.0.0.1:{os.getenv('PARLER_PORT', '9881')}"
PARLER_PY = ROOT / "engines" / "parler" / ".venv" / "Scripts" / "python.exe"
PARLER_LOG = ROOT / "engines" / "parler_server.log"
# Ultron effect: how much slower the audio plays (0.85 = pitch down ~2.8 semitones, formants too, so the
# voice sounds bigger, not just lower) and how much faster to generate to keep the pace natural
ULTRON_DEPTH = 0.85
ULTRON_PACE = 1.1


def ultron_fx(audio: np.ndarray, sr: int, depth: float = ULTRON_DEPTH) -> np.ndarray:
    """Make a voice sound like a powerful machine: deeper, metallic, with a short room behind it."""
    audio = audio.astype(np.float32)
    # 1. deeper: play it slower (pitch and formants drop together)
    n = int(len(audio) / depth)
    x = np.interp(np.linspace(0, len(audio) - 1, n), np.arange(len(audio)), audio)
    t = np.arange(n, dtype=np.float32)
    # 2. metallic double: a copy 8 ms behind (comb) plus a slowly wobbling copy (chorus) for the inhuman shimmer
    comb = np.interp(t - 0.008 * sr, t, x)
    chorus = np.interp(t - sr * (0.012 + 0.0025 * np.sin(2 * np.pi * 0.4 * t / sr)), t, x)
    x = x + 0.35 * comb + 0.25 * chorus
    # 3. growl: light saturation adds harmonics and presence
    x = np.tanh(1.6 * x) / np.tanh(1.6)
    # 4. room: a few decaying early reflections
    for delay_s, gain in ((0.045, 0.22), (0.095, 0.14), (0.17, 0.08)):
        d = int(delay_s * sr)
        x[d:] += gain * x[:-d]
    peak = np.max(np.abs(x)) or 1.0
    return (0.9 * x / peak).astype(np.float32)


def pick_reference(lang: str = "en") -> tuple[str, str]:
    """Longest clean clip of my voice (GPT-SoVITS wants a 3-10 s reference)."""
    best = ("", "", 0.0)
    for line in (ROOT / "data/voice" / lang / "train.list").read_text(encoding="utf-8").splitlines():
        path, _, _, text = line.split("|", 3)
        d = sf.info(path).duration
        if best[2] < d <= 10:
            best = (path, text, d)
    return best[0], best[1]


class StockVoice:
    """Kokoro (Apache-2.0): about 1 s to make 3 s of speech on the CPU."""

    name = "stock"

    def __init__(self, voice: str = "am_michael", speed: float = 1.0, fx: str = "off", model: Kokoro | None = None) -> None:
        self.voice, self.speed, self.fx = voice, speed, fx
        self.lang = "en-gb" if voice.startswith("b") else "en-us"
        self.model = model or Kokoro(str(KOKORO_DIR / "kokoro-v1.0.onnx"), str(KOKORO_DIR / "voices-v1.0.bin"))
        self.accent = accent.accent()
        self.label = f"Kokoro {voice}" + (", Indian accent" if self.accent == "indian" else "") + (f" + {fx} effect" if fx != "off" else "")

    def ready(self) -> bool:
        return True

    def _create(self, text: str, speed: float) -> tuple[np.ndarray, int]:
        text = tamil.to_tanglish(text)  # Kokoro can't read Tamil script: Ravana's Tamil words in English letters
        if self.accent in ("names", "indian"):  # our own phonemes: names and Tanglish said properly
            phonemes = accent.to_phonemes(text, self.model.tokenizer.phonemize, self.lang, self.accent == "indian")
            return self.model.create(phonemes, voice=self.voice, speed=speed, is_phonemes=True)
        return self.model.create(text, voice=self.voice, speed=speed, lang=self.lang)

    def synth(self, text: str) -> tuple[np.ndarray, int] | None:
        if self.fx == "ultron":  # generate a little faster, the effect slows it down again
            audio, sr = self._create(text, self.speed * ULTRON_PACE)
            return ultron_fx(audio, sr), sr
        return self._create(text, self.speed)


# names as each voice must see them to say them whole. Written "Kumbhakarna", every Microsoft voice dropped the end
# ("Kumbhakar"); "Kumbha-karna" came out complete. The Tamil voices say names natively from Tamil script.
SAY_AS = {
    "en": [(r"\bKumbhakarna\b", "Kumbha-karna")],
    "hi": [(r"\bKumbhakarna\b", "Kumbha-karna")],
    "ta": [(r"\bKumbhakarna\b", "கும்பகர்ணா"), (r"\bKumbha\b", "கும்பா"), (r"\bRavana\b", "ராவணா"),
           (r"\bYogan\b", "யோகன்")],
}


# An English word with a Tamil ending on it (project-க்கு, office-ல, with or without the hyphen): Microsoft's Tamil
# voices skip the whole English word. With a space between the two they say it.
ENDING = re.compile(r"([A-Za-z])[-\u2010-\u2013]?(?=[\u0b80-\u0bff])")


class EdgeVoice:
    """Microsoft's neural voices through edge-tts (online, free, no key): Indian English that sounds like a person.
    About a second to the first audio of a sentence. If the service can't be reached, the offline Kokoro voice
    (`fallback`, made when first needed) says the sentence instead."""

    name = "edge"
    TIMEOUT_S = 8
    REST_S = 60  # after a failure, the offline voice speaks for this long before the online one is tried again

    def __init__(self, voice: str, speed: float = 1.0, fallback=None, tamil_voice: str | None = None) -> None:
        self.voice, self.speed = voice, speed
        self.tamil_voice = tamil_voice  # says the sentences written in Tamil script (Kumbha's Tanglish replies)
        self.rate = f"{round((speed - 1) * 100):+d}%"
        self._fallback, self._make_fallback = None, fallback
        self._resting_until = 0.0
        self.label = f"{voice.replace('Neural', '')} (Microsoft, online)"

    def ready(self) -> bool:
        return True

    async def _stream(self, text: str, voice: str) -> bytes:
        import edge_tts
        data = b""
        async for chunk in edge_tts.Communicate(text, voice, rate=self.rate).stream():
            if chunk["type"] == "audio":
                data += chunk["data"]
        return data

    def voice_for(self, text: str) -> str:
        return self.tamil_voice if self.tamil_voice and tamil.has_tamil(text) else self.voice

    def say_as(self, text: str, voice: str | None = None) -> str:
        lang = (voice or self.voice)[:2]
        if lang == "ta":
            text = ENDING.sub(r"\1 ", text)
        for pattern, spoken in SAY_AS.get(lang, []):
            text = re.sub(pattern, spoken, text, flags=re.I)
        return text

    def synth(self, text: str) -> tuple[np.ndarray, int] | None:
        if time.monotonic() < self._resting_until and self._fallback is not None:
            return self._fallback.synth(text)
        try:
            voice = self.voice_for(text)
            data = asyncio.run(asyncio.wait_for(self._stream(self.say_as(text, voice), voice), self.TIMEOUT_S))
            if not data:
                raise RuntimeError("no audio")
            audio, sr = sf.read(io.BytesIO(data), dtype="float32")
            return (audio.mean(axis=1) if audio.ndim > 1 else audio), sr
        except Exception as e:
            if self._make_fallback is None:
                raise
            log.warning("Online voice failed (%s): the offline voice speaks for a minute", str(e)[:160])
            self._resting_until = time.monotonic() + self.REST_S
            if self._fallback is None:
                self._fallback = self._make_fallback()
            return self._fallback.synth(text)


class BulbulVoice:
    """Sarvam AI's Bulbul voices over their REST API; `fallback` (a Microsoft voice) speaks if it fails."""

    name = "bulbul"
    URL = "https://api.sarvam.ai/text-to-speech"
    TIMEOUT_S = 8
    REST_S = 60  # after a failure, the fallback speaks for this long before Bulbul is tried again

    def __init__(self, speaker: str, key: str, fallback: "EdgeVoice") -> None:
        self.speaker, self.key, self.fallback = speaker, key, fallback
        self.model = "bulbul:v4-flash" if "_ta_" in speaker else "bulbul:v3"  # v4-flash's only Tamil voices are *_ta_*
        self._resting_until = 0.0
        self.label = f"{speaker} (Sarvam {self.model}, online)"

    def ready(self) -> bool:
        return True

    def synth(self, text: str) -> tuple[np.ndarray, int] | None:
        if time.monotonic() < self._resting_until:
            return self.fallback.synth(text)
        try:
            r = requests.post(self.URL, headers={"api-subscription-key": self.key}, timeout=self.TIMEOUT_S,
                              json={"text": text[:1500], "target_language_code": "ta-IN", "speaker": self.speaker,
                                    "model": self.model})
            if r.status_code != 200:  # the body never holds the key, but keep it short in the log
                raise RuntimeError(f"HTTP {r.status_code}: {r.text[:160]}")
            audio, sr = sf.read(io.BytesIO(base64.b64decode(r.json()["audios"][0])), dtype="float32")
            return (audio.mean(axis=1) if audio.ndim > 1 else audio), sr
        except Exception as e:
            log.warning("Bulbul voice failed (%s): the Microsoft voice speaks for a minute", str(e)[:200])
            self._resting_until = time.monotonic() + self.REST_S
            return self.fallback.synth(text)


class CloneVoice:
    """My trained voice, served by GPT-SoVITS api_v2 on port 9880."""

    name = "clone"

    def __init__(self) -> None:
        self.ref_path, self.ref_text = pick_reference()
        self.label = f"Cloned voice ({Path(self.ref_path).name or 'no reference'})"

    def ready(self) -> bool:
        try:
            requests.get(f"{TTS_URL}/docs", timeout=2)
            return True
        except requests.RequestException:
            log.warning("Voice server not running - replies will be text only. Start: uv run python -m kumbha.voice_server")
            return False

    def synth(self, text: str) -> tuple[np.ndarray, int] | None:
        # long timeout: the server's first request warms up for up to a minute
        r = requests.post(f"{TTS_URL}/tts", timeout=180, json={
            "text": text, "text_lang": "en", "ref_audio_path": self.ref_path,
            "prompt_text": self.ref_text, "prompt_lang": "en", "text_split_method": "cut5",
            "media_type": "wav", "speed_factor": 1.0, "temperature": 0.8, "top_k": 15,
        })
        if r.status_code != 200:
            log.error("Voice server error %s: %s", r.status_code, r.text[:200])
            return None
        audio, sr = sf.read(io.BytesIO(r.content), dtype="float32")
        return audio, sr


def parler_up() -> bool:
    try:
        return requests.get(f"{PARLER_URL}/health", timeout=0.5).status_code == 200
    except requests.RequestException:
        return False


def start_parler() -> None:
    """Start the Parler voice server (its own Python) unless one is already answering; it dies with the app."""
    try:
        requests.get(f"{PARLER_URL}/health", timeout=0.5)
        return  # running (maybe still warming up)
    except requests.RequestException:
        pass
    log.info("Starting the Parler voice server (log: %s)", PARLER_LOG)
    proc = subprocess.Popen([str(PARLER_PY), "-I", str(Path(__file__).with_name("parler_server.py"))],
                            stdout=PARLER_LOG.open("w", encoding="utf-8"), stderr=subprocess.STDOUT,
                            creationflags=subprocess.CREATE_NO_WINDOW)
    atexit.register(lambda: subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True))


class ParlerVoice:
    """One character's voice from the local Parler server (`who`: kumbha or ravana). Until the server is warm, or
    when it fails, `fallback` (a Microsoft voice) says the sentence."""

    name = "parler"
    RECHECK_S = 5  # how often a voice that isn't up yet asks the server again
    KEEP_CHARS = 60  # short lines (fillers, "Okay, I won't.") are kept, so saying them again costs no GPU time
    KEEP_MAX = 100

    def __init__(self, who: str, fallback: "EdgeVoice") -> None:
        self.who, self.fallback = who, fallback
        self._up, self._checked = False, 0.0
        self.kept: dict[str, tuple[np.ndarray, int]] = {}
        self.label = f"Indic Parler-TTS, {who} (local GPU; {fallback.label} until it is ready)"

    def ready(self) -> bool:
        return True

    def synth(self, text: str) -> tuple[np.ndarray, int] | None:
        if not self._up and time.monotonic() - self._checked > self.RECHECK_S:
            self._checked = time.monotonic()
            self._up = parler_up()
            if self._up:
                log.info("Parler voice ready for %s", self.who)
        if text in self.kept:
            return self.kept[text]
        if not self._up:
            return self.fallback.synth(text)
        try:
            r = requests.post(f"{PARLER_URL}/tts", json={"text": text, "who": self.who}, timeout=30)
            r.raise_for_status()
            audio, sr = sf.read(io.BytesIO(r.content), dtype="float32")
            if len(text) <= self.KEEP_CHARS and len(self.kept) < self.KEEP_MAX:
                self.kept[text] = (audio, sr)
            return audio, sr
        except Exception as e:
            log.warning("Parler voice failed (%s): the Microsoft voice speaks", str(e)[:160])
            self._up, self._checked = False, time.monotonic()
            return self.fallback.synth(text)

    def prepare(self, lines: list[str]) -> None:
        """Make these lines in the background once the server is warm: a filler made live would take the GPU
        from the brain right when it is answering."""
        def run() -> None:
            while not parler_up():
                time.sleep(self.RECHECK_S)
            for line in lines:
                if line not in self.kept:
                    self.synth(line)
        threading.Thread(target=run, daemon=True).start()


_kokoro: Kokoro | None = None


def kokoro_model() -> Kokoro:
    """One Kokoro model for every offline voice, loaded the first time one is needed."""
    global _kokoro
    if _kokoro is None:
        _kokoro = Kokoro(str(KOKORO_DIR / "kokoro-v1.0.onnx"), str(KOKORO_DIR / "voices-v1.0.bin"))
    return _kokoro


def kokoro_voice() -> StockVoice:
    return StockVoice(os.getenv("KOKORO_VOICE", "am_onyx"), float(os.getenv("VOICE_SPEED", "1.0")),
                      os.getenv("VOICE_FX", "ultron").strip().lower(), kokoro_model())


def kokoro_chat_voice() -> StockVoice:
    return StockVoice(os.getenv("CHAT_VOICE", "am_michael").strip() or "am_michael",
                      float(os.getenv("CHAT_VOICE_SPEED", "1.1")), "off", kokoro_model())


def edge_voice() -> EdgeVoice:
    # Pallavi (Tamil) says the names right from Tamil script (SAY_AS); every English voice got them wrong
    return EdgeVoice(os.getenv("EDGE_VOICE", "ta-IN-PallaviNeural").strip() or "ta-IN-PallaviNeural",
                     float(os.getenv("VOICE_SPEED", "1.0")), kokoro_voice,
                     tamil_voice=os.getenv("KUMBHA_TAMIL_VOICE", "ta-IN-PallaviNeural").strip() or None)


def edge_chat_voice() -> EdgeVoice:
    return EdgeVoice(os.getenv("CHAT_EDGE_VOICE", "ta-IN-ValluvarNeural").strip() or "ta-IN-ValluvarNeural",
                     float(os.getenv("CHAT_VOICE_SPEED", "1.1")), kokoro_chat_voice)


def make_voice() -> BulbulVoice | ParlerVoice | EdgeVoice | StockVoice | CloneVoice:
    load_dotenv(ROOT / ".env")
    kind = os.getenv("KUMBHA_VOICE", "edge").strip().lower()
    if kind == "bulbul" and os.getenv("SARVAM_API_KEY", "").strip():
        voice = BulbulVoice(os.getenv("BULBUL_VOICE", "kavitha").strip() or "kavitha",
                            os.getenv("SARVAM_API_KEY", "").strip(), edge_voice())
    elif kind == "parler" and PARLER_PY.exists():
        start_parler()
        voice = ParlerVoice("kumbha", edge_voice())
    elif kind == "clone":
        voice = CloneVoice()
    elif kind == "stock":
        voice = kokoro_voice()
    else:
        voice = edge_voice()
    log.info("Voice: %s", voice.label)
    return voice


def make_chat_voice(base) -> BulbulVoice | ParlerVoice | EdgeVoice | StockVoice:
    """The chat character's own voice, a man's: Parler's warm male voice when Kumbha uses Parler, Microsoft's
    (CHAT_EDGE_VOICE) when he uses the online voices, else Kokoro (CHAT_VOICE, plain, no effect)."""
    if isinstance(base, BulbulVoice):
        voice = BulbulVoice(os.getenv("CHAT_BULBUL_VOICE", "gokul_ta_narration").strip() or "gokul_ta_narration",
                            base.key, edge_chat_voice())
    elif isinstance(base, ParlerVoice):
        voice = ParlerVoice("ravana", edge_chat_voice())
    elif isinstance(base, EdgeVoice):
        voice = edge_chat_voice()
    else:
        voice = kokoro_chat_voice()
    log.info("Chat voice: %s", voice.label)
    return voice
