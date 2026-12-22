"""Reads a customer message with word lists. No network, no model, a few milliseconds.

It covers the common replies in English, Hinglish, Hindi and Tamil. When it is not sure it
says so (`Reading.sure`), and only then is Gemini asked.
"""

import re
from datetime import datetime

from app.agent.address import read_address
from app.agent.reading import Reading
from app.agent.text import WORDS, clauses, clean, language, tokens
from app.agent.when import read_when

STOP_ONLY = {
    "stop", "please", "pls", "plz", "it", "now", "this", "all", "sir", "bhai", "immediately", "right",
    "everything", "ok", "just", "yaar", "bro", "madam", "completely",
}  # fmt: skip

# Anything outside these lists counts as a word we did not understand.
MEANINGFUL = [
    getattr(WORDS, name)
    for name in (
        "yes no filler deliver refuse dont_want not_return not_ordered order_word never_did "
        "never_came received wrong_number wrong_address unavailable prepaid cash human "
        "courier_note about_order where charges concession not_concession abuse opt_out "
        "off_topic greeting thanks small_talk"
    ).split()
]
# Chunks of text about these things are never part of an address.
OTHER_TALK = [
    getattr(WORDS, name)
    for name in (
        "yes deliver refuse dont_want not_ordered never_came prepaid cash human courier_note "
        "about_order where charges concession abuse opt_out off_topic greeting thanks"
    ).split()
]


def read(text: str, asked: str, now: datetime) -> tuple[Reading, str]:
    """Return what the message means, and a masked copy that is safe to send out."""

    def is_other_talk(chunk: str) -> bool:
        t = tokens(chunk)
        when = read_when(t, clean(chunk), now)
        return bool(when.day or when.slot or when.any_time) or any(p.search(t) for p in OTHER_TALK)

    address, masked = read_address(text, asked, is_other_talk)
    raw = re.sub(r"\[(?:ADDRESS|NUMBER)\]", " ", masked)
    t = tokens(re.sub(r"([👍✅👌🙏👎❌])[\U0001F3FB-\U0001F3FF]?", r" \1 ", raw))

    r = Reading(lang=language(text), address=address)
    r.opt_out = _is_opt_out(t)
    r.abuse = bool(WORDS.abuse.search(t))
    offer_talk = WORDS.not_concession.sub(" ", t)
    r.concession = bool(WORDS.concession.search(offer_talk) or re.search(r"\d ?%", raw))

    when = read_when(t, raw, now)
    r.day, r.slot, r.any_time = when.day, when.slot, when.any_time
    r.avoid_days, r.avoid_slots = when.avoid_days, when.avoid_slots

    body = WORDS.not_return.sub(" ", WORDS.filler.sub(" ", t))
    refuses, keeps = _refuses(body, now)
    if _did_not_order(body):
        r.wants.add("not_ordered")
    elif refuses:
        r.wants.add("refuse")
    if keeps or WORDS.deliver.search(WORDS.dont_want.sub(" ", WORDS.refuse.sub(" ", body))):
        r.wants.add("deliver")
    _read_payment(r, body)

    if WORDS.wrong_number.search(t):
        r.wants.add("wrong_number")
    if WORDS.received.search(t):
        r.wants.add("received")
    if WORDS.never_came.search(t):
        r.wants.add("never_came")
    note = _courier_note(masked, when.clock)
    if note:
        r.note = note
    if WORDS.human.search(WORDS.courier_note.sub(" ", t)) and not WORDS.courier_note.search(t):
        r.wants.add("human")
    if WORDS.about_order.search(t):
        r.wants.add("about_order")
    if WORDS.where.search(t):
        r.wants.add("where")
    if WORDS.charges.search(t):
        r.wants.add("charges")
    if WORDS.wrong_address.search(t) and not address:
        r.wants.add("wrong_address")
    if WORDS.greeting.search(t):
        r.wants.add("greeting")
    if WORDS.thanks.search(t):
        r.wants.add("thanks")

    # "What is the score today?" mentions a day but is not asking for a delivery.
    if WORDS.off_topic.search(t) and not r.wants & {"deliver", "prepaid", "refuse"} and not address:
        r.wants.add("off_topic")
        r.day = r.slot = None

    # "There will be no extra charge, right?" is a question, not a no.
    answer = " ".join(c for c, asked_us in _with_question_marks(raw, body) if not asked_us)
    r.no = bool(WORDS.no.search(f" {answer} "))
    r.yes = bool(WORDS.yes.search(WORDS.no.sub(" ", f" {answer} ")))
    r.question = "?" in raw and not (r.yes or r.no)
    # "The address is wrong. It is ..." corrects us, it does not answer our question with a no.
    if address or r.avoid_days or r.avoid_slots:
        r.no = False

    r.sure = _is_sure(r, t, when)
    return r, masked


def _is_opt_out(t: str) -> bool:
    t = re.sub(r"(?<= )(?:dont|do not|non|bus) stop(?= )", " ", t)
    if WORDS.opt_out.search(t) or t.strip() in ("band karo", "bandh karo", "बंद करो", "बंद कीजिए"):
        return True
    for clause in clauses(t):
        words = set(clause.split())
        if "stop" in words and words <= STOP_ONLY:
            return True
        if WORDS.message_word.search(clause) and WORDS.forbid.search(clause):
            return True
    return False


def _did_not_order(t: str) -> bool:
    if WORDS.not_ordered.search(t):
        return True
    return any(
        WORDS.order_word.search(c) and WORDS.never_did.search(c) and not WORDS.not_arrived.search(c)
        for c in clauses(t)
    )


def _refuses(t: str, now: datetime) -> tuple[bool, bool]:
    """Does the customer refuse the parcel, or ask us not to cancel it?"""
    refuses = keeps = False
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


def _is_sure(r: Reading, t: str, when) -> bool:
    if r.opt_out:
        return True
    if r.yes and r.no:
        return False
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
    rest = list(t)
    for start, end in when.spans:
        rest[start:end] = " " * (end - start)
    left = "".join(rest)
    for words in MEANINGFUL:
        left = words.sub(" ", left)
    unknown = [w for w in left.replace("|", " ").split() if not w.isdigit()]
    return len(unknown) <= (1 if len(t.split()) <= 4 else 3)
