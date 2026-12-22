"""After STOP nothing goes out, whatever the TMS, the desk or a restart does."""

import asyncio
from datetime import timedelta

import pytest

from app import db
from tests.test_service import live_chat, texts

GOODBYE = "will not get any more messages"


async def test_a_retry_says_nothing_after_stop(world):
    awb = world.tms.add()
    world.tms.faults = ["500"] * 10  # the booking and the opt-out both fail at first
    cid, heard = await world.chat(awb, "tomorrow evening", "yes", "STOP")
    await world.retries()
    assert GOODBYE in heard[-1] and (await texts(cid))[-1] == heard[-1]
    assert world.tms.events(awb) == ["CUSTOMER_OPTED_OUT"]
    assert (await world.service.load(cid))["status"] == "opted_out"


async def test_the_desk_cannot_write_or_act_after_stop(world):
    first, second = await live_chat(world), await live_chat(world)
    await world.service.hear(first, "tomorrow evening")
    await world.service.hear(first, "yes")
    await world.service.hear(first, "STOP")
    for cid in (first, second):
        before = await texts(cid)
        body = {"date": "2026-12-23", "slot": "evening", "note": ""}
        written = await world.service.desk_action(cid, "reattempt", body, "ops")
        assert (written.status, written.code) == ("rejected", "OPTED_OUT")
        assert not await world.service.desk_reply(cid, "hello?", "ops")
        await world.service.take_over(cid, "ops")
        assert await texts(cid) == before
        assert (await world.service.load(cid))["status"] == "opted_out"


async def test_stop_holds_even_if_we_crash_before_the_tms_answers(world):
    cid = await live_chat(world)
    world.tms.gate = asyncio.Event()
    turn = asyncio.create_task(world.service.hear(cid, "STOP"))
    await asyncio.sleep(0.05)
    assert not await world.service.desk_reply(cid, "Shall we deliver tomorrow?", "ops")
    turn.cancel()
    world.tms.gate = None
    await world.crash()
    await world.retries()
    before = await texts(cid)
    world.now += timedelta(minutes=31)
    await world.service.nudge(cid)
    assert await texts(cid) == before
    awb = (await db.row("select awb from ndrs"))["awb"]
    assert world.tms.shipments[awb]["opted_out"]


@pytest.mark.parametrize("phone", ["9167021521", "+91 91670 21521"])
async def test_stop_in_one_chat_silences_a_turn_running_in_another(world, phone):
    a = await live_chat(world)
    customer = {"name": "Kavya Sharma", "phone": phone, "preferred_language": "en"}
    b = await live_chat(world, customer=customer)
    await world.service.hear(b, "tomorrow evening")
    world.tms.gate = asyncio.Event()
    turn = asyncio.create_task(world.service.hear(b, "yes"))
    await asyncio.sleep(0.05)
    before = await texts(b)
    stop = asyncio.create_task(world.service.hear(a, "STOP"))
    await asyncio.sleep(0.05)
    world.tms.gate.set()
    assert await turn is None and GOODBYE in await stop
    assert await texts(b) == before
    assert (await world.service.load(b))["status"] == "opted_out"
