"""Was that the PC talking? Speech from the speakers (a video, a call, a voice sample, Kumbha himself) reaches the
mic too, and Whisper can't tell it from the owner: a sample saying "Kumbhakarna is awake, Master" woke him.

Two parts:
  SpeakerMeter  the speakers' level, read from Windows every 20 ms: were they playing at all during the turn?
  PcSound       what the speakers played, recorded from the sound card's loopback input ("Stereo Mix")

When the speakers were playing during a turn, what they played is transcribed too, and a turn whose words are
mostly the PC's words came from the PC. The owner talking over a video or music says other words, so he's heard.

Comparing the sound itself didn't work on this laptop: its mic array cleans up its own speakers' echo, and the two
recordings drift apart by up to 0.6 s. Comparing words did (20 Dec 2026, 10 sentences played): English playback
matched 0.57-1.00, a voice talking over it 0.00-0.29. Tamil played by the PC isn't caught: the English Whisper turns
it into different nonsense each time.
"""

import difflib
import logging
import os
import re
import threading
import time
from collections import deque

import numpy as np

log = logging.getLogger("kumbha")

ON = os.getenv("PC_SOUND_CHECK", "on").strip().lower() not in ("0", "off", "no", "false")
SR = 16000
STEP_S = 0.02  # how often the speakers' level is read
KEEP_S = 30.0
LOUD = 0.02  # speakers' peak (0..1) below this all through a turn: they weren't playing
SAME_WORDS = 0.6  # share of the turn's words found, in order, in what the PC played


