"""The part ops care about most: every rescue lands in the TMS once, and only once."""

import asyncio
from datetime import timedelta
from itertools import accumulate

import httpx
import psycopg
import pytest

from app import db, service
from app.agent.chat import Chat, Memory
from app.main import app
from app.outbox import LANDS_WITHIN, Outbox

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


# The test hook answers when the write is finished


async def test_the_hook_waits_for_a_write_that_needed_a_retry(world):
    awb = world.tms.add()
    cid, _ = await world.chat(awb, "tomorrow evening")
    world.service.finish_within = 3
    world.tms.faults = DOWN * 2
    said = await world.say(cid, "yes")
    # Whoever reads the shipment right after this answer sees the booking.
    assert world.tms.events(awb) == ["REATTEMPT_SCHEDULED"]
    assert len(said) == 2 and "booked" in said[1]
    assert (await world.service.load(cid))["status"] == "resolved"


async def test_the_hook_does_not_wait_for_ever(world):
    awb = world.tms.add()
    cid, _ = await world.chat(awb, "tomorrow evening")
    world.service.finish_within = 0.2
    world.tms.faults = ["500"] * 5000
    said = await world.say(cid, "yes")
    assert len(said) == 1 and "booked" not in said[0]
    world.tms.faults = []
    await world.retries()
    assert world.tms.events(awb) == ["REATTEMPT_SCHEDULED"]


async def test_the_hook_waits_for_an_opt_out_too(world):
    awb = world.tms.add()
    cid, _ = await world.chat(awb)
    world.service.finish_within = 3
    world.tms.faults = DOWN
    said = await world.say(cid, "STOP")
    assert len(said) == 1 and world.tms.shipments[awb]["opted_out"]


async def test_a_pincode_we_could_not_check_is_not_called_fine(world):
    awb = world.tms.add("ADDRESS_ISSUE")
    cid, _ = await world.chat(awb)
    world.tms.read_faults = ["500"] * 5
    said = await world.say(cid, ADDRESS_A)
    assert "could not check yet if we deliver to 400021" in " ".join(said)
    checked = await db.row(
        "select detail from events where conversation_id = %s and kind = 'pincode_checked'", cid
    )
    assert checked["detail"]["result"] == "unknown"
    await world.say(cid, "yes")  # the TMS checks it again with the address
    assert world.tms.events(awb) == ["ADDRESS_UPDATED"]


async def test_the_hook_does_not_wait_when_all_is_done(world, monkeypatch):
    awb = world.tms.add()
    cid, _ = await world.chat(awb, "tomorrow evening")
    world.service.finish_within = 60
    # The timer that would come back to this write is still running after it has landed.
    monkeypatch.setattr(world.service, "_finish_later", lambda _: asyncio.sleep(60))
    async with asyncio.timeout(2):
        said = await world.say(cid, "yes")
    assert len(said) == 1 and world.tms.events(awb) == ["REATTEMPT_SCHEDULED"]


async def test_stop_while_we_look_at_the_parcel_books_nothing(world):
    """The TMS is slow, nothing is sent yet, and the customer has had enough."""
    awb = world.tms.add()
    cid, _ = await world.chat(awb, "tomorrow evening")
    world.tms.read_gate = asyncio.Event()
    yes = asyncio.create_task(world.service.hear(cid, "yes"))
    await asyncio.sleep(0.05)
    stop = asyncio.create_task(world.service.hear(cid, "STOP"))
    await asyncio.sleep(0.05)
    world.tms.read_gate.set()
    await asyncio.gather(yes, stop)
    await world.retries()
    assert world.tms.events(awb) == ["CUSTOMER_OPTED_OUT"]


async def test_stop_between_two_tries_books_nothing(world):
    awb = world.tms.add()
    cid, _ = await world.chat(awb, "tomorrow evening")
    real, stops = world.tms.handle_async_request, []

    async def handle(request):
        if request.url.path.endswith("/reattempt") and not stops:
            stops.append(asyncio.create_task(world.service.hear(cid, "STOP")))
            await asyncio.sleep(0.05)
            return httpx.Response(500, json={})
        return await real(request)

    world.tms.handle_async_request = handle
    await world.service.hear(cid, "yes")
    await asyncio.gather(*stops)
    await world.retries()
    assert world.tms.events(awb) == ["CUSTOMER_OPTED_OUT"]


