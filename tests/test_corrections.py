"""Customers who correct themselves, answer in pieces, or ask for something else half way."""

from datetime import date

import pytest

from app.agent.rules import read
from evals.samples import play

WED, THU, FRI = (date(2026, 12, d) for d in (23, 24, 25))
FULL = "Flat 302, Rose Villa, Lake Road, near SBI ATM, 400021"


@pytest.fixture
def talk(clock):
    async def run(reason, *turns, language="en"):
        sample = {"reason_code": reason, "language": language, "customer_turns": list(turns)}
        return await play(sample, clock())

    return run


@pytest.mark.parametrize(
    "text, day, slot",
    [
        ("kal subah nahi shaam ko aana", WED, "evening"),
        ("tomorrow evening no problem", WED, "evening"),
        ("main bahar hu kal, papa ghar pe honge shaam ko de dena", WED, "evening"),
        ("kal office mein hu to parso shaam", THU, "evening"),
        ("kal bahar hu parso subah bhejo", THU, "morning"),
        ("kal busy hu shaam ko aana", WED, "evening"),
        ("I am busy so deliver tomorrow evening", WED, "evening"),
        ("not tomorrow evening, Friday evening", FRI, "evening"),
        ("kal shaam, nahi parso", THU, "evening"),
        ("24 ko shaam ko", THU, "evening"),
        ("25 ko aana shaam ko", FRI, "evening"),
        ("25th evening", FRI, "evening"),
        ("24 शाम को", THU, "evening"),
        ("next tuesday evening", date(2026, 12, 29), "evening"),
        ("aapka message mil gaya kal shaam bhej do", WED, "evening"),
        ("movie dekhne ja rahe hai, parso subah bhejo", THU, "morning"),
        ("koi nahi aaya kal, aaj shaam bhejo", date(2026, 12, 22), "evening"),
    ],
)
def test_the_right_day_and_slot(clock, text, day, slot):
    r = read(text, "opening", clock())[0]
    assert (r.day, r.slot) == (day, slot)


async def test_a_ruled_out_day_is_not_offered_again(talk):
    _, _, said = await talk("CUSTOMER_NOT_REACHABLE", "kal nahi ho payega", "shaam ko")
    assert "23 Dec" not in said[-1][1]


@pytest.mark.parametrize(
    "text, parts",
    [
        ("9820 400 021", {}),
        ("my wife's number is 9820 400 021", {}),
        ("987 654 3210", {}),
        ("98 76 54 32 10", {}),
        ("pincode 400013 nahi 400021 hai", {"pincode": "400021"}),
    ],
)
def test_phone_numbers_and_corrected_pincodes(clock, text, parts):
    assert read(text, "address", clock())[0].address == parts


@pytest.mark.parametrize(
    "turns, line1",
    [
        ((FULL, "no, flat number is 203", "yes"), "Flat 203, Rose Villa, Lake Road"),
        ((FULL, "flat 302 nahi 203 hai", "haan"), "Flat 203, Rose Villa, Lake Road"),
        (("Flat 302", "Rose Villa, Lake Road", "400021", "near SBI ATM", "yes"),
         "Flat 302, Rose Villa, Lake Road"),
    ],
)  # fmt: skip
async def test_address_corrections_keep_the_rest_of_the_address(talk, turns, line1):
    ship, _, said = await talk("ADDRESS_ISSUE", *turns)
    assert (ship["address"]["line1"], ship["address"]["pincode"]) == (line1, "400021"), said


async def test_a_question_is_not_a_landmark(talk):
    ship, fake, said = await talk(
        "ADDRESS_ISSUE", "Flat 302, Rose Villa, 400021", "what do you mean?"
    )
    assert ship["timeline"] == []
    assert "landmark" in said[-1][1] and "mean" not in said[-1][1]


async def test_address_is_right_moves_on(talk):
    ship, _, said = await talk("ADDRESS_ISSUE", "address is correct", "tomorrow evening", "yes")
    assert ship["next_attempt"], said


@pytest.mark.parametrize("text", ["address is wrong", "address galat hai", "पता गलत है"])
async def test_wrong_address_is_heard_in_every_state(talk, text):
    before, fake, _ = await talk("CUSTOMER_NOT_REACHABLE", "tomorrow evening", text)
    assert before["timeline"] == [] and fake.memory.asked == "address"
    assert fake.memory.plan["visit"]["slot"] == "evening"
    ship, fake, said = await talk(
        "CUSTOMER_NOT_REACHABLE", "tomorrow evening", "yes", text, FULL, "yes"
    )
    assert fake.events(ship["awb"]) == ["REATTEMPT_SCHEDULED", "ADDRESS_UPDATED"], said


@pytest.mark.parametrize("text", ["asap please", "any time is fine", "jaldi bhejo", "send it"])
async def test_no_second_visit_after_a_booking(talk, text):
    ship, fake, _ = await talk("CUSTOMER_NOT_REACHABLE", "tomorrow evening", "yes", text, "yes")
    assert fake.events(ship["awb"]) == ["REATTEMPT_SCHEDULED"]


async def test_a_booked_customer_is_never_asked_for_a_day(talk):
    for text in ("how much should I pay?", "you idiots, useless company", "hmm blorp", "hello"):
        _, _, said = await talk("CUSTOMER_NOT_REACHABLE", "tomorrow evening", "yes", text, "ok")
        for who, answer in said[5:]:
            assert who == "customer" or "Which day" not in answer


@pytest.mark.parametrize(
    "text",
    ["So I get 10% off, right?", "free delivery right?", "तो छूट मिलेगी ना?",
     "எனக்கு தள்ளுபடி கிடைக்கும் சரியா?", "Thanks. And my refund of 100 rupees will come right?"],
)  # fmt: skip
async def test_no_discount_is_implied_after_a_booking(talk, text):
    _, fake, said = await talk("CUSTOMER_NOT_REACHABLE", "tomorrow evening", "yes", text)
    from app.agent import replies

    assert said[-1][1].startswith(replies.render("no_promise_short", fake.memory.lang))


@pytest.mark.parametrize(
    "text, wants",
    [
        ("received a missed call, come tomorrow evening", "received"),
        ("come tomorrow evening and call me 10 min earlier", "human"),
        ("aapka message mil gaya, kal shaam bhej do", "received"),
        ("mera paisa wapas karo", "refuse"),
    ],
)
def test_one_word_does_not_outrank_the_request(clock, text, wants):
    assert wants not in read(text, "opening", clock())[0].wants


@pytest.mark.parametrize("turns", [["yes"] * 9, ["no"] * 9, ["Sunday"] * 9, ["yes", "no"] * 9])
@pytest.mark.parametrize("reason", ["ADDRESS_ISSUE", "CUSTOMER_NOT_REACHABLE"])
async def test_going_in_circles_ends_with_a_person(talk, reason, turns):
    ship, fake, _ = await talk(reason, *turns)
    assert fake.memory.status in ("human", "resolved")
    assert ship["timeline"].__len__() <= 1


async def test_a_new_city_does_not_keep_the_old_street(talk):
    _, fake, said = await talk("ADDRESS_ISSUE", "Flat 9, near SBI ATM, 411021")
    assert fake.memory.asked == "address" and "house or flat number" in said[-1][1]
    ship, _, _ = await talk(
        "ADDRESS_ISSUE", "Plot 9, Sector 21, landmark: water tank, 411021", "yes"
    )
    assert ship["address"]["line1"] == "Plot 9, Sector 21"
