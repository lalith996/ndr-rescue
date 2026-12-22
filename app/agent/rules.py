"""Reads a customer message with word lists. No network, no model, a few milliseconds.

It covers the common replies in English, Hinglish, Hindi and Tamil. When it is not sure it
says so (`Reading.sure`), and only then is Gemini asked.
"""

import re
from datetime import datetime

from app.agent.address import read_address
from app.agent.reading import Reading
from app.agent.stop import wants_silence
from app.agent.text import WORDS, clauses, clean, language, tokens
from app.agent.when import read_when

LONGEST = 1000  # characters we read. Nobody confirms a delivery in an essay.
THUMBS = re.compile(r"([👍✅👌🙏👎❌])[\U0001F3FB-\U0001F3FF]?")
POLITE_NA = re.compile(r"(?<=\S) (?:na|naa|ना) (?=\| |$)")  # "bhej do na" is a polite yes, not a no
# "300 mein de do", "only 300", "100 kam": a price of their own.
BARGAIN = re.compile(
    r"(?<= )(?:only|sirf|bas|just|सिर्फ|मात्र) \d{2,5}(?= )"
    r"|(?<= )\d{2,5} (?:rs |rupees |rupaye |rupay |rupee |रुपये |रुपए |ரூபாய் |ரூபா )?"
    r"(?:only|kam|less|off|mein de|me de|mein do|me do|कम|में दे|குறை[^ |]*|கம்மி[^ |]*)(?= )"
)
# Tamil puts the "don't" and the "if" into the ending: பண்ணாதீங்க, கொடுத்தா.
TAMIL_DONT = re.compile(
    r"(?<= )(?:[^ |]+(?:ாதீ|ாதே|ாத)[^ |]*|[a-z]+(?:adhee|aadhee|adhi|aadhe|atheeng)[a-z]*)(?= )"
)
TAMIL_IF = re.compile(r"(?<= )[^ |]+(?:ந்தா|த்தா|ட்டா|ச்சா|னால்)(?= )")

# Anything outside these lists counts as a word we did not understand.
MEANINGFUL = [
    getattr(WORDS, name)
    for name in (
        "yes no filler no_problem deliver refuse dont_want not_return keep_it not_ordered "
        "order_word never_did never_came received wrong_number wrong_address right_address "
        "unavailable prepaid cash human call_me courier_note about_order where charges "
        "concession not_concession abuse opt_out off_topic greeting thanks small_talk courtesy"
    ).split()
]
# Chunks of text about these things are never part of an address.
OTHER_TALK = [
    getattr(WORDS, name)
    for name in (
        "yes deliver refuse dont_want not_ordered never_came prepaid cash human call_me "
        "courier_note about_order where charges concession abuse opt_out off_topic greeting thanks"
    ).split()
]
# What may stand next to a yes without making us ask again. See _leftovers.
UNDERSTOOD = [
    getattr(WORDS, name)
    for name in "refuse dont_want not_ordered deliver prepaid cash thanks greeting yes courtesy".split()
]


def read(
    text: str, asked: str, now: datetime, agreed_slot: str | None = None
) -> tuple[Reading, str]:
    """Return what the message means, and a copy without the address and phone numbers."""
    text = clean(text)[:LONGEST]
    lang = language(text)
    silence, rest = wants_silence(text, asked)
    if silence and not _asks_for_something(rest, now):
        return Reading(lang=lang, opt_out=True), ""

    def is_other_talk(chunk: str) -> bool:
        t = tokens(chunk)
        when = read_when(t, clean(chunk), now)
        return bool(when.day or when.slot or when.any_time) or any(p.search(t) for p in OTHER_TALK)

    address, masked = read_address(text, asked, is_other_talk)
    raw = re.sub(r"\[(?:ADDRESS|NUMBER)\]", " ", masked)
    t = tokens(THUMBS.sub(r" \1 ", raw))
    t = WORDS.grumble.sub(" ", POLITE_NA.sub(" ", t))
    when = read_when(t, raw, now, agreed_slot)

    r = Reading(lang=lang, address=address, maybe_stop=silence)
    r.day, r.slot, r.any_time = when.day, when.slot, when.any_time
    r.avoid_days, r.avoid_slots = when.avoid_days, when.avoid_slots
    r.abuse = bool(WORDS.abuse.search(t))
    r.concession = _wants_money(t, raw)
    r.question = "?" in raw or bool(WORDS.question_word.search(t))
    r.note = _courier_note(masked, when.clock)

    # A refund demand ("mera paisa wapas karo") is not a request to return the parcel.
    body = WORDS.concession.sub(" ", WORDS.no_problem.sub(" ", WORDS.filler.sub(" ", t)))
    _read_wants(r, t, body, now)
    _read_yes_or_no(r, raw, t, body, when)
    r.sure = _is_sure(r, t, when, asked)
    return r, masked


