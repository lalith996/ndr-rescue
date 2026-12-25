"""STOP, reminders, people taking over, and the console's view of it all."""

import asyncio
from datetime import datetime, timedelta

import psycopg
import pytest

from app import db, metrics, replay
from app.agent.slots import IST
from app.api.console import _signer
from app.config import settings
from tests.test_replies import SITUATIONS

DESK_KEY = "desk-key"


async def live_chat(world, **ndr) -> str:
    awb = world.tms.add(**ndr)
    tenant = await world.service.tenant(DESK_KEY, "desk")
    return (await world.service.open(tenant, awb, "live"))["id"]


async def texts(cid: str) -> list[str]:
    return [m["text"] for m in await db.rows(
        "select text from messages where conversation_id = %s and sender <> 'customer' order by id",
        cid,
    )]  # fmt: skip


async def pass_time(world, cid: str, minutes: float) -> None:
    world.now += timedelta(minutes=minutes)
    await world.service.nudge(cid)


async def test_hook_contract(world):
    awb = world.tms.add()
    r = await world.http.post(
        "/api/eval/conversations", json={"awb": awb, "tms_api_key": "judge-key"}
    )
    assert set(r.json()) == {"conversation_id", "messages"}
    assert [set(m) for m in r.json()["messages"]] == [{"text"}]
    missing = {"awb": "NOPE", "tms_api_key": "judge-key"}
    assert (await world.http.post("/api/eval/conversations", json=missing)).status_code == 404


async def test_starting_twice_returns_the_same_chat_until_it_is_used(world):
    awb = world.tms.add()
    first, _ = await world.chat(awb)
    again, _ = await world.chat(awb, "tomorrow evening")
    fresh, heard = await world.chat(awb)
    assert first == again != fresh
    assert len(heard) == 1


async def test_a_yes_that_waits_while_a_new_chat_starts_does_not_book_behind_its_back(
    world, monkeypatch
):
    awb = world.tms.add()
    old, _ = await world.chat(awb, "tomorrow evening")
    save, waiting = world.service.save_ndr, []

    async def slow_save(*args):  # the TMS has been read, the new chat is not there yet
        waiting.append(asyncio.create_task(world.say(old, "yes")))
        await asyncio.sleep(0.05)
        return await save(*args)

    monkeypatch.setattr(world.service, "save_ndr", slow_save)
    _, heard = await world.chat(awb)
    await asyncio.gather(*waiting)
    assert world.tms.shipments[awb]["status"] == "NDR"
    assert "already booked" not in heard[0]
    refused = await world.service.desk_action(old, "rto", {"reason": "Desk"}, "ops")
    assert refused.code == "NEWER_CHAT"


async def test_stop_is_final(world):
    awb = world.tms.add()
    cid, heard = await world.chat(awb, "STOP")
    assert len(heard) == 2
    assert world.tms.shipments[awb]["opted_out"]
    assert await world.say(cid, "hello") == []
    _, later = await world.chat(awb)
    assert later == []


async def test_stop_covers_every_parcel_of_that_person(world):
    first, second = await live_chat(world), await live_chat(world)
    await world.service.hear(first, "stop")
    assert (await world.service.load(second))["status"] == "opted_out"
    before = len(await texts(second))
    await pass_time(world, second, 600)
    assert len(await texts(second)) == before
    third = await live_chat(world)
    assert await texts(third) == []


async def test_stop_works_after_a_person_took_over_and_the_desk_cannot_write_again(world):
    cid = await live_chat(world)
    await world.service.take_over(cid, "ops")
    assert await world.service.hear(cid, "stop messaging me")
    assert not await world.service.desk_reply(cid, "hello?", "ops")


async def test_one_reminder_then_a_person(world):
    cid = await live_chat(world)
    minutes = settings().reminder_minutes + 1
    await pass_time(world, cid, minutes)
    assert len(await texts(cid)) == 2
    await pass_time(world, cid, minutes)
    await pass_time(world, cid, minutes)
    c = await world.service.load(cid)
    assert len(await texts(cid)) == 2
    assert (c["status"], c["handoff_reason"]) == ("human", "no_reply")


