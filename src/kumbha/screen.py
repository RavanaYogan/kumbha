"""Seeing the screen: a screenshot goes to Gemini with the person's question, and the answer comes back to be said aloud.

It runs only when the person asks (the look_at_screen tool). The picture leaves the PC for Google's Gemini API, so
KUMBHA_SCREEN=off in .env turns it off. Nothing is written to disk. Gemini models are tried in turn
(SCREEN_GEMINI_MODELS), on GEMINI_API_KEY, or CHAT_GEMINI_API_KEY if that one isn't set.
"""

import io
import logging
import os
import time

from google import genai
from google.genai import types
from PIL import ImageGrab

log = logging.getLogger("kumbha")

SCREEN_GEMINI_MODELS = "gemini-2.5-flash,gemini-2.5-flash-lite,gemini-3.1-flash-lite"  # fastest first (about 2-3 s)
MAX_SIDE = 1600  # longest side sent; small text stays readable, the upload stays small
JPEG_QUALITY = 80
TIMEOUT_MS = 30_000
QUOTA_REST_S = 60  # a model out of free quota is skipped for this long
PROMPT = ("This is a screenshot of the person's Windows PC screen. Answer their question about it in at most three "
          "short sentences that will be spoken aloud: plain words, no markdown, no lists. Read out exact text, numbers "
          "or error messages when they ask for them. Never read out a password, key, OTP or card number, even if one "
          "is visible. If the answer isn't on the screen, say so.")


def enabled() -> bool:
    return os.getenv("KUMBHA_SCREEN", "on").strip().lower() not in ("0", "off", "no", "false")


def grab() -> bytes:
    """The whole screen (every monitor) as a JPEG, shrunk to MAX_SIDE."""
    img = ImageGrab.grab(all_screens=True).convert("RGB")
    img.thumbnail((MAX_SIDE, MAX_SIDE))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=JPEG_QUALITY)
    return buf.getvalue()


class ScreenReader:
    def __init__(self) -> None:
        key = os.getenv("GEMINI_API_KEY", "").strip() or os.getenv("CHAT_GEMINI_API_KEY", "").strip()
        self.client = genai.Client(api_key=key, http_options=types.HttpOptions(api_version="v1beta", timeout=TIMEOUT_MS)) if key else None
        chain = os.getenv("SCREEN_GEMINI_MODELS") or SCREEN_GEMINI_MODELS
        self.models = [m.strip() for m in chain.split(",") if m.strip()]
        self.resting: dict[str, float] = {}

    def ask(self, jpeg: bytes, question: str) -> str | None:
        """Gemini's answer, or None when no model could be reached."""
        if self.client is None:
            return None
        cfg = types.GenerateContentConfig(system_instruction=PROMPT, temperature=0.2, max_output_tokens=300,
                                          thinking_config=types.ThinkingConfig(thinking_budget=0))
        contents = [types.Part.from_bytes(data=jpeg, mime_type="image/jpeg"), question or "What is on the screen?"]
        for model in self.models:
            if self.resting.get(model, 0) > time.monotonic():
                continue
            try:
                out = (self.client.models.generate_content(model=model, contents=contents, config=cfg).text or "").strip()
                if out:
                    return out
            except Exception as e:  # quota, no internet, timeout: try the next model
                if getattr(e, "code", None) == 429:
                    self.resting[model] = time.monotonic() + QUOTA_REST_S
                log.warning("Screen look with %s failed: %s", model, str(e)[:120])
        return None
