"""Phrase lists first, Gemini as a second opinion, and masking in between."""

import re
from datetime import datetime

from app import llm
from app.agent.address import NAMED
from app.agent.chat import Case, Memory
from app.agent.reading import Reading
from app.agent.rules import read
from app.agent.text import EVERYDAY, PHRASES, clauses, tokens

# Words in our phrase lists that are also names: Shyam, Mangal, May ...
NAMES_TOO = set(
    "shyam mangal eve juma jumma june may sham sun bina sona tom bill singh kumar pandey pooja puja "
    "velli sani budhan manzoor manjoor manzur chadha dal pani thappa mani "
    "सोम पूजा मंजूर मंज़ूर मणि மணி வெள்ளி சனி புதன்".split()
)
# Everyday words that are only names when written like one: "give it to Happy".
NAMES_IN_CAPITALS = {
    "happy",
    "hope",
    "will",
    "baby",
    "more",
    "anna",
    "akka",
    "abhi",
    "mann",
    "badal",
}
SURNAMES = {"de", "kar", "seri", "court"}  # "ask Mr De", but "De do" at the start is Hindi
AGREEING = {"deliver", "prepaid", "cash", "thanks"}  # what people say along with a yes
# "Is this address right?" "Yes, change it": change it to that one. Next to a visit it is a no.
_YES = (
    r"(?:yes|yeah|yep|ya|ok|ha+n?|theek hai|thik hai|हाँ|हां|जी|ठीक है|ஆமாம்|ஆமாங்க|ஆமா|ஆம்|சரி|aama|seri)"
)
_CHANGE_IT = (
    r"(?:(?:change|update|switch) (?:it|that)|badal (?:do|dijiye|lo)|change kar (?:do|dijiye)"
    r"|बदल (?:दो|दीजिए|दीजिये|लो)|மாத்திடுங்க|மாத்துங்க|மாற்றிவிடுங்கள்|மாத்திருங்க|maathidunga|maathunga)"
)
CHANGE_IT = re.compile(_CHANGE_IT, re.IGNORECASE)
_POLITE = (
    r"(?:please|sir|madam|bhai|bhaiya|ji|now|ab|yaar|thanks|जी|अब|भाई|प्लीज|இப்போ|சார்|ப்ளீஸ்"
    r"|to (?:this|that|online|the new one|the new address))"
)
LEADING_YES = re.compile(rf" {_YES}(?: (?:ji|जी|हाँ|now|ab|अब|இப்போ))*(?= )")
ONLY_CHANGE_IT = re.compile(rf"(?:{_POLITE} )*{_CHANGE_IT}(?: {_POLITE})*")
ABOUT_PAYING = re.compile(r"cash|online|upi|gpay|कैश|नकद|ऑनलाइन|கேஷ்|காசு|ஆன்லைன்")
# "B-6" or "sorry 12, Rajajipuram", right after we read an address back: a house, not an hour.
OTHER_HOUSE = re.compile(
    r"(?:(?:sorry|no|nahi|oops|actually|its|it's|not that)[ ,]+)*(?:[A-Za-z]{1,2}[-/ ]?\d{1,4}|\d{1,4}(?:[/-]?[A-Za-z])?)(?:, ?[^\d,]{4,})?[ .!]*",
    re.IGNORECASE,
)
OUR_TAGS = {"[ADDRESS]", "[NUMBER]", "[WORD]"}


def _known_words() -> tuple[set[str], tuple[str, ...]]:
    """Every word we would recognise, and the longer stems that may take an ending."""
    listed = {w for phrases in PHRASES.values() for phrase in phrases for w in phrase.split()}
    stems = {w[:-1] for w in listed if w.endswith("*")}
    return (EVERYDAY | stems) - NAMES_TOO, tuple(
        s for s in stems if len(s) >= 5 and s not in NAMES_TOO
    )


