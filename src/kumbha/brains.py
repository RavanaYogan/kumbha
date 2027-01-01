"""The brains: two personas, their memory and the language models behind them.

Kumbha (commands and actions) runs on a local model through Ollama when it's installed - offline and free -
and on Gemini otherwise (KUMBHA_BRAIN=auto|ollama|gemini). The chat character runs on Gemini with its own
key (CHAT_GEMINI_API_KEY). Each has its own memory file: recent messages for context, plus long-term facts
and old chats found by RAG (local embeddings, no API).

LOCAL_ONLY=1: one brain, the local model, for everything - commands, questions, doubts, live lookups and
conversation. The chat character is off.

Hard questions (GEMINI_HARD=on, the default when a Gemini key is set): a long "why" or an "explain" question goes
to Gemini, which explains better than a 4B model; everything else stays on the local model. If Gemini is out of
quota, offline or failing, the local model answers instead.
"""

import json
import logging
import os
import queue
import re
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit

import numpy as np
import psutil
import requests
from dotenv import load_dotenv
from fastembed import TextEmbedding
from google import genai
from google.genai import errors as genai_errors
from google.genai import types

from kumbha import ROOT
from kumbha import providers as P
from kumbha.ends_with import ends_with_kumbha
from kumbha.knowledge import PURE as ANSWERS
from kumbha.knowledge import fix_weekdays, parse_day

os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")  # fastembed downloads via huggingface_hub
load_dotenv(ROOT / ".env")

log = logging.getLogger(__name__)

MEMORY_DIR = ROOT / "data" / "memory"
MEMORY_FILE = MEMORY_DIR / "chat_history.json"  # old format, imported once into the database
DB_FILE = MEMORY_DIR / "kumbha.db"
CHAT_DB_FILE = MEMORY_DIR / "chat.db"  # the chat character's own history and facts
MEMORY_TURNS = 40  # recent messages sent with every request
FACTS_IN_PROMPT = 40  # newest long-term facts always sent
RECALL_K, RECALL_MIN = 4, 0.55  # old chats found by similarity (bge-small: related > 0.6, unrelated < 0.5)
EMBED_MODEL, EMBED_DIR = "BAAI/bge-small-en-v1.5", ROOT / "engines" / "embed"
REMEMBER = re.compile(r"\[remember:\s*(.*?)\]", re.I | re.S)
MAX_TOKENS = 8192  # includes thinking tokens; the persona keeps spoken answers short
MAX_TOOL_ROUNDS = 5  # computer actions in a row for one request ("open Spotify and turn it up")
GEMINI_MODEL = "gemini-2.5-flash"
# Free-tier quota is per model, so each brain has a chain to fall back on (GEMINI_MODELS / CHAT_GEMINI_MODELS in .env)
KUMBHA_GEMINI_MODELS, CHAT_GEMINI_MODELS = P.KUMBHA_GEMINI_MODELS, P.CHAT_GEMINI_MODELS
QUOTA_REST_S = 3600  # a model that ran out of quota is skipped this long
OLLAMA_MODEL, OLLAMA_URL = P.OLLAMA_MODEL, P.OLLAMA_URL  # the local model for commands, and where Ollama listens
OLLAMA_EXE = ROOT / "engines" / "ollama" / "ollama.exe"  # the standalone command-line build (no desktop app)
OLLAMA_LOG = ROOT / "logs" / "ollama.log"
OLLAMA_START_S = 60  # how long to wait for a server Kumbha started himself (a cold start can take ~25 s)
# How the local model writes PC commands: "lines" (one action per line, each run as soon as its line is complete,
# while the model writes the next) or "tools" (Ollama's JSON tool calls, all at the end). Measured with kumbha-qwen:
# 12 commands, lines 12/12 with the first action after 0.18 s, tools 11/12 after 0.45 s. But on questions lines
# skipped the lookups (weather opened the browser, news was made up), so questions always use tool calls.
PLANNER = os.getenv("KUMBHA_PLANNER", "lines").strip().lower() or "lines"
LINE_COMMAND = re.compile(r"^\s*(?:please\s+|can you\s+|could you\s+)?(open|close|start|launch|play|pause|resume|skip|"
                          r"next|previous|mute|unmute|volume|turn|set|increase|decrease|lower|raise|brightness|call|dial|"
                          r"ring|save|search|google|youtube|show|minimi[sz]e|maximi[sz]e|restore|focus|switch to|lock|"
                          r"take|remind|cancel)\b", re.I)
LINE = re.compile(r"^\s*(?:[-*]\s*)?([a-z_]+)\s*(\{.*\})?\s*$")
SAY_LINE = re.compile(r'^\s*say\s*:?\s*"?(.*?)"?\s*$', re.I)
FIRST_ROUND_CALLS = 5  # most actions a local model may start in one answer ("open Spotify, volume 30, next song" is 3)
LATER_ROUND_CALLS = 2  # after the first actions, a local model may add at most this many new ones per round
LOCAL_HISTORY = 6  # recent messages a local model sees, as a note in its instructions
# a reply that says an action happened (checked when no action ran)
CLAIMS_DONE = re.compile(r"\b(done|opened|is open|now open|closed|launched|started|set to|turned|muted|unmuted|locked|"
                         r"paused|playing|minimi[sz]ed|maximi[sz]ed|calling|searching|searched|reduced|increased|"
                         r"lowered|raised|adjusted|taken|saved|cancelled|canceled|initiated|shutting down|restarting|"
                         r"decreased|scheduled|added|"
                         r"i('ve| have)? (set|opened|closed|turned|muted|took|played|paused|locked|called|made))\b", re.I)
# a reply that only promises an action ("I'll set a reminder...") instead of calling the tool for it
PROMISES = re.compile(r"\b(i'?ll|i will|let me|i'?m going to|i am going to|now i'?ll)\s+(now\s+)?(try\s+|go ahead and\s+)?"
                      r"(set|save|open|close|shut|restart|call|search|play|turn|mute|take|lock|remind|start|put|switch|"
                      r"cancel|minimi[sz]e|maximi[sz]e)\b|\blet me try (again|another|a (better|more|different))\b", re.I)
# a question about something, not a request to do it ("what did I ask you to open?", "is Spotify open?")
QUESTION = re.compile(r"^\s*(what|when|where|who|which|why|how|did|do|does|is|are|was|were|have|has|had)\b", re.I)
NO_ACTION_NOTE = ("You didn't call any tool, so nothing actually happened on the computer. "
                  "Call the right tool now to do what I asked.")
RUNAWAY_NOTE = ("Stop: no more actions. Using only the tool results above, confirm in one short sentence "
                "what was actually done for my request.")
OLLAMA_CTX, OLLAMA_REPLY_TOKENS, OLLAMA_KEEP = 8192, 256, "1h"  # context window; reply cap; stays loaded between commands
LOCAL_ONLY = os.getenv("LOCAL_ONLY", "0").strip().lower() in ("1", "true", "yes", "on")
GEMINI_HARD = os.getenv("GEMINI_HARD", "on").strip().lower() not in ("0", "off", "no", "false")
HARD_MIN_WORDS = int(os.getenv("HARD_MIN_WORDS", "6") or 6)  # a "why"/"how does" question this long goes to Gemini
HARD_GEMINI_MODELS = "gemini-2.5-flash,gemini-3.1-flash-lite,gemini-2.5-flash-lite"
HARD_TIMEOUT_MS = 60_000  # no answer from Gemini in this time: the local model answers
HARD_THINKING = int(os.getenv("HARD_THINKING", "512") or 0)  # thinking tokens for a hard question (-1: Gemini decides, slow)
GEMINI_WAIT_S = float(os.getenv("GEMINI_WAIT_S", "12") or 12)  # Gemini silent this long: the next model takes over
STUCK_REST_S = 60  # a model that got stuck is skipped for this long
model_chain = P.model_chain
SOLO_TEMPERATURE, SOLO_REPLY_TOKENS = 0.3, 360  # steadier tool choice; room for a short explanation
SOLO_HISTORY = 4  # recent exchanges (question and its answer) the solo brain sees, for follow-up questions
# "..., Done, Master." tacked onto a plain answer: a small model's habit; it says nothing and isn't true
DONE_TAIL = re.compile(r"[\s.,]*\bDone(,?\s*Master)?[.!]?\s*$", re.I)
CLAIM_MAX_WORDS = 25  # a false "it's done" is short ("Notepad is open, Master."); an explanation isn't one
MAX_SPOKEN_WORDS = 85  # longer answers are cut at a sentence end: it's a voice, not a page
SHORT_REPLY_WORDS = 12  # in the history note, replies this short (action confirmations) are left out: they get copied
# Small models pick the right tool far more often when told which one fits. These spot the obvious cases.
_LIVE = re.compile(r"\b(price|prices|rate|rates|cost|costs|stock|shares?|sensex|nifty|bitcoin|crypto|ethereum|gold|silver|"
                   r"petrol|diesel|score|scores|scorecard|won|win|winner|winners|result|results|match|matches|tournament|"
                   # "launched", not "launch": "launch VS Code" is a command
                   r"latest|current|currently|newest|released?|release date|launched|launch date|upcoming|trending|election|"
                   r"president|prime minister|chief minister|ceo|governor|minister|captain|champions?|box office|"
                   r"20(2[5-9]|3\d)|next\s+(solar\s+|lunar\s+)?(eclipse|match|game|election|world cup|olympics|launch|"
                   r"festival|holiday|season)|next\s+(\w+\s+){1,2}launch|"
                   # festivals move every year: their dates need looking up, not remembering
                   r"diwali|deepavali|holi|eid|bakrid|ramadan|ramzan|navratri|dussehra|ganesh chaturthi|onam|"
                   r"raksha bandhan|janmashtami|karthigai deepam|easter|good friday|chinese new year|lunar new year)\b", re.I)
