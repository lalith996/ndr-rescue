"""What if it breaks off right here? Lost connections, restarts and a silent TMS at every step.

The customer must hear the truth, the TMS must get each change once, and a STOP must hold.
"""

import asyncio
from datetime import timedelta

import psycopg
import pytest

from app import db
from app.service import Service
from tests.test_service import DESK_KEY, live_chat, pass_time, texts

BOOK = ("tomorrow evening", "yes")
WANTED = {"date": "2026-12-23", "slot": "evening"}
THURSDAY = {"date": "2026-12-24", "slot": "morning"}
ADDRESS = "Flat 302, Rose Villa, near SBI ATM, 400021"
DOWN = ["500"] * 5  # one write with all its tries
GOODBYE = "You will not get any more messages from us"


class Killed(BaseException):
    """The process is gone. Nothing may catch this and tidy up."""


async def break_off(monkeypatch, work, step: int, error: type) -> bool:
    """Run `work` and fail its database call number `step`. False if it never got that far."""
    real, calls, task = db.rows, 0, None

    async def rows(sql, *args):
        nonlocal calls
        if asyncio.current_task() is task:
            calls += 1
            if calls == step:
                raise error("connection lost")
        return await real(sql, *args)

    with monkeypatch.context() as patch:
        patch.setattr(db, "rows", rows)
        task = asyncio.create_task(work)
        try:
            await task
        except (Killed, psycopg.OperationalError):
            pass
    return calls >= step


async def say_again_if_lost(world, cid: str, text: str) -> None:
    """If it was never stored, the customer saw an error and sends it again."""
    stored = "select 1 from messages where conversation_id = %s and text = %s"
    if not await db.row(stored, cid, text):
        await world.service.hear(cid, text)


async def shipment(world, cid: str) -> dict:
    n = await db.row(
        "select awb from ndrs n join conversations c on c.ndr = n.id where c.id = %s", cid
    )
    return world.tms.shipments[n["awb"]]


async def events(world, cid: str) -> list[str]:
    return [e["event"] for e in (await shipment(world, cid))["timeline"]]


async def chat_ready_to_book(world, **ndr) -> str:
    cid = await live_chat(world, **ndr)
    await world.service.hear(cid, "tomorrow evening")
    return cid


# A break at every single step


@pytest.mark.parametrize("error", [psycopg.OperationalError, Killed])
async def test_a_yes_is_booked_once_wherever_it_breaks_off(world, monkeypatch, error):
    step, reached = 0, True
    while reached:
        step += 1
        cid = await chat_ready_to_book(world)
        reached = await break_off(monkeypatch, world.service.hear(cid, "yes"), step, error)
        if error is Killed:
            await world.crash()
        await world.retries()
        await say_again_if_lost(world, cid, "yes")
        assert await events(world, cid) == ["REATTEMPT_SCHEDULED"], step
        assert sum("is booked" in t for t in await texts(cid)) == 1, step
        c = await world.service.load(cid)
        assert (c["status"], c["memory"]["saving"], c["due_at"]) == ("resolved", False, None), step
    assert step > 10


@pytest.mark.parametrize("error", [psycopg.OperationalError, Killed])
async def test_a_plan_of_three_parts_is_finished_wherever_it_breaks_off(world, monkeypatch, error):
    step, reached = 0, True
    while reached:
        step += 1
        cid = await live_chat(world, reason="ADDRESS_ISSUE")
        await world.service.hear(cid, f"{ADDRESS}, deliver tomorrow evening, I will pay online")
        reached = await break_off(monkeypatch, world.service.hear(cid, "yes"), step, error)
        if error is Killed:
            await world.crash()
        await world.retries()
        await say_again_if_lost(world, cid, "yes")
        assert await events(world, cid) == [
            "ADDRESS_UPDATED", "PAYMENT_LINK_SENT", "REATTEMPT_SCHEDULED",
        ], step  # fmt: skip
        told = " ".join(await texts(cid))
        assert told.count("is booked") == 1 and told.count("https://pay.") == 1, step
        assert "keep ₹399 ready" not in told, step