KNOWN, STEMS = _known_words()
CLOCK = re.compile(
    r"\d{1,2}(?::\d\d)?\s?(?:am|pm|baje|bje|बजे|o'?clock"
    r"|மணி(?:க்கு|க்குள்ள?|க்குள்|வரை|வரைக்கும்|யில்|யிலிருந்து|ல|லிருந்து|தான்)?)(?![\w\u0900-\u0dff])",
    re.IGNORECASE,
)
# Phone numbers get spelled out too: "nine eight seven six ..."
_DIGIT = (
    "zero|one|two|three|four|five|six|seven|eight|nine|shunya|ek|do|teen|char|chaar|paanch|panch"
    "|che|chhe|chhah|saat|aath|nau|onnu|rendu|moonu|naalu|anju|aaru|ezhu|ettu|ombadhu|double|triple|dabal|oh"
    "|शून्य|ज़ीरो|जीरो|एक|दो|तीन|चार|पांच|पाँच|छह|छः|सात|आठ|नौ|डबल|ट्रिपल"
    "|பூஜ்ஜியம்|ஒன்று|ஒண்ணு|இரண்டு|ரெண்டு|மூன்று|மூணு|நான்கு|நாலு|ஐந்து|அஞ்சு|ஆறு|ஏழு|எட்டு|ஒன்பது|ஒம்பது|டபுள்"
)
SPELLED = re.compile(
    rf"(?<![\w\u0900-\u0dff])(?:(?:{_DIGIT})[^\w\u0900-\u0dff]+(?:(?:and|then|aur|और|n|plus|uh|மற்றும்)[^\w\u0900-\u0dff]+)?)+(?:{_DIGIT})(?![\w\u0900-\u0dff])",
    re.IGNORECASE,
)
ONE_DIGIT = re.compile(rf"(?<!\w)(?:{_DIGIT})(?![\w\u0900-\u0dff])", re.IGNORECASE)
# "Temple Road" is made of everyday words and still says where somebody lives.
STREET = re.compile(
    r"(?<!\S)(?:(?!(?:the|my|main|a|ye|yeh|is|on|in|at|near|to|ke|ki|ka)\s)[^\s,.\[\]]+\s+){1,2}"
    rf"(?:{NAMED}|town)(?![\w\u0900-\u0dff])",
    re.IGNORECASE,
)
WORD_BREAKS = re.compile(r"(\[[A-Z]+\]|[\s,.!?।;:()\-–—…/\"]+)")


async def understand(
    text: str, case: Case, memory: Memory, now: datetime, gemini: llm.Gemini | None
) -> tuple[Reading, llm.Usage | None]:
    visit = memory.plan.get("visit") or memory.booked or {}
    agreed_slot = visit.get("slot") or memory.slot
    only_paying = set(memory.plan) == {"prepaid"}
    if memory.asked == "confirm" and ("address" in memory.plan or only_paying):
        if _agrees_to_the_change(text):
            text = CHANGE_IT.sub(" ok ", text)
    asked = memory.asked
    if asked == "confirm" and "address" in memory.plan and OTHER_HOUSE.fullmatch(text.strip()):
        asked = "address"
    reading, masked = read(
        text, asked, now, agreed_slot, case.name, said_no_sunday=memory.said_no_sunday
    )
    if reading.sure or not gemini or gemini.resting:
        return reading, None
    if memory.asked in ("address", "landmark", "pincode"):
        return reading, None
    shown = mask(masked, case)
    if not says_enough(shown):
        return reading, None
    second, usage = await gemini.read(shown, _question(memory), now)
    if second and memory.plan.get("visit"):
        _forget_our_words(second, memory.plan["visit"], reading)
    return (merge(reading, second) if second else reading), usage


def _forget_our_words(gemini: Reading, visit: dict, rules: Reading) -> None:
    """Asked about "Monday, afternoon", Gemini fills both in for a "Monday works" as well. Only
    what differs from the plan is news from the customer."""
    if not rules.day and gemini.day and gemini.day.isoformat() == visit["date"]:
        gemini.day = None
    if not rules.slot and gemini.slot == visit["slot"]:
        gemini.slot = None


def _agrees_to_the_change(text: str) -> bool:
    """ "Yes, change it" and "yes, not cash, switch it", but not "yes, change it back"."""
    t = tokens(text)
    if not (yes := LEADING_YES.match(t)):
        return False
    rest = [c.strip() for c in clauses(t[yes.end() :])]
    said = " ".join(c for c in rest if not ABOUT_PAYING.search(c) or CHANGE_IT.search(c))
    return bool(ONLY_CHANGE_IT.fullmatch(said))


def mask(text: str, case: Case) -> str:
    """Only words on our lists may leave. Everything else becomes [WORD] or [NUMBER]."""
    text = text.replace("[CLOCK]", " ")  # only ours count, not one the customer typed
    names = {tokens(n).strip() for n in case.name.split()}
    clocks: list[str] = []

    def keep_clock(m: re.Match) -> str:
        clocks.append(m.group())
        return " [CLOCK] "

    digits = [word for run in SPELLED.findall(text) for word in ONE_DIGIT.findall(run)]
    if len(digits) > 2:  # "nine eight seven, call six five four"
        text = SPELLED.sub("[NUMBER]", text)
    out: list[str] = []
    for piece in WORD_BREAKS.split(CLOCK.sub(keep_clock, STREET.sub("[WORD]", text))):
        word = tokens(piece).strip(" |")
        if piece == "[CLOCK]":
            out.append(clocks.pop(0))
        elif not word or piece in OUR_TAGS:
            out.append(piece)
        elif re.search(r"\d", word):
            out.append("[NUMBER]")
        elif (
            word in names
            or _bare(piece) in BARE_NAMES
            or (word in NAMES_IN_CAPITALS and piece.lstrip("*_~'\"")[:1].isupper())
            or (word in SURNAMES and piece[:1].isupper() and _in_mid_sentence(out))
        ):
            out.append("[WORD]")
        elif word in KNOWN or _has_known_stem(word):
            # Vanga is a name, "vanga" a way to spell "vaanga": only our own spelling goes out.
            out.append(piece if piece.lower() in KNOWN or " " in word else word)
        else:
            out.append("[WORD]")
    return re.sub(r"\s+", " ", "".join(out)).strip()


