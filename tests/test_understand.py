"""What Gemini is allowed to see, and what its answer is allowed to change."""

from datetime import date

import pytest

from app import llm
from app.agent.chat import Case, Memory
from app.agent.reading import Reading
from app.agent.understand import merge, understand
from tests.conftest import TUESDAY

CASE = Case(
    awb="DLV1",
    reason="CUSTOMER_NOT_REACHABLE",
    name="Kavya Sharma",
    brand="Plum",
    item="Kurta",
    amount=749,
    prepaid=False,
    address={"line1": "108, Civil Lines", "city": "Mumbai", "pincode": "400013"},
)


class FakeGemini:
    """Remembers what it was shown and gives a prepared answer."""

    def __init__(self, answer: Reading | None = None):
        self.answer, self.seen = answer, []

    async def read(self, masked, question, now):
        self.seen.append(masked)
        return self.answer, llm.Usage("fake", ok=self.answer is not None)


@pytest.mark.parametrize(
    "text",
    [
        "blorp zindle my number is 98765 43210",
        "blorp zindle +91-9876543210 pe",
        "Kavya Sharma here, blorp zindle",
        "blorp zindle at 108, Civil Lines",
        "blorp zindle 400013",
    ],
)
async def test_gemini_never_sees_private_details(text):
    gemini = FakeGemini()
    await understand(text, CASE, Memory(), TUESDAY, gemini)
    for shown in gemini.seen:
        for secret in ("98765", "43210", "Kavya", "Sharma", "108", "Civil Lines", "400013"):
            assert secret not in shown


async def test_gemini_is_not_asked_during_an_address_question():
    gemini = FakeGemini()
    for asked in ("address", "landmark", "pincode"):
        await understand("blorp zindle", CASE, Memory(asked=asked), TUESDAY, gemini)
    assert gemini.seen == []


async def test_gemini_is_not_asked_when_the_phrase_lists_are_sure():
    gemini = FakeGemini()
    reading, usage = await understand("kal shaam ko bhej do", CASE, Memory(), TUESDAY, gemini)
    assert (reading.day, reading.slot) == (date(2026, 12, 23), "evening")
    assert gemini.seen == [] and usage is None


async def test_phrase_lists_stand_when_gemini_is_down():
    gemini = FakeGemini(None)
    reading, usage = await understand("blorp zindle", CASE, Memory(), TUESDAY, gemini)
    assert gemini.seen and reading.source != "gemini" and not usage.ok


def test_gemini_cannot_undo_a_stop_or_hide_a_discount_request():
    rules = Reading(opt_out=True, concession=True)
    merged = merge(rules, Reading(yes=True, source="gemini"))
    assert merged.opt_out and merged.concession


def test_unknown_answers_from_gemini_are_dropped():
    form = {"intents": ["refund_now", "deliver"], "day": "", "slot": "midnight", "language": "en"}
    reading = llm.to_reading(form)
    assert reading.wants == {"deliver"} and reading.slot is None and reading.day is None
