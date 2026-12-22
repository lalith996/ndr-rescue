"""The part ops care about most: every rescue lands in the TMS once, and only once."""

import asyncio
from datetime import timedelta

import pytest

from app import db
from app.service import Outbox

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
        await Outbox(world.service, c, ndr).write("prepaid", {"mode": "prepaid"})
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
