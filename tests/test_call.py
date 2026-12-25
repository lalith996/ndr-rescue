"""The call to customers who do not reply: in the browser, on a real phone, and what can go wrong."""

import asyncio
import base64
import hashlib
import hmac
import re
from datetime import datetime
from xml.etree import ElementTree

import pytest

from app import calls, db, metrics
from app.agent import replies
from app.agent.call import SPEAKS, aloud, script
from app.agent.chat import Brand, Case, Chat, Memory
from app.agent.slots import IST
from app.config import settings
from tests.test_service import live_chat, pass_time, texts
from tests.test_whatsapp import events

LATER = settings().reminder_minutes + 1


async def demo_chat(world, **ndr) -> str:
    awb = world.tms.add(**ndr)
    tenant = await world.service.tenant("demo-key", "demo")
    return (await world.service.open(tenant, awb, "demo"))["id"]


class Browser:
    """The customer on the demo page."""

    def __init__(self, world, cid):
        self.world, self.url, self.step, self.line = world, f"/api/chat/{cid}", 0, {}

    async def ring(self) -> str | None:
        for _ in range(2):
            assert (await self.world.http.post(f"{self.url}/skip")).status_code == 200
        return (await self.world.http.get(self.url)).json()["call"]

    async def press(self, key="", step=None) -> str:
        """Returns what is said, without the keys."""
        body = {"step": self.step if step is None else step, "key": key}
        r = await self.world.http.post(f"{self.url}/call", json=body)
        assert r.status_code == 200, r.text
        self.line = r.json()
        self.step = self.line["step"]
        return " ".join(self.line["said"])


async def status(world, cid) -> tuple:
    c = await world.service.load(cid)
    return c["status"], c["outcome"] or c["handoff_reason"]


# The conversation on the phone


async def test_a_rescue_on_a_call(world):
    cid = await demo_chat(world)
    phone = Browser(world, cid)
    assert await phone.ring() == "ringing"
    assert len(await texts(cid)) == 2  # the first message and the one reminder
    said = await phone.press()
    assert "automated call from Dellivery about your Wakefit order" in said
    assert phone.line["keys"] == {
        "1": "Tomorrow, Wednesday evening", "2": "Another day", "3": "I do not want the parcel",
        "4": "I want to pay online", "0": "I want to talk to a person",
        "9": "No more calls and messages",
    }  # fmt: skip
    await phone.press("2")
    assert list(phone.line["keys"].values())[:4] == [
        "Today, Tuesday", "Tomorrow, Wednesday", "Thursday", "Friday",
    ]  # fmt: skip
    await phone.press("4")
    assert phone.line["keys"]["3"] == "Friday evening"
    assert await phone.press("3") == "Delivery Friday evening. Is that right?"
    assert world.tms.events("DLVT000001") == []  # nothing is written before the yes
    said = await phone.press("1")
    assert (
        said
        == "Your delivery is booked for Friday evening. Please keep ₹399 ready. Thank you, goodbye."
    )
    assert phone.line["over"] and "399 rupees" in phone.line["aloud"]
    booked = world.tms.shipments["DLVT000001"]["next_attempt"]
    assert booked == {"date": "2026-12-25", "slot": "evening"}
    assert await status(world, cid) == ("resolved", "reattempt")
    heard = await db.rows("select text from messages where sender = 'customer' order by id")
    assert [m["text"] for m in heard] == ["📞 3: Friday evening", "📞 1: Yes"]
    [ended] = await events(cid, "call_ended")
    assert ended["how"] == "completed"


@pytest.mark.parametrize(
    "ndr, keys, said, written",
    [
        ({}, "31", "going back to Wakefit", ["RTO_CONFIRMED"]),
        ({}, "321", "booked for tomorrow", ["REATTEMPT_SCHEDULED"]),  # they want it after all
        ({}, "4111", "payment link is in the chat", ["PAYMENT_LINK_SENT", "REATTEMPT_SCHEDULED"]),
        ({}, "12211", "booked for tomorrow, Wednesday morning", ["REATTEMPT_SCHEDULED"]),
        ({}, "0", "A person from our team", []),
        ({}, "9", "not call or message you again", ["CUSTOMER_OPTED_OUT"]),
        ({"reason": "ADDRESS_ISSUE"}, "11", "booked for", ["REATTEMPT_SCHEDULED"]),
        ({"reason": "ADDRESS_ISSUE"}, "31", "going back", ["RTO_CONFIRMED"]),
        ({"reason": "COD_NOT_READY"}, "11", "keep ₹399 ready", ["REATTEMPT_SCHEDULED"]),
        ({"reason": "CUSTOMER_REFUSED"}, "31", "going back", ["RTO_CONFIRMED"]),
    ],
)
async def test_every_way_through_the_menu(world, ndr, keys, said, written):
    phone = Browser(world, await demo_chat(world, **ndr))
    await phone.ring()
    await phone.press()
    for key in keys:
        assert not phone.line["over"]
        last = await phone.press(key)
    assert phone.line["over"] and said in last
    assert world.tms.events("DLVT000001") == written