@pytest.mark.parametrize(
    "turns, why",
    [
        (["who is this?"], "went_quiet"),
        (["change it to flat 7, Meher Building, near Jain temple, 400021", "yes"], "no_day"),
        (["can i pay online?", "yes"], "no_day"),
    ],
)
async def test_the_desk_sees_where_a_silent_customer_stopped(world, turns, why):
    """It said "did not reply" for all of them, also when the new address was already saved."""
    cid = await live_chat(world)
    for text in turns:
        await world.service.hear(cid, text)
    for _ in range(3):
        await pass_time(world, cid, settings().reminder_minutes + 1)
    c = await world.service.load(cid)
    assert (c["status"], c["handoff_reason"]) == ("human", why)
    # A chat from before the change is filed again when the app starts.
    await db.run("update conversations set handoff_reason = 'no_reply' where id = %s", cid)
    await db.run(db.SCHEMA.read_text())
    assert (await world.service.load(cid))["handoff_reason"] == why


async def test_no_reminders_at_night(world):
    world.now = world.now.replace(hour=20, minute=50)
    cid = await live_chat(world)
    due = (await world.service.load(cid))["due_at"].astimezone(world.now.tzinfo)
    assert (due.day, due.hour) == (23, 9)


async def test_agent_is_silent_while_a_person_is_in_the_chat(world):
    cid = await live_chat(world)
    assert await world.service.desk_reply(cid, "Hi, Ritu's team here", "ops")
    assert await world.service.hear(cid, "tomorrow evening") is None
    await world.service.release(cid, "ops")
    assert "Is that right?" in await world.service.hear(cid, "tomorrow evening")


async def test_customer_hears_about_what_the_desk_did(world):
    cid = await live_chat(world, language="hinglish")
    await world.service.take_over(cid, "ops")
    await world.service.desk_action(cid, "prepaid", {"mode": "prepaid"}, "ops")
    assert "https://pay.dellivery.example/" in (await texts(cid))[-1]
    slot = {"date": "2026-12-23", "slot": "evening", "note": ""}
    await world.service.desk_action(cid, "reattempt", slot, "ops")
    assert "book ho gayi" in (await texts(cid))[-1]
    assert (await world.service.load(cid))["status"] == "resolved"


async def test_brand_settings_change_what_the_agent_may_do(world):
    await db.run(
        "insert into brands values ('Wakefit', 'formal', '{reattempt,address,rto}', '{en,hi}')"
    )
    cid = await live_chat(world, reason="COD_NOT_READY", language="ta")
    assert (await world.service.load(cid))["lang"] == "en"
    await world.service.hear(cid, "I want to pay online")
    assert await db.row("select 1 from writes") is None
    assert (await world.service.load(cid))["handoff_reason"] == "prepaid_not_allowed"


async def test_going_live_does_not_message_the_whole_backlog(world):
    world.feed.desk = await world.service.tenant(DESK_KEY, "desk")
    for _ in range(60):
        world.tms.add()
    assert await world.feed.sync() == 60
    assert await world.feed.sync() == 0
    assert await db.rows("select 1 from conversations") == []

    old = world.tms.add(attempted_at="2026-12-15T05:30:00.000Z")
    fresh = world.tms.add()
    assert await world.feed.sync() == 2
    chats = await db.rows("select n.awb from conversations c join ndrs n on n.id = c.ndr")
    assert [c["awb"] for c in chats] == [fresh] != [old]


async def test_restart_during_the_first_import_still_messages_nobody(world):
    world.feed.desk = await world.service.tenant(DESK_KEY, "desk")
    for _ in range(120):
        world.tms.add()
    async for page in (await world.service.tms(world.feed.desk)).open_ndrs():
        world.feed.known.update(n["ndr_id"] for n in page["data"])  # got one page, then died
        break
    await world.feed.sync()
    assert await db.rows("select 1 from conversations") == []


async def test_webhook_delivered_twice_starts_one_chat(world):
    world.feed.desk = await world.service.tenant(DESK_KEY, "desk")
    awb = world.tms.add()
    for payload in ({"event": "ndr.created", "data": {"awb": awb}}, {"awb": awb}):
        await world.feed.webhook(payload)
    assert (await db.row("select count(*) as n from conversations"))["n"] == 1


async def test_console_needs_a_login_and_shows_the_chat(world, monkeypatch):
    monkeypatch.setattr(settings(), "ops_password", "test-password")
    cid = await live_chat(world)
    assert (await world.http.post("/api/console/conversations", json={})).status_code == 401
    wrong = {"user": "ops", "password": "nope"}
    assert (await world.http.post("/api/login", json=wrong)).status_code == 401
    right = {"user": "ops", "password": "test-password"}
    assert (await world.http.post("/api/login", json=right)).status_code == 200

    listed = (await world.http.post("/api/console/conversations", json={"status": "open"})).json()
    assert [c["id"] for c in listed["items"]] == [cid]
    await world.service.hear(cid, "tomorrow evening")
    await world.service.hear(cid, "yes")
    detail = (await world.http.get(f"/api/console/conversations/{cid}")).json()
    assert detail["outcome"] == "reattempt"
    assert "9167021521" not in str(detail)
    numbers = (await world.http.get("/api/console/metrics")).json()
    assert (numbers["contacted"], numbers["rescued"]) == (1, 1)
    assert numbers["cost"]["per_rescue"] < 10


