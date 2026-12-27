"""Answers a small local model can't work out reliably on its own: exact maths, calendar sums, and anything
live from the internet (weather, news, prices, scores, current facts). Free services only, no API keys:
Open-Meteo (weather), Google News RSS (headlines), CoinGecko (crypto), open.er-api.com (currency rates) and
web search snippets through the ddgs package (Yahoo, then Google).

Nothing here touches the computer, so none of it needs a password.
"""

import ast
import html
import logging
import math
import operator
import os
import re
from datetime import date, datetime, timedelta

import requests
from ddgs import DDGS

log = logging.getLogger(__name__)

TIMEOUT_S = 8
SEARCH_TIMEOUT_S = 4  # per search attempt: a stuck engine shouldn't keep the person waiting (one took 14 s)
# a small model trusts its own (older) memory over search results unless told otherwise, and forgets what "next"
# means against today's date ("the next eclipse is in August" - already past)
FRESH_NOTE = ("These results are from today's internet and are newer than anything you remember: answer from them, "
              "even where they differ from what you know. Today is {today}: anything dated before today has already "
              "happened, so for 'next' or 'upcoming' pick the first event date after today; if every date here is "
              "already past, search again with the next year in the query. A date at the start of a "
              "result is when the article was written, not when the event happens.")
_YEAR_WORDS = re.compile(r"\b(next|coming|this|last|previous)\s+year'?s?\b", re.I)
_YEAR_SHIFT = {"next": 1, "coming": 1, "this": 0, "last": -1, "previous": -1}


def fresh_note() -> str:
    return FRESH_NOTE.format(today=f"{datetime.now():%A} {datetime.now().day} {datetime.now():%B %Y}")


def absolute_years(text: str) -> str:
    """'diwali next year' -> 'diwali 2027': search engines read "next year" as this year's page."""
    return _YEAR_WORDS.sub(lambda m: str(datetime.now().year + _YEAR_SHIFT[m.group(1).lower()]), text)
UA = {"User-Agent": "kumbha-voice-assistant/0.1"}
SEARCH_BACKENDS = ("yahoo", "auto")  # Yahoo answers most reliably from here; then whatever ddgs has working
SEARCH_RESULTS, SNIPPET_CHARS = 5, 320
STOPWORDS = {"who", "what", "what's", "whats", "when", "where", "which", "is", "are", "was", "were", "the", "a", "an",
             "of", "in", "on", "did", "does", "do", "tell", "me", "please", "can", "you", "could", "about", "for", "kumbha", "kumbhakarna"}
NEWS_COUNT = 6
NEWS_REGION = os.getenv("NEWS_REGION", "IN").strip().upper() or "IN"
HOME_CITY = os.getenv("HOME_CITY", "").strip()  # used when the person asks for the weather without a place
# the weather service knows today's official names only
OLD_NAMES = {"bangalore": "Bengaluru", "bombay": "Mumbai", "madras": "Chennai", "calcutta": "Kolkata",
             "trichy": "Tiruchirappalli", "pondicherry": "Puducherry", "pondy": "Puducherry", "gurgaon": "Gurugram",
             "mysore": "Mysuru", "mangalore": "Mangaluru", "vizag": "Visakhapatnam", "cochin": "Kochi",
             "trivandrum": "Thiruvananthapuram", "baroda": "Vadodara", "poona": "Pune", "benares": "Varanasi",
             "calicut": "Kozhikode", "tuticorin": "Thoothukudi", "conjeevaram": "Kanchipuram", "ooty": "Udhagamandalam"}
MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
          "november", "december"]
WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
_M = r"(january|february|march|april|may|june|july|august|september|october|november|december)"
_D = r"(monday|tuesday|wednesday|thursday|friday|saturday|sunday)"
WEEKDAY_DMY = re.compile(_D + r",?\s+(?:the\s+)?(\d{1,2})(?:st|nd|rd|th)?\s+(?:of\s+)?" + _M + r"(?:,?\s+(\d{4}))?", re.I)
WEEKDAY_MDY = re.compile(_D + r",?\s+" + _M + r"\s+(\d{1,2})(?:st|nd|rd|th)?(?:,?\s+(\d{4}))?", re.I)
WMO = {0: "clear sky", 1: "mainly clear", 2: "partly cloudy", 3: "overcast", 45: "fog", 48: "fog",
       51: "light drizzle", 53: "drizzle", 55: "heavy drizzle", 56: "freezing drizzle", 57: "freezing drizzle",
       61: "light rain", 63: "rain", 65: "heavy rain", 66: "freezing rain", 67: "freezing rain",
       71: "light snow", 73: "snow", 75: "heavy snow", 77: "snow grains", 80: "light showers", 81: "showers",
       82: "violent showers", 85: "snow showers", 86: "heavy snow showers", 95: "thunderstorm",
       96: "thunderstorm with hail", 99: "thunderstorm with heavy hail"}