async def test_an_address_is_never_said_on_a_call(world):
    cid = await demo_chat(world, reason="ADDRESS_ISSUE")
    await world.service.hear(cid, "Flat 302, Rose Villa, Lake Road, near SBI ATM, 400021")
    phone = Browser(world, cid)
    await phone.ring()
    said = await phone.press()
    assert "the new address you wrote in the chat" in said
    assert not re.search("Rose|Lake|SBI|400021|Kavya|916702", str(phone.line))
    await phone.press("1")
    assert world.tms.shipments["DLVT000001"]["address"]["pincode"] == "400021"


async def test_the_call_starts_where_the_chat_stopped(world):
    cid = await demo_chat(world, language="hinglish")
    await world.service.hear(cid, "parso shaam")
    phone = Browser(world, cid)
    await phone.ring()
    said = await phone.press()
    assert said.endswith("Delivery Thursday shaam ko. Kya yeh sahi hai?")
    assert phone.line["voice"] == "hi" and "गुरुवार शाम" in phone.line["aloud"]
    await phone.press("1")
    assert world.tms.shipments["DLVT000001"]["next_attempt"]["date"] == "2026-12-24"


def test_every_sentence_works_in_every_language():
    now = datetime(2026, 12, 22, 11, 0, tzinfo=IST)
    visit = {"date": "2026-12-23", "slot": "evening"}
    memories = [
        {}, {"asked": "slot", "day": "2026-12-23"}, {"asked": "address"}, {"link_sent": True},
        {"asked": "confirm", "plan": {"visit": visit, "address": {}, "prepaid": True}},
        {"asked": "confirm_return", "plan": {"return": "refused"}}, {"saving": True},
        {"booked": visit}, {"status": "human"}, {"status": "opted_out"}, {"status": "closed"},
        {"status": "resolved", "outcome": "rto"},
    ]  # fmt: skip
    for lang in replies.LANGUAGES:
        for memory in memories:
            for view in (None, "days", "2026-12-24"):
                chat = Chat(
                    Case("A", "Boat", "X", amount=1299), Brand(), Memory(**memory), None, now
                )
                turn = script(chat, lang, view, ["call_hello", "call_again", "call_wait"])
                spoken = aloud(script(chat, SPEAKS[lang], view), SPEAKS[lang])
                assert "₹" not in spoken and "{" not in str(turn.said) and len(turn.keys) <= 10
                if SPEAKS[lang] in ("hi", "ta"):
                    assert not re.search(
                        r"[a-z]{4}", spoken.replace("Boat", "").replace("Dellivery", "")
                    )


# When it rings, and when it does not


async def test_a_real_customer_is_not_called_unless_the_brand_wants_it(world, twilio):
    cid = await live_chat(world)
    await pass_time(world, cid, LATER)
    await pass_time(world, cid, LATER)
    assert world.channels.calls == [] and await status(world, cid) == ("human", "no_reply")


async def test_nobody_picks_up(world, monkeypatch):
    monkeypatch.setattr(calls, "RINGS", 0.05)
    cid = await demo_chat(world)
    phone = Browser(world, cid)
    await phone.ring()
    async with asyncio.timeout(3):
        while (await status(world, cid))[0] != "human":
            await asyncio.sleep(0.01)
    assert await status(world, cid) == ("human", "no_reply")
    assert (await events(cid, "call_ended"))[0]["how"] == "no-answer"
    assert (await world.http.get(phone.url)).json()["call"] is None


