"""Bypass-resistant vulgar-language matcher. Pure Python, no Discord imports, so it can be unit-tested.

How it defeats evasion:
  * Unicode: NFKD (fullwidth, bold/script/fraktur, circled, superscript), zero-width/invisible chars,
    combining marks (zalgo), accents, Cyrillic/Greek lookalikes, small caps, regional-indicator letters
  * Leetspeak: digits (0 1 3 4 5 6 7 8 9) and symbols (@ $ ! | + ( ...), both "as letter" and "as separator"
  * Repeated letters (fuuuuck), letter swaps (fvck, phuck, shyt), vowel-dropped forms (fck, btch, sht)
  * Separators: f.u.c.k  f_u_c_k  f-u-ck  f**u**ck  f u c k  fu ck  mother f ucker  f🔥u🔥c🔥k
  * Censor wildcards: f*ck  sh*t  f**k
  * Scunthorpe problem: whole-token matching by default, with explicit "embedded" (~) words and an allow-list
"""
import re
import unicodedata
from pathlib import Path
from typing import NamedTuple

CATEGORIES = ("vulgar", "racial", "homophobic")
MAX_LEN = 4000

DISCORD_NOISE = re.compile(
    r"<a?:\w+:\d+>|<[@#][!&]?\d+>|<t:\d+(?::\w)?>|https?://\S+|www\.\S+|:[a-z0-9_]{2,}:", re.I
)
ALNUM = re.compile(r"[a-z0-9]+")
CONTRACTION = re.compile(r"(?<=[a-z0-9])'(?:s|t|re|ve|ll|d|m)\b")
APOSTROPHES = str.maketrans("’ʼ`´", "''''")

INVISIBLE = {
    0x00AD, 0x034F, 0x061C, 0x115F, 0x1160, 0x17B4, 0x17B5, 0x180B, 0x180C, 0x180D, 0x180E,
    0x2800, 0x3164, 0xFEFF, 0xFFA0,
}

_LOOKALIKES = {
    # Cyrillic
    "а": "a", "в": "b", "с": "c", "ԁ": "d", "е": "e", "ғ": "f", "һ": "h", "і": "i", "ј": "j", "к": "k",
    "ӏ": "l", "м": "m", "н": "h", "о": "o", "р": "p", "ԛ": "q", "г": "r", "ѕ": "s", "т": "t", "у": "y",
    "х": "x", "ѵ": "v", "ԝ": "w", "ь": "b",
    # Greek
    "α": "a", "β": "b", "γ": "y", "ε": "e", "ι": "i", "κ": "k", "ν": "v", "ο": "o", "ρ": "p", "τ": "t",
    "υ": "u", "χ": "x", "ω": "w", "η": "n", "μ": "u",
    # misc Latin lookalikes
    "ı": "i", "ĸ": "k", "ø": "o", "đ": "d", "ł": "l", "ħ": "h", "ŧ": "t", "ƒ": "f", "ɨ": "i", "ɡ": "g",
    # small caps
    "ᴀ": "a", "ʙ": "b", "ᴄ": "c", "ᴅ": "d", "ᴇ": "e", "ꜰ": "f", "ɢ": "g", "ʜ": "h", "ɪ": "i", "ᴊ": "j",
    "ᴋ": "k", "ʟ": "l", "ᴍ": "m", "ɴ": "n", "ᴏ": "o", "ᴘ": "p", "ʀ": "r", "ꜱ": "s", "ᴛ": "t", "ᴜ": "u",
    "ᴠ": "v", "ᴡ": "w", "ʏ": "y", "ᴢ": "z",
}
LOOK_TABLE = {ord(k): v for k, v in _LOOKALIKES.items()}

# (range start, range end) of codepoints that map 1:1 onto a-z
_LETTER_RANGES = (0x1F1E6, 0x1F150, 0x1F170, 0x1F130, 0x1F110)  # regional, neg-circled, neg-squared, squared, parenthesised

