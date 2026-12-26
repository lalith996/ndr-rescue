"""Reads the delivery day and slot out of a message, in all four languages.

Two things make this harder than it looks. "kal" is both tomorrow and yesterday. And most
times in a message are not requests: "kal exam hai, parso shaam ko aana" and "I am out till
Thursday, so Friday morning" name two days and want one. So every time gets a role first
(ruled out, busy, a limit, in the past) and only what is left can be booked.
"""

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from app.agent.clock import AFTER_THAT, NIGHT, find_clock
from app.agent.slots import IST, SLOTS, WINDOW_DAYS
from app.agent.text import WORDS, phrases

AN_HOUR = re.compile(r" \d+ ?(?:baje|bje|baj|pm|am|mani|manikku|बजे|மணி[^ |]*)(?= )")
MOST_TIMES = 12  # days or slots in one message. "kal kal kal ..." 300 times is no request.
DAY_NAMES = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
WEEKDAYS = [getattr(WORDS, name) for name in DAY_NAMES]
SLOT_WORDS = {slot: getattr(WORDS, slot) for slot in SLOTS}

NUMBER_WORDS = {
    "one": 1, "ek": 1, "एक": 1, "ஒரு": 1, "two": 2, "do": 2, "दो": 2, "இரண்டு": 2, "ரெண்டு": 2,
    "three": 3, "teen": 3, "तीन": 3, "மூன்று": 3, "மூணு": 3, "four": 4, "char": 4, "chaar": 4,
    "rendu": 2, "randu": 2, "moonu": 3, "munu": 3, "naalu": 4, "nalu": 4, "நாலு": 4,
    "चार": 4, "நான்கு": 4, "five": 5, "paanch": 5, "पांच": 5, "पाँच": 5, "ஐந்து": 5, "week": 7,
}  # fmt: skip
_N = r"(\d{1,2}|" + "|".join(NUMBER_WORDS) + ")"
_DAYS = r"(?:days?|din|दिन|நாள்|நாட்கள்|நாட்களுக்கு|நாளுக்கு|நாளில்|naal|naalaikku)"
IN_N_DAYS = [
    re.compile(
        rf"(?<= ){_N} {_DAYS} (?:later|baad|bad|ke baad|बाद|के बाद|கழித்து|கழிச்சு|பிறகு|அப்புறம்|kazhichu|kalichu|kazhithu|apparam|appuram|mein|में)(?= )"
    ),
    re.compile(rf"(?<= )(?:in|after) {_N} {_DAYS}(?= )"),
]

# "Tomorrow is a wedding, come the day after that": counts from the day named before it.
DAY_AFTER_THAT = re.compile(
    r"(?<= )(?:(?:the )?(?:next day|day after)(?: that| it)?|(?:us ?ke|iske|uske) (?:agle|dusre|doosre|baad wale|next) (?:din|day)"
    r"|(?:उसके|इसके) (?:अगले|दूसरे|बाद वाले) दिन|(?:அதுக்கு |அதற்கு |அதோட )?(?:அடுத்த|மறு) நாள்|மறுநாள்"
    r"|(?:(?:athuku|adhuku|adhukku|athukku) )?(?:adutha|aduttha|maru) naal|maru ?naal)(?= )"
)


def next_day_phrase(t: str) -> re.Match | None:
    # "நாளை மறுநாள்" is the day after tomorrow, one phrase of its own.
    return DAY_AFTER_THAT.search(WORDS.day_after.sub(lambda m: "_" * len(m.group()), t))


