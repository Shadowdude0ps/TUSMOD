"""Run: python test_automod.py   (checks the matcher against a wall of bypass attempts and innocent text)"""
from pathlib import Path
from automod_core import Matcher

m = Matcher(Path(__file__).with_name("wordlist.txt"))
fails = 0


def check(text, expect, label=""):
    global fails
    got = bool(m.find(text))
    if got != expect:
        fails += 1
        print(f"FAIL ({'should block' if expect else 'should allow'}): {label or repr(text)}")


# --- bypass attempts that MUST be blocked ---
BLOCK = [
    "fuck", "FUCK", "FuCk", "fuuuuuck", "ffuucckk", "f u c k", "f.u.c.k", "f_u_c_k", "f-u-c-k", "f,u,c,k",
    "fu ck", "f uck", "fuc k", "f*ck", "f**k", "f**u**ck", "||f||||u||||c||||k||", "ｆｕｃｋ", "𝐟𝐮𝐜𝐤", "𝕗𝕦𝕔𝕜",
    "ⓕⓤⓒⓚ", "🇫🇺🇨🇰", "f🔥u🔥c🔥k", "fυck", "fuсk", "fúck", "fück", "ƒuck", "f\u200bu\u200bc\u200bk", "fu\u0336ck",
    "fvck", "phuck", "fuk", "fck", "f.u.c.king", "mother.fucker", "motherfu.cker", "sh.it", "f'u'c'k", "ass hole", "jack ass", "dumb ass", "dick head", "ᶠᵘᶜᵏ", "ꜰᴜᴄᴋ", "what the fuck", "you fucking idiot", "fuckyou", "fuckin", "f u c k i n g",
    "sh1t", "$h!t", "5h1t", "sh!t", "shyt", "s h i t", "sh it", "bullshit", "b-u-l-l-s-h-i-t", "shiiiit",
    "b1tch", "b!tch", "bitches", "biiiitch", "b i t c h", "bi tch",
    "a55hole", "@$$hole", "ass", "a$$", "@ss", "4ss", "a s s", "asshole", "assh0le", "dumbass", "dumb a$$",
    "motherfucker", "mother fucker", "motherf ucker", "m0th3rfvck3r", "mother f u c k e r",
    "c*nt", "cunt", "cvnt", "d1ck", "d!ck", "dickhead", "wh0re", "sl*t", "stfu", "s t f u", "pussy", "pu55y",
    "FUCK YOU", "fuck", "you are a b i t c h", "go fuck yourself", "f​uck",
    # n-word variants (slurs-only filter)
    "nigger", "niggers", "nigga", "niggas", "niggaz", "niggah", "niggar", "niggor", "niggur", "nigguh", "nigg3r",
    "n1gger", "n!gga", "ni99a", "ni66er", "n i g g a", "n.i.g.g.a", "n*gger", "n**ga", "nlgga", "nyggah",
    "niqqa", "niqqah", "niqquh", "niqqer", "nikka", "nikker", "nicca", "niccer", "nigha", "negga", "neggah",
    "niglet", "nigs", "ngga", "niiiigga", "ɴɪɢɢᴀ", "ｎｉｇｇａ", "nig ger", "nig ga", "ni-gga", "nigger's",
]
for t in BLOCK:
    check(t, True)

# --- innocent text that must NOT be blocked ---
ALLOW = [
    "class", "classic", "assassin", "assess the situation", "assume", "pass it", "this hit the spot", "pass hit",
    "is hit by", "Scunthorpe", "shiitake mushrooms", "I love Mississippi", "grass", "bass guitar", "Dickens",
    "cockpit", "cocktail", "peacock", "hello world", "ship it", "analysis", "document", "okay", "duck", "luck",
    "truck", "tuck", "title", "the spices are good", "he was spiked", "they spiced it", "u r a good one",
    "a b c d e f g", "u s a", "h e l l o w o r l d", "https://example.com/fuck-this-page", "niggardly", "he sniggered", "niggle", "niggling", "Niger", "Nigeria", "Nigerian", "nickname", "nicker", "bigger", "digger", "trigger", "Nigel", "night", "Ngā",
    "I am going to the shop", "special", "Hancock", "bookshelf", "therapist", "what the hell", "damn it", "crap",
    "Cooperate with the coop", "raccoon", "cookie", "Essex", "assistant", "passage", "massive", "embassy",
    "5 minutes", "1337", "100% sure", "<@123456789012345678> hi", "see you at 5pm", "that's a nice hat",
    "I like pizza", "I like this.Hit the road", "okay...pass.hit", "see this.It is fine", "bye.Shipping now", "who're you", "we're here", "they've gone", "can't stop", "it's fine", "who’re you", "assessor", "assessment", "assessed", "go on", "ok then", "no problem",
]
for t in ALLOW:
    check(t, False)

# --- every word in the list must be caught in its own category, in many disguises ---
def disguises(w):
    yield w
    yield w.upper()
    yield " ".join(w)
    yield ".".join(w)
    yield "\u200b".join(w)
    yield "".join(c * 3 for c in w)
    yield "".join(chr(ord(c) + 0xFEE0) for c in w)          # fullwidth
    if len(w) >= 3:
        yield w[0] + "*" * (len(w) - 2) + w[-1]

for cat, entries in m.sections.items():
    for e in entries:
        w = e.lstrip("~")
        for d in disguises(w):
            got = {h.category for h in m.find(d)}
            if cat not in got:
                fails += 1
                print(f"FAIL: [{cat}] list word not caught in a disguise (word length {len(w)}, form length {len(d)})")

print("ALL PASSED" if not fails else f"{fails} FAILURES")