CRYPTO = {"bitcoin": "bitcoin", "btc": "bitcoin", "ethereum": "ethereum", "ether": "ethereum", "eth": "ethereum",
          "dogecoin": "dogecoin", "doge": "dogecoin", "solana": "solana", "xrp": "ripple", "ripple": "ripple",
          "cardano": "cardano", "bnb": "binancecoin", "tether": "tether", "usdt": "tether", "litecoin": "litecoin"}
CURRENCY = {"us dollar": "USD", "dollar": "USD", "usd": "USD", "euro": "EUR", "eur": "EUR", "pound": "GBP",
            "gbp": "GBP", "sterling": "GBP", "yen": "JPY", "jpy": "JPY", "dirham": "AED", "aed": "AED",
            "riyal": "SAR", "sar": "SAR", "singapore dollar": "SGD", "sgd": "SGD", "australian dollar": "AUD",
            "aud": "AUD", "canadian dollar": "CAD", "cad": "CAD", "ringgit": "MYR", "yuan": "CNY", "cny": "CNY",
            "rupee": "INR", "rupees": "INR", "inr": "INR", "dinar": "KWD", "franc": "CHF", "won": "KRW"}
RATE_WORDS = re.compile(r"\b(rate|rates|exchange|convert|in rupees|to rupees|to inr|in inr|value|worth|price)\b", re.I)
OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
       ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod, ast.Pow: operator.pow,
       ast.USub: operator.neg, ast.UAdd: operator.pos}
FUNCS = {"sqrt": math.sqrt, "cbrt": lambda x: math.copysign(abs(x) ** (1 / 3), x), "abs": abs, "round": round,
         "log": math.log10, "log10": math.log10, "ln": math.log, "log2": math.log2, "exp": math.exp,
         "sin": lambda x: math.sin(math.radians(x)), "cos": lambda x: math.cos(math.radians(x)),
         "tan": lambda x: math.tan(math.radians(x)), "factorial": math.factorial, "floor": math.floor,
         "ceil": math.ceil, "min": min, "max": max}
CONSTS = {"pi": math.pi, "e": math.e}


def ok(summary: str, **extra) -> dict:
    return {"ok": True, "summary": summary, **extra}


def fail(error: str) -> dict:
    return {"ok": False, "error": error}


# ---------- maths ----------