async def test_a_message_that_broke_off_comes_before_the_next_one(world, monkeypatch):
    """ "No, make it Thursday morning" got lost in a database error. Then they write "yes"."""
    awb = world.tms.add()
    cid, _ = await world.chat(awb, "tomorrow evening")
    answer = world.service._answer

    async def broken(*_):
        raise psycopg.OperationalError("connection lost")

    async with world.before_any_retry():
        monkeypatch.setattr(world.service, "_answer", broken)
        with pytest.raises(psycopg.OperationalError):
            await world.service.hear(cid, "no, make it Thursday morning")
        monkeypatch.setattr(world.service, "_answer", answer)
        said = await world.say(cid, "yes")
    assert "Thursday" in said[0] and "booked for Thursday" in said[1]
    assert world.tms.shipments[awb]["next_attempt"] == {"date": "2026-12-24", "slot": "morning"}


def no_answer(world, ending: str, times: int = 5) -> list[httpx.Request]:
    """The first tries get no answer. The TMS may still be working on them, so a test can let one
    of them land later."""
    real, late = world.tms.handle_async_request, []

    async def handle(request):
        if request.url.path.endswith(ending) and len(late) < times:
            late.append(request)
            raise httpx.ReadTimeout("no answer", request=request)
        return await real(request)

    world.tms.handle_async_request = handle
    return late


async def change_of_mind(
    world, reason: str, ending: str, *turns: str, lands: bool, before: tuple = ()
) -> str:
    """Nothing comes back for the first wish, then they want something else. Returns the AWB."""
    awb = world.tms.add(reason)
    cid, _ = await world.chat(awb, *before)
    events = world.tms.events(awb)
    late = no_answer(world, ending)
    async with world.before_any_retry():
        for text in turns:
            await world.say(cid, text)
        assert world.tms.events(awb) == events  # the new wish waits for the old one
        if lands:
            await world.tms.handle_async_request(late[0])
    world.now += timedelta(seconds=31)
    await world.retries()
    return awb


async def last_words(awb: str) -> str:
    said = await db.rows(
        """select m.text from messages m join conversations c on c.id = m.conversation_id
           join ndrs n on n.id = c.ndr where n.awb = %s and m.sender = 'agent' order by m.id""",
        awb,
    )
    return said[-1]["text"]


THURSDAY_INSTEAD = (*BOOK, "no, make it Thursday morning", "yes")


async def test_a_booking_that_lands_late_is_not_booked_twice(world):
    """Every try for Wednesday timed out, and they want Thursday now. The TMS may still be working
    on Wednesday, so we give it half a minute and look again before we send Thursday."""
    awb = await change_of_mind(
        world, "CUSTOMER_NOT_REACHABLE", "/reattempt", *THURSDAY_INSTEAD, lands=True
    )
    assert world.tms.events(awb) == ["REATTEMPT_SCHEDULED"]
    assert world.tms.shipments[awb]["next_attempt"]["date"] == "2026-12-23"
    assert "booked for tomorrow (Wednesday, 23 Dec)" in await last_words(awb)


async def test_if_the_old_booking_never_lands_the_new_one_goes_out(world):
    awb = await change_of_mind(
        world, "CUSTOMER_NOT_REACHABLE", "/reattempt", *THURSDAY_INSTEAD, lands=False
    )
    assert world.tms.shipments[awb]["next_attempt"] == {"date": "2026-12-24", "slot": "morning"}


WANTS_IT_AFTER_ALL = ("I don't want it, send it back", "yes", "no wait, I want it, deliver tomorrow evening", "yes")  # fmt: skip


async def test_no_delivery_is_promised_on_a_parcel_that_goes_back(world):
    """The return went through after all. Then "booked for tomorrow" would be a lie."""
    awb = await change_of_mind(
        world, "CUSTOMER_NOT_REACHABLE", "/rto", *WANTS_IT_AFTER_ALL, lands=True
    )
    assert world.tms.events(awb) == ["RTO_CONFIRMED"]
    assert "A person will reply" in await last_words(awb)


async def test_the_delivery_goes_out_if_the_return_never_lands(world):
    awb = await change_of_mind(
        world, "CUSTOMER_NOT_REACHABLE", "/rto", *WANTS_IT_AFTER_ALL, lands=False
    )
    assert world.tms.events(awb) == ["REATTEMPT_SCHEDULED"]


async def test_the_newest_address_is_the_last_one_the_tms_gets(world):
    turns = (ADDRESS_A, "yes", ADDRESS_B, "yes")
    awb = await change_of_mind(world, "ADDRESS_ISSUE", "/address", *turns, lands=True)
    assert world.tms.shipments[awb]["address"]["pincode"] == "560038"
    assert "address is updated" in await last_words(awb)


async def state(awb: str) -> tuple[str, str | None]:
    c = await db.row(
        "select status, handoff_reason from conversations c join ndrs n on n.id = c.ndr where awb = %s",
        awb,
    )
    return c["status"], c["handoff_reason"]