def split_at_next_day(t: str) -> str:
    """ "Kal shaadi hai uske agle din aana": busy on the first day, not on the second."""
    m = next_day_phrase(t)
    return f"{t[: m.start()]}| {t[m.start() :]}" if m else t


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
_ANY_SLOT = f"{phrases('morning')}|{phrases('afternoon')}|{phrases('evening')}"
DAY_MONTH = re.compile(rf"(?<!\d)(\d{{1,2}})(?:st|nd|rd|th)? (?:of )?({_MONTH})(?= )")
MONTH_DAY = re.compile(rf"(?<= )({_MONTH}) (\d{{1,2}})(?:st|nd|rd|th)?(?= )")
_LATE_DAY = r"(1[3-9]|2\d|3[01])"  # too high for a clock time, so it must be a date
DAY_ONLY = re.compile(
    r"(?<= )(\d{1,2})(?:st|nd|rd|th| ?ஆம்| ?ம்| aam)? (?:tarikh|tareekh|tareek|taarikh|date|तारीख|தேதி|thethi|thedhi|thedi)(?= )"
    r"|(?<= )(\d{1,2})(?:st|nd|rd|th)(?= )(?! (?:floor|flr|cross|crs|main|mn|block|blk|blck|street|road|phase|sector|stage|stg|avenue|ave|lane|gali|wing|time)\b)"
    r"|(?<= )(\d{1,2}) (?:ko|को|அன்று)(?= )"
    rf"|(?<= ){_LATE_DAY}(?= (?:{_ANY_SLOT}|ke baad|tak|varai|varaikkum|varaikum|से|तक|के बाद|வரை|வரைக்கும்|between|only) )"
    rf"|(?:(?<=only )|(?<=free )|(?<=sirf )){_LATE_DAY}(?= )"
    # "Send it on 24", "make it 24 please", "24 bhej do"
    rf"|(?:(?<= on )|(?<= by )|(?<= for )|(?<= till )|(?<= until )|(?<= after )|(?<= before )|(?<= make it )|(?<= date to )|(?<= send )|(?<= deliver )|(?<= come )){_LATE_DAY}"
    r"(?= (?:\||$|not |please |only |or |and |ok ))"
    rf"|(?<= ){_LATE_DAY}(?= (?:kar do|kardo|kar dena|bhej|bhejo|bhejna|bhejdo|aana|chalega|कर दो|भेज|भेजो|आना|चलेगा)(?: do| dena| dijiye| दो| देना)? )"
)
DAY_ALONE = re.compile(
    rf"^(?: \|)* {_LATE_DAY}(?: hi| only| is ok| is fine| please| ok)?(?: \|)* $"
)
NUMERIC_DATE = re.compile(
    r"(?<![\d/-])(\d{1,2})([/-])(1[0-2]|0?[1-9])(?:[/-](?:20)?\d{2})?(?![\d/-])"
)
DOTTED_DATE = re.compile(r"(?<![\d.])(1[3-9]|2\d|3[01])\.(1[0-2]|0?[1-9])(?![\d.])")


def dates_with_slash(raw: str, now: datetime) -> str:
    """ "24.12" is a date in December. In any other month it may be a time: "18.30"."""
    months = {now.astimezone(IST).month, (now + timedelta(days=WINDOW_DAYS)).month}
    return DOTTED_DATE.sub(lambda m: f"{m[1]}/{m[2]}" if int(m[2]) in months else m.group(), raw)


HOLIDAYS = [
    (re.compile(rf"(?<= )(?<! happy )(?<! merry )(?:{names})(?: day| ke din| के दिन| அன்னைக்கு| அன்று)?(?= )"), day, month)
    for names, day, month in (
        ("christmas eve|xmas eve", 24, 12),
        (r"(?:christmas|xmas)(?! gift| party| sale)|x mas|क्रिसमस|बड़ा दिन|கிறிஸ்ம[^ |]*|கிறிஸ்துமஸ[^ |]*|கிறிஸ்துமஸ்", 25, 12),
        ("new years eve|new year eve|year end", 31, 12),
        (r"new years|new year(?! gift| party| sale)|naya saal|naye saal|नया साल|नये साल|नए साल|न्यू ईयर|புத்தாண்டு|புது வருஷம்|நியூ இயர[^ |]*|நியூ இயர்", 1, 1),
    )
]  # fmt: skip
# "Day after Christmas", "one day before Friday"
DAY_NEXT_TO = re.compile(r"(?<= )(?:(?:the|a|one|1) )?day (after|before|prior to) (?:the )?")
# "Friday ke agle din", "Christmas se ek din pehle", கிறிஸ்துமஸுக்கு அடுத்த நாள்
_THEN = r"^ (?:(?:ke|k|se|ku|kku|के|से|க்கு) )?"
DAY_THEN = {
    1: re.compile(
        _THEN
        + r"(?:(?:agle|agla|next|doosre|dusre|baad wale|अगले|दूसरे|बाद वाले) (?:din|day|दिन)|(?:ek|1|एक) (?:din|दिन) (?:ke )?(?:baad|bad|बाद)"
        r"|(?:அடுத்த|மறு) ?நாள்[^ |]*|(?:adutha|aduttha|maru) ?naal)(?= )"
    ),
    -1: re.compile(
        _THEN
        + r"(?:(?:ek|1|एक) (?:din|दिन) (?:pehle|pahle|pehele|पहले)|(?:pehle|pahle|पहले) (?:wale|vale|वाले) (?:din|दिन)"
        r"|(?:முந்தைய|முந்தின|முன்) ?(?:நாள்[^ |]*|தினம்)|ஒரு நாள் (?:முன்[^ |]*)|(?:mundhina|munthina|mundhaya) naal|oru naal munnadi)(?= )"
    ),
}