def to_16k(x: np.ndarray, rate: int) -> np.ndarray:
    """Mono audio at `rate` resampled to 16 kHz. Whole multiples (48 kHz) average each group of samples; other rates
    (44.1 kHz: 44100 // 16000 = 2 made 22 kHz audio labelled 16 kHz) are smoothed, then interpolated."""
    if rate == SR or len(x) == 0:
        return x.astype(np.float32)
    k = rate / SR
    if k.is_integer():
        k = int(k)
        return x[: len(x) // k * k].reshape(-1, k).mean(axis=1).astype(np.float32)
    w = round(k)
    if w > 1:  # a short moving average keeps most of what's above 8 kHz from folding back into speech
        x = np.convolve(x, np.ones(w) / w, mode="same")
    n = int(len(x) / k)
    return np.interp(np.arange(n) * k, np.arange(len(x)), x).astype(np.float32)


def words(text: str) -> list[str]:
    """Lower-case words; every Kumbha/Kumbhakarna spelling counts as one word, so the names compare equal."""
    return ["kumbha" if w.startswith("kumbh") else w for w in re.sub(r"[^a-z0-9 ]", " ", text.lower()).split()]


def overlap(heard: str, played: str) -> float:
    """How much of what the mic heard is in what the PC played (0..1), in order."""
    a, b = words(heard), words(played)
    if not a or not b:
        return 0.0
    return sum(m.size for m in difflib.SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks()) / len(a)


class SpeakerMeter:
    """Reads the default speakers' peak level in the background."""

    def __init__(self) -> None:
        self.levels: deque = deque(maxlen=int(KEEP_S / STEP_S))  # (time, peak)
        threading.Thread(target=self._run, name="speaker-meter", daemon=True).start()

    @staticmethod
    def _meter():
        import comtypes
        from comtypes import CLSCTX_ALL
        from pycaw.pycaw import AudioUtilities, IAudioMeterInformation
        comtypes.CoInitialize()
        raw = getattr(dev := AudioUtilities.GetSpeakers(), "_dev", dev)
        return raw.Activate(IAudioMeterInformation._iid_, CLSCTX_ALL, None).QueryInterface(IAudioMeterInformation)

    def _run(self) -> None:
        meter, failures = None, 0
        while True:
            try:
                meter = meter or self._meter()
                self.levels.append((time.monotonic(), float(meter.GetPeakValue())))
                failures = 0
            except Exception as e:  # the speakers changed (headphones plugged in): find the new default
                meter, failures = None, failures + 1
                if failures == 3:
                    log.warning("Can't read the speakers' level: %s", str(e)[:100])
                time.sleep(min(5.0, 0.5 * failures))
            time.sleep(STEP_S)

    def playing(self, start: float, end: float) -> bool:
        peaks = [p for t, p in list(self.levels) if start <= t <= end]
        return bool(peaks) and max(peaks) >= LOUD


class PcSound:
    """Records what the speakers play, from the loopback input, into a 30 s ring (mono at the device's own rate,
    timed); clip() gives it at 16 kHz."""

    def __init__(self) -> None:
        self.blocks: deque = deque()  # (end time, samples)
        self.lock = threading.Lock()
        self.ok = False
        self.stream = None
        self.rate = SR
        threading.Thread(target=self._open, name="pc-sound", daemon=True).start()

    def _open(self) -> None:
        import sounddevice as sd
        names = [n.strip().lower() for n in os.getenv("PC_SOUND_DEVICE", "stereo mix,what u hear,loopback").split(",")]
        devices = [(i, d) for i, d in enumerate(sd.query_devices())
                   if d["max_input_channels"] > 0 and any(n and n in d["name"].lower() for n in names)]
        if not devices:
            log.info("No loopback input (Stereo Mix) found: sound from the PC isn't told apart from you")
            return
        i, d = devices[0]
        rate, ch = int(d["default_samplerate"]), min(2, d["max_input_channels"])
        self.rate = rate
        try:
            self.stream = sd.InputStream(device=i, samplerate=rate, channels=ch, dtype="float32",
                                         callback=lambda data, n, t, s: self._add(data))
            self.stream.start()
            self.ok = True
            log.info("Listening to the PC's own sound on %s, to ignore it", d["name"])
        except Exception as e:
            log.warning("Couldn't open %s (%s): sound from the PC isn't told apart from you", d["name"], str(e)[:100])

    def close(self) -> None:
        self.ok = False
        if self.stream is not None:
            try:
                self.stream.close()
            except Exception as e:
                log.debug("Closing the PC's sound: %s", e)

    def _add(self, data: np.ndarray) -> None:
        x = data.mean(axis=1).astype(np.float32)  # resampled only when a clip is asked for (clip), not every block
        now = time.monotonic()
        with self.lock:
            self.blocks.append((now, x))
            while self.blocks and now - self.blocks[0][0] > KEEP_S:
                self.blocks.popleft()

    def clip(self, start: float, end: float) -> np.ndarray | None:
        """What the speakers played from `start` to `end` (monotonic times), at 16 kHz."""
        with self.lock:
            got = [x for t, x in self.blocks if start <= t <= end + 0.3]
        return to_16k(np.concatenate(got), self.rate) if got else None


class PcCheck:
    """from_pc(audio, end, heard, transcribe): the turn (`heard`, its last sample at monotonic time `end`) came
    from the PC's speakers."""

    def __init__(self) -> None:
        self.meter = SpeakerMeter() if ON else None
        self.sound = PcSound() if ON else None

    def reopen(self, look_again) -> None:
        """Close the loopback input, let look_again() refresh the sound devices, and open it again."""
        if self.sound:
            self.sound.close()
        try:
            look_again()
        finally:
            if self.sound:
                self.sound = PcSound()

    def from_pc(self, audio: np.ndarray, end: float, heard: str, transcribe) -> bool:
        if not (self.sound and self.sound.ok and heard and audio is not None):
            return False
        start = end - len(audio) / SR
        if not self.meter.playing(start, end):
            return False
        played = self.sound.clip(start - 0.5, end)
        if played is None or len(played) < SR // 2:
            return False
        said = transcribe(played)
        share = overlap(heard, said)
        log.debug("Heard %r, the PC played %r: %.2f the same", heard, said, share)
        return share >= SAME_WORDS