def _asks_for_something(rest: str, now: datetime) -> bool:
    """ "Stop messaging me and just deliver tomorrow": that needs a question, not an opt-out."""
    when = read_when(rest, "", now)
    return bool(when.day or when.slot or WORDS.call_me.search(rest))


def _wants_money(t: str, raw: str) -> bool:
    t = WORDS.not_concession.sub(" ", t)
    return bool(WORDS.concession.search(t) or BARGAIN.search(t) or re.search(r"\d ?%", raw))


def _read_wants(r: Reading, t: str, body: str, now: datetime) -> None:
    refuses, keeps = _refuses(WORDS.not_return.sub(" ", body), now)
    if _did_not_order(body):
        r.wants.add("not_ordered")
    elif refuses:
        r.wants.add("refuse")
    wishes = WORDS.dont_want.sub(" ", WORDS.refuse.sub(" ", WORDS.keep_it.sub(" ", body)))
    if keeps or WORDS.deliver.search(wishes):
        r.wants.add("deliver")
    _read_payment(r, body)

    for name in ("wrong_number", "never_came", "right_address", "human", "about_order", "where"):
        if getattr(WORDS, name).search(t):
            r.wants.add(name)
    for name in ("charges", "greeting", "thanks"):
        if getattr(WORDS, name).search(t):
            r.wants.add(name)
    if WORDS.wrong_address.search(t) and not r.address and "right_address" not in r.wants:
        r.wants.add("wrong_address")
    # "Aapka message mil gaya": they received our message, not the parcel.
    if any(
        WORDS.received.search(c)
        and not (
            WORDS.message_word.search(c) or re.search(r" (?:missed )?(?:call|phone|link|otp) ", c)
        )
        for c in clauses(t)
    ) and not (r.day or r.slot):
        r.wants.add("received")
    # "Call me" on its own asks for a person. "Come at 6 and call me" is a note for the courier.
    if WORDS.call_me.search(WORDS.courier_note.sub(" ", t)) and not r.note:
        if r.day or r.slot or r.address or "deliver" in r.wants:
            r.note = "Customer asked for a call"
        else:
            r.wants.add("human")

    # "What is the score today?" mentions a day but is not asking for a delivery.
    wants_us = r.wants & {"deliver", "prepaid", "refuse"} or r.address or r.slot
    if WORDS.off_topic.search(t) and not wants_us and not (r.day and not r.question):
        r.wants.add("off_topic")
        r.day = None


def _read_yes_or_no(r: Reading, raw: str, t: str, body: str, when) -> None:
    # "There will be no extra charge, right?" is a question, not a no.
    answers = [
        c for c, asked_us in _with_question_marks(raw, body)
        if not asked_us and not WORDS.question_word.search(f" {c.strip()} ")
    ]  # fmt: skip
    for clause in answers:
        clause = f" {clause.strip()} "
        r.no = r.no or bool(WORDS.no.search(clause))
        without_yes = WORDS.yes.sub(" ", clause)
        if WORDS.yes.search(WORDS.no.sub(" ", clause)) and not _negates(without_yes):
            r.yes = True
    # "The address is wrong. It is ..." corrects us, it does not answer our question with a no.
    if r.address or r.avoid_days or r.avoid_slots:
        r.no = False

    left = _leftovers(t, when)
    r.doubt = bool(
        r.question
        or r.concession
        or r.avoid_days
        or r.avoid_slots
        or _negates(left)
        or WORDS.condition.search(left)
        or TAMIL_IF.search(left)
        or re.search(r"\d\d", left)
    )
    unknown = len(left.replace("|", " ").split())
    firm = r.yes and WORDS.firm_yes.search(t)
    r.clear = not r.doubt and unknown <= (5 if firm else 0)


def _negates(t: str) -> bool:
    return bool(WORDS.negation.search(t) or TAMIL_DONT.search(t))


def _blank(t: str, when) -> str:
    """The message without its times."""
    rest = list(t)
    for start, end in when.spans:
        rest[start:end] = " " * (end - start)
    return re.sub(r" +", " ", "".join(rest))