# "Kal beta aayega, parso shaam ko de dena": the son comes, not the courier.
SOMEONE_COMES = re.compile(
    r"(?<= )(?:paise|paisa|salary|cash|bhai|beta|beti|wife|husband|mummy|papa|behen|bahan|mehmaan|guest|guests|पैसे|पैसा|सैलरी|कैश|भाई|बेटा|बेटी|पत्नी|पति|मम्मी|पापा|बहन|मेहमान)"
    r" (?:(?!ko |को )[^ |]+ ){0,2}(?:aayega|aayegi|aayenge|aaega|ayega|aa jayega|aa jayegi|aa jayenge|आएगा|आएगी|आएंगे|आएँगे|आ जाएगा|आ जाएगी|आ जाएंगे|आ जाएँगे|आ जायेंगे)(?= )"
)
JOINS = re.compile(r"(?:ko|ki|ke|in|the|at|in the|को|की|के|ல|la)?")  # "kal ki subah" is one time
SO = re.compile(
    r"(?<= )(?:so|to|toh|then|isliye|islie|therefore|but|lekin|तो|इसलिए|लेकिन|அதனால|அதனால்|ஆனா|ஆனால்)(?= )"
)
AND_OR = ("and", "aur", "or", "ya", "और", "या")
# "मंगल को शाम में", "जुमे के दिन". On their own these are names as well: "गुरु को दे देना".
SHORT_DAYS = {"सोम": 0, "मंगल": 1, "बुध": 2, "गुरु": 3, "शुक्र": 4, "जुमे": 4, "शनि": 5}
SHORT_DAY = re.compile(
    rf"(?<= )({'|'.join(SHORT_DAYS)}) (?:को|के दिन)(?= )(?! (?:दे|बोल|बता|पूछ|कॉल))"
)
THERE = re.compile(
    r"(?<= )(?:wahin|wahi|wahan|there|वहीं|वहाँ|वहां|அங்க|அங்கே|anga|ange) (?:bhej|de|la|deliver|aa|भेज|दे|ला|आ|அனுப்பு|வாங்க|குடுங்க|anuppu|vaanga|kudunga)"
)
# "Aaj nahi aa sakte kya?", "why not today?": a "not" that asks for the day.
WISH = re.compile(
    r"(?<= )(?:nahi|नहीं) (?:[^ |]+ )?(?:sakte|sakta|sakega|payega|paoge|paega|hoga|सकते|सकता|सकेगा|पाएगा|पाओगे|होगा)(?: ho| hai| हो| है)? (?:kya|क्या)(?= )"
    r"|(?<= )(?:kya|क्या) [^|]*(?:nahi|नहीं) (?:[^ |]+ )?(?:sakte|sakta|payega|सकते|सकता|पाएगा)(?= )"
    r"|(?<= )(?:kyu|kyun|kyon|why|y|क्यों|क्यूँ|ஏன்) (?:not|cant|nahi|नहीं)(?= )|(?<= )(?:cant|cannot|couldnt) (?:you|it be|it come|we)(?= )"
    r"|(?<= )(?:mudiyaa?dha|mudiyaa?tha|முடியாதா|வர மாட்டீங்களா)(?= )"
)
OF_THAT_WEEK = re.compile(r"(?:(?:ke|ka|ki|on|mein|me|में|के|की|\|) ?)*")
NEXT = re.compile(r"(?<= )(?:next|agle|agli|अगले|अगली|அடுத்த) $")
UNTIL = re.compile(
    r"(?: till| until| til| upto| up to| through)(?: the)? $"
    r"|^ (?:tak|तक|varai|varaikkum|varaikum|வரைக்கும்|வரை)(?= )"
)
BEFORE = re.compile(
    r"(?: before| prior to)(?: the)? $"
    r"|^ (?:(?:se|ke|k|से|के) (?:pehle|pahle|phle|पहले)|(?:(?:ku|kku|க்கு) )?(?:munnadi|munnaadi|munadi|முன்னாடி|முன்னால்?|முன்பு|முன்))(?= )"
)
NOT_THEN = re.compile(
    r"(?<= )(?:not|dont|cant|wont|no|never|nahi|mat|na|नहीं|मत|vendam|வேண்டாம்|வேணாம்)(?= )"
)
NOT_AFTER = re.compile(r" not after (?:the )?#|# (?:ke baad|k baad|के बाद) (?:nahi|mat|na|नहीं|मत) ")
ANY_BUT = re.compile(
    r" any ?(?:day|time|slot|one|thing)? (?:but|except|other than)(?: for)?(?: the)? $"
)
AFTER = re.compile(
    r" after(?: the)? $|^ (?:ke baad|k baad|के बाद|(?:(?:ku|kku|க்கு) )?"
    r"(?:kazhichu|kazhithu|appuram|appram|apparam|apram|aprom|piragu|அப்புறம்|அப்பறம்|பிறகு|கழிச்சு|கழித்து))(?= )"
)
# "Friday afternoon chalega" asks for Friday as much as "Friday afternoon bhej do".
SUITS = re.compile(
    r"(?<!nahi )(?<!not )(?<!नहीं )(?<= )(?:chalega|theek rahega|sahi rahega|चलेगा|ठीक रहेगा|सही रहेगा|சரியா இருக்கும்|சரியாக இருக்கும்|works for me|suits me|is fine|is good"
    r"|(?:same|isi|usi|wahi|wohi|sem|adhe|ade|இதே|அதே|इसी|उसी|वही|सेम) (?:time|timing|slot|samay|neram|टाइम|समय|நேரம்|டைம்))(?= )"
)
# "Dad comes home tomorrow, so Thursday I will be home all day": they mean Thursday.
FREE_THEN = re.compile(
    r"(?<= )(?<!not )(?<!wont )(?:(?:will be|ill be|ll be|be|am|im|are) (?:at |there at )?(?:home|free|available)"
    r"|(?:free|फ्री|ஃப்ரீ) (?:ah |ஆ )?(?:hu|hoon|hun|hai|hain|rah[a-z]*|irupp?[a-z]*|irukk?[a-z]*|हूँ|हूं|है|हैं|रह[^ |]*|இருப்[^ |]*|இருக்[^ |]*)"
    r"|(?:ghar|घर)(?: (?:pe|par|me|mein|पे|पर|में))?(?: (?:hi|ही))? (?:hu|hoon|hun|rah[a-z]*|milung[ai]|हूँ|हूं|रह[^ |]*|मिलूँग[^ |]*)"
    r"|(?:veetla|veetula|veettula|வீட்ல|வீட்டுல|வீட்டில்)(?: (?:dhan|thaan|தான்))? (?:irupp[a-z]*|இருப்[^ |]*))(?= )"
)
# "Guests are coming today, do it tomorrow"
DO_IT_THEN = re.compile(
    r"(?<= )(?<!dont )(?<!not )(?:do it|make it|please|pls|plz|(?:kar|kr) (?:do|do na|dena|dijiye|dijiyega|lo)|karo|kariye|karna|pannunga|pannidunga|pannu"
    r"|कर (?:दो|देना|दीजिए|दीजिये|लो)|करो|करिए|करना|பண்ணுங்க|பண்ணிடுங்க|பண்ணு)(?= )"
)
SINCE = re.compile(r"(?: from| starting)(?: the)? $|^ (?:se|से|onwards|onward|muthal|முதல்)(?= )")
BACK = re.compile(
    r"(?: back| return| returning| reach| reaching)(?: home| in town| on| by| only)* $"
    r"|^ (?:ko |को |ku )?(?:aaunga|aaungi|aa jaunga|lautunga|lautungi|laut|pahuchunga|आऊँगा|आऊंगा|आऊँगी|लौटूंगा|लौटूँगा|varuven|varven|வருவேன்|வந்துடுவேன்)(?= )"
)
# "Out of town from the 23rd to the 26th", "I am not home this week"
RANGE = re.compile(r" (?:to|till|until|through|upto|se|से)(?: the)? ")
FROM_TO = re.compile(rf"(?<= from ){_LATE_DAY} (?:to|till|until) {_LATE_DAY}(?= )")
THIS_WEEK = re.compile(
    r"(?<= )(?:this|is|iss|इस|இந்த|indha|intha) (?:whole |entire |full |poora |poore |pura |pure |पूरे )?(?:week|hafte|hafta|हफ्ते|हफ़्ते|vaaram|varam|வாரம்)(?= )"
)
SAID = re.compile(r"(?<= )(?:said|told|asked|bola|boli|kaha|कहा|बोला|சொன்னேன்|sonnen)(?= )")


