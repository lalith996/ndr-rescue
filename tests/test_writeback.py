"""The part ops care about most: every rescue lands in the TMS once, and only once."""

import asyncio
from datetime import timedelta

import psycopg
import pytest

from app import db
from app.agent.chat import Memory
from app.outbox import Outbox

BOOK = ("tomorrow evening", "yes")
WANTED = {"date": "2026-12-23", "slot": "evening"}


@pytest.mark.parametrize("fault", ["lost", "500", "500_after", "429"])
async def test_one_bad_response_still_books_once(world, fault):
    awb = world.tms.add()
    world.tms.faults = [fault]
    _, heard = await world.chat(awb, *BOOK)
    assert "booked" in heard[-1]
    assert world.tms.shipments[awb]["next_attempt"] == WANTED
    assert world.tms.events(awb) == ["REATTEMPT_SCHEDULED"]


async def test_every_response_lost_is_found_by_reading_back(world):
    awb = world.tms.add()
    world.tms.faults = ["lost"] * 5
    cid, heard = await world.chat(awb, *BOOK)
    assert "booked" in heard[-1]
    assert world.tms.events(awb) == ["REATTEMPT_SCHEDULED"]
    write = await db.row("select detail from events where kind = 'tms_write'")
    assert write["detail"]["tries"][-1] == "found it on read-back"


async def test_tms_down_is_finished_later_with_the_same_key(world):
    awb = world.tms.add()
    world.tms.faults = ["500"] * 7
    cid, heard = await world.chat(awb, *BOOK)
    assert "booked" not in heard[-1]  # never claims a booking the TMS has not confirmed
    for _ in range(100):
        await asyncio.sleep(0.01)
        if world.tms.shipments[awb]["next_attempt"]:
            break
    await asyncio.sleep(0.05)
    assert world.tms.events(awb) == ["REATTEMPT_SCHEDULED"]
    keys = {key for method, path, key in world.tms.requests if path.endswith("/reattempt")}
    assert len(keys) == 1
    last = await db.row("select text from messages order by id desc limit 1")
    assert "booked" in last["text"]


async def test_restart_finishes_a_pending_write(world):
    awb = world.tms.add()
    world.tms.faults = ["500"] * 5
    cid, _ = await world.chat(awb, *BOOK)
    await world.service.stop()
    world.service.clients.clear()
    world.tms.faults = []
    await world.service.start()
    await asyncio.sleep(0.2)
    assert world.tms.events(awb) == ["REATTEMPT_SCHEDULED"]
    assert (await world.service.load(cid))["status"] == "resolved"


async def test_two_yes_at_the_same_time_book_once(world):
    awb = world.tms.add()
    cid, _ = await world.chat(awb, "tomorrow evening")
    await asyncio.gather(*(world.say(cid, "yes") for _ in range(4)))
    assert world.tms.events(awb) == ["REATTEMPT_SCHEDULED"]


async def test_nobody_can_book_a_second_slot(world):
    awb = world.tms.add()
    cid, _ = await world.chat(awb, *BOOK)
    body = {"date": "2026-12-24", "slot": "morning", "note": ""}
    written = await world.service.desk_action(cid, "reattempt", body, "ops")
    assert (written.status, written.code) == ("rejected", "ALREADY_BOOKED")
    assert world.tms.events(awb) == ["REATTEMPT_SCHEDULED"]


async def test_same_ndr_id_in_two_tenants_does_not_share_a_key(world):
    awb = world.tms.add()
    for tenant_key in ("key-a", "key-b"):
        tenant = await world.service.tenant(tenant_key, "eval")
        c = await world.service.open(tenant, awb, "eval")
        ndr = await db.row("select * from ndrs where id = %s", c["ndr"])
        await Outbox(world.service, c, ndr, Memory()).send([("prepaid", {"mode": "prepaid"})])
    keys = {k for _, path, k in world.tms.requests if path.endswith("/payment-mode")}
    assert len(keys) == 2


async def test_prepaid_link_reaches_the_customer(world):
    awb = world.tms.add("COD_NOT_READY")
    _, heard = await world.chat(awb, "yes I will pay online", "yes")
    assert f"https://pay.dellivery.example/{awb}" in " ".join(heard)
    assert world.tms.events(awb)[0] == "PAYMENT_LINK_SENT"