async def test_declined_in_the_browser(world):
    cid = await demo_chat(world)
    phone = Browser(world, cid)
    await phone.ring()
    await world.http.delete(f"{phone.url}/call")
    assert await status(world, cid) == ("human", "no_reply")


async def test_whoever_writes_while_it_rings_stays_with_the_agent(world):
    cid = await demo_chat(world)
    phone = Browser(world, cid)
    await phone.ring()
    await world.service.hear(cid, "tomorrow evening")
    await world.http.delete(f"{phone.url}/call")
    assert await status(world, cid) == ("open", None)


async def test_only_one_call_ever_comes_on_its_own(world):
    cid = await demo_chat(world)
    phone = Browser(world, cid)
    await phone.ring()
    await phone.press()
    await world.http.delete(f"{phone.url}/call")  # picked up, listened, hung up
    assert (await status(world, cid))[0] == "open"
    await world.http.post(f"{phone.url}/skip")
    assert await status(world, cid) == ("human", "no_reply")
    assert len(await db.rows("select 1 from calls")) == 1


async def test_no_call_about_a_parcel_somebody_already_sorted_out(world):
    cid = await demo_chat(world)
    world.tms.shipments["DLVT000001"]["status"] = "REATTEMPT_SCHEDULED"
    assert await Browser(world, cid).ring() is None
    assert await status(world, cid) == ("human", "no_reply")


async def test_skipping_the_wait_is_for_the_demo_only(world):
    cid = await live_chat(world)
    assert (await world.http.post(f"/api/chat/{cid}/skip")).status_code == 404


# Keys and what can go wrong with them


async def test_no_key_twice_ends_the_call(world):
    phone = Browser(world, await demo_chat(world))
    await phone.ring()
    await phone.press()
    assert (await phone.press("7")).startswith("Sorry, I did not get that.")
    assert phone.line["keys"]
    await phone.press("")
    assert phone.line["over"]


async def test_the_same_key_sent_twice_counts_once(world):
    phone = Browser(world, await demo_chat(world))
    await phone.ring()
    await phone.press()
    await phone.press("1")
    first = await phone.press("1", step=1)  # the network repeats the last request
    assert first == "Delivery tomorrow, Wednesday evening. Is that right?"
    assert world.tms.events("DLVT000001") == []


async def test_yes_to_an_older_plan_is_asked_again(world):
    cid = await demo_chat(world)
    phone = Browser(world, cid)
    await phone.ring()
    await phone.press()
    await phone.press("1")
    await world.service.hear(cid, "Friday evening")  # typed while the call reads out Wednesday
    assert await phone.press("1") == "Delivery Friday evening. Is that right?"
    assert world.tms.events("DLVT000001") == []
    await phone.press("1")
    assert world.tms.shipments["DLVT000001"]["next_attempt"]["date"] == "2026-12-25"


async def test_a_person_who_takes_over_during_the_call(world):
    cid = await demo_chat(world)
    phone = Browser(world, cid)
    await phone.ring()
    await phone.press()
    await world.service.take_over(cid, "ops")
    assert "A person from our team" in await phone.press("1")
    assert phone.line["over"]


async def test_a_slow_tms_does_not_keep_them_on_the_line(world, monkeypatch):
    monkeypatch.setattr(calls, "PATIENCE", 0.05)
    cid = await demo_chat(world)
    phone = Browser(world, cid)
    await phone.ring()
    await phone.press()
    await phone.press("1")
    world.tms.gate = asyncio.Event()
    assert await phone.press("1") == "One moment, please." and phone.line["wait"]
    await phone.press()
    assert "confirm it in the chat" in await phone.press() and phone.line["over"]
    world.tms.gate.set()
    async with asyncio.timeout(3):
        while (await status(world, cid))[0] != "resolved":
            await asyncio.sleep(0.01)
    assert world.tms.events("DLVT000001") == ["REATTEMPT_SCHEDULED"]


async def test_a_restart_during_a_call(world):
    cid = await demo_chat(world)
    phone = Browser(world, cid)
    await phone.ring()
    await phone.press()
    await phone.press("1")
    await world.crash()
    assert "booked for tomorrow" in await phone.press("1")


# On a real phone


@pytest.fixture
def twilio(monkeypatch):
    for name, value in {
        "twilio_account_sid": "AC1", "twilio_auth_token": "12345", "twilio_number": "+15550100",
        "call_to": "customer", "public_url": "https://ndr.example/",
    }.items():  # fmt: skip
        monkeypatch.setattr(settings(), name, value)