@dataclass
class When:
    day: date | None = None
    day_after: bool = False
    slot: str | None = None
    any_time: bool = False
    avoid_days: set[date] = field(default_factory=set)
    avoid_slots: set[str] = field(default_factory=set)
    clock: str | None = None  # "after 6 pm": passed to the courier as a note
    closed: str | None = None  # "after 9 pm", nobody delivers then: the slot closest to it
    spans: list[tuple[int, int]] = field(default_factory=list)

    def blank(self, t: str) -> str:
        """The message without its times."""
        return self.blank_from(t, 0)

    def blank_from(self, t: str, first: int) -> str:
        rest = list(t)
        for start, end in self.spans:
            if end <= len(t):
                rest[start:end] = " " * (end - start)
        return re.sub(r" +", " ", "".join(rest[first:]))


@dataclass
class Mention:
    """One time in the message. "Kal subah" is one mention, "kal, ya subah" is two."""

    start: int
    end: int
    day: date | None = None
    slot: str | None = None
    asked_for: bool = False  # in the same clause as "come" or "bhej do"
    free: bool = False  # in the same clause as "I will be home" or "do it"
    ruled_out: bool = False  # "kal nahi"
    busy: bool = False  # "kal bahar hu", "kal exam hai"
    # until | after | since | back (free from that time on) | before (they need it by then)
    limit: str | None = None
    since: date | None = None  # "from the 23rd to the 26th": the 23rd

    @property
    def out(self) -> bool:
        return self.ruled_out or self.busy or self.limit is not None