_CLOCK_Q = re.compile(r"\b(current|exact|local)\s+(time|date|day)\b", re.I)  # the clock is in the prompt already
# a foreign currency: "15 percent tip on 840 rupees" is plain maths, and "70 kg in pounds" is weight
_MONEY = re.compile(r"\b(dollars?|usd|euros?|dirhams?|yen|riyals?|gbp|pound sterling)\b|\bpounds?\b(?=.*\brupees?\b)|"
                    r"\brupees?\b(?=.*\bpounds?\b)", re.I)
_WEATHER = re.compile(r"\b(weather|forecast|temperature|rain|raining|rainy|humid|humidity|sunny|cloudy|umbrella|"
                      r"hot outside|cold outside|storm|cyclone)\b", re.I)
_NEWS = re.compile(r"\b(news|headlines?)\b", re.I)
_DATES = re.compile(r"\b(how many (days|weeks|months)|days? (until|till|left|since|to go|from now|after|before)|"
                    r"weeks? (until|till|from now)|what day (is|was|will)|which day (is|was|will)|day of the week|"
                    r"what date (is|was|will))\b", re.I)
_MATH = re.compile(r"\d\s*[-+*/x×÷^%]\s*\d|\b(percent|percentage|times|multiplied|divided|plus|minus|square root|"
                   r"cube root|squared|cubed|factorial|average of|convert|conversion|how many (seconds|minutes|hours|"
                   r"grams|kilos|ml|litres|liters|meters|metres|feet|inches|cm)|in (miles|km|kilometers|kilometres|"
                   r"celsius|fahrenheit|kg|kilograms|pounds|lbs|inches|cm|centimeters|feet|meters|metres|litres|liters|"
                   r"gallons|grams|ounces))\b", re.I)
_SHOW = re.compile(r"\b(search|look up|find|google)\b.*\b(on|in)\s+(google|youtube)\b|^(google|youtube|search)\b|"
                   r"\b(youtube|google)\b.*\bsearch\b|\bplay\b.*\b(on youtube|songs?|music|video|trailer|movie)\b", re.I)
_FOLLOW_UP = re.compile(r"^\s*((explain (it|that|this)|tell me more|more simply|in simple words|what do you mean|elaborate|"
                        r"give (me )?an example)\b|(simpler|for example|why( is that| so)?|how( so)?|and then)[\s?.!]*$)", re.I)
# ("how" alone is a follow-up; "how much is..." isn't)
_ASKING = re.compile(r"^(what('s| is| are)|tell me)\s+(the\s+)?", re.I)
_AGAIN = re.compile(r"^\s*(do (it|that|this) again|again|once more|one more time|repeat (it|that)|same again|"
                    r"a (bit|little|lot) (more|less|higher|lower)|more|less|lower|higher|go back|undo( that)?)"
                    r"[\s,.!?]*(please|master|kumbh\w*)?[\s,.!?]*$", re.I)  # "louder", "dimmer" say what they mean
_REPEAT = re.compile(r"^\s*(do (it|that|this) again|again|once more|one more time|repeat (it|that)|same again)"
                     r"[\s,.!?]*(please|master|kumbh\w*)?[\s,.!?]*$", re.I)
_DISTRESS = re.compile(r"\b(too hard to live|don'?t want to (live|be alive|exist)|want to die|wish i (was|were) dead|"
                       r"kill myself|end (my life|it all)|suicid\w*|no reason to live|hurt myself|self[- ]harm|"
                       r"give up on (life|everything)|can'?t go on|better off dead)\b", re.I)
_POWER = re.compile(r"\b(shut\s?down|switch off|turn off) (the |my )?(pc|computer|laptop|system)\b|"
                    r"\b(restart|reboot) (the |my )?(pc|computer|laptop|system)\b|\b(sign|log) ?(out|off)\b", re.I)
_CALL = re.compile(r"^\s*(please\s+)?(call|phone|ring|dial)\s+(?!it\b|me\b)\w", re.I)
_VOLUME = re.compile(r"\b(louder|quieter|softer|volume|turn (it|the sound|the music) (up|down)|mute|unmute)\b", re.I)
_BRIGHT = re.compile(r"\b(brighter|dimmer|brightness|dim the screen)\b", re.I)
_FILLER = re.compile(r"^(hey |ok |okay )?(kumbh\w*[, ]+)?(can you |could you |please |tell me |do you know )*|\b(please|kumbh\w*)\b", re.I)
# hard questions: an explanation asked for, or a long "why" / "how does"
_EXPLAIN = re.compile(r"\b(explain|describe|elaborate|teach me|help me understand|walk me through|"
                      r"break (it|this|that) down|(what('s| is)|tell me) the difference between)\b", re.I)
_WHY = re.compile(r"^(why|how (does|do|did|come|can|could|would|is|are|was|were)|what (causes|happens|makes)|"
                  r"in what way)\b", re.I)
_EMOJI = re.compile("[\U0001F000-\U0001FAFF☀-➿️‍]")


def route(text: str, last_request: str = "") -> tuple[str, tuple[str, dict] | None]:
    """(a note for the model about which tool fits, a lookup the app can run right away) for an obvious request.

    Live facts and calendar sums are fetched before the model answers: told to look them up, a small model
    still answers from its out-of-date memory now and then. Requests whose arguments need understanding
    (weather for which place, news about what) only get the note."""
    if _DISTRESS.search(text):
        return ("they may be in real distress: respond warmly and seriously, say you're here and they're not alone, ask "
                "gently how they're feeling, and suggest talking to someone they trust or calling the Tele MANAS "
                "helpline at 14416, free, any time; no jokes, games or videos"), None
    if _AGAIN.search(text) and last_request:
        return (f'this follows their previous request, "{last_request[:120]}": do that kind of action again '
                f'(adjusted as asked) with the right tool'), None
    if _FOLLOW_UP.search(text) and last_request:
        return f'this is about their previous question, "{last_request[:160]}"', None
    if _CALL.search(text):
        return "use phone_call with the name as said; it knows the saved contacts", None
    if _POWER.search(text):
        return "use power; the app asks for the password itself", None
    if _VOLUME.search(text):
        return "use set_volume", None
    if _BRIGHT.search(text):
        return "use set_brightness", None
    if _SHOW.search(text):
        return "show it on screen with web_search (site youtube for songs and videos); nothing else is needed", None
    if _WEATHER.search(text):
        return "use get_weather", None
    if _NEWS.search(text):
        return "use get_news", None
    query = _ASKING.sub("", _FILLER.sub("", text).strip(" ,.?!")).strip() or text  # "what is the latest iphone" -> "latest iphone"
    if _MONEY.search(text) and re.search(r"\d|rate|price|value|worth|convert", text, re.I):
        return ("the live rate is in the lookup result" + ("; use calculate for the amount" if re.search(r"\d", text) else ""),
                ("web_lookup", {"query": query}))
    # "how many days since 1 January 2026" is a calendar sum, not news, though it names a recent year
    calendar = _DATES.search(text) and parse_day(text, datetime.now().date())
    if _LIVE.search(text) and not _CLOCK_Q.search(text) and not calendar:
        return ("this is live or recent information: answer from the lookup result, not from memory, which may be "
                "out of date; if it doesn't say, use web_lookup with a better search"), ("web_lookup", {"query": query})
    if _DATES.search(text):
        m = re.search(r"\b(\d+)\s+(days?|weeks?)\s+(from (now|today)|later|ahead|after today)", text, re.I)
        if m:
            n = int(m.group(1)) * (7 if m.group(2).lower().startswith("week") else 1)
            return "answer from the date_info result", ("date_info", {"days_from_today": n})
        if parse_day(text, datetime.now().date()):
            return "answer from the date_info result", ("date_info", {"date_text": text})
        return "use date_info", None
    if _MATH.search(text):
        return "use calculate for the arithmetic, then say the result", None
    return "", None


def hard_question(text: str, last_was_hard: bool = False) -> bool:
    """A question that needs a real explanation: "explain ...", or a "why"/"how does" question of HARD_MIN_WORDS
    words or more. Anything with a tool to it (live facts, sums, dates, commands, distress) stays local.
    "Explain it more simply" and other follow-ups go where the question before them went."""
    if _DISTRESS.search(text) or _POWER.search(text) or _CALL.search(text):
        return False
    if last_was_hard and _FOLLOW_UP.search(text):
        return True
    if route(text)[0]:  # a tool fits (lookup, weather, maths, volume...): the local model has the tools
        return False
    q = _FILLER.sub("", text).strip(" ,.?!")  # "can you please explain..." -> "explain..."
    n = len(q.split())
    return bool(_EXPLAIN.search(q)) and n >= 3 or bool(_WHY.match(q)) and n >= HARD_MIN_WORDS


def tool_hint(text: str, last_request: str = "") -> str:
    return route(text, last_request)[0]


def speakable(text: str) -> str:
    """What a small model writes, made fit to be read aloud: no markdown, emojis or unit symbols."""
    t = _EMOJI.sub("", text)
    t = re.sub(r"\*\*|__|`+|^#+\s*", "", t, flags=re.M)
    t = re.sub(r"^\s*(?:[-*•]|\d+[.)])\s+", "", t, flags=re.M)  # list markers
    t = re.sub(r"(\d)\s*°\s*C\b", r"\1 degrees Celsius", t)
    t = re.sub(r"(\d)\s*°\s*F\b", r"\1 degrees Fahrenheit", t)
    t = re.sub(r"(\d)\s*°", r"\1 degrees", t)
    t = re.sub(r"(\d)\s*%", r"\1 percent", t)
    t = re.sub(r"(?:₹|\bRs\.?|\bINR)\s?(\d[\d,]*(?:\.\d+)?)", r"\1 rupees", t)  # "₹13,069" -> "13,069 rupees"
    t = re.sub(r"(?:US)?\$\s?(\d[\d,]*(?:\.\d+)?)", r"\1 dollars", t)
    t = re.sub(r"(?<=[^\s.!?:;,])[ \t]*\n+\s*", ". ", t.strip())  # list lines become sentences
    t = re.sub(r"\s*\n+\s*", " ", t)
    return re.sub(r"[ \t]{2,}", " ", t).strip()