async def test_timeline_and_logs_hold_no_private_data(world, caplog):
    awb = world.tms.add("ADDRESS_ISSUE")
    await world.chat(awb, "Flat 302, Rose Villa, near SBI ATM, 400021", "yes")
    timeline = str(await db.rows("select kind, detail from events")) + caplog.text
    for private in ("Rose Villa", "SBI", "400021", "9167021521", "Kavya", "judge-key"):
        assert private not in timeline


async def test_a_reminder_that_is_late_waits_for_the_morning(world):
    world.now = world.now.replace(hour=20)
    cid = await live_chat(world)
    world.now = world.now.replace(hour=23)  # we were down at 20:30
    await world.crash()
    await world.service.nudge(cid)
    assert len(await texts(cid)) == 1
    world.now += timedelta(hours=10, minutes=1)
    await world.service.nudge(cid)
    assert len(await texts(cid)) == 2


async def test_a_new_message_during_someone_elses_reminder_keeps_its_timer(world):
    a, b = await live_chat(world), await live_chat(world)
    world.now += timedelta(minutes=settings().reminder_minutes + 1)
    await world.service.locks[a].acquire()
    timers = asyncio.create_task(world.service._timers())
    await asyncio.sleep(0.02)
    await world.service.hear(b, "tomorrow")
    world.service.locks[a].release()
    await asyncio.sleep(0.1)
    timers.cancel()
    assert b in world.service.due


async def test_one_client_per_key_however_many_ask_at_once(world):
    tenants = await asyncio.gather(*(world.service.tenant("same-key", "eval") for _ in range(20)))
    clients = {id(await world.service.tms(t)) for t in tenants}
    assert len(clients) == len(world.service.clients) == 1


async def test_webhook_leaves_old_and_backlog_failures_to_the_desk(world):
    world.feed.desk = await world.service.tenant(DESK_KEY, "desk")
    backlog = world.tms.add()
    await world.feed.sync()  # the first import
    old = world.tms.add(attempted_at="2026-12-15T05:30:00.000Z")
    for awb in (backlog, old, "NO-SUCH-AWB"):
        await world.feed.webhook({"awb": awb})
    assert await db.rows("select 1 from conversations") == []


async def test_one_bad_moment_does_not_lose_a_failed_delivery(world, monkeypatch):
    world.feed.desk = await world.service.tenant(DESK_KEY, "desk")
    awb, save, broken = world.tms.add(), world.service.save_ndr, [True]

    async def flaky(*args):
        if broken:
            broken.pop()
            raise psycopg.OperationalError("connection lost")
        return await save(*args)

    monkeypatch.setattr(world.service, "save_ndr", flaky)
    await world.feed.webhook({"awb": awb})
    assert world.feed.waiting == {awb}
    await world.feed.contact_waiting()
    assert (await db.row("select count(*) as n from conversations"))["n"] == 1


async def test_a_quiet_poll_leaves_the_database_asleep(world, monkeypatch):
    world.feed.desk = await world.service.tenant(DESK_KEY, "desk")
    world.tms.add()
    await world.feed.sync()
    monkeypatch.setattr(db, "_pool", None)  # any query would fail from here on
    assert await world.feed.sync() == 0


async def test_the_feed_keeps_polling_after_an_error(world, monkeypatch):
    calls = []

    async def sync():
        calls.append(1)
        raise psycopg.OperationalError("connection lost")

    monkeypatch.setattr(world.feed, "sync", sync)
    monkeypatch.setattr(settings(), "poll_minutes", 0)
    poll = asyncio.create_task(world.feed._poll())
    await asyncio.sleep(0.05)
    assert len(calls) > 1 and not poll.done()
    poll.cancel()