def read_when(
    t: str, raw: str, now: datetime, agreed_slot: str | None = None, asked: str = ""
) -> When:
    """`t` is the output of text.tokens(), `raw` the cleaned text it came from."""
    today = now.astimezone(IST).date()
    out = When()
    for harmless in (WORDS.time_greeting, WORDS.no_problem):
        t = harmless.sub(lambda m: " " * len(m.group()), t)

    days = _find_days(t, raw, today, asked)
    slots = [
        (*m.span(), slot)
        for slot, words in SLOT_WORDS.items()
        for m in words.finditer(t)
        if not any(a <= m.start() and m.end() <= b for a, b, _ in days)  # "Christmas eve"
    ]
    days, slots = days[:MOST_TIMES], sorted(slots)[:MOST_TIMES]
    out.spans = [(a, b) for a, b, _ in days + slots]
    mentions = _mentions(t, days, slots, today)
    corrections = [m.start() for m in WORDS.correction.finditer(t) if not _praises(t, m)]
    _choose(out, mentions, corrections, today)

    without_days = list(t)
    for a, b, _ in days:
        if not NIGHT.search(f" {t[a:b].strip()} "):  # "tonight at 9" is not nine in the morning
            without_days[a:b] = " " * (b - a)
    loose = bool(days or slots) or asked in ("slot", "visit", "confirm")
    # Blanking leaves double spaces, which the clock patterns do not expect, so a day acts as a break.
    clock = find_clock(
        re.sub(r"  +", lambda m: " " + "|" * (len(m.group()) - 2) + " ", "".join(without_days)),
        out.slot or agreed_slot,
        loose,
    )
    if clock:
        out.spans.append(clock.span)
        if not clock.closed:
            out.slot = out.slot or clock.slot
            out.clock = clock.text
        elif not (out.slot and _said_apart(t, slots, clock.span)):
            out.slot, out.closed = None, clock.slot
    out.avoid_slots.discard(out.slot)
    if m := WORDS.any_time.search(t) or re.match(r"^ any $", t):
        out.any_time = True
        out.spans.append(m.span())
    return out


def _said_apart(t: str, slots: list[tuple], span: tuple[int, int]) -> bool:
    """ "I am back at 9 pm, my son takes it in the evening": then the evening stands."""
    return any(start > span[1] and "|" in t[span[1] : start] for start, _, _ in slots)


def _praises(t: str, word: re.Match) -> bool:
    """ "Morning is better, evening I have a movie": this "better" is about the morning."""
    before, after = t[: word.start()].rsplit("|", 1)[-1], t[word.end() :].strip()
    return bool(
        word.group() in ("better", "instead", "rather")
        and any(w.search(f"{before} ") for w in SLOT_WORDS.values())
        and (not after or after.startswith("|"))
    )


def _start(m: Mention) -> int:
    return m.start


def _mentions(t: str, days: list[tuple], slots: list[tuple], today: date) -> list[Mention]:
    found = [Mention(a, b, day=v) for a, b, v in days] + [
        Mention(a, b, slot=v) for a, b, v in slots
    ]
    found.sort(key=lambda m: m.start)
    merged: list[Mention] = []
    for m in found:
        last = merged[-1] if merged else None
        if last and bool(last.day) != bool(m.day) and not (last.day and last.slot):
            if JOINS.fullmatch(t[last.end : m.start].strip()):
                last.end, last.day, last.slot = m.end, last.day or m.day, last.slot or m.slot
                continue
        merged.append(m)
    merged = [m for m in merged if not _is_past(t, m)]

    for i, m in enumerate(merged):
        before, after = _around(t, m, merged[i - 1] if i else None, merged[i + 1 : i + 2])
        segment = _segment(t, m.start)
        m.asked_for = _asks_us_to_come(segment) or bool(SUITS.search(segment))
        m.free = bool(FREE_THEN.search(segment) or DO_IT_THEN.search(f"{before} # {after} "))
        near = re.sub(r"(?: (?:in|on|at|the|for))+ $", " ", before)  # "not in the morning"
        m.ruled_out = bool(
            WORDS.not_before.search(f" {' '.join(near.split()[-2:])} ")
            or WORDS.not_after.search(f" {' '.join(after.split()[:4])} ")
            or WORDS.dont_come.search(before)
            or WORDS.dont_come.search(after)
            or ANY_BUT.search(before)
        )
        if WISH.search(_segment(t, m.start)):
            m.asked_for, m.ruled_out = True, False
            continue
        m.limit = _limit(t, m)
        if m.limit == "back":  # "don't come before Friday": Friday itself is fine
            m.ruled_out = False
            m.limit = None if m.slot else "back"
        elif m.limit == "after" and NOT_AFTER.search(before + "#" + after):
            m.day, m.limit = m.day + timedelta(days=1), "before"  # "not after Friday"
    for phrase in WORDS.unavailable.finditer(t):
        _mark_busy(t, phrase, merged)
    if then := AFTER_THAT.search(t):
        _count_from(t, then, merged)
    if (week := THIS_WEEK.search(t)) and WORDS.unavailable.search(_segment(t, week.start())):
        sunday = today + timedelta(days=6 - today.weekday())
        merged = sorted([*merged, Mention(*week.span(), day=sunday, limit="until")], key=_start)
    if THERE.search(t):  # "Kal office mein rahunga, wahin bhej do"
        for m in merged:
            m.busy = False
    for first, last in zip(merged, merged[1:], strict=False):
        if not (first.day and last.day and RANGE.fullmatch(t[first.end : last.start])):
            continue
        # "To" is also a Hindi "so", which ends a segment. So look on both sides of it.
        if any(WORDS.unavailable.search(_segment(t, m.start)) for m in (first, last)):
            last.since = first.day if first.day <= last.day else None  # "Monday" is over
            first.day, first.limit, last.limit = last.day, "until", "until"
            first.since = last.since
            first.busy = last.busy = first.ruled_out = last.ruled_out = False
    # A holiday only rules a day out next to another one: "aaj chhutti hai, kal lana".
    if sum(bool(m.day) for m in merged) > 1:
        for phrase in WORDS.day_off.finditer(t):
            _mark_busy(t, phrase, merged)
    return merged