def signature(url: str, form: dict, token="12345") -> str:
    text = url + "".join(k + form[k] for k in sorted(form))
    return base64.b64encode(hmac.digest(token.encode(), text.encode(), hashlib.sha1)).decode()


async def from_twilio(world, url: str, token="12345", **form):
    headers = {"x-twilio-signature": signature(url, form, token)}
    path = url.removeprefix("https://ndr.example")
    return await world.http.post(path, data=form, headers=headers)


def somebody(phone: str) -> dict:
    return {"name": "Ravi Iyer", "phone": phone, "preferred_language": "en"}


async def calling(world, awb: str) -> str:
    """A brand that wants calls, and a customer who has not replied for an hour."""
    await db.run("insert into brands (name, calls) values ('Wakefit', true) on conflict do nothing")
    tenant = await world.service.tenant("desk-key", "desk")
    cid = (await world.service.open(tenant, awb, "live"))["id"]
    await pass_time(world, cid, LATER)
    await pass_time(world, cid, LATER)
    await asyncio.sleep(0.05)
    return cid


def test_our_signature_is_twilios(twilio, monkeypatch):
    """The example from Twilio's own documentation."""
    monkeypatch.setattr(settings(), "public_url", "https://mycompany.com")
    form = {
        "CallSid": "CA1234567890ABCDE", "Caller": "+14158675309", "Digits": "1234",
        "From": "+14158675309", "To": "+18005551212",
    }  # fmt: skip
    path, theirs = "/myapp.php?foo=1&bar=2", "RSOYDt4T1cUTdK1PDd93/VVr8B8="
    assert calls.is_signed(path, list(form.items()), theirs)
    assert not calls.is_signed(path, list(form.items()), theirs.lower())


async def test_a_rescue_on_a_real_phone(world, twilio):
    awb = world.tms.add(language="hi")
    cid = await calling(world, awb)
    [dialled] = world.channels.calls
    assert dialled["To"] == "+919167021521" and dialled["From"] == "+15550100"
    url = dialled["Url"]
    for key in (None, "1", "1"):
        form = {"CallSid": "CA1", "CallStatus": "in-progress"} | ({"Digits": key} if key else {})
        r = await from_twilio(world, url, **form)
        xml = ElementTree.fromstring(r.content)
        if (gather := xml.find("Gather")) is not None:
            url = "https://ndr.example" + gather.get("action")
            assert gather.find("Say").get("language") == "hi-IN"
    assert xml.find("Hangup") is not None and "बुक हो गई है" in xml.find("Say").text
    assert world.tms.events(awb) == ["REATTEMPT_SCHEDULED"]
    r = await from_twilio(
        world, dialled["StatusCallback"], CallStatus="completed", CallDuration="40"
    )
    assert r.status_code == 200 and len(await events(cid, "call_ended")) == 1


async def test_only_twilio_can_press_keys(world, twilio):
    await calling(world, world.tms.add())
    url = world.channels.calls[0]["Url"]
    assert (await from_twilio(world, url, token="guess")).status_code == 403
    assert (await world.http.post(url.removeprefix("https://ndr.example"))).status_code == 403
    assert (await from_twilio(world, url.replace("voice/", "voice/x"))).status_code == 404


@pytest.mark.parametrize("how", ["busy", "no-answer", "failed", "completed"])
async def test_not_reached_goes_to_the_desk(world, twilio, how):
    cid = await calling(world, world.tms.add())
    await from_twilio(world, world.channels.calls[0]["StatusCallback"], CallStatus=how)
    assert await status(world, cid) == ("human", "no_reply")
    [ended] = await events(cid, "call_ended")
    assert ended["how"] == ("no-answer" if how == "completed" else how)


async def test_twilio_refuses_or_does_not_answer(world, twilio):
    world.channels.faults = [21215]
    cid = await calling(world, world.tms.add())
    assert await status(world, cid) == ("human", "no_reply")
    assert (await events(cid, "call_ended"))[0]["why"] == "Twilio error 21215"
    world.channels.faults = ["timeout"]
    cid = await calling(
        world, world.tms.add(customer=somebody("9000000002"))
    )  # it may ring all the same
    assert (await status(world, cid))[0] == "open" and len(world.channels.calls) == 1