def _eval(node):
    if isinstance(node, ast.Expression):
        return _eval(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value
    if isinstance(node, ast.Name) and node.id in CONSTS:
        return CONSTS[node.id]
    if isinstance(node, ast.BinOp) and type(node.op) in OPS:
        a, b = _eval(node.left), _eval(node.right)
        if isinstance(node.op, ast.Pow) and abs(b) > 300:
            raise ValueError("power too large")
        return OPS[type(node.op)](a, b)
    if isinstance(node, ast.UnaryOp) and type(node.op) in OPS:
        return OPS[type(node.op)](_eval(node.operand))
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in FUNCS and not node.keywords:
        if node.func.id == "factorial" and _eval(node.args[0]) > 200:
            raise ValueError("factorial too large")
        return FUNCS[node.func.id](*[_eval(a) for a in node.args])
    raise ValueError("only numbers, + - * / ^ %, brackets and sqrt, log, sin... are allowed")


def number_words(x: float) -> str:
    """A result the way it should be read: whole numbers plain, others to at most 4 decimals."""
    if isinstance(x, float) and x.is_integer() and abs(x) < 1e15:
        x = int(x)
    if isinstance(x, int):
        return str(x)
    return f"{x:.4f}".rstrip("0").rstrip(".") if abs(x) >= 1e-4 else f"{x:.3g}"


# A number written with thousands separators: 1,234,567 or the Indian 1,00,000. The commas between a function's
# arguments stay: round(3.14159,2) is round(3.14159, 2), not 314159.
GROUPED = re.compile(r"(?<![\d.,])\d{1,3}(?:(?:,\d{3})+|(?:,\d{2})+,\d{3})(?!\d)")


def calculate(expression: str) -> dict:
    """Exact arithmetic on an expression like '0.18*2500', 'sqrt(144)' or '(100-32)*5/9'."""
    expr = str(expression).strip().lower().replace("×", "*").replace("÷", "/").replace("^", "**")
    expr = GROUPED.sub(lambda m: m.group().replace(",", ""), expr)
    expr = re.sub(r"(\d+(?:\.\d+)?)\s*%\s*of\s*", r"(\1/100)*", expr)  # 18% of 2500
    expr = re.sub(r"(\d+(?:\.\d+)?)\s*%", r"(\1/100)", expr)
    expr = re.sub(r"(?<=\d)\s*x\s*(?=\d)", "*", expr)
    try:
        value = _eval(ast.parse(expr, mode="eval"))
    except ZeroDivisionError:
        return fail("Division by zero.")
    except (SyntaxError, ValueError, TypeError, OverflowError) as e:
        return fail(f"Couldn't work out {expression!r}: {e}")
    return ok(f"{expression} = {number_words(value)}", result=number_words(value))


# ---------- dates ----------

def parse_day(text: str, today: date) -> date | None:
    """'2026-12-02', '2 December', 'December 2 2026', '15 august 1947', 'new year', 'christmas'."""
    t = re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", str(text).strip().lower()).replace(",", " ")
    named = {"new year": (1, 1), "new year's day": (1, 1), "christmas": (12, 25), "valentine's day": (2, 14),
             "independence day": (8, 15), "republic day": (1, 26), "gandhi jayanti": (10, 2), "pongal": (1, 14)}
    for name, (m, d) in named.items():
        if name in t and not re.search(r"\d{4}", t):
            day = date(today.year, m, d)
            return day if day >= today else date(today.year + 1, m, d)
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(t.split()[0], fmt).date()
        except (ValueError, IndexError):
            pass
    m = re.search(r"(\d{1,2})\s+(?:of\s+)?" + _M + r"(?:\s+(\d{4}))?", t) or None
    if m:
        d, mon, y = int(m.group(1)), MONTHS.index(m.group(2)) + 1, m.group(3)
    else:
        m = re.search(_M + r"\s+(\d{1,2})(?:\s+(\d{4}))?", t)
        if not m:
            return weekday_ahead(t, today)
        mon, d, y = MONTHS.index(m.group(1)) + 1, int(m.group(2)), m.group(3)
    try:
        day = date(int(y) if y else today.year, mon, d)
    except ValueError:
        return None
    if not y and day < today:  # "2 December" in December's past means next year's
        day = date(today.year + 1, mon, d)
    return day


def weekday_ahead(text: str, today: date) -> date | None:
    """'saturday' / 'this friday' -> the coming one (today if it is that day); 'next friday' -> never today."""
    m = re.search(r"\b(next\s+)?" + _D + r"\b", text)
    if not m:
        return None
    ahead = (WEEKDAYS.index(m.group(2).title()) - today.weekday()) % 7
    return today + timedelta(days=ahead or (7 if m.group(1) else 0))


def date_info(date_text: str = "", days_from_today: int | None = None) -> dict:
    """The weekday of a date and how far it is from today, or the date a number of days from today."""
    today = datetime.now().date()
    if days_from_today not in (None, "") and not date_text:
        try:
            day = today + timedelta(days=int(float(days_from_today)))
        except (TypeError, ValueError):
            return fail("days_from_today must be a number.")
    else:
        day = parse_day(date_text, today)
        if day is None:
            return fail(f"Couldn't read the date {date_text!r}. Use a form like 2026-12-02 or 2 December 2026.")
    n = (day - today).days
    when = "today" if n == 0 else f"in {n} day{'s' * (n != 1)}" if n > 0 else f"{-n} day{'s' * (n != -1)} ago"
    text = f"{WEEKDAYS[day.weekday()]} {day.day} {day:%B %Y}"
    return ok(f"{text}, {when}", date=text, weekday=WEEKDAYS[day.weekday()], days_from_today=n)


def minutes_until(clock: str) -> float | None:
    """Minutes from now until a clock time ('6 PM', '6:30 pm', '18:30', '6 o'clock'); the next one if it has passed."""
    t = str(clock).strip().lower().replace(".", "").replace("o'clock", "").replace("oclock", "")
    m = re.match(r"^(\d{1,2})(?:[:\s](\d{2}))?\s*(am|pm)?\s*$", t)
    if not m:
        return None
    h, mins, half = int(m.group(1)), int(m.group(2) or 0), m.group(3)
    if half == "pm" and h < 12:
        h += 12
    elif half == "am" and h == 12:
        h = 0
    if h > 23 or mins > 59:
        return None
    now = datetime.now()
    due = now.replace(hour=h, minute=mins, second=0, microsecond=0)
    if not half and h < 12 and due <= now and due + timedelta(hours=12) > now:  # "at 6" in the afternoon means 6 PM
        due += timedelta(hours=12)
    if due <= now:
        due += timedelta(days=1)
    return round((due - now).total_seconds() / 60, 1)


def fix_weekdays(text: str) -> str:
    """Correct the weekday a small model wrote next to a date ('Tuesday 2 December 2026' -> 'Wednesday ...')."""
    today = datetime.now().date()

    def fix(m, order):
        wd, a, b, y = m.groups()
        d, mon = (int(a), b) if order == "dmy" else (int(b), a)
        day = parse_day(f"{d} {mon} {y or ''}", today)
        if not day:
            return m.group(0)
        right = WEEKDAYS[day.weekday()]
        return m.group(0) if right.lower() == wd.lower() else right + m.group(0)[len(wd):]

    text = WEEKDAY_DMY.sub(lambda m: fix(m, "dmy"), text)
    return WEEKDAY_MDY.sub(lambda m: fix(m, "mdy"), text)


# ---------- internet ----------

def get_weather(place: str = "", days_ahead: int = 0) -> dict:
    """Current weather (days_ahead 0) or the forecast for a day up to 6 days ahead, from Open-Meteo."""
    place = (place or HOME_CITY).strip()
    if not place:
        return fail("No place given. Ask which city.")
    try:
        days_ahead = max(0, min(6, int(float(days_ahead or 0))))
        name = place.split(",")[0].strip()
        name = OLD_NAMES.get(name.lower(), name)
        geo = requests.get("https://geocoding-api.open-meteo.com/v1/search", timeout=TIMEOUT_S,
                           params={"name": name, "count": 10}).json().get("results")
        if not geo:
            return fail(f"Couldn't find a place called {place}.")
        # "Bangalore" is also a village in Pakistan: prefer the home region, then the biggest place
        g = max(geo, key=lambda r: ((r.get("population") or 0) + 1) * (5 if r.get("country_code") == NEWS_REGION else 1))
        w = requests.get("https://api.open-meteo.com/v1/forecast", timeout=TIMEOUT_S, params={
            "latitude": g["latitude"], "longitude": g["longitude"], "timezone": "auto", "forecast_days": 7,
            "current": "temperature_2m,apparent_temperature,relative_humidity_2m,weather_code,wind_speed_10m",
            "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max"}).json()
    except (requests.RequestException, ValueError) as e:
        log.warning("Weather lookup failed: %s", e)
        return fail("Couldn't reach the weather service. Check the internet.")
    d, i = w["daily"], days_ahead
    where = f"{g['name']}, {g.get('admin1') or g.get('country', '')}".strip(", ")
    day = (f"{'Today' if i == 0 else 'Tomorrow' if i == 1 else datetime.fromisoformat(d['time'][i]).strftime('%A')}: "
           f"{WMO.get(d['weather_code'][i], 'mixed weather')}, high {round(d['temperature_2m_max'][i])} and low "
           f"{round(d['temperature_2m_min'][i])} degrees Celsius, chance of rain {d['precipitation_probability_max'][i]} percent.")
    if i == 0:
        c = w["current"]
        now = (f"Now in {where}: {round(c['temperature_2m'])} degrees Celsius, feels like {round(c['apparent_temperature'])}, "
               f"{WMO.get(c['weather_code'], 'mixed weather')}, humidity {c['relative_humidity_2m']} percent. ")
        return ok(now + day)
    return ok(f"{where}. {day}")


def get_news(topic: str = "") -> dict:
    """Latest headlines (Google News), optionally about a topic."""
    lang = f"hl=en-{NEWS_REGION}&gl={NEWS_REGION}&ceid={NEWS_REGION}:en"
    url = (f"https://news.google.com/rss/search?q={requests.utils.quote(topic)}+when:2d&{lang}" if topic.strip()
           else f"https://news.google.com/rss?{lang}")
    try:
        xml = requests.get(url, timeout=TIMEOUT_S, headers=UA).text
    except requests.RequestException as e:
        log.warning("News lookup failed: %s", e)
        return fail("Couldn't reach the news. Check the internet.")
    titles = [html.unescape(re.sub(r"<!\[CDATA\[|\]\]>", "", t)) for t in re.findall(r"<item>.*?<title>(.*?)</title>", xml, re.S)]
    titles = [re.sub(r"\s+-\s+[^-]+$", "", t).strip() for t in titles][:NEWS_COUNT]  # drop " - Source name"
    if not titles:
        return fail(f"No recent news found{' about ' + topic if topic else ''}.")
    return ok("Headlines: " + " | ".join(titles), headlines=titles, note=fresh_note())


def _crypto(q: str) -> dict | None:
    ids = sorted({v for k, v in CRYPTO.items() if re.search(rf"\b{k}\b", q)})
    if not ids:
        return None
    try:
        r = requests.get("https://api.coingecko.com/api/v3/simple/price", timeout=TIMEOUT_S,
                         params={"ids": ",".join(ids), "vs_currencies": "inr,usd"}).json()
    except (requests.RequestException, ValueError):
        return None
    parts = [f"1 {k.replace('binancecoin', 'BNB')} = {v['inr']:,} rupees ({v['usd']:,} US dollars)" for k, v in r.items() if "inr" in v]
    return ok("Live price: " + "; ".join(parts)) if parts else None


def _currency(q: str) -> dict | None:
    if not RATE_WORDS.search(q):
        return None
    found = []
    for name in sorted(CURRENCY, key=len, reverse=True):  # "singapore dollar" before "dollar"
        m = re.search(rf"\b{name}s?\b", q)
        if m and CURRENCY[name] not in [c for _, c in found]:
            found.append((m.start(), CURRENCY[name]))
            q = q[:m.start()] + " " * len(m.group(0)) + q[m.end():]
    codes = [c for _, c in sorted(found)]
    if not codes or codes == ["INR"]:
        return None
    base, to = (codes[0], codes[1]) if len(codes) > 1 else (codes[0], "INR")
    if base == to:
        return None
    try:
        r = requests.get(f"https://open.er-api.com/v6/latest/{base}", timeout=TIMEOUT_S).json()
        rate = r["rates"][to]
    except (requests.RequestException, ValueError, KeyError):
        return None
    return ok(f"Exchange rate today: 1 {base} = {rate:.4g} {to} (updated {r.get('time_last_update_utc', '')[:16]})", rate=rate)


def web_lookup(query: str) -> dict:
    """Live answers: crypto prices and currency rates from their own services, anything else from search snippets."""
    q = absolute_years(str(query).strip())
    if not q:
        return fail("Nothing to look up.")
    low = q.lower()
    for special in (_crypto, _currency):
        hit = special(low)
        if hit:
            return hit
    # search engines answer some phrasings and not others ("who won the ipl in 2026" fails, "won ipl 2026" works)
    keywords = " ".join(w for w in re.findall(r"[\w.+'-]+", low) if w not in STOPWORDS)
    for text in dict.fromkeys([q, keywords]):
        for backend in SEARCH_BACKENDS:
            if not text:
                continue
            try:
                rows = DDGS(timeout=SEARCH_TIMEOUT_S).text(text, max_results=SEARCH_RESULTS, backend=backend)
            except Exception as e:  # the package raises its own errors for "no results" and blocks
                log.debug("Search %s failed for %r: %s", backend, text, e)
                continue
            if rows:
                found = [f"{r.get('title', '')[:90]}: {r.get('body', '')[:SNIPPET_CHARS]}" for r in rows]
                return ok(f"Search results for {text!r}", results=found, note=fresh_note())
    wiki = _wikipedia(keywords or q)  # the search engines are down or found nothing: the encyclopedia's own API
    if wiki:
        return ok(f"Wikipedia on {keywords or q!r}", results=wiki, note=fresh_note())
    return fail("The web search found nothing or couldn't be reached.")


def _wikipedia(q: str) -> list[str]:
    """Summaries of the two best-matching Wikipedia articles (official API, no key)."""
    try:
        pages = requests.get("https://en.wikipedia.org/w/rest.php/v1/search/page", headers=UA, timeout=TIMEOUT_S,
                             params={"q": q, "limit": 2}).json().get("pages", [])
        out = []
        for p in pages:
            s = requests.get(f"https://en.wikipedia.org/api/rest_v1/page/summary/{requests.utils.quote(p['key'], safe='')}",
                             headers=UA, timeout=TIMEOUT_S).json()
            if s.get("extract"):
                out.append(f"{s.get('title', '')}: {s['extract'][:600]}")
        return out
    except (requests.RequestException, ValueError, KeyError) as e:
        log.debug("Wikipedia lookup failed for %r: %s", q, e)
        return []


PURE = {"calculate": calculate, "date_info": date_info, "get_weather": get_weather, "get_news": get_news,
        "web_lookup": web_lookup}
