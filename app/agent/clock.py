"""Clock times in a message: "after 6 pm", "4-6 baje", "at 5", "18:30"."""

import re
from dataclasses import dataclass

from app.agent.slots import slot_for_hour

_HOUR = r"(?P<{0}>\d{{1,2}})(?:_\d\d)?"
_UNIT = r"(?P<{0}>am|pm|a m|p m|baje|bje|bjee|bajey|बजे|oclock|o clock|மணி[^ |]*|mani|manikku)"
_LIMIT = r"(?P<limit>after|before|by|till|until|around|about|post|at|between|from|only after|only before) "
_LIMIT_AFTER = (
    r"(?: (?P<after>ke baad|k baad|baad|ke bad|se pehle|se pahle|ke pehle|tak|onwards|ke aas paas|के बाद|से पहले|तक|"
    r"க்கு மேல்?|க்கு முன்|க்குள்|முன்|munnadi|mela|kulla)(?: hi| ही)?)?"
)
_TO = r"(?:to|till|se|से|and|\|)"

WITH_UNIT = [
    re.compile(
        rf"(?<= )(?:{_LIMIT})?{_HOUR.format('hour')}(?: ?{_UNIT.format('first_unit')})? ?{_TO} "
        rf"{_HOUR.format('late')} ?{_UNIT.format('unit')}(?= )"
    ),
    re.compile(
        rf"(?<= )(?:{_LIMIT})?{_HOUR.format('hour')} ?{_UNIT.format('unit')}{_LIMIT_AFTER}(?= )"
    ),
]
# Without "pm" or "baje" a number is only a time when something else says so.
BARE = [
    re.compile(rf"(?<= ){_LIMIT}{_HOUR.format('hour')} ?{_TO} {_HOUR.format('late')}(?= )"),
    re.compile(rf"(?<= ){_LIMIT}{_HOUR.format('hour')}(?= )"),
    re.compile(r"(?<= )(?P<hour>\d{1,2})(?:_\d\d|ish)(?= )"),
]
# Next to a day, or as an answer to "Morning, afternoon or evening?".
LOOSE = [
    re.compile(rf"(?<= ){_HOUR.format('hour')} ?{_TO} {_HOUR.format('late')}(?= )"),
    re.compile(
        rf"(?<= ){_HOUR.format('hour')}{_LIMIT_AFTER}(?= (?:\| |$|is |hi |only |par |pe |ok ))"
    ),
]
ENDS_BY = re.compile(
    r"before|by|till|until|se pehle|se pahle|tak|से पहले|तक|முன்|க்குள்|munnadi|kulla|ke pehle"
)