def _count_from(t: str, then: re.Match, mentions: list[Mention]) -> None:
    """ "Salary on Wednesday, bring it after that": from Thursday on."""
    before = [m for m in mentions if m.end <= then.start()]
    if not before or any(m.day for m in mentions if m not in before):
        return
    last = before[-1]
    # "Tomorrow I have a meeting till 5, come after that" is still tomorrow.
    # So is "my duty ends at 10 pm, come on Monday after that".
    hour = AN_HOUR.search(t[: last.start]) or re.search(r"\d", t[last.end : then.start()])
    if last.day and not last.slot and not hour:
        last.limit = "after"


def _asks_us_to_come(segment: str) -> bool:
    return bool(WORDS.deliver.search(SOMEONE_COMES.sub(" ", WORDS.dont_come.sub(" ", segment))))


def _around(t: str, m: Mention, last: Mention | None, following: list[Mention]) -> tuple[str, str]:
    """The words of the same clause on both sides, up to the next time in it."""
    clause_start, clause_end = t.rfind("|", 0, m.start) + 1, t.find("|", m.end)
    start = max(clause_start, last.end if last else 0)
    end = clause_end if clause_end >= 0 else len(t)
    end = min(end, following[0].start) if following else end
    before = t[start : m.start]
    after = t[m.end : end]
    if following and after.split()[-1:] in (["not"], ["dont"]):
        after = after.rsplit(" ", 2)[0]  # "24th not 23rd": the "not" is about the next one
    if start == clause_start and before.split()[:1] == ["no"]:
        before = before.replace(" no ", " ", 1)  # "No tomorrow evening" corrects us
    return before, f"{after} "


def _limit(t: str, m: Mention) -> str | None:
    before, after = f"{t[: m.start]}", t[m.end :]
    segment = _segment(t, m.start)
    wants_us = _asks_us_to_come(segment)
    away = WORDS.unavailable.search(segment) or WORDS.dont_come.search(segment)
    if BEFORE.search(before) or BEFORE.match(after):
        return "back" if away or NOT_THEN.search(segment) else "before"
    if UNTIL.search(before) and WORDS.dont_come.search(segment):
        return "back"
    if UNTIL.search(before) or UNTIL.match(after):
        return None if wants_us and not WORDS.unavailable.search(segment) else "until"
    if m.day and not m.slot and AFTER.search(before) or AFTER.match(after) and m.day:
        return "after"
    if BACK.search(before) or BACK.match(after):
        return "back"
    if (SINCE.search(before) or SINCE.match(after)) and WORDS.unavailable.search(segment):
        return "since"
    return None


def _mark_busy(t: str, phrase: re.Match, mentions: list[Mention]) -> None:
    """ "Kal bahar hu, parso bhejo": being out belongs to the time next to it."""
    near = []
    for m in mentions:
        between = (
            t[m.end : phrase.start()] if m.end <= phrase.start() else t[phrase.end() : m.start]
        )
        between = f" {between.strip()} "
        if m.end <= phrase.start():  # "kal to shaadi mein jana hai": this "to" is no "so"
            between = re.sub(r"^ (?:to|toh|तो) ", " ", between)
        if "|" not in between and not SO.search(between) and not WORDS.deliver.search(between):
            near.append((len(between), m))
    # "Kal subah exam hai shaam ko aana": the evening goes with "aana".
    near = [n for n in near if not _is_asked_right_after(t, n[1])] or near
    if not near:
        return
    nearest = min(near, key=lambda n: n[0])[1]
    nearest.busy = True
    i = mentions.index(nearest)
    if i and t[mentions[i - 1].end : nearest.start].strip() in AND_OR:
        mentions[i - 1].busy = True
    for following in mentions[i + 1 : i + 2]:  # "out of town today and tomorrow"
        if t[nearest.end : following.start].strip() in AND_OR and not following.asked_for:
            following.busy = True


def _is_asked_right_after(t: str, m: Mention) -> bool:
    return bool(WORDS.deliver.search(f" {' '.join(t[m.end :].split('|')[0].split()[:2])} "))


