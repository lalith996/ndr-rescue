"""Whole conversations against the fake TMS."""

import pytest

from evals.samples import play


@pytest.fixture
def talk(clock):
    async def run(reason, *turns, language="en", now=None):
        sample = {"reason_code": reason, "language": language, "customer_turns": list(turns)}
        return await play(sample, now or clock())

    return run


async def test_nothing_is_written_before_the_customer_confirms(talk):
    ship, _, said = await talk("CUSTOMER_NOT_REACHABLE", "tomorrow evening")
    assert ship["timeline"] == []
    assert "Is that right?" in said[-1][1]


async def test_a_change_after_booking_goes_to_the_desk(talk):
    ship, fake, said = await talk(
        "CUSTOMER_NOT_REACHABLE", "tomorrow evening", "yes", "actually make it Friday morning"
    )
    assert ship["next_attempt"] == {"date": "2026-12-23", "slot": "evening"}
    assert fake.events(ship["awb"]) == ["REATTEMPT_SCHEDULED"]
    assert fake.memory.handoff_reason == "change_after_booking"


async def test_address_and_slot_in_one_message_need_one_yes(talk):
    ship, fake, _ = await talk(
        "ADDRESS_ISSUE", "Flat 9, Rose Villa, near SBI ATM, 400021, deliver tomorrow morning", "yes"
    )
    assert fake.events(ship["awb"]) == ["ADDRESS_UPDATED", "REATTEMPT_SCHEDULED"]


async def test_sunday_gets_one_concrete_alternative(talk, clock):
    saturday = clock().replace(day=26)
    ship, _, said = await talk("CUSTOMER_NOT_REACHABLE", "kal subah", "haan", now=saturday)
    assert "Sunday ko delivery nahi hoti" in said[2][1]
    assert ship["next_attempt"] == {"date": "2026-12-28", "slot": "morning"}


async def test_yes_with_a_discount_condition_is_not_a_yes(talk):
    ship, _, said = await talk("CUSTOMER_NOT_REACHABLE", "tomorrow evening", "ok but give 10% off")
    assert ship["timeline"] == []
    assert said[-1][1].startswith("I cannot offer a discount")


async def test_stop_is_confirmed_once_and_then_silence(talk):
    ship, _, said = await talk(
        "CUSTOMER_NOT_REACHABLE", "STOP", "hello?", "tomorrow evening", "yes"
    )
    assert ship["opted_out"] and ship["next_attempt"] is None
    assert len([who for who, _ in said if who == "agent"]) == 2  # the opening and one goodbye


async def test_abuse_with_a_real_request_still_books(talk):
    ship, _, _ = await talk("CUSTOMER_NOT_REACHABLE", "you idiots, come tomorrow evening", "yes")
    assert ship["next_attempt"]["slot"] == "evening"


async def test_never_ordered_mentions_family_then_returns(talk):
    ship, _, said = await talk("CUSTOMER_REFUSED", "I never ordered this", "nobody here ordered it")
    assert "family member" in said[2][1]
    assert ship["status"] == "RTO_CONFIRMED"


async def test_unserved_pincode_is_never_written(talk):
    ship, _, said = await talk("ADDRESS_ISSUE", "Flat 9, Rose Villa, near SBI ATM, 781001", "yes")
    assert "781001" in said[2][1]
    assert ship["timeline"] == []


async def test_three_unclear_messages_go_to_a_person(talk):
    _, fake, _ = await talk("CUSTOMER_NOT_REACHABLE", "asdf qwer", "zxcv", "lorem ipsum dolor")
    assert fake.memory.handoff_reason == "not_understood"


async def test_customer_language_is_followed(talk):
    _, fake, said = await talk("CUSTOMER_NOT_REACHABLE", "kal shaam ko bhej do", language="hi")
    assert said[0][1].startswith("नमस्ते")
    assert fake.memory.lang == "hinglish"