@pytest.mark.parametrize("error", [psycopg.OperationalError, Killed])
async def test_a_stop_holds_wherever_it_breaks_off(world, monkeypatch, error):
    step, reached = 0, True
    while reached:
        step += 1
        phone = f"98{step:08d}"  # another person each time
        customer = {"name": "Kavya Sharma", "phone": phone, "preferred_language": "en"}
        first = await live_chat(world, customer=customer)
        other = await live_chat(world, customer=customer)
        reached = await break_off(monkeypatch, world.service.hear(first, "STOP"), step, error)
        if error is Killed:
            await world.crash()
        await world.retries()
        await say_again_if_lost(world, first, "STOP")
        assert (await shipment(world, first))["opted_out"], step
        said = [await texts(first), await texts(other)]
        for cid in (first, other):
            assert (await world.service.load(cid))["status"] == "opted_out", step
            await pass_time(world, cid, 60)
        assert [await texts(first), await texts(other)] == said, step
        assert len(said[0]) == 2 and len(said[1]) == 1, step
        world.now -= timedelta(minutes=120)


@pytest.mark.parametrize("error", [psycopg.OperationalError, Killed])
async def test_a_failed_delivery_is_contacted_wherever_it_breaks_off(world, monkeypatch, error):
    tenant = await world.service.tenant(DESK_KEY, "desk")
    step, reached = 0, True
    while reached:
        step += 1
        awb = world.tms.add()
        work = world.service.open(tenant, awb, "live")
        reached = await break_off(monkeypatch, work, step, error)
        if error is Killed:
            await world.crash()
        cid = (await world.service.open(tenant, awb, "live"))["id"]  # the feed asks again
        c = await world.service.load(cid)
        assert len(await texts(cid)) == 1 and c["due_at"] and cid in world.service.due, step


# STOP


async def test_stop_does_not_wait_behind_a_slow_write(world):
    cid = await chat_ready_to_book(world)
    world.tms.gate = asyncio.Event()
    turn = asyncio.create_task(world.service.hear(cid, "yes"))
    await asyncio.sleep(0.05)
    stop = asyncio.create_task(world.service.hear(cid, "STOP"))
    async with asyncio.timeout(2):  # while the write still hangs
        while (await world.service.load(cid))["status"] != "opted_out":
            await asyncio.sleep(0.01)
    world.tms.gate.set()
    assert await turn is None and GOODBYE in await stop
    await world.retries()
    assert GOODBYE in (await texts(cid))[-1]
    assert (await shipment(world, cid))["opted_out"]


async def test_a_restart_right_after_stop_forgets_nothing(world):
    cid = await chat_ready_to_book(world)
    world.tms.gate = asyncio.Event()
    turns = [asyncio.create_task(world.service.hear(cid, "yes"))]
    await asyncio.sleep(0.05)
    turns.append(asyncio.create_task(world.service.hear(cid, "STOP")))
    await asyncio.sleep(0.05)
    for turn in turns:
        turn.cancel()
    await asyncio.gather(*turns, return_exceptions=True)
    world.tms.gate = None
    await world.crash()
    world.now += timedelta(seconds=31)  # then we look if the booking landed after all
    await world.retries()
    assert await events(world, cid) == ["CUSTOMER_OPTED_OUT"]
    assert GOODBYE in (await texts(cid))[-1]


async def test_a_message_cut_off_by_a_shutdown_is_answered_after_it(world):
    """Our connections close under a running turn. That is no bug for a person to look at."""
    cid = await chat_ready_to_book(world)
    world.tms.gate = asyncio.Event()
    turn = asyncio.create_task(world.service.hear(cid, "yes"))
    await asyncio.sleep(0.05)
    await world.service.stop()
    world.tms.gate.set()
    await asyncio.gather(turn, return_exceptions=True)
    world.tms.gate = None
    await world.crash()
    await world.retries()
    assert (await world.service.load(cid))["status"] == "resolved"
    assert await events(world, cid) == ["REATTEMPT_SCHEDULED"]


async def test_a_second_stop_repairs_what_the_first_could_not_do(world):
    cid = await live_chat(world)
    await world.service.hear(cid, "STOP")
    await db.run("delete from writes")
    world.tms.replays.clear()
    (await shipment(world, cid))["opted_out"] = False
    assert await world.service.hear(cid, "STOP") is None  # but no second goodbye
    assert (await shipment(world, cid))["opted_out"]


