"""Reads the delivery day and slot out of a message, in all four languages.

Two things make this harder than it looks. "kal" is both tomorrow and yesterday, and a
customer who says "kal nahi, parso" has named two days but wants one.
"""

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from app.agent.slots import IST, SLOTS, slot_for_hour
from app.agent.text import WORDS

DAY_NAMES = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
WEEKDAYS = [getattr(WORDS, name) for name in DAY_NAMES]
SLOT_WORDS = {slot: getattr(WORDS, slot) for slot in SLOTS}

NUMBER_WORDS = {
    "one": 1, "ek": 1, "एक": 1, "ஒரு": 1, "two": 2, "do": 2, "दो": 2, "இரண்டு": 2, "ரெண்டு": 2,
    "three": 3, "teen": 3, "तीन": 3, "மூன்று": 3, "மூணு": 3, "four": 4, "char": 4, "chaar": 4,
    "चार": 4, "நான்கு": 4, "five": 5, "paanch": 5, "पांच": 5, "पाँच": 5, "ஐந்து": 5, "week": 7,
}  # fmt: skip
_N = r"(\d{1,2}|" + "|".join(NUMBER_WORDS) + ")"
_DAYS = r"(?:days?|din|दिन|நாள்|நாட்கள்|நாளில்|naal)"
IN_N_DAYS = [
    re.compile(
        rf"(?<= ){_N} {_DAYS} (?:later|baad|bad|ke baad|बाद|के बाद|கழித்து|kazhichu|mein|में)(?= )"
    ),
    re.compile(rf"(?<= )(?:in|after) {_N} {_DAYS}(?= )"),
]

MONTHS = {
    m: i
    for i, names in enumerate(
        [
            "january jan जनवरी ஜனவரி", "february feb फरवरी பிப்ரவரி", "march mar मार्च மார்ச்",
            "april apr अप्रैल ஏப்ரல்", "may मई மே", "june jun जून ஜூன்", "july jul जुलाई ஜூலை",
            "august aug अगस्त ஆகஸ்ட்", "september sept sep सितंबर சென்டெம்பர்", "october oct अक्टूबर அக்டோபர்",
            "november nov नवंबर நவம்பர்", "december dec दिसंबर दिसम्बर டிசம்பர்",
        ],
        start=1,
    )
    for m in names.split()
}  # fmt: skip
_MONTH = "|".join(sorted(MONTHS, key=len, reverse=True))
DAY_MONTH = re.compile(rf"(?<!\d)(\d{{1,2}})(?:st|nd|rd|th)? (?:of )?({_MONTH})(?= )")
MONTH_DAY = re.compile(rf"(?<= )({_MONTH}) (\d{{1,2}})(?:st|nd|rd|th)?(?= )")
DAY_ONLY = re.compile(
    r"(?<= )(\d{1,2})(?:st|nd|rd|th|ஆம்|ம்)? (?:tarikh|tareekh|tareek|taarikh|date|तारीख|தேதி|thethi)(?= )"
    r"|(?<= )(?:on|by|for) (?:the )?(\d{1,2})(?:st|nd|rd|th)(?= )"
    r"|^ (\d{1,2})(?:st|nd|rd|th) $"
)
NUMERIC_DATE = re.compile(
    r"(?<![\d/-])(\d{1,2})[/-](1[0-2]|0?[1-9])(?:[/-](?:20)?\d{2})?(?![\d/-])"
)

_UNIT = r"(am|pm|a m|p m|baje|bje|बजे|oclock|மணி[^ ]*|mani|manikku)"
CLOCK = re.compile(rf"(?<= )(\d{{1,2}})(?:_(\d\d))? ?{_UNIT}(?= )")
CLOCK_RANGE = re.compile(
    rf"(?<= )(\d{{1,2}})(?:_\d\d)? ?(?:to|till|se|से|and|\|) (\d{{1,2}})(?:_\d\d)? ?{_UNIT}(?= )"
)
AROUND = re.compile(r"(?<= )(after|before|by|around|till|post) (\d{1,2})(?:_\d\d)?(?= )")
BEFORE = re.compile(r"(?:before|by|till) $|^ (?:se pehle|tak|से पहले|तक|க்குள்|munnadi|முன்)")


@dataclass
class When:
    day: date | None = None
    slot: str | None = None
    any_time: bool = False
    avoid_days: set[date] = field(default_factory=set)
    avoid_slots: set[str] = field(default_factory=set)
    clock: str | None = None  # "after 6 pm": passed to the courier as a note
    spans: list[tuple[int, int]] = field(default_factory=list)


def read_when(t: str, raw: str, now: datetime) -> When:
    """`t` is the output of text.tokens(), `raw` the cleaned text it came from."""
    today = now.astimezone(IST).date()
    out = When()
    t = WORDS.time_greeting.sub(lambda m: " " * len(m.group()), t)

    days = _find_days(t, raw, today)
    slots = sorted(
        (m.start(), m.end(), slot) for slot, words in SLOT_WORDS.items() for m in words.finditer(t)
    )
    out.spans = [(a, b) for a, b, _ in days + slots]
    out.day, out.avoid_days = _pick(t, days)
    out.slot, out.avoid_slots = _pick(t, slots)

    hour, span = _find_hour(t, out.slot)
    if hour is not None:
        out.spans.append(span)
        out.slot = out.slot or slot_for_hour(hour)
        out.clock = t[span[0] : span[1]].replace("_", ":").replace(" | ", "-").strip()
    out.avoid_slots.discard(out.slot)
    if m := WORDS.any_time.search(t):
        out.any_time = True
        out.spans.append(m.span())
    return out