DIGITS_I = str.maketrans("013456789", "oieasgtbg")
DIGITS_L = str.maketrans("013456789", "oleasgtbg")
SYMBOLS = str.maketrans("@$!|+(¢€§¡", "asi1tcceSi".lower())


def normalize(text: str) -> str:
    text = DISCORD_NOISE.sub(" ", text[:MAX_LEN])
    out = []
    for ch in unicodedata.normalize("NFKD", text):
        if ch.isspace():
            out.append(" ")
            continue
        cp = ord(ch)
        if cp in INVISIBLE or unicodedata.category(ch) in ("Mn", "Me", "Cf", "Cc", "Cs"):
            continue
        for start in _LETTER_RANGES:
            if start <= cp < start + 26:
                ch = chr(97 + cp - start)
                break
        out.append(ch)
    return "".join(out).casefold().translate(LOOK_TABLE).translate(APOSTROPHES)


# ---- pattern building ----
_CLASSES = {"f": "(?:f|ph)", "u": "[uv]", "i": "[iy]", "s": "[sz]"}


def _pat(word: str) -> str:
    """Letters may repeat any number of times; a few look-alike swaps are allowed."""
    return "".join(_CLASSES.get(ch, re.escape(ch)) + "+" for ch in word)


def _digit_variants(tok: str):
    tok = tok[:100]
    if not any(c.isalpha() for c in tok):
        return ()
    if not any(c.isdigit() for c in tok):
        return (tok,)
    return tuple({tok.translate(DIGITS_I), tok.translate(DIGITS_L)})


class Hit(NamedTuple):
    category: str
    text: str


