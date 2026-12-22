"""Text helpers shared by the rule reader: normalising, phrase matching, language."""

import re
import tomllib
import unicodedata
from pathlib import Path
from types import SimpleNamespace

INDIC_DIGITS = {ord(c): str(unicodedata.digit(c)) for c in "०१२३४५६७८९௦௧௨௩௪௫௬௭௮௯"}
ZERO_WIDTH = dict.fromkeys(map(ord, "\u200b\u200c\u200d\ufeff"))


def clean(text: str) -> str:
    """One form per character, ASCII digits, single spaces. Keeps case and punctuation."""
    text = unicodedata.normalize("NFKC", text).translate(INDIC_DIGITS).translate(ZERO_WIDTH)
    return re.sub(r"\s+", " ", text.replace("’", "'").replace("`", "'")).strip()


def tokens(text: str) -> str:
    """Lower-case words with single spaces and ' | ' at clause breaks, padded both ends."""
    t = clean(text).lower()
    t = re.sub(r"(\w)'(\w)", r"\1\2", t)  # don't -> dont
    t = re.sub(r"(?<=\d)[:.](?=\d)", "_", t)  # keep 6:30 in one piece
    t = re.sub(r"(?<=\d)-(?=[^\W\d])", "", t)  # and 2-ஆம்
    t = re.sub(r"(?<=[a-z0-9])-(?=[\u0900-\u097f\u0b80-\u0bff])", " ", t)  # message-உம், list-ல
    t = re.sub(r"([a-z])\1{2,}", r"\1", t)  # pleaseee -> please
    t = re.sub(r"[,.!?।;:\n()\-–—…/]+", " | ", t)
    t = re.sub(r"[\"'“”*_~](?!\d)", " ", t)
    return " " + re.sub(r"\s+", " ", t).strip() + " "


PHRASES = {
    name: sorted(
        {" ".join(w.split()) for w in unicodedata.normalize("NFKC", words).split(",")} - {""}
    )
    for name, words in tomllib.loads(Path(__file__).with_name("phrases.toml").read_text()).items()
}


def phrases(name: str) -> str:
    """One entry of phrases.toml as a regex, longest first. A trailing * matches any ending.

    A Tamil word drops its last dot when an ending follows: மெசேஜ், but மெசேஜும். So "்*" also
    matches without the dot.
    """
    ordered = sorted(PHRASES[name], key=len, reverse=True)
    return "|".join(re.escape(w.replace("்*", "*")).replace(r"\*", r"[^ |]*") for w in ordered)


# WORDS.yes, WORDS.deliver, WORDS.monday ... one compiled pattern per entry. They match on
# spaces, because \b breaks inside Indic words (vowel signs are not \w).
WORDS = SimpleNamespace(
    **{name: re.compile(rf"(?<= )(?:{phrases(name)})(?= )") for name in PHRASES}
)


# Tamil puts the "don't" into the ending: பண்ணாதீங்க, "pannadheenga".
TAMIL_DONT = re.compile(
    r"(?<= )(?:[^ |]+(?:ாதீ|ாதே|ாத)[^ |]*|[a-z]+(?:adhee|aadhee|adhi|aadhe|adhe|atheeng|adheng)[a-z]*)(?= )"
)


def clauses(t: str) -> list[str]:
    return [f" {c.strip()} " for c in t.split("|") if c.strip()]


def language(text: str) -> str | None:
    """Best guess for the customer's language, or None when there is nothing to go on."""
    if re.search(r"[\u0b80-\u0bff]", text):
        return "ta"
    if re.search(r"[\u0900-\u097f]", text):
        return "hi"
    t = tokens(text)
    tamil = len(WORDS.tanglish.findall(t))
    # "main", "do" or "se" also turn up in English text, so they count for less.
    weak = len(WORDS.hinglish_weak.findall(t))
    hinglish = len(WORDS.hinglish.findall(t)) - 0.6 * weak
    english = len(WORDS.english.findall(t))
    if tamil and tamil >= max(hinglish, 1) and tamil >= english * 0.5:
        return "ta"
    if hinglish >= 1 and hinglish >= english * 0.5:
        return "hinglish"
    return "en" if english >= 3 else None  # "Yes, correct" does not mean switch to English