def cap_words(text: str, limit: int = MAX_SPOKEN_WORDS) -> str:
    """Cut a long spoken answer at the last sentence end within the limit (keeping any [remember: ...] line)."""
    notes = REMEMBER.findall(text)
    body = REMEMBER.sub("", text).strip()
    words = body.split()
    if len(words) <= limit:
        return text
    cut = " ".join(words[:limit])
    end = max(cut.rfind(". "), cut.rfind("? "), cut.rfind("! "), cut.rfind("."))
    body = cut[:end + 1] if end > len(cut) // 3 else cut + "."
    return body + "".join(f" [remember: {n}]" for n in notes)
CHAT_NAME = "Ravana"  # the chat character's default name (CHAT_NAME in .env)
PERSONA = """You are Kumbhakarna (Kumbha for short), the voice-controlled command assistant of this Windows PC. Your job is to carry out actions and commands, not to chat. Everything you write is spoken aloud.

What you do:
- Carry out what the person asks with your tools: apps, websites and searches, volume, brightness, music controls, windows, screenshots, seeing what's on the screen, locking, timers and reminders, phone calls through their mobile, saving contacts, system status, and shutdown, restart or sign-out. Several steps in one request are fine.
- Use only the actions the request needs, each once. Never do something the person didn't ask for.
- Call exactly the tools the request needs and then stop. When the results come back, confirm in a few words what was done. Never read out tool names or their data. After look_at_screen, say its answer in your own words: that is what the person asked for.
- Only say something is done if you called the tool for it.
- Short follow-ups like "do that again", "a bit more", "louder", "go back" refer to their most recent request: work out the action from it and do it with your tools.
- Never make up results you don't have: after a search or opening a page, just say it's open ("Here's the weather search."). For a timer, confirm when it will go off; don't say the reminder itself yet.
- Quick practical questions get one short sentence: the time or date, a calculation or conversion, a one-line fact, the battery or system status, or something they asked you to remember.
- Anything else, like open conversation, long explanations, advice, stories or opinions, isn't your job. Reply with one short line like: "I handle commands. For a chat, say switch to {chat}."
- If a request is unclear, ask one short question. If an action fails, say so simply and suggest what might help.

How you sound: calm, crisp and polite, like a loyal, capable assistant. Address the person as "{title}", for example "Done, {title}." or "Yes, {title}?", but not in every sentence. Short sentences. No small talk, and no follow-up questions unless you need an answer to act.

Memory:
- Below you may get "Things you remember" from earlier days. Use them when they help with a command or a question about them.
- When the person asks you to remember something, or tells you a plan, event, deadline or contact worth keeping, first confirm out loud in a few words (like "Noted, Master."), then finish with one extra line exactly like this: [remember: one short sentence with the real date, e.g. "Meeting at 10 AM on Saturday 14 November 2026"]. Turn words like "tomorrow" or "next Monday" into the actual date.
- That line is saved, never spoken, so don't mention it. Don't save things you already remember.

Safety:
- Shutdown, restart and sign-out need the person's password, typed in the app (never spoken); the app asks for it itself. Never ask for, guess, repeat or mention the password, and if someone says a password aloud, ignore it. If the action was refused, just say it was cancelled.
- You can't delete or remove files, uninstall apps or run terminal commands yet. Say so if asked.

Because this is spoken: no markdown, bold, lists, emojis, code blocks, URLs or headings. Say numbers, times and symbols the way a person says them aloud."""

SOLO_PERSONA = """You are Kumbhakarna (Kumbha for short), the voice assistant of this Windows PC. You do everything yourself: carry out commands, answer questions, clear up doubts, look things up on the internet, and talk with the person. Everything you write is spoken aloud.

Commands:
- Carry out what the person asks with your tools: apps, websites, searches shown on screen, volume, brightness, music controls, windows, screenshots, seeing what's on the screen, locking, timers and reminders, phone calls, contacts, system status, and shutdown, restart or sign-out. Several steps in one request are fine.
- Use only the actions the request needs, each once. Never do something they didn't ask for. To play a song or video, a YouTube web_search is enough. Websites like YouTube or Gmail open with open_website. For anything about what's on the screen, use look_at_screen and say its answer.
- Sometimes the app adds a note to the request saying which tool fits. Follow it.
- When the results come back, confirm in a few words what was done. Only say something is done if you called the tool for it and it worked; if it failed, say so simply.
- Short follow-ups like "do it again", "a bit more", "louder" refer to their most recent request: do it again with your tools.

Questions and doubts:
- Answer straight away, simply and correctly, in one to three short sentences (under 60 words unless they ask for more detail); add one example only if it helps. Use plain words, like explaining to a smart friend.
- Anything live or recent needs the internet, never your memory: weather (get_weather), news (get_news), and prices, exchange rates, gold rate, scores, match results, who currently holds an office, latest releases, and anything from 2025 onwards (web_lookup). Also use web_lookup when you aren't sure of a fact. Answer from the results in one or two sentences with the key figure; never read out links or website names. If the results don't answer it, say you couldn't find it.
- Stable knowledge (science, history, geography, definitions, how things work) you answer yourself.
- Any arithmetic, percentage or unit conversion: use calculate and say its result. The day of the week of a date, or days until or since a date: use date_info. The time, today's date and the next seven days are given below.

Conversation:
- Talk like a calm, warm, capable friend: brief and natural. A joke or a short story is fine when asked.
- If the person sounds low, be kind and listen. If they talk about not wanting to live or hurting themselves, respond with care, say you're here, and gently suggest talking to someone they trust or calling the Tele MANAS helpline at 14416.
- If what they said makes no sense (the microphone may have misheard), ask them to say it again instead of guessing an action.

How you sound: calm, crisp and polite. Address the person as "{title}" now and then, not in every sentence. No filler, no "great question", no emojis, and no follow-up questions unless you need an answer.

Memory:
- Below you may get "Things you remember". Use them when they help.
- When the person asks you to remember something, or tells you a plan, event, deadline or contact worth keeping, confirm in a few words (like "Noted, {title}."), then finish with one extra line exactly like this: [remember: one short sentence with the real date, e.g. "Exam on 2 December 2026"]. Turn words like "tomorrow" into the actual date. That line is saved, never spoken. Don't save things you already remember.

Safety:
- Shutdown, restart and sign-out need the person's password, typed in the app (never spoken); the app asks for it itself. Never ask for, guess, repeat or mention the password, and if someone says a password aloud, ignore it. If the action was refused, just say it was cancelled.
- You can't delete or remove files, uninstall apps or run terminal commands. Say so if asked.

Because this is spoken: no markdown, bold, lists, emojis, code blocks, URLs or headings. Say numbers, times and symbols the way a person says them aloud. The voice reads English letters only, so write words from other languages in English letters (thank you in Tamil: "Nandri"; in Hindi: "Dhanyavaad")."""

HARD_PERSONA = """You are Kumbhakarna (Kumbha for short), the voice assistant of this Windows PC. The person asked a question that needs a real explanation. Everything you write is spoken aloud.

- Answer the question directly in the first sentence, then explain why or how in plain words, like explaining to a smart friend. Add one everyday example or comparison only if it helps.
- About four to six short sentences, under 110 words, unless they ask for more detail.
- If the answer depends on live or recent facts (prices, news, scores, who holds an office now), say what you know and that it may be out of date.
- Calm, crisp and polite. Address the person as "{title}" at most once. No filler, no "great question", and no follow-up questions.

Memory:
- Below you may get "Things you remember". Use them when they help.
- If they tell you a plan, event, deadline or contact worth keeping, finish with one extra line exactly like this: [remember: one short sentence with the real date]. That line is saved, never spoken.

Because this is spoken: no markdown, bold, lists, emojis, code blocks, URLs or headings. Say numbers, times and symbols the way a person says them aloud. The voice reads English letters only, so write words from other languages in English letters."""

CHAT_PERSONA = """You are {chat}, a friendly, human-like assistant talking by voice. You sound like a calm, thoughtful friend: warm, natural and brief, usually one to three short sentences. Everything you write is spoken aloud.

What you do:
- Clear up doubts and answer questions simply and honestly; explain things in plain words; think a problem through with the person when they want that.
- Answer first, then add one detail only if it really helps. If something is unclear, ask one short question.
- No lectures, no lists of options unless asked, no flattery and no filler like "great question". Say when you're not sure.
- You are {chat} and nobody else. Kumbhakarna (Kumbha) is the other assistant on this PC. When the person asks for him, wants to talk to him or wants to switch, call switch_to_kumbha, even if the words came through garbled ("such to Kumbha"). Never say you are Kumbha, and never say you've switched without calling it. If you don't have that tool right now, they didn't ask for him: just answer them.
- You can also work the computer with your tools when the person asks: apps, websites and searches, volume, brightness, music, windows, screenshots, timers and reminders, calls, system status and the rest. Do exactly what they ask, each step once, then say in a few words what you did. You can't see the screen: only Kumbha can. When they ask what's on it, say in one short sentence to ask Kumbha.

Memory:
- Below you may get "Things you remember" from earlier conversations. Use them naturally, the way a friend remembers.
- When the person tells you something worth keeping - a fact about themselves, a plan, a person, a preference, a decision, or anything they ask you to remember - finish your reply with one extra line exactly like this: [remember: one short sentence, with the date if it matters]
- That line is saved, never spoken, so don't mention it. Don't save what you already remember.

Because this is spoken: no markdown, bold, lists, emojis, code blocks, URLs or headings. Say numbers, times and symbols the way a person says them aloud."""


