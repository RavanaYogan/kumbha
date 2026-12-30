"""Where each brain runs: a provider (a ready-made preset, or any server with the OpenAI chat API), a model and a key.

There are two brains, Kumbha (commands) and the chat character (Ravana), and each is set the same way in .env, with
KUMBHA_* for Kumbha and CHAT_* for Ravana, or in the widget (Brains), which writes the same lines:

  KUMBHA_BRAIN    auto (Kumbha only: Ollama when it has the model, else Gemini), or a provider below
  KUMBHA_MODEL    the model, or a few separated by commas: the next takes over when one is out of quota or busy
  KUMBHA_URL      the server's address: needed for custom, or to point a preset at another machine or port
  KUMBHA_API_KEY  the key; empty = the provider's usual variable (GROQ_API_KEY, OPENAI_API_KEY...)

CHAT_BRAIN also takes "same": Ravana uses Kumbha's provider, model and key.

Most providers speak the OpenAI chat API, so one brain (brains.OpenAIBrain) covers them all; Ollama and Gemini
have brains of their own. A new OpenAI-compatible provider is one line in PRESETS. The older settings (OLLAMA_MODEL,
OLLAMA_URL, GEMINI_MODELS, CHAT_GEMINI_MODELS, CHAT_GEMINI_API_KEY) still work when the new ones are empty.

Keys stay in .env on this PC: they're never logged, never sent to the widget, and only go to the provider's server.
"""

import ipaddress
import os
from dataclasses import dataclass, field, replace
from urllib.parse import urlsplit

import requests

OLLAMA_URL = "http://127.0.0.1:11434"
OLLAMA_MODEL = "qwen3:4b-instruct"  # local model for commands: ~4 GB on the GPU, under a second per command
KUMBHA_GEMINI_MODELS = "gemini-2.5-flash,gemini-3.1-flash-lite,gemini-2.5-flash-lite"
CHAT_GEMINI_MODELS = "gemini-3.1-flash-lite,gemini-2.5-flash-lite,gemini-flash-lite-latest,gemini-2.5-flash"
ROLES = {"kumbha": "KUMBHA", "chat": "CHAT"}
MAX_MODEL, MAX_URL, MAX_KEY = 200, 300, 400  # characters, for what the widget sends


@dataclass(frozen=True)
class Provider:
    name: str
    title: str
    kind: str  # "ollama", "gemini" or "openai" (any server with the OpenAI chat-completions API)
    url: str = ""
    key_env: str = ""  # the provider's usual key variable, read when <ROLE>_API_KEY is empty
    local: bool = False  # runs on this PC (or the home network): no key, and a first answer may wait for the model to load
    hint: str = ""  # one line for the widget: what it is, where to get a key


PRESETS = [
    Provider("ollama", "Ollama", "ollama", OLLAMA_URL, local=True,
             hint="Free and offline, on this PC. Kumbha starts it himself; pull a model first."),
    Provider("gemini", "Gemini", "gemini", key_env="GEMINI_API_KEY",
             hint="Google. Free key at aistudio.google.com/apikey"),
    Provider("openai", "OpenAI", "openai", "https://api.openai.com/v1", "OPENAI_API_KEY",
             hint="Paid key at platform.openai.com/api-keys"),
    Provider("groq", "Groq", "openai", "https://api.groq.com/openai/v1", "GROQ_API_KEY",
             hint="Very fast. Free key at console.groq.com/keys"),
    Provider("openrouter", "OpenRouter", "openai", "https://openrouter.ai/api/v1", "OPENROUTER_API_KEY",
             hint="Hundreds of models behind one key: openrouter.ai/keys"),
    Provider("mistral", "Mistral", "openai", "https://api.mistral.ai/v1", "MISTRAL_API_KEY",
             hint="Key at console.mistral.ai"),
    Provider("deepseek", "DeepSeek", "openai", "https://api.deepseek.com/v1", "DEEPSEEK_API_KEY",
             hint="Key at platform.deepseek.com"),
    Provider("together", "Together", "openai", "https://api.together.xyz/v1", "TOGETHER_API_KEY",
             hint="Open models. Key at api.together.ai"),
    Provider("lmstudio", "LM Studio", "openai", "http://127.0.0.1:1234/v1", local=True,
             hint="On this PC: load a model and start LM Studio's server"),
    Provider("llamacpp", "llama.cpp", "openai", "http://127.0.0.1:8080/v1", local=True,
             hint="On this PC: llama-server -m model.gguf"),
    Provider("vllm", "vLLM", "openai", "http://127.0.0.1:8000/v1", local=True,
             hint="Your own GPU server: vllm serve <model>"),
    Provider("custom", "Custom", "openai",
             hint="Any server with the OpenAI chat API: give its address (…/v1)"),
]
PROVIDERS = {p.name: p for p in PRESETS}