def _in_mid_sentence(before: list[str]) -> bool:
    return bool(re.search(r"[^.!?।\n]\s*$", "".join(before)))


def _bare(word: str) -> str:
    """ "*Shammm*" and "Sham" are the same name. "Shaam" is the evening."""
    return re.sub(r"(.)\1{2,}", r"\1", re.sub(r"[^\w\u0900-\u0dff]|_", "", word.lower()))


BARE_NAMES = {_bare(name) for name in NAMES_TOO}


def _has_known_stem(word: str) -> bool:
    ending = 3 if word.isascii() else 4  # "kammi" with an ending, but not "Kammineni"
    return any(word.startswith(stem) and len(word) <= len(stem) + ending for stem in STEMS)


def says_enough(masked: str) -> bool:
    """A message that is mostly blanks tells Gemini nothing, so do not ask."""
    words = [w for w in WORD_BREAKS.split(masked) if tokens(w).strip(" |") and w not in OUR_TAGS]
    return len(words) >= 2 and len(words) >= len(re.findall(r"\[(?:WORD|NUMBER)\]", masked))


def merge(rules: Reading, gemini: Reading) -> Reading:
    """Gemini adds meaning. It never removes or overrules what the phrase lists found.

    A write needs a yes from the customer that our own lists can see. If that yes comes with
    words we do not know, Gemini may settle it. Without one, whatever Gemini hears only moves the
    chat along, and then we read the plan back and ask. It may always stop a confirmation, and
    it may turn a refusal into a "wait" or an "only if", because those write nothing.
    """
    heard = (rules.yes, set(rules.wants), rules.day, rules.slot)
    rules.source = "rules and gemini"
    rules.lang = rules.lang or gemini.lang
    rules.abuse = rules.abuse or gemini.abuse
    rules.concession = rules.concession or gemini.concession
    rules.no = rules.no or gemini.no
    # An opt-out cannot be undone, so on Gemini's word alone we only ask.
    # If our lists were close to one as well, that makes two of us.
    rules.opt_out = rules.maybe_stop and gemini.opt_out
    rules.maybe_stop = rules.maybe_stop or gemini.opt_out

    rejects = {"refuse", "not_ordered"}
    if gemini.pause or gemini.condition:
        rules.pause = rules.pause or gemini.pause
        rules.condition = rules.condition or gemini.condition
        rules.wants -= rejects
        gemini.wants -= rejects
        if gemini.condition == "call":
            rules.note = "Please call the customer before coming"
    wants_it = rules.day or rules.slot or "deliver" in rules.wants or rules.condition
    added = gemini.wants - (rejects if wants_it else set())
    if rules.wants & rejects:
        added -= {"deliver", "prepaid", "cash"}
    rules.hedged = rules.hedged or bool(added & rejects)
    rules.wants |= added
    if not rules.wants & rejects:
        if not rules.day and gemini.day not in rules.avoid_days:
            rules.day = gemini.day
        if not rules.slot and not rules.closed and gemini.slot not in rules.avoid_slots:
            rules.slot = gemini.slot
        rules.any_time = rules.any_time or (gemini.any_time and not rules.closed)

    rules.yes = rules.yes or gemini.yes
    doubts = gemini.pause or gemini.condition
    objects = gemini.no or gemini.opt_out or gemini.concession or gemini.abuse or doubts
    rules.vague = False
    agrees = gemini.yes or gemini.wants & AGREEING
    # Next to a yes from the customer it may say "wants the parcel" as well. That is not news.
    old_news = AGREEING if heard[0] else set()
    changed = heard != (
        rules.yes, rules.wants - (old_news - heard[1]), rules.day, rules.slot
    )  # fmt: skip
    rules.clear = bool(
        (rules.clear or (rules.half_yes and gemini.yes)) and agrees and not (objects or changed)
    )
    return rules


def _question(memory: Memory) -> str:
    if not memory.asked.startswith("confirm"):
        return llm.QUESTIONS.get(memory.asked, llm.QUESTIONS["opening"])
    plan = memory.plan
    if "return" in plan:
        return "to confirm that the parcel should be sent back"
    parts = []
    if visit := plan.get("visit"):
        parts.append(f"delivery on {visit['date']}, {visit['slot']}")
    if "address" in plan:
        parts.append("the new address")
    if "prepaid" in plan:
        parts.append("switching to online payment")
    return f"to confirm {' and '.join(parts)}"