async def test_stop_while_it_rings(world, twilio):
    cid = await calling(world, world.tms.add())
    await world.service.hear(cid, "STOP")
    await asyncio.sleep(0.05)
    assert world.channels.hung_up == ["CA1"]
    r = await from_twilio(world, world.channels.calls[0]["Url"])  # picked up in the last second
    assert r.text.endswith("<Response><Hangup/></Response>")
    assert await world.service.call(cid, "ops") == "OPTED_OUT"
    assert len(world.channels.calls) == 1


async def test_stop_while_we_are_dialling(world, twilio):
    world.channels.gate = asyncio.Event()
    cid = await calling(world, world.tms.add())
    await world.service.hear(cid, "STOP")
    await asyncio.sleep(0.05)
    assert world.channels.hung_up == []  # Twilio has not told us yet which call it is
    world.channels.gate.set()
    await asyncio.sleep(0.05)
    assert world.channels.hung_up == ["CA1"]


async def test_three_parcels_are_one_call_a_day(world, twilio):
    await calling(world, world.tms.add())
    second = await calling(world, world.tms.add(customer=somebody("+91 91670 21521")))
    assert len(world.channels.calls) == 1 and await status(world, second) == ("human", "no_reply")
    await calling(world, world.tms.add(customer=somebody("9000000002")))
    assert len(world.channels.calls) == 2


async def test_no_calls_at_night(world, twilio):
    world.now = world.now.replace(hour=20, minute=20)
    cid = await calling(world, world.tms.add())
    assert world.now.hour == 21 and world.channels.calls == []
    assert await status(world, cid) == ("human", "no_reply")


async def test_strangers_are_never_called(world, twilio, monkeypatch):
    """With one test phone set, only the desk can ring it, and only for its own feed."""
    monkeypatch.setattr(settings(), "call_to", "+919000000001")
    cid = await calling(world, world.tms.add())
    assert world.channels.calls == [] and await status(world, cid) == ("human", "no_reply")
    assert await world.service.call(cid, "ops") is None
    await asyncio.sleep(0.05)
    assert [c["To"] for c in world.channels.calls] == ["+919000000001"]
    eval_chat, _ = await world.chat(world.tms.add())
    assert await world.service.call(eval_chat, "ops") == "NO_PHONE"
    monkeypatch.setattr(settings(), "call_to", "")
    other = await live_chat(world)
    assert await world.service.call(other, "ops") == "NO_PHONE"


async def test_the_desk_knows_whose_phone_will_ring(world, twilio, monkeypatch):
    rings = world.service.calls.rings
    assert rings("live", "+919812345678") == "customer"
    assert (rings("demo", "+919812345678"), rings("eval", "+919812345678")) == ("browser", None)
    monkeypatch.setattr(settings(), "call_to", "+919000000001")
    assert rings("live", "+919812345678") == "test_phone"
    monkeypatch.setattr(settings(), "call_to", "")
    assert (rings("live", "+919812345678"), rings("demo", "")) == (None, "browser")


async def test_the_desk_lets_the_assistant_call(world, twilio, monkeypatch):
    cid = await live_chat(world)
    await world.service.take_over(cid, "ops")
    assert await world.service.call(cid, "ops") is None
    assert await world.service.call(cid, "ops") == "ALREADY_RINGING"
    assert await status(world, cid) == ("open", None)  # so that the keys are answered
    await asyncio.sleep(0.05)
    await from_twilio(world, world.channels.calls[0]["StatusCallback"], CallStatus="busy")
    assert await status(world, cid) == ("human", "no_reply")
    monkeypatch.setattr(calls, "CALLS_A_DAY", 1)
    assert await world.service.call(cid, "ops") == "ENOUGH_TODAY"


async def test_what_calls_cost(world):
    phone = Browser(world, await demo_chat(world))
    await phone.ring()
    await phone.press()
    world.now = world.now.replace(second=50)
    await phone.press("1")
    await phone.press("1")
    m = await metrics.summary("")
    assert (m["calls"]["made"], m["calls"]["answered"], m["calls"]["minutes"]) == (1, 1, 1)
    assert m["cost"]["calls"] == metrics.CALL_RUPEES
    assert m["cost"]["per_rescue"] > metrics.CALL_RUPEES
