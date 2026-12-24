"""Real WhatsApp: joining a chat, answering in it, STOP, and a Meta that fails."""

import asyncio
import hashlib
import hmac
import json
from datetime import UTC, datetime, timedelta

import pytest

from app import db
from app.config import settings
from tests.test_service import live_chat, pass_time

PHONE = "919812345678"


@pytest.fixture(autouse=True)
def connected(monkeypatch):
    for name, value in {
        "token": "meta-token", "phone_id": "1234", "number": "+1 555 010 0000",
        "app_secret": "app-secret", "verify_token": "our words",
    }.items():  # fmt: skip
        monkeypatch.setattr(settings(), f"whatsapp_{name}", value)


class Phone:
    """A customer's WhatsApp."""

    def __init__(self, world, number=PHONE):
        self.world, self.number, self.count = world, number, 0
        self.clock = datetime(2026, 12, 22, 6, 0, tzinfo=UTC)

    def message(self, text=None, **other) -> dict:
        self.count += 1
        self.clock += timedelta(seconds=5)
        content = {"type": "text", "text": {"body": text}} if text else other
        return {
            "from": self.number, "id": f"wamid.{self.number}.{self.count}",
            "timestamp": str(int(self.clock.timestamp())), **content,
        }  # fmt: skip

    async def deliver(self, *messages, **more) -> None:
        r = await event(self.world, messages=messages, **more)
        assert r.status_code == 200, r.text
        await settle(self.world)

    async def say(self, text=None, **other) -> list[str]:
        """Send it and return what comes back."""
        before = len(self.world.channels.sent)
        await self.deliver(self.message(text, **other))
        new = self.world.channels.sent[before:]
        assert {to for to, _ in new} <= {self.number}
        return [text for _, text in new]


async def event(world, *, secret="app-secret", phone_id="1234", **value):
    value["metadata"] = {"phone_number_id": phone_id}
    body = json.dumps({"entry": [{"changes": [{"field": "messages", "value": value}]}]}).encode()
    signature = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    headers = {"x-hub-signature-256": signature, "content-type": "application/json"}
    return await world.http.post("/webhooks/whatsapp", content=body, headers=headers)


async def settle(world) -> None:
    """Until every answer is out."""
    async with asyncio.timeout(3):
        while world.service.tasks:
            await asyncio.sleep(0.005)


async def events(cid: str, kind: str) -> list[dict]:
    found = await db.rows(
        "select detail from events where conversation_id = %s and kind = %s order by id", cid, kind
    )
    return [e["detail"] for e in found]


async def test_a_rescue_on_whatsapp(world):
    cid, phone = await live_chat(world), Phone(world)
    link = (await world.http.get(f"/api/chat/{cid}")).json()["whatsapp"]
    assert link.startswith("https://wa.me/15550100000?text=") and link.endswith(cid)
    first = await phone.say(f"My delivery chat: {cid}")
    assert len(first) == 1 and "Dellivery" in first[0]  # what the chat said last
    assert "Is that right?" in (await phone.say("tomorrow evening"))[0]
    assert "booked" in (await phone.say("yes"))[0]
    shipment = next(iter(world.tms.shipments.values()))
    assert shipment["next_attempt"]["date"] == "2026-12-23"
    assert await events(cid, "whatsapp_connected") == [{}]


async def test_we_never_write_first_and_ignore_strangers(world):
    cid = await live_chat(world)
    await pass_time(world, cid, settings().reminder_minutes + 1)
    assert await Phone(world).say("hello") == []
    assert await Phone(world).say("My delivery chat: AAAAAAAAAAAAAAAA") == []
    assert world.channels.sent == []


async def test_a_second_phone_cannot_take_over_a_chat(world):
    """The desk shows the id of every chat, and its login is public."""
    cid, kavya, stranger = await live_chat(world), Phone(world), Phone(world, "919800000001")
    await kavya.say(f"My delivery chat: {cid}")
    assert await stranger.say(f"My delivery chat: {cid}") == []
    assert await stranger.say("STOP") == []
    assert "Is that right?" in (await kavya.say("tomorrow evening"))[0]


async def test_a_scripted_test_cannot_be_continued_on_whatsapp(world):
    cid, _ = await world.chat(world.tms.add(), "tomorrow evening")
    assert await Phone(world).say(f"My delivery chat: {cid}") == []


async def test_the_number_is_stored_encrypted_and_not_on_the_timeline(world):
    cid = await live_chat(world)
    await Phone(world).say(cid)
    stored = await db.rows("select * from whatsapp")
    logged = await db.rows("select detail::text from events")
    assert PHONE not in f"{stored} {logged}"


async def test_only_meta_can_send_us_events(world):
    cid, phone = await live_chat(world), Phone(world)
    for wrong in ({"secret": "guess"}, {"secret": ""}):
        r = await event(world, messages=[phone.message(cid)], **wrong)
        assert r.status_code == 403
    r = await world.http.post("/webhooks/whatsapp", json={})
    assert r.status_code == 403
    await phone.deliver(phone.message(cid), phone_id="another number of the same account")
    assert await db.rows("select 1 from whatsapp") == []


