"""Tamil script -> Tanglish letters, for showing Ravana's words.

Ravana writes his Tamil words in Tamil script so the Tamil voice says them like a native speaker (from English
letters it can only guess). People read Tanglish, so the subtitles, the log and the conversation show the same
words in English letters, spelt the way Tanglish is usually typed: "என் day ரொம்ப நல்லா இருந்துச்சு" ->
"En day romba nalla irundhuchu".
"""

import re

VOWELS = {"அ": "a", "ஆ": "aa", "இ": "i", "ஈ": "ee", "உ": "u", "ஊ": "oo", "எ": "e", "ஏ": "e", "ஐ": "ai",
          "ஒ": "o", "ஓ": "o", "ஔ": "au"}
SIGNS = {"ா": "aa", "ி": "i", "ீ": "ee", "ு": "u", "ூ": "oo", "ெ": "e", "ே": "e", "ை": "ai", "ொ": "o", "ோ": "o",
         "ௌ": "au"}
VIRAMA = "்"
# consonant: (at the start or doubled, between vowels, after a nasal)
CONSONANTS = {
    "க": ("k", "g", "g"), "ங": ("ng", "ng", "ng"), "ச": ("s", "s", "j"), "ஞ": ("nj", "nj", "nj"),
    "ட": ("d", "d", "d"), "ண": ("n", "n", "n"), "த": ("th", "dh", "dh"), "ந": ("n", "n", "n"),  # "டா" is "da"
    "ப": ("p", "b", "b"), "ம": ("m", "m", "m"), "ய": ("y", "y", "y"), "ர": ("r", "r", "r"),
    "ல": ("l", "l", "l"), "வ": ("v", "v", "v"), "ழ": ("zh", "zh", "zh"), "ள": ("l", "l", "l"),
    "ற": ("r", "r", "r"), "ன": ("n", "n", "n"), "ஜ": ("j", "j", "j"), "ஷ": ("sh", "sh", "sh"),
    "ஸ": ("s", "s", "s"), "ஹ": ("h", "h", "h"),
}
NASALS = set("ஙஞணநமன")
DOUBLED = {"க": "kk", "ச": "ch", "ட": "tt", "த": "th", "ப": "pp", "ற": "tr", "ம": "mm", "ல": "ll", "ள": "ll",
           "ன": "nn", "ண": "nn", "ந": "nn", "ய": "yy", "வ": "vv"}
TAMIL = re.compile(r"[\u0B80-\u0BFF]+")


def _word(w: str) -> str:
    out, i, prev = [], 0, ""  # prev: the letter before ("v" vowel, a consonant with virama, or "" at the start)
    while i < len(w):
        ch = w[i]
        if ch in VOWELS:
            out.append(VOWELS[ch])
            prev, i = "v", i + 1
            continue
        if ch == "ஃ":
            out.append("h")
            i += 1
            continue
        if ch not in CONSONANTS:
            i += 1
            continue
        nxt = w[i + 1] if i + 1 < len(w) else ""
        if prev == ch + VIRAMA and ch in DOUBLED:  # a doubled consonant: written once more as its double form
            out[-1] = DOUBLED[ch]
        else:
            start, mid, after_nasal = CONSONANTS[ch]
            if prev == "v":
                out.append(mid)
            elif prev and prev[0] in NASALS:
                out.append(after_nasal)
            else:
                out.append(start)
        if nxt == VIRAMA:
            prev, i = ch + VIRAMA, i + 2
        elif nxt in SIGNS:
            out.append(SIGNS[nxt])
            prev, i = "v", i + 2
        else:
            out.append("a")  # the vowel every consonant carries
            prev, i = "v", i + 1
    return "".join(out)


def _tidy(word: str) -> str:
    """The usual Tanglish spellings: "ungga" -> "unga", "nallaa" -> "nalla", "-kku" -> "-ku"."""
    word = word.replace("ngg", "ng")
    word = re.sub(r"^(kk|tt|pp|ch)(?=[aeiou])", lambda m: m.group(1)[0] if m.group(1) != "ch" else "ch", word)
    word = re.sub(r"aa$", "a", word)  # "nalla", "da", "vaa" -> "va"
    return word


def to_tanglish(text: str, at_start: bool = True) -> str:
    """Every Tamil word in English letters; everything else as it is. A Tamil word that starts a sentence gets a
    capital (at_start: the text itself starts a sentence)."""
    if not TAMIL.search(text):
        return text

    def word(m: re.Match) -> str:
        w = _tidy(_word(m.group()))
        before = text[:m.start()].rstrip()
        first = (not before and at_start) or before.endswith((".", "!", "?"))
        return w[:1].upper() + w[1:] if first else w

    return TAMIL.sub(word, text)


def has_tamil(text: str) -> bool:
    return bool(TAMIL.search(text))


class TanglishStream:
    """Turns streamed text into Tanglish as it arrives. A Tamil word at the end of a piece may still be cut in two
    (a letter here, its vowel sign in the next piece), so it waits for the next piece before it's shown."""

    def __init__(self) -> None:
        self.held, self.sentence_start = "", True

    def _out(self, text: str) -> str:
        out = to_tanglish(text, self.sentence_start)
        if text.strip():
            self.sentence_start = text.rstrip().endswith((".", "!", "?"))
        return out

    def feed(self, piece: str) -> str:
        text = self.held + piece
        m = re.search(r"[\u0B80-\u0BFF]+$", text)
        self.held = m.group() if m else ""
        return self._out(text[:m.start()] if m else text)

    def flush(self) -> str:
        out, self.held = self._out(self.held), ""
        return out