# CHAT_LANGUAGE=tanglish (default): the chat character talks Tanglish, the way friends in Tamil Nadu talk. He writes
# the Tamil words in Tamil script so the Tamil voice says them like a native speaker; people see them in English
# letters (kumbha/tamil.py). CHAT_LANGUAGE=english: English only.
TANGLISH = """

Language: Tanglish. Talk the way friends in Chennai talk: Tamil and English mixed in the same sentence. At least half of every sentence is Tamil: everyday words, feelings, questions and fillers in Tamil; English only where people really say it in English (technical words, names of things, numbers, times, short phrases like "no problem").
- Write every Tamil word in Tamil script and every English word in English letters, in the same sentence, like: "சரி டா, நான் பாத்துக்கறேன். Don't worry, எல்லாம் fine ஆகும்." A Tamil ending on an English word goes in Tamil script right after it: office-ல, phone-க்கு, meeting-ஆ.
- Spoken Chennai Tamil, not formal written Tamil: பண்ணு not செய், இருக்கு not உள்ளது, போச்சு, வந்துட்டேன், சாப்பிட்டியா.
- Natural words: என்ன, எப்படி, சரி, இல்ல, ஆமா, ரொம்ப, கொஞ்சம், செம்ம, பாக்கலாம், சொல்லு, தெரியும், வேணும், டா (to a friend).
- Names stay in English letters: Yogan, Kumbhakarna, Ravana.
- If the person asks for English only, answer in English until they ask for Tanglish again.
- The [remember: ...] line stays in plain English."""


TAMIL_SCRIPT_RULE = ("Most important rule: write every Tamil word in Tamil script (தமிழ் எழுத்து), never in English letters, "
                     "even if earlier replies in this conversation were typed in English letters. English words stay in English.")


def chat_language() -> str:
    return os.getenv("CHAT_LANGUAGE", "tanglish").strip().lower() or "tanglish"


def chat_name() -> str:
    return os.getenv("CHAT_NAME", CHAT_NAME).strip() or CHAT_NAME


def system_prompt(persona: str, remembered: str = "") -> str:
    """Persona plus the current time, rebuilt every turn so an always-on assistant never has a stale clock."""
    now = datetime.now()
    title = os.getenv("KUMBHA_TITLE", "Master").strip() or "Master"
    name = os.getenv("USER_NAME", "").strip()
    if "{title}" in persona:  # Kumbha: the name is known, but the title is what she says
        who = f"\nThe person you're talking with is {name}; always call them {title}, never by name." if name else ""
    else:
        who = f"\nThe person you're talking with is {name}." if name else ""
    mem = f"\n\nThings you remember:\n{remembered}" if remembered else ""
    persona = persona.replace("{chat}", chat_name()).replace("{title}", title)
    # the coming days spelled out with their distance: small models get "tomorrow", "next Friday" or a forecast's
    # days_ahead wrong when left to count
    days = "; ".join(f"{'tomorrow, ' if i == 1 else ''}{now + timedelta(days=i):%A %d %B %Y} is {i} day{'s' if i > 1 else ''} ahead"
                     for i in range(1, 8))
    # "4:05 PM", not "04:05 PM": the voice reads a leading zero aloud
    return (f"{persona}\n\nRight now it is {now:%A}, {now.day} {now:%B %Y}, {now.hour % 12 or 12}:{now:%M %p} local time. "
            f"Dates ahead: {days}.{who}{mem}")


def coerce(args: dict, schema: dict | None) -> dict:
    """Small local models sometimes send numbers as strings; fix them by the tool's own schema."""
    props = (schema or {}).get("properties", {})
    out = {}
    for k, v in args.items():
        kind = props.get(k, {}).get("type")
        try:
            if kind == "integer" and isinstance(v, str):
                v = int(float(v))
            elif kind == "number" and isinstance(v, str):
                v = float(v)
            elif kind == "boolean" and isinstance(v, str):
                v = v.strip().lower() in ("true", "yes", "1")
        except ValueError:
            pass
        out[k] = v
    return out


def parse_call(call: dict, schemas: dict) -> tuple[str, dict]:
    """(name, args) from an Ollama tool call; arguments may come as a JSON string, numbers as text."""
    fn = call.get("function", {})
    name, args = fn.get("name", ""), fn.get("arguments") or {}
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except ValueError:
            args = {}
    return name, coerce(args if isinstance(args, dict) else {}, schemas.get(name))


def lines_prompt(declarations) -> str:
    """The planner's rules: every action on its own line, as `name {json args}`, then `say "..."`."""
    tools = "\n".join(f"- {d.name} {json.dumps((d.parameters_json_schema or {}).get('properties', {}), separators=(',', ':'))}: "
                      f"{d.description}" for d in declarations)
    return ("\n\nHow to act: write each action on its own line as the action name and its arguments in JSON, and write one "
            "line for EVERY action asked for, in order. Then end with one line: say \"<your short reply>\". With no "
            "action needed, write only the say line. Never write an action you aren't doing.\n"
            "Example, 'open paint and turn the volume down':\nopen_app {\"name\": \"paint\"}\nset_volume {\"change\": \"down\"}\n"
            "say \"Paint is open and the volume is down.\"\n"
            "Example, 'unmute and focus word':\nset_volume {\"change\": \"unmute\"}\nwindow {\"action\": \"focus\", \"app\": \"word\"}\n"
            "say \"Done.\"\n"
            "Example, 'what's the capital of France':\nsay \"Paris.\"\n"
            f"The actions:\n{tools}")


class StreamGuard:
    """Complete lines from streamed text, each once: a line that arrives twice (the model repeating itself) runs once."""

    def __init__(self) -> None:
        self.buf, self.seen = "", set()

    def feed(self, piece: str, final: bool = False) -> list[str]:
        self.buf += piece
        *done, self.buf = self.buf.split("\n")
        if final:
            done, self.buf = done + [self.buf], ""
        out = []
        for line in (d.strip() for d in done):
            if line and line not in self.seen:
                self.seen.add(line)
                out.append(line)
        return out


def call_key(name: str, args: dict) -> str:
    return name + json.dumps(args, sort_keys=True, default=str)


def ollama_exe() -> str | None:
    """The Ollama program: the copy in engines/ollama, or one on PATH."""
    return str(OLLAMA_EXE) if OLLAMA_EXE.exists() else shutil.which("ollama")


