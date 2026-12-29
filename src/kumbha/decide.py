"""The decider: short, typed questions about an action, answered instantly by rules.

  risk(name, args)  -> 0..4   how bad is it if this action is a mistake? ASK_AT or more: Kumbha asks first
  question(name, args)        what he asks ("Call Amma now?")
  yes_no(text)      -> True / False / None   the person's spoken answer, in English, Tamil or Tanglish

No model answers these. Tested on 19 Dec 2026 with qwen3:0.6b, qwen3:1.7b and kumbha-qwen: unclear yes-or-no
answers 6-9 of 14 right (one read "illa da" as yes), "is this said to Kumbha?" 8-13 of 22. A wrong yes rings someone's
phone, so the rules decide and fail closed: anything unclear is asked once more, then means no.
"""

import re

ASK_AT = 3  # risk score from which Kumbha asks before acting

# ---------- risk ----------

# Words that make an unknown action risky, in its name or arguments (Freefall's "floor").
RISKY_WORDS = re.compile(r"\b(delet\w*|remov\w*|uninstall\w*|format\w*|erase\w*|wipe\w*|send\w*|pay\w*|payment|"
                         r"transfer\w*|purchase\w*|buy|order\w*|password\w*|bank\w*|upi|otp|kill\w*|terminate\w*)\b", re.I)

# Each action's own risk: 0 harmless, 1 changes something small, 2 changes something you'd notice,
# 3 reaches other people or loses work (ask first), 4 password (see tools.Tools.guarded).
ACTION_RISK = {
    "phone_call": 3,  # rings someone else's phone
    "save_contact": 1,
    "power": 4,  # shut down, restart, sign out; cancelling one is 0 (see risk)
    "lock_pc": 1,
    "set_volume": 0, "set_brightness": 0, "media": 0, "screenshot": 0, "look_at_screen": 0, "system_status": 0,
    "open_app": 0, "open_website": 0, "web_search": 0, "set_timer": 0, "cancel_timers": 1,
    # answers, not actions
    "calculate": 0, "date_info": 0, "get_weather": 0, "get_news": 0, "web_lookup": 0,
}
WINDOW_RISK = {"close": 3, "show_desktop": 0, "minimize": 0, "maximize": 0, "restore": 0, "focus": 0}


def risk(name: str, args: dict) -> int:
    """0..4. Every action Kumbha has today gets its fixed score (searching for "delete" deletes nothing). An action
    this list doesn't know (a future file or terminal tool) starts at 2, and a risky word in it makes it ask."""
    if name == "window":
        return WINDOW_RISK.get(args.get("action", ""), ASK_AT)
    if name == "power" and args.get("action") == "cancel":  # stopping a shutdown runs at once: asking first (and
        return 0  # silence meaning no) let the 15 s shutdown go ahead while you were cancelling it
    if name in ACTION_RISK:
        return ACTION_RISK[name]
    text = " ".join(str(v) for v in args.values())
    return ASK_AT if RISKY_WORDS.search(f"{name} {text}") else 2


def question(name: str, args: dict) -> str:
    """What Kumbha asks out loud before a risky action."""
    if name == "phone_call":
        return f"Call {args.get('who', 'them')} now?"
    if name == "window" and args.get("action") == "close":
        app = (args.get("app") or "").strip()
        return f"Close {app}?" if app else "Close this window?"
    what = " ".join(str(v) for v in args.values() if v)
    return f"Should I {name.replace('_', ' ')} {what}?".replace("  ", " ")


# ---------- yes or no ----------

# English, Tamil (in English letters and in Tamil script) and Hindi: what people really say back.
YES = re.compile(r"\b(yes|yeah|yep|yup|ya|yea|sure|okay|ok|o\.k|go ahead|go for it|do it|go on|please do|confirm\w*|"
                 r"correct|right|of course|absolutely|definitely|proceed|call (?:him|her|them)|close it|why not|"
                 r"no problem|aama|aamaa|aam|ama|amam|seri|sari|sarri|pannu|pannunga|podu|kandippa|haan|theek)\b"
                 r"|ஆமா|ஆமாம்|சரி|பண்ணு|போடு|கண்டிப்பா", re.I)
NO = re.compile(r"\b(no|nope|nah|not|don'?t|do not|cancel\w*|stop|wait|hold on|never ?mind|leave it|skip|negative|later|"
                r"changed my mind|illa|illai|vendam|vendaam|venam|venaam|vidu|podhum|apram|appuram|nahi|nahin|mat)\b"
                r"|இல்ல|இல்லை|வேண்டாம்|வேணாம்|விடு|போதும்", re.I)
NOT_NO = re.compile(r"\b(no problem|no worries|why not)\b", re.I)  # a no word that means yes


def yes_no(text: str) -> bool | None:
    """The person's answer to a yes-or-no question; None when it isn't clear. Any no word wins ("yes... no, wait"
    is a no): a wrong no costs a repeat, a wrong yes calls someone."""
    t = NOT_NO.sub("yes", (text or "").strip().lower())
    if NO.search(t):
        return False
    if YES.search(t):
        return True
    return None