SEND_BACK = ("I don't want it, send it back", "yes")
BY_HAND = ("human", "landed_late")


@pytest.mark.parametrize(
    "reason, ending, turns, landed",
    [
        # No new write follows, because the delivery was booked before
        ("CUSTOMER_NOT_REACHABLE", "/rto", ("no wait, I want it, please deliver", "ok thanks"), "RTO_CONFIRMED"),
        # No payment link and no "address is updated" on a parcel that goes back
        ("CUSTOMER_REFUSED", "/rto", ("no wait, I want it, I will pay online, deliver tomorrow evening", "yes"), "RTO_CONFIRMED"),
        ("CUSTOMER_REFUSED", "/rto", (f"no wait, I want it. deliver tomorrow evening to {ADDRESS_B}", "yes"), "RTO_CONFIRMED"),
    ],
)  # fmt: skip
async def test_a_return_that_lands_late_goes_to_a_person(world, reason, ending, turns, landed):
    before = BOOK if turns[-1] == "ok thanks" else ()
    turns = (*SEND_BACK, *turns)
    awb = await change_of_mind(world, reason, ending, *turns, lands=True, before=before)
    assert world.tms.events(awb)[-1] == landed
    assert "PAYMENT_LINK_SENT" not in world.tms.events(awb)
    assert await state(awb) == BY_HAND
    assert "went through after all" in await last_words(awb)


async def test_nothing_is_booked_to_an_address_they_took_back(world):
    turns = (f"my address is {ADDRESS_A}", "yes", "no", "right address", "tomorrow evening", "yes")
    awb = await change_of_mind(world, "CUSTOMER_NOT_REACHABLE", "/address", *turns, lands=True)
    assert "REATTEMPT_SCHEDULED" not in world.tms.events(awb)
    assert await state(awb) == BY_HAND


async def test_no_cash_is_asked_for_when_the_online_switch_lands_late(world):
    turns = ("I will pay online, deliver tomorrow evening", "yes", "no, I will pay cash", "yes")
    awb = await change_of_mind(world, "COD_NOT_READY", "/payment-mode", *turns, lands=True)
    assert await state(awb) == BY_HAND
    assert "399" not in await last_words(awb)


async def test_back_to_the_first_address_is_a_third_write(world):
    """A is saved, B gets no answer, then A again. B may still land, so A has to go out once more."""
    turns = (ADDRESS_B, "yes", ADDRESS_A, "yes")
    awb = await change_of_mind(
        world, "ADDRESS_ISSUE", "/address", *turns, lands=True, before=(ADDRESS_A, "yes")
    )
    assert world.tms.shipments[awb]["address"]["pincode"] == "400021"
    assert "address is updated" in await last_words(awb)


async def test_they_hear_about_a_booking_they_wanted_to_wait_with(world):
    turns = (*BOOK, "wait, don't book it yet")
    awb = await change_of_mind(world, "CUSTOMER_NOT_REACHABLE", "/reattempt", *turns, lands=True)
    assert "booked for tomorrow (Wednesday, 23 Dec)" in await last_words(awb)
    assert await state(awb) == ("resolved", None)


async def test_a_slot_that_closed_while_we_tried_is_not_booked_twice(world):
    """Today's evening closes between the "yes" and the retry, so we offer tomorrow. Then today's
    booking lands."""
    world.now = world.now.replace(hour=19, minute=59, second=57)
    awb = world.tms.add()
    cid, _ = await world.chat(awb, "today evening")
    late = no_answer(world, "/reattempt")
    async with world.before_any_retry():
        await world.say(cid, "yes")
        world.now += timedelta(seconds=5)
    while (await db.row("select status from writes"))["status"] == "pending":
        await asyncio.sleep(0.01)
    async with world.before_any_retry():
        await world.say(cid, "yes")
        await world.tms.handle_async_request(late[0])
    world.now += timedelta(seconds=31)
    await world.retries()
    assert world.tms.events(awb) == ["REATTEMPT_SCHEDULED"]
    assert await state(awb) == ("human", "booked_elsewhere")


async def test_after_a_restart_we_still_look_if_the_old_request_landed(world):
    awb = world.tms.add()
    cid, _ = await world.chat(awb, *BOOK)
    late = no_answer(world, "/rto")
    async with world.before_any_retry():
        for text in (*SEND_BACK, "no wait, I want it, please deliver"):
            await world.say(cid, text)
        await world.service.stop()
    await world.tms.handle_async_request(late[0])
    world.now += timedelta(seconds=31)
    await world.crash()
    await world.retries()
    assert await state(awb) == BY_HAND


