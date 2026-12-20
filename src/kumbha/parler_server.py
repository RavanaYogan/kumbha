"""Kumbha's and Ravana's local voices: AI4Bharat's Indic Parler-TTS (Apache-2.0) on the GPU, served on port 9881.

It runs with its own Python (engines/parler/.venv: torch, transformers 4.46, parler-tts), so it imports nothing from
Kumbha; the app starts it (voices.ParlerVoice) and speaks with the Microsoft voices until it is ready.

  engines/parler/.venv/Scripts/python.exe -I src/kumbha/parler_server.py

POST /tts {"text": ..., "who": "kumbha" | "ravana"} returns a WAV; GET /health says "ok" once warmed up.
Each character is a written description of a voice (Parler makes the voice from it) and a fixed seed, so he
sounds the same every time. Speed: the decoder uses SDPA attention and the whole model is compiled with a static
cache, which makes speech about 1.25x faster than it plays after a warm-up of under a minute. About 2.4 GB of VRAM.
"""

import copy
import io
import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor
import time
import traceback
from http.server import BaseHTTPRequestHandler, HTTPServer

import numpy as np
import soundfile as sf
import torch
from transformers import AutoTokenizer, StaticCache, StoppingCriteria, StoppingCriteriaList

if not hasattr(StaticCache, "max_batch_size"):  # parler-tts reads a name this transformers version calls batch_size
    StaticCache.max_batch_size = property(lambda self: self.batch_size)

from parler_tts import ParlerTTSForConditionalGeneration  # noqa: E402
from parler_tts.modeling_parler_tts import ParlerTTSForCausalLM  # noqa: E402

MODEL = "ai4bharat/indic-parler-tts"
PORT = int(os.getenv("PARLER_PORT", "9881"))
QUALITY = "The recording is very high quality, clear and close-sounding, with no background noise."
VOICES = {  # who: (description, seed). Jaya is the voice Movio Tanglish TTS uses.
    "kumbha": ("Jaya speaks with a slightly low-pitched voice at a moderate pace. " + QUALITY, 42),
    "ravana": ("A male speaker with a warm, slightly low-pitched voice speaks casually at a moderate pace, "
               "like talking to a close friend. " + QUALITY, 42),
}
PAD = 64  # text and description are padded to a multiple of this, so the compiled model sees few shapes
MAX_TOKENS = 1500  # fixed (about 17 s of audio): a changing budget would recompile; StopAt ends each line sooner
CHARS_PER_S = 13  # how fast these voices speak, to guess how long a line should be
compile_on = os.getenv("PARLER_COMPILE", "on").strip().lower() != "off"


class StopAt(StoppingCriteria):
    """Ends a line that runs far past its expected length (Parler sometimes keeps babbling)."""

    def __init__(self, tokens: int) -> None:
        self.tokens = tokens

    def __call__(self, input_ids, scores, **kwargs):
        return torch.full((input_ids.shape[0],), input_ids.shape[-1] >= self.tokens, device=input_ids.device)


def load():
    m = ParlerTTSForConditionalGeneration.from_pretrained(MODEL, torch_dtype=torch.bfloat16, attn_implementation="eager")
    # the T5 text encoder has no SDPA, so only the decoder is rebuilt with it (0.68x to 0.89x real time)
    dc = copy.deepcopy(m.decoder.config)
    dc._attn_implementation = "sdpa"
    dec = ParlerTTSForCausalLM(dc).to(torch.bfloat16)
    dec.load_state_dict(m.decoder.state_dict())
    m.decoder = dec
    m.config.decoder._attn_implementation = "sdpa"
    m = m.to("cuda").eval()
    if compile_on:
        m.generation_config.cache_implementation = "static"
        # "default", not "reduce-overhead": CUDA graphs were 1.5x but slow on every new reply length, tied to one
        # thread and about 4 GB; this is a steady 1.25x on any length after one compile
        m.forward = torch.compile(m.forward)
    return m, AutoTokenizer.from_pretrained(MODEL), AutoTokenizer.from_pretrained(m.config.text_encoder._name_or_path)


model, tok, desc_tok = load()
fps, rate = model.audio_encoder.config.frame_rate, model.config.sampling_rate
gpu = ThreadPoolExecutor(1)  # one line at a time on the GPU
ready = False


def padded(tokenizer, text: str):
    n = len(tokenizer(text).input_ids)
    return tokenizer(text, return_tensors="pt", padding="max_length", max_length=-(-n // PAD) * PAD).to("cuda")


def speak(text: str, who: str) -> np.ndarray:
    desc, seed = VOICES.get(who, VOICES["kumbha"])
    d, p = padded(desc_tok, desc), padded(tok, text)
    secs = len(text) / CHARS_PER_S
    with torch.inference_mode():
        torch.manual_seed(seed)
        torch.cuda.manual_seed(seed)
        audio = model.generate(input_ids=d.input_ids, attention_mask=d.attention_mask, prompt_input_ids=p.input_ids,
                               prompt_attention_mask=p.attention_mask, do_sample=True, temperature=1.0,
                               min_new_tokens=10, max_new_tokens=MAX_TOKENS,
                               stopping_criteria=StoppingCriteriaList([StopAt(int(fps * (secs * 1.8 + 1.5)))]))
    audio = audio.float().cpu().numpy().squeeze()
    loud = np.flatnonzero(np.abs(audio) > 0.01)  # cut the silence it sometimes leaves at the end
    return audio[: loud[-1] + int(rate * 0.15)] if loud.size else audio


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args) -> None:
        pass

    def _send(self, code: int, body: bytes, kind: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        self._send(200 if ready else 503, b"ok" if ready else b"warming up", "text/plain")

    def do_POST(self) -> None:
        try:
            req = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
            t = time.perf_counter()
            audio = gpu.submit(speak, str(req["text"])[:400], str(req.get("who", "kumbha"))).result()
            buf = io.BytesIO()
            sf.write(buf, audio, rate, format="WAV", subtype="PCM_16")
            print(f"{req.get('who')}: {len(audio) / rate:.1f}s audio in {time.perf_counter() - t:.1f}s", flush=True)
            self._send(200, buf.getvalue(), "audio/wav")
        except Exception as e:  # one bad line must not stop the server
            print("error:", traceback.format_exc()[-1500:], flush=True)
            self._send(500, repr(e)[:300].encode(), "text/plain")


def warm_up() -> None:
    """Compile for both characters before the app uses this voice (the first lines take tens of seconds)."""
    global ready
    t = time.perf_counter()
    for who in VOICES:
        speak("Okay.", who)
        speak("Spotify open பண்ணிட்டேன், Master.", who)
    ready = True
    print(f"Ready after {time.perf_counter() - t:.0f}s warm-up, VRAM {torch.cuda.max_memory_allocated() / 1e9:.1f} GB",
          flush=True)


if __name__ == "__main__":
    gpu.submit(warm_up)
    print(f"Parler voice server on 127.0.0.1:{PORT}", flush=True)
    try:
        HTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
    except KeyboardInterrupt:
        sys.exit(0)