@dataclass
class BrainConfig:
    """One brain's settings, read from the environment. `key` is never shown or logged."""
    role: str
    provider: Provider
    models: list[str] = field(default_factory=list)
    url: str = ""
    key: str = field(default="", repr=False)
    auto: bool = False  # KUMBHA_BRAIN=auto: Ollama if it has the model, else Gemini

    def describe(self) -> str:
        model = self.models[0] if self.models else "no model set"
        return f"{self.provider.title}: {model}" + (" (auto)" if self.auto else "")

    def public(self) -> dict:
        """What the widget may see: everything but the key."""
        return {"provider": "auto" if self.auto else self.provider.name, "model": ", ".join(self.models), "url": self.url,
                "key_set": bool(self.key), "key_env": self.provider.key_env, "describe": self.describe()}


def _env(name: str) -> str:
    return os.getenv(name, "").strip()


def model_chain(text: str) -> list[str]:
    """'a, b,c' -> ['a', 'b', 'c'] (also takes a single model, or the old 'model  (comment)' style)."""
    return [m.strip().split()[0] for m in (text or "").split(",") if m.strip()]


def config(role: str, provider: str | None = None) -> BrainConfig:
    """The settings of `role` ("kumbha" or "chat"), or of another `provider` for that role (auto falling back to
    Gemini). The role's own MODEL, URL and API_KEY only go with the provider they were set for: a fallback never
    gets another provider's model, address or key."""
    pre = ROLES[role]
    chosen = (_env(f"{pre}_BRAIN") or ("auto" if role == "kumbha" else "gemini")).lower()
    if role == "chat" and chosen == "same" and provider is None:
        return replace(config("kumbha"), role="chat")
    name = (provider or chosen).lower()
    auto = name == "auto" and role == "kumbha"
    p = PROVIDERS.get("ollama" if auto else name)
    if p is None:
        raise ValueError(f"{pre}_BRAIN={name} isn't a provider Kumbha knows: use one of {', '.join(PROVIDERS)}")
    own = name == chosen or (chosen == "auto" and p.name == "ollama")

    def mine(key: str) -> str:
        return _env(f"{pre}_{key}") if own else ""

    models = model_chain(mine("MODEL"))
    url = mine("URL") or p.url
    key = mine("API_KEY") or (_env(p.key_env) if p.key_env else "")
    if p.kind == "ollama":  # the older settings, when the new ones are empty
        models = models or model_chain(_env("OLLAMA_MODEL")) or [OLLAMA_MODEL]
        url = mine("URL") or _env("OLLAMA_URL") or OLLAMA_URL
    elif p.kind == "gemini":
        if role == "kumbha":
            models = models or list(dict.fromkeys(model_chain(_env("GEMINI_MODEL")) + model_chain(_env("GEMINI_MODELS") or KUMBHA_GEMINI_MODELS)))
        else:
            models = models or model_chain(_env("CHAT_GEMINI_MODELS") or CHAT_GEMINI_MODELS)
            key = key or _env("CHAT_GEMINI_API_KEY")
    return BrainConfig(role, p, models, url.rstrip("/"), key, auto)