async def test_stop_in_another_chat_cancels_a_booking_that_hangs(world):
    first, second = await live_chat(world), await chat_ready_to_book(world)
    world.tms.gate = asyncio.Event()
    turn = asyncio.create_task(world.service.hear(second, "yes"))
    await asyncio.sleep(0.05)
    stop = asyncio.create_task(world.service.hear(first, "STOP"))
    await asyncio.sleep(0.05)
    world.tms.faults = ["500"] * 10
    world.tms.gate.set()
    await asyncio.gather(turn, stop)
    world.tms.faults = []
    await world.retries()
    await world.crash()
    await world.retries()
    assert await events(world, second) == []
    write = await db.row("select status from writes where action = 'reattempt'")
    assert write["status"] == "cancelled"


async def test_stop_holds_against_the_desk_and_the_timers(world):
    first, second = await live_chat(world), await live_chat(world)
    stale = await world.service.load(second)
    await world.service.hear(first, "STOP")
    # A step that had read the chat just before the STOP came in must not bring it back.
    chat = await world.service.agent(stale)
    chat.m.status = "human"
    assert not await world.service._keep(stale, chat.m)
    assert not await world.service.desk_reply(second, "Hello", "ops")
    assert (await world.service.load(second))["status"] == "opted_out"


# The newest decision wins


@pytest.mark.parametrize("taken_over", [False, True])
@pytest.mark.parametrize(
    ("action", "body", "expected"),
    [
        ("rto", {"reason": "Desk"}, "RTO_CONFIRMED"),
        ("reattempt", {**THURSDAY, "note": ""}, "REATTEMPT_SCHEDULED"),
    ],
)
async def test_the_desk_beats_an_older_plan_even_while_the_tms_is_slow(
    world, taken_over, action, body, expected
):
    cid = await chat_ready_to_book(world)
    world.tms.faults = list(DOWN)
    async with world.before_any_retry():
        await world.service.hear(cid, "yes")
        if taken_over:
            await world.service.take_over(cid, "ops")
        world.tms.faults = list(DOWN)
        written = await world.service.desk_action(cid, action, body, "ops")
    assert written.status in ("pending", "done")
    await world.retries()
    assert await events(world, cid) == [expected]
    assert (await shipment(world, cid))["next_attempt"] == (THURSDAY if "date" in body else None)


@pytest.mark.parametrize(
    ("meanwhile", "expected"),
    [
        ("no, I don't want it anymore, send it back", []),
        ("cancel it", []),
        ("I did not order this", []),
        ("not tomorrow", []),
        ("the address is wrong", []),
        ("I already received it", []),
        ("please call before coming", ["REATTEMPT_SCHEDULED"]),
        ("ok thanks", ["REATTEMPT_SCHEDULED"]),
    ],
)
async def test_what_they_say_while_we_are_saving_counts(world, meanwhile, expected):
    cid = await chat_ready_to_book(world)
    world.tms.faults = list(DOWN)
    async with world.before_any_retry():
        await world.service.hear(cid, "yes")
        await world.service.hear(cid, meanwhile)
    await world.retries()
    assert await events(world, cid) == expected
    if not expected:
        assert "is booked" not in " ".join(await texts(cid))
    if "call before" in meanwhile:  # too late for the courier's note, so a person passes it on
        assert (await world.service.load(cid))["handoff_reason"] == "note_after_booking"


async def test_a_change_of_mind_we_cannot_check_goes_to_a_person(world):
    cid = await chat_ready_to_book(world)
    # The booking lands, but we do not hear about it, and reading the shipment fails as well.
    world.tms.faults, world.tms.read_faults = ["lost"] * 5000, ["ok"] + ["500"] * 5000
    await world.service.hear(cid, "yes")
    await world.service.hear(cid, "cancel it, I don't want it")
    world.tms.faults.clear()
    world.tms.read_faults.clear()
    await world.retries()
    c = await world.service.load(cid)
    assert (c["status"], c["handoff_reason"]) == ("human", "change_while_saving")
    assert c["memory"]["booked"] == WANTED  # the person who takes over can see that it landed
    assert "is booked" not in (await texts(cid))[-1]