async def test_outreach_at_night_waits_for_the_morning_and_survives_a_restart(world, monkeypatch):
    world.feed.desk = await world.service.tenant(DESK_KEY, "desk")
    for _ in range(4):
        world.tms.add()
    await world.feed.sync()  # the first import, so all of these are backlog
    world.now = world.now.replace(hour=22)
    assert await world.feed.contact_backlog(3) == 3 and not world.service.in_chat_hours()
    assert await world.feed.contact_backlog(3) == 1  # the same three are not picked again
    await asyncio.sleep(0.02)
    assert await db.rows("select 1 from conversations") == []
    monkeypatch.setattr(settings(), "ops_password", "secret")
    await world.http.post("/api/login", json={"user": "ops", "password": "secret"})
    shown = (await world.http.post("/api/console/conversations", json={})).json()
    assert (shown["backlog"], shown["starting"], shown["chat_hours"]) == (0, 4, False)

    await world.crash()
    monkeypatch.setattr(settings(), "tms_api_key", DESK_KEY)
    await world.service.tenant("demo-key", "demo")
    await world.feed.start()
    assert len(world.feed.waiting) == 4
    world.now += timedelta(hours=11, minutes=5)
    await world.feed.contact_waiting()
    await asyncio.sleep(0.05)  # the feed's own round may still be busy with one of them
    assert len(await db.rows("select 1 from conversations")) == 4


async def test_a_parcel_that_fails_again_is_one_rescue(world):
    tenant = await world.service.tenant(DESK_KEY, "desk")
    awb = world.tms.add()
    for attempt in ("first", "second"):
        world.tms.ndrs[awb]["ndr_id"] = f"NDR-{attempt}"
        world.tms.shipments[awb].update(status="NDR", next_attempt=None)
        cid = (await world.service.open(tenant, awb, "live"))["id"]
        await world.service.hear(cid, "tomorrow evening")
        await world.service.hear(cid, "yes")
        world.now += timedelta(minutes=5)
    numbers = await metrics.summary("")
    assert (numbers["contacted"], numbers["rescued"]) == (2, 1)
    assert sum(row["rescued"] for row in numbers["by_brand"]) == 1


async def test_time_to_settle_counts_only_customers_who_answered(world):
    tenant = await world.service.tenant(DESK_KEY, "desk")
    silent = (await world.service.open(tenant, world.tms.add(), "live"))["id"]
    world.now += timedelta(hours=3)
    body = {"date": "2026-12-23", "slot": "evening", "note": ""}
    assert (await world.service.desk_action(silent, "reattempt", body, "ops")).status == "done"
    assert (await metrics.summary(""))["median_seconds"] is None

    cid = (await world.service.open(tenant, world.tms.add(), "live"))["id"]
    world.now += timedelta(minutes=2)
    await world.service.hear(cid, "tomorrow evening")
    await world.service.hear(cid, "yes")
    assert (await metrics.summary(""))["median_seconds"] == 120


async def test_the_console_shows_what_the_tms_has_not_confirmed(world, monkeypatch):
    monkeypatch.setattr(settings(), "ops_password", "secret")
    await world.http.post("/api/login", json={"user": "ops", "password": "secret"})
    cid = await live_chat(world, reason="ADDRESS_ISSUE")
    said = "Flat 302, Rose Villa, near SBI ATM, 400021, deliver tomorrow evening"
    await world.service.hear(cid, said)
    world.tms.faults = ["500"] * 5000
    await world.service.hear(cid, "yes")
    shown = (await world.http.get(f"/api/console/conversations/{cid}")).json()["unconfirmed"]
    assert [w["action"] for w in shown] == ["address", "reattempt"]
    assert "Villa" not in str(shown)


async def test_a_new_console_gets_all_its_demo_chats_also_the_hinglish_ones(world, monkeypatch):
    # The TMS knows en, hi and ta, and sometimes no language. It never says "hinglish".
    for language in ("en", "hi", "ta", None) * 5:
        for reason in {reason for reason, _ in SITUATIONS.values()}:
            world.tms.add(reason=reason, language=language)
    world.feed.desk = await world.service.tenant(DESK_KEY, "desk")
    await world.feed.sync()
    monkeypatch.setattr(settings(), "replay_samples", 40)
    await replay.fill_empty_console(world.service, world.feed)
    chats = await db.rows("select lang from conversations where source = 'replay'")
    assert len(chats) == 40 and "hinglish" in {c["lang"] for c in chats}


async def test_the_desk_cannot_step_into_a_running_test(world):
    """The desk login is in the README. It must not be able to spoil a scripted run."""
    world.http.cookies.set("desk", _signer().dumps("ops"))
    awb = world.tms.add()
    cid, _ = await world.chat(awb, "tomorrow evening")
    for what, body in (
        ("takeover", {}),
        ("reply", {"text": "hello"}),
        ("action", {"action": "rto"}),
        ("call", {}),
    ):
        r = await world.http.post(f"/api/console/conversations/{cid}/{what}", json=body)
        assert r.status_code == 409 and "scripted test" in r.json()["detail"], what
    await world.say(cid, "yes")
    # Booked, and whoever runs the test reads the parcel next.
    for what, body in (("action", {"action": "rto"}), ("takeover", {}), ("release", {})):
        r = await world.http.post(f"/api/console/conversations/{cid}/{what}", json=body)
        assert r.status_code == 409, what
    assert world.tms.events(awb) == ["REATTEMPT_SCHEDULED"]


