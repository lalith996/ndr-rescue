"""What the assistant says on a phone call, and what each key means.

A call is not a second conversation. It reads out where the chat stands, and a key goes back
into the chat as a message whose meaning is known. So the read-back, the yes and the write to the
TMS are the same as in writing. It never says a name, an address or a link: somebody else may
have picked up, and the words go through a speech service.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, timedelta

from app.agent import replies
from app.agent.chat import Chat
from app.agent.slots import WINDOW_DAYS, open_slots

SPEAKS = {"en": "en", "hinglish": "hi", "hi": "hi", "ta": "ta"}  # no voice reads Hinglish well
RUPEES = {"en": "rupees", "hi": "रुपये", "ta": "ரூபாய்"}


@dataclass
class Turn:
    """One thing we say, and the keys that answer it. Without keys the call is over."""

    said: list[str] = field(default_factory=list)
    # "1": its label, and either what it means in the chat or which list to read next
    keys: dict[str, dict] = field(default_factory=dict)


def script(chat: Chat, lang: str, view: str | None = None, first: Iterable[str] = ()) -> Turn:
    """`view` is "days", or a day whose slots we read out. `first`: sentences to begin with."""
    m, case, turn = chat.m, chat.case, Turn()
    today = chat.now.date()

    def say(key: str, **values) -> None:
        values = {"brand": case.brand, "amount": f"{case.amount:,}", **values}
        turn.said.append(replies.without_emoji(replies.render(key, lang, **values)))

    def offer(key: str, label: str, **does) -> None:
        turn.keys[key] = {"label": label[0].upper() + label[1:], **does}

    def named(key: str) -> str:
        return replies.render(f"key_{key}", lang)

    def visit(day: date | str, slot: str) -> str:
        day = date.fromisoformat(day) if isinstance(day, str) else day
        return f"{replies.spoken_day(day, today, lang)} {replies.SLOT_NAMES[lang][slot]}"

    for key in first:
        say(key)
    if m.status == "opted_out":
        say("call_stopped")
    elif m.status == "human":
        say("call_person")
    elif m.saving:
        say("call_saving")
    elif m.outcome == "rto":
        say("return_done")
    elif m.booked:
        say("call_booked", visit=visit(m.booked["date"], m.booked["slot"]))
        if m.link_sent:
            say("call_link")
        elif not case.prepaid:
            say("keep_cash")
    elif m.status != "open":
        pass
    elif m.asked == "confirm" and m.plan:
        if "visit" in m.plan:
            say("call_visit", visit=visit(m.plan["visit"]["date"], m.plan["visit"]["slot"]))
        if "address" in m.plan:
            say("call_new_address")
        if "prepaid" in m.plan:
            say("call_prepaid")
        say("call_right")
        offer("1", named("yes"), meaning={"yes": True})
        only_visit = not m.plan.keys() - {"visit", "offered"}
        offer("2", named("change"), meaning={"no": True}, view="days" if only_visit else None)
    elif m.asked == "confirm_return" and m.plan:
        say("call_return")
        say("call_right")
        offer("1", named("yes"), meaning={"yes": True})
        offer("2", named("keep"), meaning={"no": True})
    elif m.asked in ("address", "landmark", "pincode"):
        say("call_address")
        offer("1", named("address_right"), meaning={"wants": ["right_address"]})
        offer("3", named("refuse"), meaning={"wants": ["refuse"]})
    else:
        if m.link_sent:
            say("call_link")
        say("call_when")
        days = [today + timedelta(days=n) for n in range(WINDOW_DAYS + 1)]
        days = [d for d in days if open_slots(d, chat.now)]
        day = m.day if m.asked == "slot" else view
        day = next((d for d in days if d.isoformat() == day), None)
        if day:
            for n, slot in enumerate(open_slots(day, chat.now), 1):
                offer(str(n), visit(day, slot), meaning={"day": day.isoformat(), "slot": slot})
        elif view:
            for n, d in enumerate(days, 1):
                offer(str(n), replies.spoken_day(d, today, lang), view=d.isoformat())
        else:
            best, slot = chat.suggest(None)
            offer("1", visit(best, slot), meaning={"day": best.isoformat(), "slot": slot})
            offer("2", named("other_day"), view="days")
            offer("3", named("refuse"), meaning={"wants": ["refuse"]})
            if not case.prepaid and "prepaid" in chat.brand.actions:
                offer("4", named("prepaid"), meaning={"wants": ["prepaid"]})
    if turn.keys:
        offer("0", named("person"), meaning={"wants": ["human"]})
        offer("9", named("stop"), meaning={"opt_out": True})
    else:
        say("call_bye")
    return turn


def aloud(turn: Turn, lang: str) -> str:
    """All of it as one text for a speech service, keys included."""
    keys = [
        replies.render("call_press", lang, number=key, label=does["label"])
        for key, does in turn.keys.items()
    ]
    return re.sub(r"₹([\d,]+)", rf"\1 {RUPEES[lang]}", " ".join(turn.said + keys))