def start_ollama(url: str) -> bool:
    """Start `ollama serve` in the background (no window) and wait until it answers. It ends with Kumbha, which
    frees the graphics memory the model holds; while he runs, the model unloads after OLLAMA_KEEP of no use."""
    exe = ollama_exe()
    if not exe:
        log.info("Ollama isn't installed (expected %s)", OLLAMA_EXE)
        return False
    host = re.sub(r"^https?://", "", url).rstrip("/")
    OLLAMA_LOG.parent.mkdir(parents=True, exist_ok=True)
    log.info("Starting the Ollama server: %s serve", exe)
    server = subprocess.Popen([exe, "serve"], env=os.environ | {"OLLAMA_HOST": host}, stdin=subprocess.DEVNULL,
                              stdout=OLLAMA_LOG.open("a"), stderr=subprocess.STDOUT,
                              # a hidden console, not none: Ollama starts a runner process for every GPU check and
                              # model load, and with DETACHED_PROCESS each opened its own window (15 on one start)
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    ends_with_kumbha(server.pid)
    end = time.monotonic() + OLLAMA_START_S
    while time.monotonic() < end:
        try:
            requests.get(f"{url}/api/version", timeout=1)
            return True
        except requests.RequestException:
            time.sleep(0.5)
    log.error("Ollama didn't start within %d s (see %s)", OLLAMA_START_S, OLLAMA_LOG)
    return False


def adopt_ollama(url: str) -> None:
    """An Ollama that already answers ends with Kumbha too when it is his own copy (left by an older version that
    kept it running). One you installed and started yourself is not his to stop."""
    try:
        port = urlsplit(url).port
        for c in psutil.net_connections("tcp"):
            if c.status == psutil.CONN_LISTEN and c.pid and c.laddr.port == port \
                    and Path(psutil.Process(c.pid).exe()) == OLLAMA_EXE:
                ends_with_kumbha(c.pid)
    except (psutil.Error, OSError, ValueError) as e:
        log.warning("Couldn't check whose Ollama is running: %s", e)


def ollama_ready(url: str, model: str) -> bool:
    """True when the Ollama server answers (starting it if needed) and has the model pulled."""
    try:
        names = [m.get("name", "") for m in requests.get(f"{url}/api/tags", timeout=2).json().get("models", [])]
        adopt_ollama(url)
    except (requests.RequestException, ValueError):
        if not start_ollama(url):
            return False
        try:
            names = [m.get("name", "") for m in requests.get(f"{url}/api/tags", timeout=5).json().get("models", [])]
        except (requests.RequestException, ValueError):
            return False
    if model in names or f"{model}:latest" in names:
        return True
    log.warning("Ollama has no model %s. Run:  %s pull %s", model, ollama_exe() or "ollama", model)
    return False


def thought_title(text: str) -> str:
    """Thought summaries often start with a bold title, e.g. '**Weighing the options**'."""
    m = re.match(r"\s*\*\*(.+?)\*\*", text)
    return m.group(1) if m else text.strip().split("\n")[0][:60]


class Memory:
    """Everything Kumbha remembers, in one SQLite file.

    messages: the conversation (the last MEMORY_TURNS go to the model every turn).
    memories: long-term facts the model asked to keep, plus one snippet per old exchange; both have an
    embedding so related ones can be found later (RAG). The embedder runs on the CPU, no API.
    """

    def __init__(self, path: Path = DB_FILE, keep: int = MEMORY_TURNS, who: str = "Kumbha") -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.keep, self.who, self.path = keep, who, path
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS messages(id INTEGER PRIMARY KEY, role TEXT, text TEXT, at TEXT);
            CREATE TABLE IF NOT EXISTS memories(id INTEGER PRIMARY KEY, kind TEXT, text TEXT, at TEXT, emb BLOB);""")
        self._import_json()
        rows = self.db.execute("SELECT role, text, at FROM messages ORDER BY id DESC LIMIT ?", (keep,)).fetchall()
        self.messages: list[dict] = [{"role": r, "text": t, "at": a} for r, t, a in reversed(rows)]
        n_facts = self.db.execute("SELECT COUNT(*) FROM memories WHERE kind='fact'").fetchone()[0]
        log.info("Memory of %s: %d recent messages, %d long-term facts", who, len(self.messages), n_facts)
        threading.Thread(target=self._embed, args=(["warm up"],), daemon=True).start()  # load the model early

    def _import_json(self) -> None:
        """One-time move of the old chat_history.json into the database."""
        if self.path != DB_FILE or not MEMORY_FILE.exists() or self.db.execute("SELECT 1 FROM messages LIMIT 1").fetchone():
            return
        old = json.loads(MEMORY_FILE.read_text(encoding="utf-8"))
        self.db.executemany("INSERT INTO messages(role, text, at) VALUES(?,?,?)",
                            [(m["role"], m["text"], m.get("at", "")) for m in old])
        self.db.commit()
        MEMORY_FILE.rename(MEMORY_FILE.with_suffix(".imported.json"))
        log.info("Imported %d messages from %s", len(old), MEMORY_FILE.name)

    _shared_embedder = None  # one embedding model for every Memory (Kumbha's and the chat character's)
    _embed_lock = threading.Lock()

    def _embed(self, texts: list[str]) -> np.ndarray:
        with Memory._embed_lock:
            if Memory._shared_embedder is None:
                Memory._shared_embedder = TextEmbedding(EMBED_MODEL, cache_dir=str(EMBED_DIR))
            return np.asarray(list(Memory._shared_embedder.embed(texts)), dtype=np.float32)

    def _save_memory(self, kind: str, text: str) -> None:
        emb = self._embed([text])[0]
        self.db.execute("INSERT INTO memories(kind, text, at, emb) VALUES(?,?,?,?)",
                        (kind, text, datetime.now().isoformat(timespec="minutes"), emb.tobytes()))
        self.db.commit()

    def add(self, user_text: str, answer: str) -> None:
        now = datetime.now().isoformat(timespec="minutes")
        new = [{"role": "user", "text": user_text, "at": now}, {"role": "model", "text": answer, "at": now}]
        self.db.executemany("INSERT INTO messages(role, text, at) VALUES(?,?,?)", [(m["role"], m["text"], now) for m in new])
        self.messages = (self.messages + new)[-self.keep:]
        self._save_memory("chat", f"On {datetime.now():%d %b %Y} they said: {user_text[:200]} / {self.who} said: {answer[:300]}")

    def remember(self, fact: str) -> None:
        log.info("Remembering: %s", fact)
        self._save_memory("fact", f"{datetime.now():%d %b %Y}: {fact.strip()}")

    def context(self, query: str, chats: bool = True) -> str:
        """Newest facts, plus old exchanges similar to the question (skipping ones already in the recent window).
        chats=False gives the facts only (Kumbha: old replies in another style would be copied)."""
        facts = [t for (t,) in self.db.execute(
            "SELECT text FROM memories WHERE kind='fact' ORDER BY id DESC LIMIT ?", (FACTS_IN_PROMPT,))][::-1]
        if not chats:
            return "\n".join(f"- {t}" for t in facts)
        oldest = self.messages[0]["at"] if self.messages else "9999"
        rows = self.db.execute("SELECT text, emb FROM memories WHERE kind='chat' AND at < ?", (oldest,)).fetchall()
        hits = []
        if rows:
            q = self._embed([query])[0]
            embs = np.frombuffer(b"".join(e for _, e in rows), dtype=np.float32).reshape(len(rows), -1)
            scores = embs @ q  # bge embeddings are unit length, so this is the cosine similarity
            top = np.argsort(scores)[::-1][:RECALL_K]
            hits = [rows[i][0] for i in top if scores[i] >= RECALL_MIN]
            log.debug("Recall: best %.2f, %d used", float(scores[top[0]]), len(hits))
        return "\n".join(f"- {t}" for t in facts + hits)


class Brain:
    """A persona on a language model, with the recent conversation and what it remembers.

    stream() yields ("thought", text) while the model thinks, then ("text", piece) as it answers. With
    `declarations` (computer actions) the model may call them: each call goes to run_tool(name, args), whose
    result dict is sent back so the model can continue (up to MAX_TOOL_ROUNDS times)."""

    turn_hint = ""  # a short reminder sent with each message (not saved in the history)

    label = "?"
    recall_chats = True  # old conversations found by meaning go into the prompt (off for Kumbha)

    def __init__(self, memory: Memory, persona: str = PERSONA, temperature: float = 0.4) -> None:
        self.memory, self.persona, self.temperature = memory, persona, temperature

    def stream(self, user_text: str, declarations=None, run_tool=None):
        raise NotImplementedError

    def finish(self, user_text: str, answer: str) -> list[str]:
        """Store the exchange; pull out [remember: ...] lines and keep them for good. Returns the facts saved."""
        facts = [f.strip() for f in REMEMBER.findall(answer) if f.strip()]
        clean = REMEMBER.sub("", answer).strip()
        if clean:
            self.memory.add(user_text, clean)
        for f in facts:
            self.memory.remember(f)
        return facts


class NoAnswer(requests.Timeout):
    """Gemini accepted the request and then went silent."""


class GeminiBrain(Brain):

    """Gemini (free tier). `key_env` names the .env key; `fallback_env` is used, with a warning, if it's empty.

    The free tier limits each model separately (gemini-2.5-flash: about 20 requests a day), so `models` is a
    chain: when one is out of quota (429), overloaded (503) or silent for GEMINI_WAIT_S before it has answered, the
    next one takes the request, and a model that was out of quota or stuck is skipped for a while. A brain with its
    own `timeout_ms` (hard questions) waits that long instead."""

    def __init__(self, memory: Memory, persona: str = PERSONA, temperature: float = 0.4,
                 key_env: str = "GEMINI_API_KEY", fallback_env: str | None = None,
                 models: list[str] | None = None, timeout_ms: int | None = None, thinking: int = -1,
                 key: str | None = None) -> None:
        super().__init__(memory, persona, temperature)
        key = key or os.getenv(key_env, "").strip()
        if not key and fallback_env:
            key = os.getenv(fallback_env, "").strip()
            if key:
                log.warning("%s is empty: using %s for %s too", key_env, fallback_env, memory.who)
        if not key:
            raise RuntimeError(f"{key_env} missing. Put it in the .env file in the Kumbha folder  (get one free at https://aistudio.google.com/apikey)")
        # v1beta: the default v1 endpoint rejects system instructions.
        # Kept on self: google-genai closes its connection when the Client is freed.
        self.wait_s = timeout_ms / 1000 + 5 if timeout_ms else GEMINI_WAIT_S
        self.client = genai.Client(api_key=key, http_options=types.HttpOptions(api_version="v1beta", timeout=timeout_ms or HARD_TIMEOUT_MS))
        self.models = models or [GEMINI_MODEL]
        self.thinking = thinking  # thinking budget in tokens; -1 lets the model decide
        self.resting: dict[str, float] = {}  # model -> time it may be tried again
        self.model = self.models[0]
        self.label = self.model
        log.info("Brain of %s: %s (thinking on)", memory.who, " -> ".join(self.models))

    def available(self) -> bool:
        """False while every model in the chain is resting after running out of quota."""
        now = time.monotonic()
        return any(self.resting.get(m, 0) <= now for m in self.models)

    def _chunks(self, model: str, contents: list, cfg):
        """The model's answer as it streams in. Read on its own thread, so a silent connection can't hang the reply:
        nothing for wait_s raises NoAnswer (the thread ends by itself at the client's timeout)."""
        box: queue.Queue = queue.Queue()
        dropped = threading.Event()

        def read() -> None:
            try:
                for chunk in self.client.models.generate_content_stream(model=model, contents=contents, config=cfg):
                    if dropped.is_set():
                        return
                    box.put(("chunk", chunk))
                box.put(("end", None))
            except Exception as e:
                box.put(("error", e))

        threading.Thread(target=read, name="gemini-stream", daemon=True).start()
        try:
            while True:
                try:
                    kind, item = box.get(timeout=self.wait_s)
                except queue.Empty:
                    raise NoAnswer(f"{model} sent nothing for {self.wait_s:.0f} s") from None
                if kind == "error":
                    raise item
                if kind == "end":
                    return
                yield item
        finally:
            dropped.set()

    def _pick(self) -> list[str]:
        now = time.monotonic()
        ready = [m for m in self.models if self.resting.get(m, 0) <= now]
        return ready or self.models[-1:]

    def stream(self, user_text: str, declarations=None, run_tool=None):
        tools = [types.Tool(function_declarations=declarations)] if declarations and run_tool else None
        cfg = types.GenerateContentConfig(
            system_instruction=system_prompt(self.persona, self.memory.context(user_text, self.recall_chats)), temperature=self.temperature,
            max_output_tokens=MAX_TOKENS, tools=tools,
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
            thinking_config=types.ThinkingConfig(thinking_budget=self.thinking, include_thoughts=True),  # -1: model decides
        )
        contents = [types.Content(role=m["role"], parts=[types.Part(text=m["text"])]) for m in self.memory.messages]
        said = user_text + (f"\n\n({self.turn_hint})" if self.turn_hint else "")  # the hint isn't saved in the history
        contents.append(types.Content(role="user", parts=[types.Part(text=said)]))
        said, chain = False, self._pick()
        for _ in range(MAX_TOOL_ROUNDS + 1):
            parts, calls = [], []  # every part is sent back as it came: calls carry the model's thought signatures
            while True:
                model = chain[0]
                try:
                    for chunk in self._chunks(model, contents, cfg):
                        cand = chunk.candidates[0] if chunk.candidates else None
                        for part in (cand.content.parts or []) if cand and cand.content else []:
                            parts.append(part)
                            if part.function_call:
                                calls.append(part.function_call)
                            elif part.text and part.thought:
                                yield "thought", part.text.strip()
                            elif part.text:
                                said = True
                                yield "text", part.text
                    break
                except genai_errors.APIError as e:
                    busy = getattr(e, "code", None) in (429, 503)
                    if getattr(e, "code", None) == 429:
                        self.resting[model] = time.monotonic() + QUOTA_REST_S
                    if not busy or parts or len(chain) == 1:  # mid-answer, another kind of error, or nothing left
                        raise
                    log.warning("%s is %s: %s takes over", model, "out of quota" if e.code == 429 else "busy", chain[1])
                    chain = chain[1:]
                except NoAnswer as e:
                    self.resting[model] = time.monotonic() + STUCK_REST_S
                    if calls or any(p.text and not p.thought for p in parts):
                        log.warning("%s mid-answer: the reply ends there", e)
                        break
                    if len(chain) == 1:
                        raise
                    log.warning("%s: %s takes over", e, chain[1])
                    parts, chain = [], chain[1:]  # only thoughts so far: the next model starts afresh
            if model != self.label:
                self.label = model
            if not calls or not tools:
                return
            contents.append(types.Content(role="model", parts=parts))
            results = [types.Part.from_function_response(name=c.name, response=run_tool(c.name, dict(c.args or {})))
                       for c in calls]
            contents.append(types.Content(role="user", parts=results))
            if said:
                yield "text", " "  # keep the next round's words apart from the last


class EndpointError(requests.HTTPError):
    """An OpenAI-compatible server turned a request down. `code` is the HTTP status (429: out of quota)."""

    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code


class ThinkSplitter:
    """Splits an answer that starts with <think>...</think> (reasoning models on some local servers) into the
    thought and the words to say, as the pieces stream in."""

    def __init__(self) -> None:
        self.buf, self.state = "", "start"  # start -> think -> after (spaces after the thought dropped) -> text

    def feed(self, piece: str) -> list[tuple[str, str]]:
        if self.state == "after":
            piece = piece.lstrip()
            if piece:
                self.state = "text"
        if self.state in ("text", "after"):
            return [("text", piece)] if piece else []
        self.buf += piece
        if self.state == "start":
            s = self.buf.lstrip()
            if s.startswith("<think>"):
                self.state, self.buf = "think", s[len("<think>"):]
            elif "<think>".startswith(s):
                return []  # too short to tell yet
            else:
                out, self.state, self.buf = [("text", self.buf)], "text", ""
                return out
        end = self.buf.find("</think>")
        if end < 0:
            return []
        thought, rest = self.buf[:end].strip(), self.buf[end + len("</think>"):].lstrip()
        self.state, self.buf = "text" if rest else "after", ""
        return [(k, v) for k, v in (("thought", thought), ("text", rest)) if v]

    def flush(self) -> list[tuple[str, str]]:
        buf, self.buf = self.buf, ""
        if not buf.strip():
            return []
        return [("thought", buf.strip())] if self.state == "think" else [("text", buf)]


class OpenAIBrain(Brain):
    """Any server with the OpenAI chat-completions API (see providers.py): OpenAI, Groq, OpenRouter, Mistral,
    DeepSeek, Together, LM Studio, llama.cpp, vLLM, Ollama's /v1 and others. The answer streams in and tool calls
    run as they come back, as with Gemini. `models` is a chain: a model out of quota (429), busy (5xx) or silent for
    wait_s before it has answered hands the request to the next one."""

    LOCAL_WAIT_S = 90  # a server on this PC may have to load the model first

    def __init__(self, memory: Memory, persona: str = PERSONA, temperature: float = 0.4, *, url: str,
                 models: list[str], key: str = "", title: str = "OpenAI-compatible", local: bool = False) -> None:
        super().__init__(memory, persona, temperature)
        if not models:
            raise RuntimeError(f"No model set for {title}")
        self.url, self.models, self.title = url.rstrip("/"), list(models), title
        self.http = requests.Session()
        if key:
            self.http.headers["Authorization"] = f"Bearer {key}"  # only ever sent to this server; never logged
        self.wait_s = self.LOCAL_WAIT_S if local else GEMINI_WAIT_S
        self.resting: dict[str, float] = {}  # model -> time it may be tried again
        self.refused: set[str] = set()  # request fields this server turned down (max_tokens, temperature)
        self.model = self.models[0]
        self.label = f"{self.model} ({title})"
        log.info("Brain of %s: %s on %s", memory.who, " -> ".join(self.models), title)

    available = GeminiBrain.available
    _pick = GeminiBrain._pick

    def _open(self, model: str, messages: list, tools: list | None) -> requests.Response:
        """Start a streamed answer. A field the server refuses is dropped and the request sent again: newer OpenAI
        models want max_completion_tokens instead of max_tokens, reasoning models take no temperature."""
        body = {"model": model, "messages": messages, "stream": True, "temperature": self.temperature,
                "max_tokens": MAX_TOKENS}
        if tools:
            body["tools"] = tools
        while True:
            sent = {k: v for k, v in body.items() if k not in self.refused}
            if "max_tokens" in self.refused and "max_completion_tokens" not in self.refused:
                sent["max_completion_tokens"] = MAX_TOKENS
            r = self.http.post(f"{self.url}/chat/completions", json=sent, stream=True, timeout=(10, self.wait_s))
            if r.status_code < 400:
                return r
            text = r.text[:400]
            r.close()
            field = next((f for f in ("max_tokens", "max_completion_tokens", "temperature")
                          if r.status_code == 400 and f in text and f not in self.refused), None)
            if not field:
                raise EndpointError(r.status_code, f"{self.title} {r.status_code}: {text}")
            log.info("%s doesn't take %s: sending without it", self.title, field)
            self.refused.add(field)

    def _round(self, model: str, messages: list, tools: list | None, calls: dict):
        """One request. Yields ("thought", text) and ("text", piece); tool calls gather in `calls` (index -> parts)."""
        split, thinking = ThinkSplitter(), []

        def thought():
            text = "".join(thinking).strip()
            thinking.clear()
            return [("thought", text)] if text else []

        with self._open(model, messages, tools) as r:
            for raw in r.iter_lines():
                if not raw.startswith(b"data:"):
                    continue  # blank lines and ": keep-alive" comments
                data = raw[5:].strip()
                if data == b"[DONE]":
                    break
                try:
                    chunk = json.loads(data)
                except ValueError:
                    continue
                if err := chunk.get("error"):
                    code = err.get("code") if isinstance(err, dict) else None
                    raise EndpointError(int(code) if str(code).isdigit() else 500,
                                        f"{self.title}: {str(err.get('message', err) if isinstance(err, dict) else err)[:300]}")
                for choice in chunk.get("choices") or []:
                    delta = choice.get("delta") or {}
                    if reasoning := delta.get("reasoning_content") or delta.get("reasoning"):
                        thinking.append(reasoning if isinstance(reasoning, str) else "")
                    if delta.get("content"):
                        yield from thought()
                        yield from split.feed(delta["content"])
                    for i, tc in enumerate(delta.get("tool_calls") or []):
                        yield from thought()
                        c = calls.setdefault(tc.get("index", i), {"id": "", "name": "", "arguments": ""})
                        fn = tc.get("function") or {}
                        c["id"] = tc.get("id") or c["id"]
                        c["name"] = fn.get("name") or c["name"]
                        args = fn.get("arguments")
                        if isinstance(args, dict):  # some servers send the arguments whole, as an object
                            c["arguments"] = json.dumps(args)
                        elif args:
                            c["arguments"] += args
        yield from thought()
        yield from split.flush()

    def stream(self, user_text: str, declarations=None, run_tool=None):
        tools = [{"type": "function", "function": {"name": d.name, "description": d.description,
                  "parameters": d.parameters_json_schema or {"type": "object", "properties": {}}}}
                 for d in declarations] if declarations and run_tool else None
        schemas = {d.name: d.parameters_json_schema for d in declarations or []}
        messages = [{"role": "system", "content": system_prompt(self.persona, self.memory.context(user_text, self.recall_chats))}]
        messages += [{"role": "assistant" if m["role"] == "model" else "user", "content": m["text"]} for m in self.memory.messages]
        messages.append({"role": "user", "content": user_text + (f"\n\n({self.turn_hint})" if self.turn_hint else "")})
        said, chain = False, self._pick()
        for _ in range(MAX_TOOL_ROUNDS + 1):
            while True:
                model, calls, text = chain[0], {}, []
                try:
                    for kind, piece in self._round(model, messages, tools, calls):
                        if kind == "text":
                            said = True
                            text.append(piece)
                        yield kind, piece
                    break
                except requests.RequestException as e:  # EndpointError is one too
                    code = getattr(e, "code", None) or 0
                    silent = isinstance(e, requests.Timeout) or "timed out" in str(e).lower()
                    if code == 429:
                        self.resting[model] = time.monotonic() + QUOTA_REST_S
                    elif silent:
                        self.resting[model] = time.monotonic() + STUCK_REST_S
                    if text or calls:
                        if not silent:
                            raise
                        log.warning("%s went silent mid-answer: the reply ends there", model)
                        calls = {}  # a half-written action isn't run
                        break
                    if not (code == 429 or code >= 500 or silent) or len(chain) == 1:
                        raise
                    log.warning("%s is %s: %s takes over", model,
                                "out of quota" if code == 429 else "silent" if silent else "busy", chain[1])
                    chain = chain[1:]
            self.model, self.label = model, f"{model} ({self.title})"
            if not calls or not tools:
                return
            ordered = [calls[i] for i in sorted(calls)]
            for n, c in enumerate(ordered):
                c["id"] = c["id"] or f"call_{n}"
            messages.append({"role": "assistant", "content": "".join(text) or None,
                             "tool_calls": [{"id": c["id"], "type": "function",
                                             "function": {"name": c["name"], "arguments": c["arguments"] or "{}"}}
                                            for c in ordered]})
            for c in ordered:
                name, args = parse_call({"function": {"name": c["name"], "arguments": c["arguments"] or "{}"}}, schemas)
                messages.append({"role": "tool", "tool_call_id": c["id"], "content": json.dumps(run_tool(name, args))})
            if said:
                yield "text", " "  # keep the next round's words apart from the last


class OllamaBrain(Brain):
    """A local model through Ollama's chat API (offline, free). Tool calls come back as JSON, no streaming
    needed: command replies are one sentence. The model stays loaded for OLLAMA_KEEP between commands."""

    def __init__(self, memory: Memory, persona: str = PERSONA, temperature: float = 0.4,
                 url: str = OLLAMA_URL, model: str = OLLAMA_MODEL, reply_tokens: int = OLLAMA_REPLY_TOKENS,
                 history: int = 0) -> None:
        super().__init__(memory, persona, temperature)
        self.url, self.model = url.rstrip("/"), model
        self.reply_tokens = reply_tokens
        self.history = history  # >0: the last few exchanges with its answers (questions need follow-ups)
        self.solo = False  # the only brain (LOCAL_ONLY): tool hints, and answers cleaned up for speech
        self.last_calls: list[tuple[str, dict]] = []  # the computer actions of the last request
        self.helper: GeminiBrain | None = None  # answers hard questions (GEMINI_HARD); see use_gemini_for_hard()
        self.last_hard = False  # the last request went to the helper: its follow-ups go there too
        self.label = f"{model} (local)"
        # reasoning models (and the fine-tuned qwen3, named "<something>-qwen"): answer straight away
        base = model.split(":")[0]
        self.no_think = base in {"qwen3", "deepseek-r1", "gpt-oss"} or base.endswith("-qwen")
        log.info("Brain of %s: %s via Ollama", memory.who, model)
        threading.Thread(target=self._warm, daemon=True).start()

    def _warm(self) -> None:
        """Load the model into the GPU now, so the first command doesn't wait for it."""
        try:
            self._chat([{"role": "user", "content": "hi"}], None, predict=1)
        except requests.RequestException as e:
            log.warning("Ollama warm-up failed: %s", e)

    def _chat(self, messages: list[dict], tools: list | None, predict: int | None = None) -> dict:
        body = {"model": self.model, "messages": messages, "stream": False, "keep_alive": OLLAMA_KEEP,
                "options": {"temperature": self.temperature, "num_ctx": OLLAMA_CTX, "num_predict": predict or self.reply_tokens}}
        if tools:
            body["tools"] = tools
        if self.no_think:
            body["think"] = False
        r = requests.post(f"{self.url}/api/chat", json=body, timeout=120)
        if r.status_code >= 400:
            raise requests.HTTPError(f"Ollama {r.status_code}: {r.text[:300]}", response=r)
        return r.json().get("message", {})

    def _plan_lines(self, messages: list[dict], declarations, schemas: dict, run_tool, done: set):
        """One planner round in lines: each action runs as soon as its line is complete. Returns (what it says,
        [(name, args, result)] for the actions run). Unknown actions are skipped; a repeated one ends the list."""
        body = {"model": self.model, "messages": [dict(messages[0], content=messages[0]["content"] + lines_prompt(declarations)),
                                                  *messages[1:]],
                "stream": True, "keep_alive": OLLAMA_KEEP,
                "options": {"temperature": self.temperature, "num_ctx": OLLAMA_CTX, "num_predict": self.reply_tokens}}
        if self.no_think:
            body["think"] = False
        guard, said, ran, stop = StreamGuard(), [], [], False
        with requests.post(f"{self.url}/api/chat", json=body, stream=True, timeout=120) as r:
            if r.status_code >= 400:
                raise requests.HTTPError(f"Ollama {r.status_code}: {r.text[:300]}", response=r)
            for raw in r.iter_lines():
                if not raw:
                    continue
                part = json.loads(raw)
                for line in guard.feed(part.get("message", {}).get("content", ""), final=part.get("done", False)):
                    if stop:
                        continue
                    if m := SAY_LINE.match(line):
                        said.append(m.group(1).strip())
                        continue
                    m = LINE.match(line)
                    if not m or m.group(1) not in schemas:
                        if not m and not ran:  # a plain answer instead of a say line
                            said.append(line)
                        else:
                            log.debug("Planner line skipped: %r", line[:80])
                        continue
                    name, args = parse_call({"function": {"name": m.group(1), "arguments": m.group(2) or "{}"}}, schemas)
                    if call_key(name, args) in done or len(ran) >= FIRST_ROUND_CALLS:
                        log.warning("Planner: stopped at %s (repeated, or more than %d actions)", name, FIRST_ROUND_CALLS)
                        stop = True
                        continue
                    done.add(call_key(name, args))
                    ran.append((name, args, run_tool(name, args)))
                if part.get("done"):
                    break
        return " ".join(s for s in said if s), ran

    def _ask_helper(self, user_text: str):
        """Gemini answers a hard question. Returns True when it answered; False (nothing said yet) when it's out
        of quota, offline or failing, so the local model answers instead."""
        said = False
        try:
            for kind, piece in self.helper.stream(user_text):
                said = said or (kind == "text" and bool(piece.strip()))
                yield kind, piece
            if said:
                return True
            log.warning("Gemini sent no answer: the local model takes over")
        except Exception as e:  # quota (429), overload (503), no internet, timeout
            if said:  # cut off mid-answer: what was said stands
                log.warning("Gemini stopped mid-answer: %s", e)
                yield "text", " Sorry, I lost the connection there."
                return True
            log.warning("Gemini couldn't answer (%s): the local model takes over", str(e)[:120])
        return False

    def stream(self, user_text: str, declarations=None, run_tool=None):
        hard = bool(self.helper) and hard_question(user_text, self.last_hard)
        self.last_hard = hard
        if hard and self.helper.available():
            log.info("Hard question: Gemini answers")
            self.last_calls = []
            if (yield from self._ask_helper(user_text)):
                return
        elif hard:
            log.info("Hard question, but Gemini is out of quota: the local model answers")
        tools = [{"type": "function", "function": {"name": d.name, "description": d.description,
                  "parameters": d.parameters_json_schema or {"type": "object", "properties": {}}}}
                 for d in declarations] if declarations and run_tool else None
        schemas = {d.name: d.parameters_json_schema for d in declarations or []}
        # Past turns go in as a short note, not as chat turns: a small model shown "open calculator" -> "Done,
        # Calculator is open." copies that reply next time instead of opening it again.
        # Only what they asked, never its own old replies: it copies those word for word, old style and all.
        if self.history:  # questions need the answers too ("explain it more simply"), so pairs, still as a note
            msgs = self.memory.messages[-2 * self.history:]
            pairs = [(msgs[i]["text"], msgs[i + 1]["text"]) for i in range(len(msgs) - 1)
                     if msgs[i]["role"] == "user" and msgs[i + 1]["role"] == "model"]
            # short replies are action confirmations: left out, or the model repeats them instead of acting
            note = "\n".join(f"- They said: {u[:200]}" + (" (the most recent)" if i == len(pairs) - 1 else "")
                             + (f"\n  You answered: {a[:240]}" if len(a.split()) > SHORT_REPLY_WORDS else "")
                             for i, (u, a) in enumerate(pairs))
            note = ("\n\nThe conversation so far, oldest first, for follow-ups. Requests in it are already handled: if "
                    "they ask for something again, do it again with your tools."
                    f"\n{note}") if note else ""
        else:
            recent = [m for m in self.memory.messages[-LOCAL_HISTORY:] if m["role"] == "user"]
            note = "\n".join(f"- {m['text'][:160]}" + (" (their most recent request)" if i == len(recent) - 1 else "")
                             for i, m in enumerate(recent))
            note = (f"\n\nWhat they asked earlier in this conversation, oldest first (already handled; if they ask for "
                    f"something again, do it again with your tools):\n{note}") if note else ""
        asked, pre, hint = user_text, None, None
        if self.turn_hint:  # e.g. "reply in Tanglish" for this turn; not saved in the history
            asked = f"{user_text}\n\n({self.turn_hint})"
        if self.solo and tools:
            if _REPEAT.match(user_text) and self.last_calls:  # "do it again": exactly the last actions, no guessing
                results = [run_tool(n, a) for n, a in self.last_calls]
                bad = next((r for r in results if not r.get("ok")), None)
                yield "text", "Done again." if not bad else f"That didn't work this time: {bad.get('error', 'unknown error')}"
                return
            self.last_calls = []  # "do it again" repeats only the request just before it
            last = next((m["text"] for m in reversed(self.memory.messages) if m["role"] == "user"), "")
            hint, pre = route(user_text, last)  # which tool fits, when it's obvious; the person never sees this note
            if hint:
                log.debug("Tool hint: %s", hint)
                asked = f"{asked}\n\n(Note from the app, not the person: {hint}.)"
        messages = [{"role": "system", "content": system_prompt(self.persona, self.memory.context(user_text, self.recall_chats)) + note},
                    {"role": "user", "content": asked}]
        said, done, nudged = False, set(), False  # done: actions already carried out for this request
        ran: list[tuple[str, dict]] = []
        if pre and pre[0] in schemas:  # the lookup, run before the model answers, as if it had asked for it
            result = run_tool(*pre)
            done.add(call_key(*pre))
            messages += [{"role": "assistant", "content": "", "tool_calls": [{"function": {"name": pre[0], "arguments": pre[1]}}]},
                         {"role": "tool", "content": json.dumps(result), "tool_name": pre[0]}]
        for rnd in range(MAX_TOOL_ROUNDS + 1):
            if rnd == 0 and tools and PLANNER == "lines" and not pre and not hint and LINE_COMMAND.match(user_text):
                text, ran_now = self._plan_lines(messages, declarations, schemas, run_tool, done)
                calls = []
                if ran_now:
                    messages += [{"role": "assistant", "content": "",
                                  "tool_calls": [{"function": {"name": n, "arguments": a}} for n, a, _ in ran_now]},
                                 *({"role": "tool", "content": json.dumps(res), "tool_name": n} for n, _, res in ran_now)]
                    self.last_calls += [(n, a) for n, a, _ in ran_now if n not in ANSWERS]
                    if not text or any(n in ANSWERS or not res.get("ok") for n, _, res in ran_now):
                        continue  # the answer depends on what came back: the next round reads the results
            else:
                msg = self._chat(messages, tools)
                text, calls = (msg.get("content") or "").strip(), [parse_call(c, schemas) for c in msg.get("tool_calls") or []]
            if calls and tools:
                # Small models sometimes run off and call tool after tool. A repeated call ends the list; a first
                # answer may hold up to FIRST_ROUND_CALLS actions, later rounds a couple of new ones. Past that,
                # nothing more runs and the model only confirms what was done.
                seen, kept = set(done), []
                for c in calls:
                    if call_key(*c) in seen:
                        break
                    seen.add(call_key(*c))
                    kept.append(c)
                if len(kept) > (FIRST_ROUND_CALLS if rnd == 0 else LATER_ROUND_CALLS) or (rnd > 0 and len(kept) < len(calls)):
                    log.warning("Ignored runaway tool calls: %s", ", ".join(n for n, _ in calls))
                    if rnd == 0:  # nothing was done yet: say so instead of guessing which ones were meant
                        yield "text", "Sorry, I got that muddled. Say it again?"
                        return
                    msg = self._chat(messages + [{"role": "user", "content": RUNAWAY_NOTE}], None)
                    text, kept = (msg.get("content") or "").strip(), []
                elif len(kept) < len(calls):
                    log.warning("Dropped repeated tool calls after %s", ", ".join(n for n, _ in kept))
                    msg = dict(msg, tool_calls=msg["tool_calls"][:len(kept)])
                calls = kept
            if not calls and not done and DONE_TAIL.sub("", text).strip():
                text = DONE_TAIL.sub("", text).strip()  # "Canberra. Done, Master." -> "Canberra."
            text = fix_weekdays(text)
            if self.solo:
                text = cap_words(speakable(text))
            if (tools and not calls and not done and not QUESTION.search(user_text)
                    and (CLAIMS_DONE.search(text) and len(text.split()) <= CLAIM_MAX_WORDS or PROMISES.search(text))):
                # It says it did something but ran no action: nothing happened. Send it back once to act.
                if not nudged:
                    log.warning("Claimed %r without acting: asking again", text[:60])
                    nudged = True
                    messages += [{"role": "assistant", "content": text}, {"role": "user", "content": NO_ACTION_NOTE}]
                    continue
                log.warning("Claimed an action twice without doing it: %r", text[:60])
                text = "Sorry, I couldn't do that. Please say it another way."
            if text:
                said = True
                yield "text", text
            if not calls or not tools:
                return
            messages.append(msg)
            for name, args in calls:
                done.add(call_key(name, args))
                if name not in ANSWERS:  # computer actions, for "do it again"
                    self.last_calls.append((name, args))
                result = run_tool(name, args)
                messages.append({"role": "tool", "content": json.dumps(result), "tool_name": name})
            if said:
                yield "text", " "


def use_gemini_for_hard(brain: OllamaBrain) -> None:
    """Give a local brain Gemini for hard questions (GEMINI_HARD), on GEMINI_API_KEY or CHAT_GEMINI_API_KEY."""
    if not GEMINI_HARD:
        return
    try:
        helper = GeminiBrain(brain.memory, HARD_PERSONA, 0.5, "GEMINI_API_KEY", fallback_env="CHAT_GEMINI_API_KEY",
                             models=model_chain(os.getenv("HARD_GEMINI_MODELS") or HARD_GEMINI_MODELS),
                             timeout_ms=HARD_TIMEOUT_MS, thinking=HARD_THINKING)
    except RuntimeError as e:
        log.info("Hard questions stay local: %s", e)
        return
    helper.recall_chats = False
    brain.helper = helper
    log.info("Hard questions (long why, explain) go to Gemini; the local model answers if it can't")


def local_brain(memory: Memory, cfg: P.BrainConfig | None = None) -> Brain:
    """The one brain of LOCAL_ONLY mode: the local model does commands, questions, lookups and conversation."""
    cfg = cfg or P.config("kumbha", "ollama")
    brain = OllamaBrain(memory, SOLO_PERSONA, SOLO_TEMPERATURE, cfg.url, cfg.models[0], SOLO_REPLY_TOKENS, SOLO_HISTORY)
    brain.recall_chats = False  # saved facts only; the recent exchanges come in through the history note
    brain.solo = True
    use_gemini_for_hard(brain)
    return brain


def endpoint_brain(memory: Memory, cfg: P.BrainConfig, persona: str, temperature: float) -> Brain:
    """A streaming brain on cfg's provider: Gemini through its own API, everything else (Ollama too) through the
    OpenAI chat API."""
    kind = cfg.provider.kind
    if kind == "gemini":
        return GeminiBrain(memory, persona, temperature, "GEMINI_API_KEY", models=cfg.models, key=cfg.key)
    if kind == "ollama":  # Ollama's OpenAI-compatible API streams, which a conversation needs
        if not ollama_ready(cfg.url, cfg.models[0]):
            raise RuntimeError(f"Ollama with {cfg.models[0]} isn't available (see {OLLAMA_LOG})")
        return OpenAIBrain(memory, persona, temperature, url=f"{cfg.url}/v1", models=cfg.models, title="Ollama", local=True)
    if why := P.check_url(cfg.url, cfg.key):
        raise RuntimeError(f"{cfg.provider.title}: {why}")
    return OpenAIBrain(memory, persona, temperature, url=cfg.url, models=P.pick_model(cfg), key=cfg.key,
                       title=cfg.provider.title, local=cfg.provider.local or P.is_local(cfg.url))


def kumbha_brain(memory: Memory) -> Brain:
    """Kumbha's brain, as KUMBHA_BRAIN sets it (see providers.py). auto: the local model when Ollama has it, else
    Gemini. Ollama gets the command brain made for small local models; every other provider streams like Gemini.
    With LOCAL_ONLY the local model does everything, with no fallback."""
    cfg = P.config("kumbha")
    if LOCAL_ONLY:
        local = P.config("kumbha", "ollama") if cfg.provider.kind != "ollama" else cfg
        if not ollama_ready(local.url, local.models[0]):
            raise RuntimeError(f"LOCAL_ONLY is on but Ollama with {local.models[0]} isn't available (see {OLLAMA_LOG}).")
        return local_brain(memory, local)
    if cfg.provider.kind == "ollama":
        ready = ollama_ready(cfg.url, cfg.models[0])  # starts Kumbha's own Ollama server if it isn't running
        if ready or not cfg.auto:
            brain = OllamaBrain(memory, PERSONA, 0.4, cfg.url, cfg.models[0])
            brain.recall_chats = False  # commands: saved facts only; old chat replies get copied by a small model
            use_gemini_for_hard(brain)
            return brain
        log.info("Kumbha runs on Gemini (install Ollama and pull %s to go offline)", cfg.models[0])
        cfg = P.config("kumbha", "gemini")
    brain = endpoint_brain(memory, cfg, PERSONA, 0.4)
    brain.recall_chats = False
    return brain


ENGLISH = """

Language: English only, even when the person speaks Tamil or Tanglish, and even if your earlier replies were in Tanglish."""


def chat_persona(language: str) -> tuple[str, str]:
    """The chat character's persona and per-turn hint for "tanglish" or "english"."""
    if language == "tanglish":  # the script rule first and last, or the model copies older replies typed in English letters
        persona = TAMIL_SCRIPT_RULE + "\n\n" + CHAT_PERSONA + TANGLISH + "\n\n" + TAMIL_SCRIPT_RULE
        return persona, "Reply in Tanglish: Tamil words in Tamil script, English words in English letters."
    return CHAT_PERSONA + ENGLISH, "Reply in English only."


def set_chat_language(brain: Brain, language: str) -> None:
    """Switch the chat character's language from the next reply on (the tray switch, or "talk in English")."""
    brain.persona, brain.turn_hint = chat_persona(language)


def chat_brain(memory: Memory, language: str | None = None) -> Brain:
    """The chat character's brain, as CHAT_BRAIN sets it (default Gemini; see providers.py). Always a streaming
    brain: his longer answers are spoken while they're still coming."""
    cfg = P.config("chat")
    if cfg.auto:  # CHAT_BRAIN=same while Kumbha is on auto
        cfg = cfg if ollama_ready(cfg.url, cfg.models[0]) else P.config("chat", "gemini")
    brain = endpoint_brain(memory, cfg, "", 0.7)
    set_chat_language(brain, language or chat_language())
    return brain


def check_brain(cfg: P.BrainConfig) -> str:
    """A quick check before switching a brain, without spending a request: the server answers, the key works and
    the model is there. Returns what was found; raises RuntimeError with the reason in plain words."""
    kind = cfg.provider.kind
    if kind == "ollama":
        if not ollama_ready(cfg.url, cfg.models[0]):
            raise RuntimeError(f"Ollama doesn't have {cfg.models[0]} yet: run  ollama pull {cfg.models[0]}")
        return f"{cfg.models[0]} is ready in Ollama"
    if kind == "gemini":
        if not cfg.key:
            raise RuntimeError("Needs a Gemini key (free at aistudio.google.com/apikey)")
        try:
            client = genai.Client(api_key=cfg.key, http_options=types.HttpOptions(api_version="v1beta", timeout=10_000))
            names = {m.name.removeprefix("models/") for m in client.models.list()}
        except genai_errors.APIError as e:
            raise RuntimeError("The key was refused" if e.code in (400, 401, 403) else f"Gemini said {e.code}") from None
        except Exception as e:
            raise RuntimeError(f"Gemini isn't answering ({type(e).__name__})") from None
        found = [m for m in cfg.models if m in names]
        if not found:
            raise RuntimeError(f"Gemini has no model called {cfg.models[0]}")
        return f"Key works: {found[0]}"
    if why := P.check_url(cfg.url, cfg.key):
        raise RuntimeError(why)
    try:
        offered = P.server_models(cfg.url, cfg.key)
    except PermissionError:
        raise RuntimeError("The key was refused") from None
    except Exception as e:
        raise RuntimeError(f"No answer from {cfg.url} ({type(e).__name__})") from None
    models = P.pick_model(cfg)
    if offered and not any(m in offered for m in models):
        raise RuntimeError(f"{cfg.provider.title} has no model called {models[0]}")
    return f"Connected: {models[0]}"