async def test_a_slot_changed_in_time_is_the_only_one_booked(world):
    cid = await chat_ready_to_book(world)
    world.tms.faults = list(DOWN)
    async with world.before_any_retry():
        await world.service.hear(cid, "yes")
        await world.service.hear(cid, "no, make it Thursday morning")
        await world.service.hear(cid, "yes")
    await world.retries()
    assert await events(world, cid) == ["REATTEMPT_SCHEDULED"]
    assert (await shipment(world, cid))["next_attempt"] == THURSDAY


# Long outages


async def three_parts_with_the_tms_down(world) -> str:
    cid = await live_chat(world, reason="ADDRESS_ISSUE")
    await world.service.hear(cid, f"{ADDRESS}, deliver tomorrow evening, I will pay online")
    world.tms.faults = ["500"] * 5000
    await world.service.hear(cid, "yes")
    return cid


async def until_with_a_person(world, cid: str) -> None:
    world.now += timedelta(minutes=31)
    async with asyncio.timeout(3):
        while (await world.service.load(cid))["status"] != "human":
            await asyncio.sleep(0.01)


async def test_a_long_outage_loses_no_part_of_the_plan(world):
    cid = await three_parts_with_the_tms_down(world)
    await until_with_a_person(world, cid)
    world.tms.faults = []
    await world.retries()
    assert await events(world, cid) == [
        "ADDRESS_UPDATED", "PAYMENT_LINK_SENT", "REATTEMPT_SCHEDULED",
    ]  # fmt: skip
    c = await world.service.load(cid)
    assert (c["status"], c["handoff_reason"]) == ("resolved", None)  # nobody has to step in now


async def test_a_change_they_took_back_is_told_when_the_desk_has_left(world):
    cid = await chat_ready_to_book(world)
    world.tms.faults, world.tms.read_faults = ["lost"] * 5000, ["ok"] + ["500"] * 5000
    await world.service.hear(cid, "yes")
    await world.service.hear(cid, "no, send it back")
    c = await world.service.load(cid)
    assert (c["status"], c["handoff_reason"]) == ("human", "change_while_saving")
    await world.service.release(cid, "ops")
    world.tms.faults, world.tms.read_faults = [], []
    await world.retries()
    assert (await shipment(world, cid))["status"] == "REATTEMPT_SCHEDULED"
    assert "booked for" in (await texts(cid))[-1]


async def test_a_desk_booking_replaces_only_the_visit(world):
    cid = await three_parts_with_the_tms_down(world)
    async with world.before_any_retry():
        world.tms.faults = []
        await world.service.desk_action(cid, "reattempt", {**THURSDAY, "note": ""}, "ops")
    await world.retries()
    assert await events(world, cid) == [
        "ADDRESS_UPDATED", "PAYMENT_LINK_SENT", "REATTEMPT_SCHEDULED",
    ]  # fmt: skip
    assert (await shipment(world, cid))["next_attempt"] == THURSDAY
    assert "keep ₹399 ready" not in " ".join(await texts(cid))


async def test_a_later_write_in_the_same_outage_reaches_a_person_too(world):
    cid = await live_chat(world)
    for turn in BOOK:
        await world.service.hear(cid, turn)
    world.tms.faults = ["500"] * 5000
    await world.service.hear(cid, f"my address is {ADDRESS}")
    await world.service.hear(cid, "yes")
    await until_with_a_person(world, cid)
    await world.service.release(cid, "ops")
    await world.service.hear(cid, "I will pay online")
    await world.service.hear(cid, "yes")
    await until_with_a_person(world, cid)
    world.tms.faults = []


# Whoever learns how a write ended passes it on


async def test_a_booking_found_by_the_desk_is_told_to_the_customer(world):
    cid = await chat_ready_to_book(world)
    ship = await shipment(world, cid)
    world.tms.faults = list(DOWN)
    await world.service.hear(cid, "yes")
    ship.update(status="REATTEMPT_SCHEDULED", next_attempt=WANTED)  # it had landed after all
    written = await world.service.desk_action(cid, "reattempt", {**THURSDAY, "note": ""}, "ops")
    assert (written.status, written.code) == ("rejected", "ALREADY_BOOKED")
    assert "is booked" in (await texts(cid))[-1]
    assert (await world.service.load(cid))["status"] == "resolved"