def _pick(t: str, found: list[tuple]) -> tuple:
    """Choose the day (or slot) the customer wants, and list the ones they ruled out."""
    wanted, avoided = [], set()
    for start, end, value in found:
        clause = _clause(t, start)
        asks = bool(WORDS.deliver.search(clause))
        if _negated(t, start, end, [f[0] for f in found]) or (
            not asks and WORDS.unavailable.search(clause)
        ):
            avoided.add(value)
        else:
            wanted.append((asks, value))
    wanted = [w for w in wanted if w[1] not in avoided]
    if not wanted:
        return None, avoided
    # "Who is home in the afternoon? Come in the evening": the clause that asks us to come wins.
    best = [v for asks, v in wanted if asks] or [v for _, v in wanted]
    choice = best[-1] if WORDS.correction.search(t) else best[0]
    return choice, avoided


def _find_days(t: str, raw: str, today: date) -> list[tuple[int, int, date]]:
    found: list[tuple[int, int, date]] = []

    def add(m: re.Match, day: date | None) -> None:
        overlaps = any(a < m.end() and m.start() < b for a, b, _ in found)
        if day and not overlaps:
            found.append((m.start(), m.end(), day))

    for pattern in IN_N_DAYS:
        for m in pattern.finditer(t):
            n = NUMBER_WORDS.get(m[1]) or int(m[1])
            add(m, today + timedelta(days=n))
    for words, offset in (
        (WORDS.day_after, 2),
        (WORDS.three_days, 3),
        (WORDS.next_week, 7),
        (WORDS.today, 0),
    ):
        for m in words.finditer(t):
            add(m, today + timedelta(days=offset))
    for m in WORDS.tomorrow.finditer(t):
        if m.group() in ("kal", "kl", "कल") and WORDS.past.search(_clause(t, m.start())):
            continue
        add(m, today + timedelta(days=1))
    for m in DAY_MONTH.finditer(t):
        add(m, _upcoming(today, int(m[1]), MONTHS[m[2]]))
    for m in MONTH_DAY.finditer(t):
        add(m, _upcoming(today, int(m[2]), MONTHS[m[1]]))
    for m in DAY_ONLY.finditer(t):
        add(m, _upcoming(today, int(m[1] or m[2] or m[3])))
    for weekday, words in enumerate(WEEKDAYS):
        for m in words.finditer(t):
            # "Sunday, 27 December" is one day, not two.
            ahead = today + timedelta(days=(weekday - today.weekday()) % 7)
            if not any(d.weekday() == weekday for _, _, d in found):
                add(m, ahead)
    numeric = None if found else NUMERIC_DATE.search(raw)
    if numeric and (day := _upcoming(today, int(numeric[1]), int(numeric[2]))):
        found.append((0, 0, day))
    return sorted(found)


def _upcoming(today: date, day: int, month: int | None = None) -> date | None:
    """The next 24th, or the next 24 December."""
    for ahead in range(370):
        d = today + timedelta(days=ahead)
        if d.day == day and month in (None, d.month):
            return d
    return None


def _clause(t: str, at: int) -> str:
    start = t.rfind("|", 0, at) + 1
    end = t.find("|", at)
    return " " + t[start : end if end >= 0 else None].strip() + " "


def _negated(t: str, start: int, end: int, others: list[int]) -> bool:
    """Is this day or slot ruled out? "not tomorrow", "kal nahi", "நாளை வேண்டாம்"."""
    before = t[:start].rsplit("|", 1)[-1].split()[-2:]
    if WORDS.not_before.search(f" {' '.join(before)} "):
        return True
    stop = min([o for o in others if o > start] + [len(t)])
    after = t[end:stop].split("|", 1)[0].split()[:4]
    return bool(WORDS.not_after.search(f" {' '.join(after)} "))


def _find_hour(t: str, slot: str | None) -> tuple[int | None, tuple[int, int]]:
    if m := CLOCK_RANGE.search(t):
        hour, unit = int(m[1]), m[3]
        late = int(m[2])
        if unit.startswith("p") and hour > late:  # "11 to 2 pm" starts in the morning
            unit = "am"
    elif m := CLOCK.search(t):
        hour, unit = int(m[1]), m[3]
    elif m := AROUND.search(t):
        hour, unit = int(m[2]), ""
    else:
        return None, (0, 0)
    if not 1 <= hour <= 23:
        return None, (0, 0)
    if (
        unit.startswith("p")
        and hour < 12
        or not unit.startswith(("a", "p"))
        and (hour <= 7 or (slot == "evening" and hour < 12))
    ):
        hour += 12
    is_limit = BEFORE.search(t[: m.start()] + "") or BEFORE.search(t[m.end() :])
    if is_limit or m[1] in ("before", "by", "till"):
        hour -= 1
    start, end = m.span()
    lead = re.search(r"(?:after|before|by|around|till|post) $", t[:start])
    return hour, (lead.start() if lead else start, end)