class Matcher:
    def __init__(self, path):
        self.path = Path(path)
        self.sections: dict[str, set[str]] = {c: set() for c in CATEGORIES}
        self.allow: set[str] = set()
        self.load()

    # ---- file handling ----
    def load(self):
        sections = {c: set() for c in CATEGORIES}
        allow, current = set(), None
        for line in self.path.read_text(encoding="utf-8").splitlines():
            line = line.strip().lower()
            if not line or line.startswith("#"):
                continue
            if line.startswith("[") and line.endswith("]"):
                current = line[1:-1]
            elif current in sections:
                sections[current].add(line)
            elif current == "allow":
                allow.add(line)
        self.sections, self.allow = sections, allow
        self._compile()

    def save(self):
        lines = ["# Blocklist. One word per line. A leading ~ also matches the word when it is embedded in a longer word.",
                 "# Edit by hand or with /automod add | allow | remove.", ""]
        for cat in CATEGORIES:
            lines += [f"[{cat}]", *sorted(self.sections[cat]), ""]
        lines += ["[allow]", *sorted(self.allow), ""]
        self.path.write_text("\n".join(lines), encoding="utf-8")

    @staticmethod
    def _clean(word: str) -> str:
        return re.sub(r"[^a-z]", "", word.lower())

    def add(self, category: str, word: str, embedded: bool = False) -> bool:
        w = self._clean(word)
        if category not in self.sections or len(w) < 2:
            return False
        self.sections[category].add(("~" if embedded else "") + w)
        self.save(); self._compile()
        return True

    def allow_word(self, word: str) -> bool:
        w = self._clean(word)
        if len(w) < 2:
            return False
        self.allow.add(w)
        self.save(); self._compile()
        return True

    def remove(self, word: str) -> bool:
        w = self._clean(word)
        found = False
        for entries in (*self.sections.values(), self.allow):
            for e in (w, "~" + w):
                if e in entries:
                    entries.discard(e); found = True
        if found:
            self.save(); self._compile()
        return found

    # ---- compile ----
    def _compile(self):
        self.patterns, self.wild = {}, {}
        for cat, entries in self.sections.items():
            exact, sub, strong, wild = set(), set(), set(), set()
            for e in entries:
                w = self._clean(e)
                if len(w) < 2:
                    continue
                exact.add(_pat(w) + ("" if w.endswith("s") else "s?"))
                if e.startswith("~"):
                    sub.add(_pat(w))
                    strong.add(_pat(w))
                skeleton = re.sub(r"[aeiou]", "", w)  # catches fck / btch / dmbss
                if len(skeleton) >= 4 and not skeleton.startswith("nl"):
                    exact.add(_pat(skeleton) + ("" if skeleton.endswith("s") else "s?"))
                wild.update({w, w + "s", w + "ing", w + "er", w + "ed"})
            ex = re.compile("(?:%s)" % "|".join(sorted(exact))) if exact else None
            sb = re.compile("|".join(sorted(sub))) if sub else None
            st = re.compile(r"(?:%s)(?:e?s|er|ers|ing|in|ed|y|ie)?" % "|".join(sorted(strong))) if strong else None
            self.patterns[cat] = (ex, sb, st)
            self.wild[cat] = wild

    # ---- candidate generation ----
    def _candidates(self, base: str):
        seen = set()

        def emit(cand, mode, parts):
            key = (cand, mode)
            if key not in seen:
                seen.add(key)
                return (cand, mode, parts)
            return None

        base = CONTRACTION.sub("", base)
        for text in (base, base.translate(SYMBOLS)):
            tokens = ALNUM.findall(text)
            for tok in tokens:                                   # single tokens
                for v in _digit_variants(tok):
                    if (c := emit(v, "token", (tok,))): yield c
            for chunk in text.split():                           # f.u.c.k / f**u**ck / fu-ck
                parts = ALNUM.findall(chunk)
                if len(parts) > 1:
                    for v in _digit_variants("".join(parts)):
                        if (c := emit(v, "joined", tuple(parts))): yield c
            n = len(tokens)                                      # f u c k / mother f ucker
            for i in range(n):
                for size in range(2, 13):
                    if i + size > n:
                        break
                    win = tokens[i:i + size]
                    short = [len(t) <= 2 for t in win]
                    pure = all(short)
                    if size > 4 and not pure:
                        break
                    if not any(short):
                        if size <= 3 and len("".join(win)) <= 40:
                            if (c := emit("".join(win), "pair", tuple(win))): yield c
                        continue
                    joined = "".join(win)
                    if len(joined) > 40:
                        break
                    for v in _digit_variants(joined):
                        if (c := emit(v, "run" if pure else "mixed", tuple(win))): yield c

    # ---- public API ----
    def find(self, text: str) -> list[Hit]:
        base = normalize(text)
        hits: dict[tuple, Hit] = {}
        for cand, mode, parts in self._candidates(base):
            if cand in self.allow or any(p in self.allow for p in parts):
                continue
            for cat, (ex, sb, st) in self.patterns.items():
                if mode == "pair":
                    ok = bool(st and st.fullmatch(cand))
                elif mode == "joined":  # punctuation-glued ("f.u.c.k", "this.Hit"): whole-word matches only
                    ok = bool((ex and ex.fullmatch(cand)) or (st and st.fullmatch(cand)))
                else:
                    ok = bool((ex and ex.fullmatch(cand)) or (sb and mode != "mixed" and sb.search(cand)))
                if ok:
                    hits.setdefault((cat, cand), Hit(cat, " ".join(parts) if len(parts) > 1 else cand))
        for chunk in base.split():                               # f*ck / sh*t / f**k
            inner = re.sub(r"[^a-z0-9*]", "", chunk).strip("*")
            letters = inner.replace("*", "")
            if "*" not in inner or not (3 <= len(inner) <= 30) or len(letters) < 2:
                continue
            for cat, words in self.wild.items():
                for w in words:
                    if len(w) == len(inner) and all(a == "*" or a == b for a, b in zip(inner, w)):
                        hits.setdefault((cat, inner), Hit(cat, inner))
        return list(hits.values())

    def explain(self, text: str):
        return normalize(text), self.find(text)
