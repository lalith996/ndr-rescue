"""Phrase lists first, Gemini as a second opinion, and masking in between."""

import re
from datetime import datetime

from app import llm
from app.agent.address import ADDRESS_WORDS
from app.agent.chat import Case, Memory
from app.agent.reading import Reading
from app.agent.rules import read

# These also mean something in plain Hinglish or English ("main" is "I").
AMBIGUOUS = {"main", "house", "post", "market", "room", "door", "sec", "st", "no", "pg", "phase"}


async def understand(
    text: str, case: Case, memory: Memory, now: datetime, gemini: llm.Gemini | None
) -> tuple[Reading, llm.Usage | None]:
    reading, masked = read(text, memory.asked, now)
    if reading.sure or not gemini:
        return reading, None
    masked = mask_known(masked, case)
    if may_contain_address(masked, memory.asked):
        return reading, None
    second, usage = await gemini.read(masked, _question(memory), now)
    return (merge(reading, second) if second else reading), usage


def mask_known(masked: str, case: Case) -> str:
    """Hide the customer's name and anything from the address on file."""
    for word in case.name.split():
        if len(word) > 2:
            masked = re.sub(rf"(?<!\w){re.escape(word)}(?!\w)", "[NAME]", masked, flags=re.I)
    for part in (case.address.get("line1"), case.address.get("landmark")):
        for piece in (part or "").split(","):
            if len(piece.strip()) > 2:
                masked = re.sub(re.escape(piece.strip()), "[ADDRESS]", masked, flags=re.I)
    return re.sub(r"\d{4,}", "[NUMBER]", masked)


def may_contain_address(masked: str, asked: str) -> bool:
    """When in doubt the message stays on our side."""
    if asked in ("address", "landmark", "pincode"):
        return True
    return any(m.group().lower() not in AMBIGUOUS for m in ADDRESS_WORDS.finditer(masked))


def merge(rules: Reading, gemini: Reading) -> Reading:
    """Gemini decides what was meant. What the rules know for certain stays."""
    gemini.address = rules.address
    gemini.note = rules.note
    gemini.question = rules.question
    gemini.avoid_days = rules.avoid_days - {gemini.day}
    gemini.avoid_slots = rules.avoid_slots - {gemini.slot}
    gemini.opt_out = gemini.opt_out or rules.opt_out
    gemini.concession = gemini.concession or rules.concession
    gemini.lang = rules.lang or gemini.lang
    return gemini


def _question(memory: Memory) -> str:
    if memory.asked != "confirm":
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