def _choose(out: When, mentions: list[Mention], corrections: list[int], today: date) -> None:
    """Pick the day and slot the customer wants, and list the ones they ruled out."""
    never = {m.day or m.slot for m in mentions if m.ruled_out and not (m.day and m.slot)}
    wanted = [m for m in mentions if not m.out and (m.asked_for or not never & {m.day, m.slot})]
    # "Send it tomorrow evening, no wait, Friday" corrects a time. "Actually make it morning, I have
    # a movie in the evening" has no time in front of the "actually", so the first one counts.
    corrected = any(m.end <= at for m in wanted for at in corrections)
    if corrected:
        wanted.reverse()
    if not any(m.end <= at < wanted[0].start for m in wanted for at in corrections):
        # "Who is home in the afternoon? Come in the evening": the clause that asks us to come wins.
        wanted.sort(key=lambda m: (not m.asked_for, not m.free))
    with_day = next((m for m in wanted if m.day), None)
    if with_day and not with_day.slot and not corrected:
        # "Thursday I am at the clinic, Friday afternoon": the day that comes with a time wins.
        full = [m for m in wanted if m.day and m.slot and m.asked_for == with_day.asked_for]
        with_day = next((m for m in full if m.start > with_day.end + 5), with_day)
    out.day = with_day and with_day.day
    slots = [m for m in wanted if m.slot]
    out.slot = slots[0].slot if slots else None
    # "Tomorrow evening or in the morning": the one next to the day comes first.
    if with_day and with_day.slot and not corrected and with_day.asked_for == slots[0].asked_for:
        out.slot = with_day.slot

    only_day = sum(bool(m.day) for m in mentions) == 1
    for m in mentions:
        if not m.out:
            continue
        if m.limit == "before":  # "I need it before Friday", "before evening"
            if m.slot:
                out.avoid_slots.add(m.slot)
                out.day = out.day or m.day
            else:
                out.avoid_days |= {d for d in _window(today) if d >= m.day}
                out.any_time = not out.day
        elif m.day and m.slot:
            if out.day in (None, m.day):
                out.day = m.day  # "kal subah nahi, shaam ko": the day still stands
                out.avoid_slots.add(m.slot)
            else:
                out.avoid_days.add(m.day)
                out.slot = out.slot or m.slot  # "24th, not 23rd evening"
        elif m.slot:
            out.avoid_slots.add(m.slot)
        elif m.limit:
            out.avoid_days |= _closed_by(m, today)
            if not out.day and m.limit != "since":  # "I am back on Thursday", "out till Thursday"
                out.day = m.day + timedelta(days=m.limit != "back")
                out.day_after = True
        elif m.busy and not out.day and out.slot and only_day:
            out.day = m.day  # "kal busy hu, shaam ko aana"
        else:
            out.avoid_days.add(m.day)
    out.avoid_days.discard(out.day)
    if out.slot in out.avoid_slots and slots:
        out.avoid_slots.discard(out.slot)


def _window(today: date) -> list[date]:
    return [today + timedelta(days=n) for n in range(WINDOW_DAYS + 1)]


def _closed_by(m: Mention, today: date) -> set[date]:
    """The days that "till Thursday" or "from tomorrow" rule out."""
    window = _window(today)
    if m.limit == "since":
        return {d for d in window if d >= m.day}
    window = [d for d in window if not m.since or d >= m.since]
    return {d for d in window if d < m.day or (d == m.day and m.limit != "back")}


def _find_days(t: str, raw: str, today: date, asked: str) -> list[tuple[int, int, date]]:
    found: list[tuple[int, int, date]] = []
    for m in DAY_NEXT_TO.finditer(t):  # "one day after Thursday"
        # The day has to follow at once. Reading on to the end for each match would take minutes
        # on "day after day after day after ...".
        named = _named_days(f" {t[m.end() : m.end() + 40]} ", "", today, asked, [])
        if named and named[0][0] <= 1:
            shift = 1 if m[1] == "after" else -1
            found.append((m.start(), m.end() + named[0][1] - 1, named[0][2] + timedelta(shift)))
    if after_that := next_day_phrase(t):
        # The day it counts from only sets the scene: "kal shaadi hai, uske agle din aana".
        named = _named_days(f"{t[: after_that.start()]} ", "", today, asked, [])
        if named:
            found += named[:-1]
            found.append((*after_that.span(), named[-1][2] + timedelta(days=1)))
            t = f"{' ' * after_that.start()}{t[after_that.start() :]}"
    return _named_days(t, raw, today, asked, found)