# Times in words: "dhai baje", "saadhe paanch baje", "seven pm", ஏழு மணி, ஆறரை மணி.
_HOURS = {
    word: hour
    for hour, words in enumerate(
        """one ek एक ஒரு ஒன்னு oru
        two do दो ரெண்டு இரண்டு rendu
        three teen तीन மூணு மூன்று moonu munu
        four char chaar चार நாலு நான்கு naalu nalu
        five paanch panch paach पाँच पांच அஞ்சு ஐந்து anju
        six chhe che chhah chah chai छह छः छे छ ஆறு aaru aru
        seven saat sat सात ஏழு ezhu elu yezhu
        eight aath ath आठ எட்டு ettu
        nine nau नौ ஒன்பது ஒம்பது ombodhu ombadhu ombothu
        ten das dus दस பத்து pathu paththu
        eleven gyarah gyara giyarah ग्यारह பதினொரு பதினோரு பதினொன்னு pathinoru padhinoru
        twelve barah bara baarah बारह பன்னிரண்டு பன்னெண்டு பன்னண்டு pannendu pannirandu""".splitlines(),
        start=1,
    )
    for word in words.split()
}
_HALVES = {
    "ஒன்றரை": 1, "ஒன்னரை": 1, "ரெண்டரை": 2, "இரண்டரை": 2, "மூணரை": 3, "மூன்றரை": 3, "நாலரை": 4,
    "அஞ்சரை": 5, "ஐந்தரை": 5, "ஆறரை": 6, "ஏழரை": 7, "எட்டரை": 8, "ஒன்பதரை": 9, "பத்தரை": 10,
    "பதினொன்றரை": 11, "rendarai": 2, "moonarai": 3, "naalarai": 4, "anjarai": 5, "aararai": 6, "ezharai": 7,
    "dhai": 2, "dhaai": 2, "ढाई": 2, "dedh": 1, "derh": 1, "डेढ़": 1,
}  # fmt: skip
_QUARTERS = {
    "saadhe": 30, "sadhe": 30, "saade": 30, "sade": 30, "साढ़े": 30, "साडे": 30, "half past": 30,
    "sava": 15, "sawa": 15, "savaa": 15, "सवा": 15, "paune": -15, "pone": -15, "पौने": -15,
}  # fmt: skip
_BAJE = r"(?= ?(?:am|pm|a m|p m|baje|bje|bajey|बजे|oclock|o clock|மணி|mani\b|manikku)(?! ?(?:நேரம்|neram)))"
SPOKEN_HALF = re.compile(rf"(?<= )({'|'.join(_HALVES)}){_BAJE}")
SPOKEN_QUARTER = re.compile(rf"(?<= )({'|'.join(_QUARTERS)}) (\d{{1,2}}|{'|'.join(_HOURS)})(?= )")
# "Sat pm" is Saturday, and "de do Mani ko" gives it to Mani.
_NO_HOUR = r"(?!sat (?:am|pm|a m|p m)|do (?:am|pm|a m|p m|mani))"
SPOKEN_HOUR = re.compile(
    rf"(?<= ){_NO_HOUR}({'|'.join(sorted(_HOURS, key=len, reverse=True))}){_BAJE}"
)


def spoken_times(t: str) -> str:
    """Rewrite times in words as digits, the way tokens() writes 5:30: "5_30 baje"."""

    def quarter(m: re.Match) -> str:
        hour, minutes = _HOURS.get(m[2]) or int(m[2]), _QUARTERS[m[1]]
        return f"{hour}_{minutes}" if minutes > 0 else f"{hour - 1 or 12}_45"

    t = SPOKEN_QUARTER.sub(quarter, SPOKEN_HALF.sub(lambda m: f"{_HALVES[m[1]]}_30", t))
    return SPOKEN_HOUR.sub(lambda m: str(_HOURS[m[1]]), t)


@dataclass
class Clock:
    slot: str
    text: str  # for the courier, in the customer's words
    span: tuple[int, int]


def find_clock(t: str, slot: str | None, loose: bool) -> Clock | None:
    """`slot` is what we already know, so that "6" next to an evening is six at night."""
    for pattern in WITH_UNIT + BARE + (LOOSE if loose else []):
        for m in pattern.finditer(t):
            got = m.groupdict()
            hour, unit = int(got["hour"]), got.get("unit") or ""
            late = int(got["late"]) if got.get("late") else None
            if not 1 <= hour <= 23 or (late is not None and not 1 <= late <= 23):
                continue
            if late and (got.get("first_unit") or "").startswith("a"):
                unit = "am"
            elif late and unit.startswith("p") and hour > late:
                unit = "am"  # "11 to 2 pm" starts in the morning
            limits = f"{got.get('limit') or ''} {got.get('after') or ''}"
            hour = _on_the_clock(hour, unit, slot, ends=bool(ENDS_BY.search(limits)))
            text = m.group().replace("_", ":").replace(" | ", "-").strip()
            return Clock(slot_for_hour(hour), text, m.span())
    return None


def _on_the_clock(hour: int, unit: str, slot: str | None, *, ends: bool) -> int:
    early = 1 if ends else 0  # "before 12" is still the morning
    if hour < 12 and unit.startswith("p"):
        hour += 12
    elif hour < 12 and not unit.startswith("a"):
        # Nobody said am or pm: "before 8" next to an evening slot is 8 at night.
        fits = [h for h in (hour, hour + 12) if slot and slot_for_hour(h - early) == slot]
        hour = fits[0] if fits else hour + 12 if hour <= 7 else hour
    return hour - early