async def test_only_who_started_a_test_can_speak_in_it(world):
    """The desk shows the id of every chat, and its login is public."""
    cid, _ = await world.chat(world.tms.add(), "tomorrow evening")
    for path in (f"/api/eval/conversations/{cid}", f"/api/chat/{cid}"):
        r = await world.http.post(f"{path}/messages", json={"text": "STOP"})
        assert r.status_code in (403, 404), path
    assert (await world.service.load(cid))["status"] == "open"


async def test_the_desk_cannot_use_up_the_calls_of_a_test_key(world):
    world.http.cookies.set("desk", _signer().dumps("ops"))
    cid, _ = await world.chat(world.tms.add())
    url = f"/api/console/conversations/{cid}/tms"
    assert [(await world.http.get(url)).status_code for _ in range(7)] == [200] * 6 + [429]


async def test_the_desk_gives_back_only_what_it_took(world):
    world.http.cookies.set("desk", _signer().dumps("ops"))
    awb = world.tms.add("CUSTOMER_REFUSED")
    tenant = await world.service.tenant(DESK_KEY, "desk")
    cid = (await world.service.open(tenant, awb, "live"))["id"]
    await db.run("update conversations set status = 'closed' where id = %s", cid)
    assert (await world.http.post(f"/api/console/conversations/{cid}/release")).status_code == 200
    assert (await world.service.load(cid))["status"] == "closed"


async def test_the_desk_can_step_in_once_a_test_is_quiet_or_needs_a_person(world):
    world.http.cookies.set("desk", _signer().dumps("ops"))
    quiet, _ = await world.chat(world.tms.add(), "tomorrow evening")
    asks, _ = await world.chat(world.tms.add(), "I want to talk to a person")
    url = "/api/console/conversations/{}/{}"
    r = await world.http.post(url.format(asks, "reply"), json={"text": "Ritu here"})
    assert r.status_code == 200
    await db.run("update messages set at = at - interval '1 minute'")
    await db.run("update conversations set created_at = created_at - interval '1 minute'")
    assert (await world.http.post(url.format(quiet, "takeover"))).status_code == 200
    assert (await world.service.load(quiet))["status"] == "human"


async def test_brand_settings_do_not_change_a_scripted_test(world):
    world.http.cookies.set("desk", _signer().dumps("ops"))
    body = {"name": "Wakefit", "tone": "formal", "actions": [], "languages": ["ta"]}
    assert (await world.http.put("/api/console/brands", json=body)).status_code == 200
    awb = world.tms.add("COD_NOT_READY")
    _, heard = await world.chat(awb, "I will pay online", "yes")
    assert "PAYMENT_LINK_SENT" in world.tms.events(awb)
    assert heard[0].startswith("Hi Kavya 👋")  # friendly, and not in Tamil
    # A real chat does follow them.
    tenant = await world.service.tenant(DESK_KEY, "desk")
    live = (await world.service.open(tenant, world.tms.add("COD_NOT_READY"), "live"))["id"]
    await world.service.hear(live, "I will pay online")
    assert (await world.service.load(live))["status"] == "human"


async def test_reach_keeps_old_failures_apart(world):
    tenant = await world.service.tenant(DESK_KEY, "desk")
    soon, late, _never, old = (world.tms.add() for _ in range(4))
    for awb in (soon, late, _never, old):
        await world.service.save_ndr(tenant, world.tms.ndrs[awb], world.tms.shipments[awb])
    await db.run("update ndrs set backlog = true where awb = %s", old)
    world.now = datetime(2026, 12, 22, 11, 20, tzinfo=IST)  # it failed at 11:00
    await world.service.open(tenant, soon, "live")
    world.now += timedelta(hours=1)
    await world.service.open(tenant, late, "live")
    await world.chat(world.tms.add())  # a test chat does not count
    settled = world.tms.add()  # by the brand's own team, before we wrote
    world.tms.shipments[settled]["status"] = "REATTEMPT_SCHEDULED"
    await world.service.save_ndr(tenant, world.tms.ndrs[settled], world.tms.shipments[settled])
    expected = {"new": 3, "new_contacted": 2, "in_time": 1, "old": 1, "old_contacted": 0}
    assert (await metrics.summary(""))["reach"] == expected
    assert (await metrics.summary("live"))["reach"] == expected
    assert set((await metrics.summary("eval"))["reach"].values()) == {0}
