"""Indian pronunciation for the offline Kokoro voices: Indian names and Tanglish (and optionally Indian English).

The main voices are Microsoft's Indian neural voices (kumbha/voices.py, EdgeVoice), which say all of this
themselves. This is for Kokoro, the offline voice.

Kokoro speaks from phonemes, and espeak makes them with an American or British accent: "Ravana" comes out as
"ra-VAA-na", "thala" as "THA-la" (with the English th), Tamil words as English guesses. Here the text is turned
into phonemes the Indian way before Kokoro speaks it:

- Indian English: the English words still go through espeak, then get the sounds of Indian English: retroflex t
  and d, a tapped r, v and w as one sound (between the two), th as an aspirated t, pure o and e (no "oh-oo",
  "eh-ee" glides), "cat" and "master" with an open a.
- Indian names and Tanglish words (Tamil written in English letters) are said from their spelling with Tamil
  sounds: words in TANGLISH, plus words that only Tamil spelling has (aa, zh, dh, endings like -nga, -dhu).

KUMBHA_ACCENT in .env: names (default: only Indian names and Tanglish words get Tamil sounds), indian (English
gets the Indian sounds too; rough, Kokoro has no real Indian-English voice) or off (espeak's own accent).
"""

import os
import re

# Tamil (and Indian) words as people write them in Tanglish. Said with Tamil sounds, not English ones.
TANGLISH = set("""
ravana raavana ravanan kumbha kumbhakarna kumbakarna lanka ilangai rama raman seetha sita hanuman
thala thalaiva thalaivar machan machi nanba nanban da di dei anna akka thambi thangachi amma appa paati thaatha
mama maama chithi chithappa periyappa sir madam
vanakkam nandri romba nalla nallaa nallathu super semma mass vera level sema
enna yenna epdi eppadi ippo ippa appo appuram apram inniki innaiku naalaiki naalaikku nethu neththu
irukka irukken irukkiya irukeenga irukku illa illai illaye aama aamaa seri sari okay-va
venum vendam venaam theriyum theriyadhu theriyala puriyudhu puriyala sollu solren sollunga paaru paarunga
vaa vaanga po ponga poda podi va vandhu vandhutten varen varuven poren pogalaam pannu pannunga pannalaam
saapadu saapaadu saaptiya saapteengala thoongu thoonga kelu kelunga konjam neraya ellam ellaam ethukku yen
naan nee neenga avan aval avanga naanga namma enga unga ivan ival inga anga enga engae
kadhal kaadhal anbu paasam santhosham kovam bayam vazhi veedu ooru oor naadu tamil tamizh thamizh
chennai madurai kovai coimbatore trichy salem tirunelveli pondicherry puducherry bangalore bengaluru kerala
kaasu panam velai padippu oru rendu moonu naalu anju pathu nooru aayiram
enakku unakku ungalukku ungalukke namakku avanukku avalukku yaarukku ethukku edhukku
aachu aagum aagudhu aagala aana aanaa kooda mattum dhaan thaan ellam ella edhu yaaru eppo ennachu ennaachu
pannuven pannidren panniten paathukaren paathu paakalaam paakren saapdu saapdunga saaptacha thoongitiya
kalyanam ponnu paiyan payyan pasanga ponnunga friendu nanbargal kadai saappaadu sambar rasam idli dosa vadai
biryani parotta kaapi kuzhambu poriyal chapathi pongal payasam
""".split())
# Tamil endings stuck to an English word: "office-la", "AI-nu", "dinner-ku", "okay-va"
TAMIL_ENDINGS = {"la", "le", "lu", "nu", "ku", "kku", "ukku", "va", "vaa", "um", "dhaan", "thaan", "a", "aa", "o", "ae",
                 "kitta", "oda", "ode", "naala", "ah"}

# English sounds -> Indian English sounds (espeak's phoneme symbols, as Kokoro reads them). Order matters.
INDIAN_ENGLISH = [
    ("tʃ", "ʧ"), ("dʒ", "ʤ"),            # keep ch and j sounds whole before t and d change
    ("t", "ʈ"), ("d", "ɖ"),               # retroflex t and d, the strongest mark of the accent
    ("θ", "tʰ"), ("ð", "d"),              # "thank" -> t-hank, "the" -> de (soft, not retroflex)
    ("ɚ", "əɾ"), ("ɝ", "əɾ"), ("ɜː", "əɾ"), ("ɹ", "ɾ"),  # tapped r, said where it's written
    ("oʊ", "oː"), ("əʊ", "oː"), ("eɪ", "eː"),          # pure vowels: "go" -> goh, "day" -> deh
    ("ɑː", "aː"), ("ɑ", "aː"), ("ɒ", "ɔ"), ("æ", "a"),
    ("w", "ʋ"), ("v", "ʋ"),               # v and w the same, between the two
    ("ɾɾ", "ɾ"), ("ɾˈɾ", "ˈɾ"),
]
# names said exactly (Sanskrit / Tamil), whatever the spelling suggests
NAMES = {
    "ravana": "ɾˈaːʋaɳa", "raavana": "ɾˈaːʋaɳa", "ravanan": "ɾˈaːʋaɳan", "kumbha": "kˈumbʰa",
    "kumbhakarna": "kˈumbʰakaɾɳa", "kumbakarna": "kˈumbʰakaɾɳa", "lanka": "lˈaŋka", "rama": "ɾˈaːma",
    "seetha": "sˈiːta", "sita": "sˈiːta", "hanuman": "hˈanumaːn", "tamil": "tˈamiɻ", "tamizh": "tˈamiɻ",
    "thamizh": "tˈamiɻ", "chennai": "ʧˈennai", "bengaluru": "bˈeŋɡaluːɾu", "bangalore": "bˈaŋɡaloːɾ",
    "kerala": "kˈeːɾala", "madurai": "mˈaduɾai", "kovai": "kˈoːʋai", "coimbatore": "kˈoːjambuʈʈuːɾ",
    "yogan": "jˈoːɡan",
}
# a word that only Tamil spelling would have (Tanglish not in the list above)
TAMIL_SHAPE = re.compile(r"^(?=[a-z]*[aeiou])[a-z]*(?:aa|zh|^dh|[aeiou]dh[aeiou]|ngal|nga$|ngo$|dhu$|thu$|chu$|ppa$|kka$|"
                         r"ttu$|nnu$|kku$|raen$|ennu$|iya$|eenga$|unga$|anga$)[a-z]*$")