def _leftovers(t: str, when) -> str:
    """The part of a message that a plain yes would not have."""
    kept = [
        c
        for c in clauses(WORDS.no_problem.sub(" ", _blank(t, when)))
        # "Yes. Please call me before coming."
        if (not WORDS.courier_note.search(c) or re.search(r"\d{3}", c)) and not _did_not_order(c)
    ]
    left = f" {'|'.join(kept)} "
    for words in UNDERSTOOD:
        left = words.sub(" ", left)
    return left


def _did_not_order(t: str) -> bool:
    if WORDS.not_ordered.search(t):
        return True
    return any(
        WORDS.order_word.search(c) and WORDS.never_did.search(c) and not WORDS.not_arrived.search(c)
        for c in clauses(t)
    )


def _refuses(t: str, now: datetime) -> tuple[bool, bool]:
    """Does the customer refuse the parcel, or ask us not to cancel it?"""
    keeps = bool(WORDS.keep_it.search(t))
    refuses = False
    t = "|".join(c for c in clauses(WORDS.keep_it.sub(" ", t)) if not WORDS.why.search(c))
    for m in WORDS.refuse.finditer(t):
        before = t[: m.start()].rsplit("|", 1)[-1].split()[-2:]
        after = t[m.end() :].split("|", 1)[0].split()[:3]
        negated = re.search(r" (?:dont|not|never|no) ", f" {' '.join(before)} ") or (
            WORDS.dont_do.search(f" {' '.join(after)} ")
        )
        keeps, refuses = keeps or bool(negated), refuses or not negated
    for clause in clauses(t):
        if not WORDS.dont_want.search(clause):
            continue
        # "Kal nahi chahiye, parso bhejo" rules out a day, not the parcel.
        when = read_when(clause, "", now)
        about_something_else = (
            when.avoid_days
            or when.avoid_slots
            or WORDS.prepaid.search(clause)
            or WORDS.cash.search(clause)
            or WORDS.concession.search(clause)
        )
        refuses = refuses or not about_something_else
    return refuses, keeps


def _with_question_marks(raw: str, body: str) -> list[tuple[str, bool]]:
    """Pair each clause of `body` with whether it ended in a question mark."""
    ends = re.findall(r"[,.!?।;:\n()\-–—…/]+", re.sub(r"(?<=\d)[:.\-](?=\w)", "", raw))
    parts = body.split("|")
    marks = [("?" in e) for e in ends] + [False] * len(parts)
    return list(zip(parts, marks, strict=False))


def _read_payment(r: Reading, t: str) -> None:
    t = WORDS.ordered_online.sub(" ", t)
    for m in WORDS.prepaid.finditer(t):
        clause_end = t.find("|", m.end())
        after = t[m.end() : clause_end if clause_end >= 0 else None].split()[:3]
        before = t[: m.start()].rsplit("|", 1)[-1].split()[-3:]
        negated = WORDS.not_after.search(f" {' '.join(after)} ") or re.search(
            r" (?:not|dont|cant|no|without|didnt) ", f" {' '.join(before)} "
        )
        r.wants.add("cash" if negated else "prepaid")
    if WORDS.cash.search(t) and "prepaid" not in r.wants:
        r.wants.add("cash")
    if "prepaid" in r.wants:
        r.wants.discard("cash")


def _courier_note(masked: str, clock: str | None) -> str | None:
    """Things the courier should know: "call before coming", "after 6 pm"."""
    notes = [f"Customer asked for {clock}"] if clock else []
    for clause in re.split(r"[,.!?।;\n]+", masked):
        if WORDS.courier_note.search(tokens(clause)) and "[" not in clause:
            notes.append(clause.strip())
    return "; ".join(notes)[:160] or None


def _is_sure(r: Reading, t: str, when, asked: str) -> bool:
    if r.yes and r.no:
        return False
    if asked == "confirm" and r.yes and not r.clear and not r.doubt:
        return False  # a yes with words we do not know
    if {"deliver", "refuse"} <= r.wants or (
        r.wants & {"refuse", "not_ordered"} and (r.day or r.slot)
    ):
        return False
    understood = (
        r.usable
        or r.yes
        or r.no
        or r.abuse
        or r.concession
        or r.wants
        or r.avoid_days
        or r.avoid_slots
    )
    if not understood:
        return False
    left = _blank(t, when)
    for words in MEANINGFUL:
        left = words.sub(" ", left)
    unknown = [w for w in left.replace("|", " ").split() if not w.isdigit()]
    return len(unknown) <= (1 if len(t.split()) <= 4 else 3)