def _named_days(t: str, raw: str, today: date, asked: str, found: list) -> list:
    """Every day with a name or a date of its own. `found` holds what was read already."""

    def add(m: re.Match, day: date | None) -> None:
        overlaps = any(a < m.end() and m.start() < b for a, b, _ in found)
        if day and not overlaps:
            found.append((m.start(), m.end(), day))

    for pattern in IN_N_DAYS:
        for m in pattern.finditer(t):
            n = NUMBER_WORDS.get(m[1]) or int(m[1])
            add(m, today + timedelta(days=n))
    for m in FROM_TO.finditer(t):  # "from 23 to 29"
        for i in (1, 2):
            found.append((*m.span(i), _upcoming(today, int(m[i]))))
    for m in WORDS.next_week.finditer(t):  # "next week Monday" is the coming Monday
        for weekday, words in enumerate(WEEKDAYS):
            named = words.search(t[m.end() :])
            if named and OF_THAT_WEEK.fullmatch(t[m.end() :][: named.start()].strip()):
                monday = today + timedelta(days=7 - today.weekday())
                found.append((m.start(), m.end() + named.end(), monday + timedelta(days=weekday)))
    if asked != "confirm" and not WORDS.prepaid.search(t):  # "send the link now"
        for m in WORDS.right_now.finditer(t):
            add(m, today)
    for words, offset in (
        (WORDS.day_after, 2), (WORDS.three_days, 3), (WORDS.next_week, 7), (WORDS.today, 0),
    ):  # fmt: skip
        for m in words.finditer(t):
            add(m, today + timedelta(days=offset))
    for m in WORDS.tomorrow.finditer(t):
        if not (m.group() in ("kal", "कल") and _is_yesterday(t, m)):
            add(m, today + timedelta(days=1))
    for m in DAY_MONTH.finditer(t):
        add(m, _upcoming(today, int(m[1]), MONTHS[m[2]]))
    for m in MONTH_DAY.finditer(t):
        add(m, _upcoming(today, int(m[2]), MONTHS[m[1]]))
    for pattern, day, month in HOLIDAYS:
        for m in pattern.finditer(t):
            add(m, _upcoming(today, day, month))
    for m in DAY_ONLY.finditer(t):
        add(m, _upcoming(today, int(next(g for g in m.groups() if g))))
    dates = {d.weekday() for _, _, d in found}  # "Sunday, 27 December" is one day, not two
    for weekday, words in enumerate(WEEKDAYS):
        short = [m for m in SHORT_DAY.finditer(t) if SHORT_DAYS[m[1]] == weekday]
        for m in [*words.finditer(t), *short]:
            ahead = today + timedelta(days=(weekday - today.weekday()) % 7)
            if ahead == today and NEXT.search(t[: m.start()]):
                ahead += timedelta(days=7)
            if weekday not in dates:
                add(m, ahead)
    if not found and asked != "slot" and (m := DAY_ALONE.match(t)):
        found.append((*m.span(1), _upcoming(today, int(m[1]))))
    if not found and (m := NUMERIC_DATE.search(raw)):
        # "4-6 pm" is not the 4th of June, so a date has to be near.
        day = _upcoming(today, int(m[1]), int(m[3]))
        # "14/2 Lakshmi Nivas" in December is a house, not a day in February.
        near = timedelta(days=45 if m[2] == "/" else 14)
        if day and day - today <= near and (m[2] == "/" or asked != "slot"):
            found.append((0, 0, day))
    for i, (start, end, day) in enumerate(found):
        for shift, pattern in DAY_THEN.items():
            if m := pattern.match(t[end:]):
                found[i] = (start, end + m.end(), day + timedelta(days=shift))
    return sorted(found)


def _upcoming(today: date, day: int, month: int | None = None) -> date | None:
    """The next 24th, or the next 24 December."""
    for ahead in range(370):
        d = today + timedelta(days=ahead)
        if d.day == day and month in (None, d.month):
            return d
    return None


def _segment(t: str, at: int) -> str:
    """The clause around a position. "So" and "but" end one just like a comma does."""
    ends = [m.span() for m in re.finditer(r"\|", t)] + [m.span() for m in SO.finditer(t)]
    start = max((b for _, b in ends if b <= at), default=0)
    end = min((a for a, _ in ends if a >= at), default=len(t))
    return f" {t[start:end].strip()} "


def _is_past(t: str, m: Mention) -> bool:
    """ "Nobody came on Monday" does not ask for Monday."""
    segment = _segment(t, m.start)
    return bool(
        WORDS.past.search(segment)
        and not SAID.search(segment)
        and not WORDS.deliver.search(WORDS.past.sub(" ", segment))
    )


KAL = re.compile(r" (?:kal|कल)(?= )")


def _is_yesterday(t: str, kal: re.Match) -> bool:
    """ "Kal phone band tha, kal shaam bhejo": the first kal is yesterday, the second tomorrow."""
    end = t.find("|", kal.end())
    after = f" {KAL.split(t[kal.end() : end if end >= 0 else None])[0].strip()} "
    if WORDS.past.search(after):
        return True
    before = f" {KAL.split(t[: kal.start()].rsplit('|', 1)[-1])[-1].strip()} "
    return bool(WORDS.past.search(before)) and not after.strip()