def is_local(url: str) -> bool:
    """This PC or the home network (where plain http is fine)."""
    host = urlsplit(url).hostname or ""
    if host in ("localhost",):
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return host.endswith((".local", ".lan", ".home.arpa"))
    return ip.is_loopback or ip.is_private or ip.is_link_local


def check_url(url: str, key: str) -> str | None:
    """Why this address can't be used, or None. A key is only ever sent over https, or to this PC / the home network."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return "The address must start with http:// or https://"
    if parts.username or parts.password:
        return "Put the key in the key field, not in the address"
    if parts.scheme == "http" and key and not is_local(url):
        return "Over the internet the address must be https://, or the key would travel unencrypted"
    return None


def server_models(url: str, key: str, timeout: float = 6) -> list[str]:
    """The models an OpenAI-compatible server offers (GET /models). Raises on a bad key or a server that isn't there."""
    r = requests.get(f"{url.rstrip('/')}/models", headers={"Authorization": f"Bearer {key}"} if key else {}, timeout=timeout)
    if r.status_code in (401, 403):
        raise PermissionError("the key was refused")
    r.raise_for_status()
    data = r.json()
    items = data.get("data", data.get("models", [])) if isinstance(data, dict) else data
    return [str(m.get("id") or m.get("name")) for m in items if isinstance(m, dict) and (m.get("id") or m.get("name"))]


def pick_model(cfg: BrainConfig) -> list[str]:
    """The models to use: the ones set, or the only model a local server has loaded. Otherwise say what to set."""
    if cfg.models:
        return cfg.models
    var = f"{ROLES[cfg.role]}_MODEL"
    try:
        found = server_models(cfg.url, cfg.key)
    except Exception as e:
        raise RuntimeError(f"{cfg.provider.title} at {cfg.url} isn't answering ({str(e)[:80]}), and {var} isn't set") from None
    if len(found) == 1:
        return found
    some = ", ".join(found[:6]) + (" ..." if len(found) > 6 else "")
    raise RuntimeError(f"Pick a model (widget: Brains, or {var} in .env): {cfg.provider.title} has {some or 'no models'}")


def clean(value, limit: int) -> str:
    """A value for .env from the widget: text, not too long, and no line breaks or control characters (a line
    break would let it write other settings)."""
    if not isinstance(value, str):
        raise ValueError("expected text")
    value = value.strip()
    if len(value) > limit or any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise ValueError("too long, or has a line break")
    return value


def _line(key: str, value: str) -> str:
    if value and all(c.isalnum() or c in "-_.:/@+,=" for c in value):
        return f"{key}={value}"
    return f'{key}="' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'  # python-dotenv reads these escapes


def save_env(updates: dict[str, str]) -> None:
    """Write settings into .env and the running app. Other lines and comments stay as they are; an empty value
    removes the setting. A commented-out example ("# KUMBHA_MODEL=...") stays, with the setting after it."""
    from kumbha import ROOT
    path = ROOT / ".env"
    text = path.read_bytes().decode("utf-8") if path.exists() else ""
    nl = "\r\n" if "\r\n" in text else "\n"
    lines = text.splitlines()
    for key, value in updates.items():
        active = [i for i, l in enumerate(lines) if l.split("=", 1)[0].strip() == key]
        example = next((i for i, l in enumerate(lines) if l.lstrip("# ").split("=", 1)[0].strip() == key), None)
        for i in reversed(active[1:]):
            del lines[i]
        if active and value:
            lines[active[0]] = _line(key, value)
        elif active:
            del lines[active[0]]
        elif value and example is not None:
            lines.insert(example + 1, _line(key, value))
        elif value:
            lines.append(_line(key, value))
        if value:
            os.environ[key] = value
        else:
            os.environ.pop(key, None)
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes((nl.join(lines) + nl).encode("utf-8"))
    os.replace(tmp, path)