async def test_midnight_between_offer_and_yes(world):
    awb = world.tms.add()
    cid, _ = await world.chat(awb, "today evening")
    world.now += timedelta(hours=14)  # 01:00 on Wednesday
    answer = (await world.say(cid, "yes"))[0]
    assert "booked" not in answer
    await world.say(cid, "yes")
    assert world.tms.events(awb) == ["REATTEMPT_SCHEDULED"]
    assert world.tms.shipments[awb]["next_attempt"]["date"] >= "2026-12-23"


# What happens around a slow or broken TMS

ADDRESS_A = "Flat 302, Rose Villa, near SBI ATM, 400021"
ADDRESS_B = "Flat 9, Lake Road, near City Mall, 560038"
DOWN = ["500"] * 5  # one write with all its tries


async def said_last(cid: str) -> str:
    return (await db.row(
        "select text from messages where conversation_id = %s and sender = 'agent' order by id desc",
        cid,
    ))["text"]  # fmt: skip


async def test_changing_an_address_back_is_a_third_write(world):
    awb = world.tms.add("ADDRESS_ISSUE")
    await world.chat(awb, ADDRESS_A, "yes", ADDRESS_B, "yes", ADDRESS_A, "yes")
    assert world.tms.events(awb) == ["ADDRESS_UPDATED"] * 3
    assert world.tms.shipments[awb]["address"]["pincode"] == "400021"


async def test_a_new_landmark_that_never_landed_is_not_called_saved(world):
    awb = world.tms.add("ADDRESS_ISSUE", courier_remark="Landmark missing")
    world.tms.faults = list(DOWN)
    cid, heard = await world.chat(awb, "near SBI ATM", "yes")
    assert "updated" not in heard[-1]
    await world.retries()
    assert world.tms.shipments[awb]["address"]["landmark"] == "SBI ATM"
    assert world.tms.events(awb) == ["ADDRESS_UPDATED"]


@pytest.mark.parametrize("meanwhile", ["you idiots, useless company", "ok", "hello?"])
async def test_a_confirmed_booking_survives_what_the_customer_says_next(world, meanwhile):
    awb = world.tms.add()
    world.tms.faults = list(DOWN)
    cid, _ = await world.chat(awb, *BOOK, meanwhile)
    await world.retries()
    assert world.tms.shipments[awb]["next_attempt"] == WANTED
    assert world.tms.events(awb) == ["REATTEMPT_SCHEDULED"]
    # Either order is fine: the retry may finish before or after their next message.
    said = await db.rows("select text from messages where conversation_id = %s", cid)
    assert sum("Done ✅" in m["text"] for m in said) == 1
    assert (await world.service.load(cid))["outcome"] == "reattempt"


async def test_asking_for_a_person_while_saving_still_gets_a_person(world):
    awb = world.tms.add()
    world.tms.faults = list(DOWN)
    cid, _ = await world.chat(awb, *BOOK, "I want to talk to a person")
    await world.retries()
    assert world.tms.shipments[awb]["next_attempt"] == WANTED
    assert (await world.service.load(cid))["status"] == "human"


async def test_a_return_by_the_desk_replaces_an_unfinished_booking(world, monkeypatch):
    awb = world.tms.add()
    # No retry in the background before the crash: it could book just before the desk acts.
    monkeypatch.setattr(world.service, "finish_later", lambda cid: None)
    world.tms.faults = list(DOWN)
    cid, _ = await world.chat(awb, *BOOK)
    await world.service.desk_action(cid, "rto", {"reason": "Desk"}, "ops")
    await world.crash()
    await world.retries()
    assert world.tms.events(awb) == ["RTO_CONFIRMED"]
    body = {**WANTED, "note": ""}
    assert (await world.service.desk_action(cid, "reattempt", body, "ops")).code == "RETURNED"


async def test_the_desk_can_book_when_the_first_try_never_landed(world):
    awb = world.tms.add()
    world.tms.faults = ["500"] * 500
    cid, _ = await world.chat(awb, *BOOK)
    world.now += timedelta(minutes=31)
    for _ in range(200):
        await asyncio.sleep(0.01)
        if (await world.service.load(cid))["handoff_reason"] == "tms_down":
            break
    world.tms.faults = []
    body = {"date": "2026-12-24", "slot": "morning", "note": ""}
    written = await world.service.desk_action(cid, "reattempt", body, "ops")
    await world.retries()
    booked = [e for e in world.tms.events(awb) if e == "REATTEMPT_SCHEDULED"]
    # Either the desk's slot went in, or the customer's own slot landed first. Never both.
    assert len(booked) == 1
    assert written.status == "done" or written.code == "ALREADY_BOOKED"