async def test_a_desk_booking_the_tms_refuses_later_comes_back_to_the_desk(world):
    cid = await live_chat(world)
    world.tms.faults = ["500"] * 5000
    today = {"date": "2026-12-22", "slot": "evening", "note": ""}
    written = await world.service.desk_action(cid, "reattempt", today, "ops")
    assert written.status == "pending"
    world.now = world.now.replace(hour=21)
    world.tms.faults = []
    await world.retries()
    c = await world.service.load(cid)
    assert (c["status"], c["handoff_reason"]) == ("human", "tms_said_bad_date")


async def test_an_old_answer_does_not_undo_what_the_console_shows(world):
    cid = await live_chat(world)
    world.tms.faults, world.tms.read_faults = ["lost"] * 5, ["500"] * 5
    link = await world.service.desk_action(cid, "prepaid", {"mode": "prepaid"}, "ops")
    assert link.status == "pending"
    await world.service.desk_action(cid, "reattempt", {**THURSDAY, "note": ""}, "ops")
    await world.retries()
    n = await db.row("select tms_status, next_attempt, payment_mode from ndrs")
    assert (n["tms_status"], n["next_attempt"]) == ("REATTEMPT_SCHEDULED", THURSDAY)
    assert n["payment_mode"] == "PREPAID_PENDING"


async def test_starting_again_does_not_undo_what_the_console_shows(world, monkeypatch):
    awb = world.tms.add()
    cid, _ = await world.chat(awb)
    save = Service.save_ndr

    async def slowly(*args):
        await asyncio.sleep(0.1)
        return await save(*args)

    monkeypatch.setattr(Service, "save_ndr", slowly)
    again = asyncio.create_task(world.chat(awb))
    await asyncio.sleep(0.03)
    await world.service.desk_action(cid, "reattempt", {**WANTED, "note": ""}, "ops")
    await again
    assert (await db.row("select tms_status from ndrs"))["tms_status"] == "REATTEMPT_SCHEDULED"


async def test_a_payment_link_and_cash_are_never_asked_for_together(world):
    cid = await live_chat(world)
    await world.service.take_over(cid, "ops")
    world.tms.faults = ["500"] * 10
    await world.service.desk_action(cid, "prepaid", {"mode": "prepaid"}, "ops")
    await world.service.desk_action(cid, "reattempt", {**THURSDAY, "note": ""}, "ops")
    await world.retries()
    told = " ".join(await texts(cid))
    assert "https://pay." in told and "is booked" in told and "ready" not in told


async def test_the_desk_pressing_twice_is_one_message(world):
    cid = await live_chat(world)
    for _ in range(2):
        written = await world.service.desk_action(cid, "rto", {"reason": "Desk"}, "ops")
        assert written.status == "done"
    assert await events(world, cid) == ["RTO_CONFIRMED"]
    assert len(await texts(cid)) == 2  # the opening and one confirmation


async def test_no_second_offer_to_pay_online_after_the_desk_sent_the_link(world):
    cid = await live_chat(world, reason="COD_NOT_READY")
    await world.service.desk_action(cid, "prepaid", {"mode": "prepaid"}, "ops")
    assert "pay" not in (await world.service.hear(cid, "hello?")).lower()


async def test_a_booking_that_lands_after_stop_still_shows_in_the_console(world):
    cid = await chat_ready_to_book(world)
    world.tms.gate = asyncio.Event()
    turn = asyncio.create_task(world.service.hear(cid, "yes"))
    await asyncio.sleep(0.5)  # a cold database takes a moment to get there
    stop = asyncio.create_task(world.service.hear(cid, "STOP"))
    await asyncio.sleep(0.05)
    world.tms.faults, world.tms.read_faults = ["lost"] * 5, ["500"] * 5  # it lands unheard
    world.tms.gate.set()
    await asyncio.gather(turn, stop)
    await world.retries()
    n = await db.row("select tms_status, next_attempt from ndrs")
    assert (n["tms_status"], n["next_attempt"]) == ("REATTEMPT_SCHEDULED", WANTED)
    assert GOODBYE in (await texts(cid))[-1]
