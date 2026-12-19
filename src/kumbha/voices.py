"""Text-to-speech voices. KUMBHA_VOICE in .env picks one:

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
import io
import logging
import os
import re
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
        for pattern, spoken in SAY_AS.get((voice or self.voice)[:2], []):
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
                      float(os.getenv("CHAT_VOICE_SPEED", "1.0")), "off", kokoro_model())


def make_voice() -> EdgeVoice | StockVoice | CloneVoice:
    load_dotenv(ROOT / ".env")
    kind = os.getenv("KUMBHA_VOICE", "edge").strip().lower()
    if kind == "clone":
        voice = CloneVoice()
    elif kind == "stock":
        voice = kokoro_voice()
    else:
        # Pallavi (Tamil) says the names right from Tamil script (SAY_AS); every English voice got them wrong
        voice = EdgeVoice(os.getenv("EDGE_VOICE", "ta-IN-PallaviNeural").strip() or "ta-IN-PallaviNeural",
                          float(os.getenv("VOICE_SPEED", "1.0")), kokoro_voice,
                          tamil_voice=os.getenv("KUMBHA_TAMIL_VOICE", "ta-IN-PallaviNeural").strip() or None)
    log.info("Voice: %s", voice.label)
    return voice


def make_chat_voice(base: EdgeVoice | StockVoice | CloneVoice) -> EdgeVoice | StockVoice:
    """The chat character's own voice, a man's: Microsoft's Indian voice (CHAT_EDGE_VOICE) when Kumbha uses the
    online voices, else Kokoro (CHAT_VOICE, plain, no effect)."""
    if isinstance(base, EdgeVoice):
        voice = EdgeVoice(os.getenv("CHAT_EDGE_VOICE", "ta-IN-ValluvarNeural").strip() or "ta-IN-ValluvarNeural",
                          float(os.getenv("CHAT_VOICE_SPEED", "1.0")), kokoro_chat_voice)
    else:
        voice = kokoro_chat_voice()
    log.info("Chat voice: %s", voice.label)
    return voice