async def test_a_failed_write_after_a_booking_reaches_the_desk(world):
    awb = world.tms.add()
    cid, _ = await world.chat(awb, *BOOK)
    world.tms.faults = ["500"] * 500
    await world.say(cid, f"my address is {ADDRESS_A}")
    await world.say(cid, "yes")
    world.now += timedelta(minutes=31)
    for _ in range(200):
        await asyncio.sleep(0.01)
        if (await world.service.load(cid))["status"] == "human":
            break
    c = await world.service.load(cid)
    assert (c["status"], c["handoff_reason"]) == ("human", "tms_down")
    world.tms.faults = []
    await world.retries()  # and we never stop trying
    assert world.tms.shipments[awb]["address"]["pincode"] == "400021"


async def test_starting_over_does_not_let_the_old_chat_book(world):
    awb = world.tms.add()
    world.tms.faults = list(DOWN) * 20  # down until the second chat has a plan
    await world.chat(awb, *BOOK)
    cid, _ = await world.chat(awb, "day after tomorrow morning")
    world.tms.faults.clear()
    await world.say(cid, "yes")
    await world.retries()
    assert world.tms.events(awb) == ["REATTEMPT_SCHEDULED"]
    assert world.tms.shipments[awb]["next_attempt"]["date"] == "2026-12-24"


async def test_someone_else_booked_in_the_tms_meanwhile(world):
    awb = world.tms.add()
    cid, _ = await world.chat(awb, "tomorrow evening")
    theirs = {"date": "2026-12-24", "slot": "morning"}
    world.tms.shipments[awb].update(status="REATTEMPT_SCHEDULED", next_attempt=theirs)
    answer = (await world.say(cid, "yes"))[0]
    assert "24 Dec" in answer
    assert world.tms.shipments[awb]["next_attempt"] == theirs
    assert (await world.service.load(cid))["status"] == "human"


async def test_the_slot_can_be_over_by_the_time_they_say_yes(world):
    awb = world.tms.add()
    world.now = world.now.replace(hour=17)
    cid, _ = await world.chat(awb, "today evening")
    world.now = world.now.replace(hour=20, minute=30)
    assert "booked" not in (await world.say(cid, "yes"))[0]
    await world.say(cid, "yes")
    assert world.tms.shipments[awb]["next_attempt"] == WANTED


async def test_a_crash_in_the_middle_finishes_everything_they_agreed_to(world):
    awb = world.tms.add("ADDRESS_ISSUE")
    cid, _ = await world.chat(awb, f"{ADDRESS_A}, deliver tomorrow evening")
    world.tms.gate = asyncio.Event()
    turn = asyncio.create_task(world.service.hear(cid, "yes"))
    await asyncio.sleep(0.05)
    turn.cancel()
    world.tms.gate = None
    await world.crash()
    await world.retries()
    assert world.tms.events(awb) == ["ADDRESS_UPDATED", "REATTEMPT_SCHEDULED"]
    assert "booked" in await said_last(cid)


async def test_one_lost_database_connection_does_not_end_the_retries(world, monkeypatch):
    awb = world.tms.add()
    world.tms.faults = list(DOWN)
    load, broken = world.service.load, [True]

    async def flaky(cid):
        if world.service.finishing and broken:
            broken.pop()
            raise psycopg.OperationalError("connection lost")
        return await load(cid)

    monkeypatch.setattr(world.service, "load", flaky)
    await world.chat(awb, *BOOK)
    await world.retries()
    assert not broken and world.tms.shipments[awb]["next_attempt"] == WANTED


async def test_a_booked_chat_is_never_asked_for_a_day_again(world):
    awb = world.tms.add()
    turns = (*BOOK, "you idiots, useless company", "hello, are you there", "ok")
    cid, heard = await world.chat(awb, *turns)
    assert not any("Which day" in text for text in heard[3:])
    await world.service.desk_reply(cid, "Hi, anything else?", "ops")
    await world.service.release(cid, "ops")
    c = await world.service.load(cid)
    assert (c["status"], c["due_at"]) == ("resolved", None)