async def test_meta_checks_our_address(world):
    ask = {"hub.mode": "subscribe", "hub.challenge": "42", "hub.verify_token": "our words"}
    r = await world.http.get("/webhooks/whatsapp", params=ask)
    assert (r.status_code, r.text) == (200, "42")
    ask["hub.verify_token"] = "wrong"
    assert (await world.http.get("/webhooks/whatsapp", params=ask)).status_code == 403


async def test_without_the_settings_there_is_no_whatsapp(world, monkeypatch):
    monkeypatch.setattr(settings(), "whatsapp_token", "")
    cid = await live_chat(world)
    assert (await world.http.get(f"/api/chat/{cid}")).json()["whatsapp"] is None
    assert (await event(world, messages=[])).status_code == 404


async def test_meta_repeating_itself_changes_nothing(world):
    first, second, phone = await live_chat(world), await live_chat(world), Phone(world)
    join, answer = phone.message(first), phone.message("tomorrow evening")
    await phone.deliver(join, answer, answer)
    await phone.deliver(answer)
    assert len(world.channels.sent) == 2
    await phone.say(second)
    await phone.deliver(join)  # days later: must not move the phone back
    assert "Is that right?" in (await phone.say("Friday morning"))[0]
    heard = await db.rows(
        "select 1 from messages where conversation_id = %s and sender = 'customer'", second
    )
    assert len(heard) == 1


async def test_stop_on_whatsapp_is_final(world):
    awb = world.tms.add()
    tenant = await world.service.tenant("desk-key", "desk")
    cid = (await world.service.open(tenant, awb, "live"))["id"]
    phone = Phone(world)
    await phone.say(cid)
    assert len(await phone.say("STOP")) == 1
    assert world.tms.shipments[awb]["opted_out"]
    assert await phone.say("hello?") == []
    assert not await world.service.desk_reply(cid, "hello", "ops")
    assert await phone.say(cid) == []  # not even when they open the link again
    await settle(world)
    assert len(world.channels.sent) == 2


async def test_stop_overtakes_what_is_still_waiting(world):
    cid, phone = await live_chat(world), Phone(world)
    await phone.say(cid)
    await db.run(
        """insert into messages (conversation_id, sender, text, whatsapp)
           values (%s, 'desk', 'too late', 'waiting')""",
        cid,
    )
    said = await phone.say("STOP")
    assert len(said) == 1 and "any more messages" in said[0]


async def test_a_voice_note_gets_an_answer(world):
    cid, phone = await live_chat(world, language="hinglish"), Phone(world)
    await phone.say(cid)
    [said] = await phone.say(type="audio", audio={"id": "1", "voice": True})
    assert "sirf text" in said
    assert await phone.say(type="reaction", reaction={"emoji": "👍"}) == []
    [said] = await phone.say(type="image", image={"id": "1", "caption": "kal shaam"})
    assert "Sahi hai?" in said


@pytest.mark.parametrize(
    "faults, tries, why",
    [
        ([500, 429, "refused"], 1, None),
        (["timeout"], 1, "did not answer"),  # it may have arrived, so it is not sent again
        ([131047], 0, "24 hours"),
        ([190], 0, "expired"),
    ],
)
async def test_when_meta_fails(world, faults, tries, why):
    cid, phone = await live_chat(world), Phone(world)
    world.channels.faults = faults
    assert len(await phone.say(cid)) == tries
    failed = await events(cid, "whatsapp_failed")
    assert [why in f["why"] for f in failed] == ([True] if why else [])
    assert len(await phone.say("tomorrow evening")) == 1  # the next one is not held up


async def test_a_message_that_comes_back_is_on_the_timeline(world):
    cid, phone = await live_chat(world), Phone(world)
    await phone.say(cid)
    failed = {"id": "wamid.out1", "status": "failed", "errors": [{"code": 131026}]}
    for _ in range(2):
        await event(world, statuses=[{"id": "wamid.out1", "status": "delivered"}, failed])
    assert await events(cid, "whatsapp_failed") == [{"why": "this phone cannot receive it"}]


async def test_a_restart_loses_nothing(world):
    cid, phone = await live_chat(world), Phone(world)
    await phone.say(cid)
    world.tms.gate = asyncio.Event()  # the TMS hangs on the booking
    await phone.say("tomorrow evening")
    await event(world, messages=[phone.message("yes")])
    await asyncio.sleep(0.05)
    world.tms.gate = None
    await world.crash()
    async with asyncio.timeout(3):
        while "is booked for" not in world.channels.sent[-1][1]:
            await asyncio.sleep(0.01)
    assert list(world.tms.shipments.values())[0]["next_attempt"]


async def test_the_desk_reaches_them_on_whatsapp(world):
    cid, phone = await live_chat(world), Phone(world)
    await phone.say(cid)
    await world.service.desk_reply(cid, "Hello from the desk", "ops")
    await settle(world)
    assert world.channels.sent[-1] == (PHONE, "Hello from the desk")