WORD = re.compile(r"[A-Za-z]+(?:-[A-Za-z]+)?")
SPLIT_ENDING = re.compile(r"^(.+)-([A-Za-z]+)$")


def accent() -> str:
    return os.getenv("KUMBHA_ACCENT", "names").strip().lower() or "names"


def indian_english(phonemes: str) -> str:
    for a, b in INDIAN_ENGLISH:
        phonemes = phonemes.replace(a, b)
    return phonemes


def is_tanglish(word: str) -> bool:
    w = word.lower()
    return w in NAMES or w in TANGLISH or w.split("-")[0] in TANGLISH or bool(TAMIL_SHAPE.match(w))


# Tamil sounds from Tanglish spelling: longest letter groups first
_LETTERS = [
    ("aa", "aː"), ("ee", "iː"), ("ii", "iː"), ("oo", "uː"), ("uu", "uː"), ("ae", "eː"), ("ai", "ai"), ("au", "au"),
    ("zh", "ɻ"), ("ngg", "ŋɡ"), ("ng", "ŋɡ"), ("nj", "ɲ"), ("ch", "ʧ"), ("sh", "ʃ"), ("th", "t"), ("dh", "d"),
    ("kh", "k"), ("bh", "bʰ"), ("ph", "f"), ("gh", "ɡ"),
    ("a", "a"), ("e", "e"), ("i", "i"), ("o", "o"), ("u", "u"),
    ("k", "k"), ("g", "ɡ"), ("c", "k"), ("j", "ʤ"), ("t", "ʈ"), ("d", "ɖ"), ("n", "n"), ("p", "p"), ("b", "b"),
    ("m", "m"), ("y", "j"), ("r", "ɾ"), ("l", "l"), ("v", "ʋ"), ("w", "ʋ"), ("s", "s"), ("h", "h"), ("z", "z"),
    ("f", "f"), ("q", "k"), ("x", "ks"),
]
VOWELS = set("aeiouɪʊəɛɔ")


def tamil_phonemes(word: str) -> str:
    """A Tanglish word said with Tamil sounds, stress on the first syllable (as Tamil does)."""
    if word.lower() in NAMES:
        return NAMES[word.lower()]
    w, out, i = word.lower().replace("-", ""), [], 0
    while i < len(w):
        for spell, sound in _LETTERS:
            if w.startswith(spell, i):
                out.append(sound)
                i += len(spell)
                break
        else:
            i += 1
    if len(out) == 2 and out[-1] == "a":
        out[-1] = "aː"  # "da", "va": a short word ends long
    first = next((k for k, s in enumerate(out) if s[0] in VOWELS), 0)
    lead = max(0, first - 1) if first and out[first - 1][0] not in VOWELS else first
    return "".join(out[:lead]) and "".join(out[:lead]) + "ˈ" + "".join(out[lead:]) or "ˈ" + "".join(out)


def to_phonemes(text: str, phonemize, lang: str = "en-us", indian: bool = True) -> str:
    """Text -> Kokoro phonemes: English parts through espeak (phonemize(text, lang)), with Indian English sounds
    when indian=True; Indian names and Tanglish words from their spelling, with Tamil sounds."""
    parts, last = [], 0
    for m in WORD.finditer(text):
        split = SPLIT_ENDING.match(m.group())
        if split and split.group(2).lower() in TAMIL_ENDINGS and not is_tanglish(split.group(1)):
            if m.start() > last:
                parts.append(("en", text[last:m.start()]))
            parts += [("en", split.group(1)), ("ta", split.group(2))]  # English word, Tamil ending
            last = m.end()
        elif is_tanglish(m.group()):
            if m.start() > last:
                parts.append(("en", text[last:m.start()]))
            parts.append(("ta", m.group()))
            last = m.end()
    parts.append(("en", text[last:]))
    out = []
    for kind, chunk in parts:
        if kind == "ta":
            out.append(tamil_phonemes(chunk))
        elif chunk.strip():
            lead = " " if chunk[0].isspace() else ""
            trail = " " if chunk[-1].isspace() else ""
            ph = phonemize(chunk.strip(), lang)
            ph = indian_english(ph) if indian else ph
            out.append(lead + ph.strip() + trail if ph.strip() else chunk)
        else:
            out.append(chunk)
    return re.sub(r"\s+", " ", "".join(out)).strip()