async def test_once_the_tms_has_answered_nothing_is_on_its_way(world):
    awb = world.tms.add("ADDRESS_ISSUE")
    no_answer(world, "/address", times=1)
    await world.chat(awb, ADDRESS_A, "yes")
    assert world.tms.events(awb) == ["ADDRESS_UPDATED"]
    assert not await db.rows("select 1 from writes where unanswered_at is not null")


async def test_a_restart_does_not_forget_a_request_on_its_way(world):
    """The process died while the TMS was working on Wednesday. They write "Thursday" before our
    first retry, and Wednesday lands after that."""
    awb = world.tms.add()
    cid, _ = await world.chat(awb, "tomorrow evening")
    real, late = world.tms.handle_async_request, []

    async def handle(request):
        if request.url.path.endswith("/reattempt") and not late:
            late.append(request)
            await asyncio.sleep(60)
        return await real(request)

    world.tms.handle_async_request = handle
    turn = asyncio.create_task(world.service.hear(cid, "yes"))
    while not late:
        await asyncio.sleep(0.01)
    turn.cancel()
    await asyncio.gather(turn, return_exceptions=True)
    await world.service.stop()
    world.service = app.state.service = world._service()
    async with world.before_any_retry():
        await world.service.start()
        for text in ("no, make it Thursday morning", "yes"):
            await world.say(cid, text)
    await real(late[0])
    world.now += timedelta(seconds=31)
    await world.retries()
    assert world.tms.events(awb) == ["REATTEMPT_SCHEDULED"]


def test_the_hook_waits_long_enough_for_a_wish_that_was_held_back():
    looks = list(accumulate(service.RETRY_AFTER))
    first = next(at for at in looks if at > LANDS_WITHIN.total_seconds())
    assert first < service.FINISH_WITHIN


async def test_one_message_that_breaks_us_does_not_block_the_chat(world, monkeypatch):
    """A bug of ours. A person gets the chat, and nothing is tried again and again."""
    awb = world.tms.add()
    cid, _ = await world.chat(awb, "tomorrow evening")
    hear = Chat.hear

    async def broken(chat, reading):
        if "human" not in chat.m.status and reading.day:
            raise KeyError("line1")
        return await hear(chat, reading)

    monkeypatch.setattr(Chat, "hear", broken)
    said = await world.say(cid, "no, on Thursday")
    assert "A person will reply" in said[0]
    assert await world.say(cid, "yes") == []  # they had changed something, so this books nothing
    c = await world.service.load(cid)
    assert (c["status"], c["handoff_reason"]) == ("human", "agent_failed")
    assert not await db.rows("select 1 from messages where not handled")
    assert not world.service.finishing and world.tms.events(awb) == []


@pytest.mark.parametrize("line", [{}, {"line1": None}])
async def test_a_parcel_without_a_street_can_be_rescued(world, line):
    awb = world.tms.add("ADDRESS_ISSUE", address={**line, "city": "Mumbai", "pincode": "400013"})
    turns = ("the pincode is wrong", "400021", "Flat 9, Lake Road, near City Mall", "yes")
    await world.chat(awb, *turns)
    assert world.tms.shipments[awb]["address"]["line1"] == "Flat 9, Lake Road"


async def test_the_retry_comes_soon_after_a_turn_that_took_long(world, monkeypatch):
    """The short waits are for the TMS, not for a turn that still runs."""
    awb = world.tms.add()
    cid, _ = await world.chat(awb, "tomorrow evening")
    monkeypatch.setattr(service, "RETRY_AFTER", [0.05, 0.1, 30])
    world.service.transport = None  # so that the waits above count
    world.service.finish_within = 1
    world.tms.gate = asyncio.Event()
    asyncio.get_running_loop().call_later(0.4, world.tms.gate.set)
    world.tms.faults = DOWN
    said = await world.say(cid, "yes")
    assert "booked" in said[-1]
    assert world.tms.events(awb) == ["REATTEMPT_SCHEDULED"]


async def test_two_messages_at_once_get_one_answer_each(world):
    cid, _ = await world.chat(world.tms.add(), "tomorrow evening")
    booked, amount = await asyncio.gather(
        world.say(cid, "yes"), world.say(cid, "how much do I have to pay?")
    )
    assert len(booked) == len(amount) == 1
    assert "booked" in booked[0] and "399" in amount[0]


async def test_the_answer_is_not_lost_when_the_database_fails_after_it(world, monkeypatch):
    awb = world.tms.add()
    cid, _ = await world.chat(awb, "tomorrow evening")

    async def broken(*_):
        raise psycopg.OperationalError("connection lost")

    monkeypatch.setattr(world.service, "_finished", broken)
    assert "booked" in (await world.say(cid, "yes"))[0]
