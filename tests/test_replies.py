"""About 1,100 customer messages, each in the situation it was sent in: tests/replies.tsv.

The second column says what must happen:
  W:BOOK  exactly this write lands (BOOK, RTO, ADDR, PRE, STOP)     W0      nothing is written
  V:23e   the plan is 23 December, evening (m, a, e)                D:23    the day    SL:e  the slot
  R, P    a return or an online payment is planned                  st:human  the chat's status
  has: line: land: pin:   parts of the address                      a:slot  the next question
  say:    words in the reply      unclear  "I did not understand"   lang:ta the language
"!" in front turns a rule around, and ";" separates them. Several messages are split by "||". A
fourth column sets the time ("now 2026-12-22 21:00") or the language of the first message.
"""

from collections import defaultdict
from datetime import datetime
from pathlib import Path

import pytest

from app.agent import replies
from evals.samples import play

NOT_HOME, ADDRESS = "CUSTOMER_NOT_REACHABLE", "ADDRESS_ISSUE"
CASH, REFUSED = "COD_NOT_READY", "CUSTOMER_REFUSED"
SITUATIONS = {
    "open": (NOT_HOME, []),
    "open_cod": (CASH, []),
    "open_ref": (REFUSED, []),
    "open_fut": ("FUTURE_DELIVERY_REQUESTED", []),
    "visit": (NOT_HOME, ["tomorrow evening", "no"]),
    "slot": (NOT_HOME, ["tomorrow"]),
    "confirm": (NOT_HOME, ["tomorrow evening"]),
    "confirm_m": (NOT_HOME, ["tomorrow morning"]),
    "conf_ret": (REFUSED, ["I don't want it"]),
    "conf_fam": (REFUSED, ["I never ordered this"]),
    "conf_pre": (CASH, ["I will pay online"]),
    "address": (ADDRESS, []),
    "pincode": (ADDRESS, ["Flat 302, Rose Villa, Lake Road"]),
    "landmark": (ADDRESS, ["Flat 302, Rose Villa, Lake Road, 400021"]),
    "conf_addr": (ADDRESS, ["Flat 302, Rose Villa, Lake Road, near SBI ATM, 400021"]),
    "booked": (NOT_HOME, ["tomorrow evening", "yes"]),
}
SLOTS = {"m": "morning", "a": "afternoon", "e": "evening"}
WRITES = {
    "BOOK": "REATTEMPT_SCHEDULED",
    "RTO": "RTO_CONFIRMED",
    "ADDR": "ADDRESS_UPDATED",
    "PRE": "PAYMENT_LINK_SENT",
    "STOP": "CUSTOMER_OPTED_OUT",
}
ROWS = [
    line.split("\t")
    for line in (Path(__file__).with_name("replies.tsv")).read_text().splitlines()
    if not line.startswith("#")
]


def broken_rules(expected: str, ship: dict, memory, said: list, events: list[str]) -> list[str]:
    visit = memory.booked or memory.plan.get("visit") or {}
    day, slot = visit.get("date") or memory.day or "", visit.get("slot") or memory.slot or ""
    address = memory.plan.get("address") or memory.address
    if "ADDRESS_UPDATED" in events:
        address = ship["address"]
    who, last = said[-1]
    last = last.lower() if who == "agent" else ""
    line, landmark = address.get("line1") or "", address.get("landmark") or ""
    broken = []
    for rule in expected.split(";"):
        kind, _, value = rule.strip().lstrip("!").partition(":")
        holds = {
            "W0": lambda v: not events,
            "W": lambda v: events == [WRITES[w] for w in v.split("+")],
            "V": lambda v: (day[-2:], slot) == (v[:-1], SLOTS[v[-1]]),
            "D": lambda v: day[-2:] == v,
            "SL": lambda v: slot == SLOTS.get(v, v),
            "R": lambda v: "return" in memory.plan,
            "P": lambda v: "prepaid" in memory.plan,
            "st": lambda v: memory.status == v,
            "a": lambda v: memory.asked.removesuffix("_return") == v,
            "unclear": lambda v: replies.TEMPLATES["unclear"][memory.lang].lower() in last,
            "say": lambda v: v.lower() in last,
            "line": lambda v: line == v,
            "has": lambda v: v.lower() in line.lower(),
            "pin": lambda v: address.get("pincode") == v,
            "land": lambda v: landmark.lower() == v.lower(),
            "lang": lambda v: memory.lang == v,
        }[kind](value)
        if holds == rule.strip().startswith("!"):
            broken.append(rule.strip())
    return broken


@pytest.mark.parametrize("situation", SITUATIONS)
async def test_customer_replies(situation, clock):
    reason, setup = SITUATIONS[situation]
    failed = defaultdict(list)
    for where, expected, text, *other in ROWS:
        if where != situation:
            continue
        given = dict(o.split(" ", 1) for o in other)
        now = clock()
        if "now" in given:
            now = datetime.strptime(given["now"], "%Y-%m-%d %H:%M").replace(tzinfo=now.tzinfo)
        sample = {"reason_code": reason, "language": given.get("language", "en")}
        before, _, _ = await play({**sample, "customer_turns": setup}, now)
        turns = setup + text.split(" || ")
        ship, fake, said = await play({**sample, "customer_turns": turns}, now)
        events = [e["event"] for e in ship["timeline"]][len(before["timeline"]) :]
        if broken := broken_rules(expected, ship, fake.memory, said, events):
            failed[text] = broken
    assert not failed
