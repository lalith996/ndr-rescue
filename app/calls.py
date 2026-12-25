"""One phone call to a customer who does not answer messages.

On a real phone it goes through Twilio. In the public demo it rings in the browser, so that
anyone can try it. Both work the same way: they ask for the next thing to say, with the key that
was pressed and the number of the step it was pressed in. What a key means is decided by
app/agent/call.py, and what comes of it by the chat.
"""

import asyncio
import base64
import hmac
import logging
import re
import secrets
from collections import Counter
from dataclasses import dataclass, field
from datetime import timedelta

import httpx

from app import db, live
from app.agent import replies
from app.agent.call import SPEAKS, aloud, script
from app.config import settings
from app.tms import TmsError

log = logging.getLogger(__name__)

API = "https://api.twilio.com/2010-04-01"
RINGS, LASTS = 60, 240  # seconds, before we stop waiting for somebody or for the end
PATIENCE, WAITS = 4, 3  # Twilio gives us five seconds for an answer. The TMS can need longer.
MISSES = 2  # wrong or missing keys in a row. Then it is a voicemail, or nobody is listening
CALLS_A_DAY = 20  # on real phones. Every one costs money, and the demo login is public


@dataclass
class Line:
    """What the phone does next: say this, then wait for a key, wait for us, or hang up."""

    step: int = 0
    said: list[str] = field(default_factory=list)  # as shown
    aloud: str = ""  # as spoken, with the keys
    voice: str = "en"
    keys: dict[str, str] = field(default_factory=dict)
    wait: bool = False  # ask again with the same step
    over: bool = False


class Calls:
    def __init__(self, service, transport: httpx.AsyncBaseTransport | None = None):
        self.service = service
        self.http = httpx.AsyncClient(timeout=15, transport=transport)
        self.working: dict[str, asyncio.Task] = {}  # the chat is dealing with a key
        self.waited: Counter[str] = Counter()

    async def start(self) -> None:
        for call in await db.rows("select id from calls where status <> 'ended'"):
            self.service.spawn(self._watch(call["id"]))

    # Ringing

    def rings(self, source: str, phone: str) -> str | None:
        """What rings if the desk asks for a call: browser, test_phone or customer. The button
        says so, because the desk should know who is about to pick up."""
        if source == "demo":
            return "browser"
        if not self._number(source, phone, by_desk=True):
            return None
        return "customer" if settings().call_to == "customer" else "test_phone"

    def _number(self, source: str, phone: str, by_desk: bool) -> str | None:
        """Sandbox parcels carry numbers of people we do not know. So nobody is called unless
        CALL_TO says who: one test phone, and then only by hand, or the customers themselves."""
        s = settings()
        ready = all((s.twilio_account_sid, s.twilio_auth_token, s.twilio_number, s.public_url))
        if not ready or source != "live":
            return None
        if s.call_to != "customer":
            return s.call_to if by_desk and s.call_to else None
        digits = re.sub(r"\D", "", phone)[-10:]
        return f"+91{digits}" if len(digits) == 10 else None

    async def ring(self, c: dict, asked_by: str | None = None) -> str | None:
        """Call this customer. Returns None, or the reason why not."""
        ndr = await db.row("select * from ndrs where id = %s", c["ndr"])
        way, number = "browser", None
        if c["source"] != "demo":
            way, number = "phone", self._number(c["source"], ndr["phone"], asked_by is not None)
            if not number:
                return "NO_PHONE"
            if not self.service.in_chat_hours():
                return "TOO_LATE"
            since = self.service.clock() - timedelta(days=1)
            today = await db.row(
                "select count(*) as n from calls where way = 'phone' and started_at > %s", since
            )
            if today["n"] >= CALLS_A_DAY:
                return "ENOUGH_TODAY"
        try:
            shipment = await (await self.service.tms(ndr["tenant_id"])).shipment(ndr["awb"])
        except TmsError:
            return "TMS_SILENT"
        if shipment["status"] != "NDR":
            return "NOT_WAITING"
        async with db.transaction():
            call = await db.row(
                """insert into calls (id, conversation_id, way, asked_by, started_at)
                   select %s, id, %s, %s::text, %s from conversations
                   where id = %s and status <> 'opted_out' for no key update
                   on conflict do nothing returning id""",
                secrets.token_urlsafe(12), way, asked_by, self.service.clock(), c["id"],
            )  # fmt: skip
            if not call:
                return "ALREADY_RINGING"
            await self.service.log(c["id"], "call_started", by=asked_by, way=way)
            self._tell(c["id"])
        self.service.spawn(self._watch(call["id"]))
        if number:
            self.service.spawn(self._dial(call["id"], number))
        return None

    async def _dial(self, call_id: str, number: str) -> None:
        s = settings()
        here = f"{s.public_url.rstrip('/')}/webhooks/voice/{call_id}"
        try:
            r = await self.http.post(
                f"{API}/Accounts/{s.twilio_account_sid}/Calls.json",
                data={
                    "To": number, "From": s.twilio_number, "Url": f"{here}/0", "Timeout": 30,
                    "TimeLimit": LASTS, "StatusCallback": f"{here}/status",
                },
                auth=(s.twilio_account_sid, s.twilio_auth_token),
            )  # fmt: skip
        except httpx.ConnectError:
            return await self.end(call_id, "failed", why="no connection to Twilio")
        except httpx.HTTPError:
            return None  # it may be ringing all the same, so do not dial twice
        if not r.is_success:
            return await self.end(call_id, "failed", why=f"Twilio error {_error_code(r)}")
        sid = r.json()["sid"]
        call = await db.row(
            "update calls set provider_id = %s where id = %s returning status", sid, call_id
        )
        if call["status"] == "ended":  # they said STOP while we were dialling
            await self._hang_up(sid)

    async def _hang_up(self, sid: str) -> None:
        s = settings()
        try:
            await self.http.post(
                f"{API}/Accounts/{s.twilio_account_sid}/Calls/{sid}.json",
                data={"Status": "completed"},
                auth=(s.twilio_account_sid, s.twilio_auth_token),
            )
        except httpx.HTTPError:
            log.warning("could not stop a call that is ringing")

    async def _watch(self, call_id: str) -> None:
        """Nobody picks up, a browser tab is closed, or Twilio's last word gets lost."""
        await asyncio.sleep(RINGS)
        call = await db.row("select status from calls where id = %s", call_id)
        if call["status"] == "ringing":
            return await self.end(call_id, "no-answer")
        await asyncio.sleep(LASTS)
        await self.end(call_id, "completed")

    # Talking

    async def turn(self, call_id: str, step: int, key: str = "") -> Line:
        """What to say next. Asking for the same step twice does nothing twice."""
        async with self.service.locks[f"call {call_id}"]:
            call = await db.row("select * from calls where id = %s", call_id)
            if call["status"] == "ended":
                return Line(over=True)
            before: list[str] = []
            if call["status"] == "ringing":
                call = await self._pick_up(call)
                before = ["call_hello"]
            elif step == call["step"] and call["menu"]:
                call, before = await self._press(call, key)
            return await self._say(call, before)

    async def _pick_up(self, call: dict) -> dict:
        await self.service.log(call["conversation_id"], "call_answered")
        self._tell(call["conversation_id"])
        return await db.row(
            """update calls set status = 'talking', step = 1, answered_at = %s where id = %s
               returning *""",
            self.service.clock(), call["id"],
        )  # fmt: skip

    async def _press(self, call: dict, key: str) -> tuple[dict, list[str]]:
        does = call["menu"].get(key)
        if not does:
            call = await db.row(
                "update calls set step = step + 1, misses = misses + 1 where id = %s returning *",
                call["id"],
            )
            return call, ["call_again"]
        seen = call["seen"]
        call = await db.row(
            """update calls set step = step + 1, misses = 0, view = %s, menu = null where id = %s
               returning *""",
            does.get("view"), call["id"],
        )  # fmt: skip
        if meaning := does.get("meaning"):
            self.working[call["id"]] = self.service.spawn(
                self.service.hear(
                    call["conversation_id"],
                    f"📞 {key}: {does['label']}",
                    meaning={**meaning, "by": "key", "after": seen},
                )
            )
        return call, []

    async def _say(self, call: dict, before: list[str]) -> Line:
        """Read out where the chat stands now."""
        cid, slow = call["conversation_id"], False
        if work := self.working.get(call["id"]):
            done, _ = await asyncio.wait({work}, timeout=PATIENCE)
            self.waited[call["id"]] += 1
            slow = not done
            if slow and self.waited[call["id"]] < WAITS:
                lang = (await self.service.load(cid))["lang"]
                return Line(call["step"], *_both(lang, "call_wait"), wait=True)
            self.working.pop(call["id"])
            self.waited.pop(call["id"])
        # Before we look at the chat: whatever comes in after this, we have not read out.
        seen = await db.row(
            """select coalesce(min(id) filter (where not handled) - 1, max(id)) as id
               from messages where conversation_id = %s""",
            cid,
        )
        chat = await self.service.agent(await self.service.load(cid))
        lang, voice = chat.m.lang, SPEAKS[chat.m.lang]
        if slow or call["misses"] >= MISSES:
            await self.end(call["id"], "completed")
            ending = ["call_saving", "call_bye"] if slow else ["call_bye"]
            return Line(call["step"], *_both(lang, *ending), over=True)
        shown = script(chat, lang, call["view"], before)
        spoken = script(chat, voice, call["view"], before)
        if shown.keys:
            await db.run(
                "update calls set menu = %s, seen = %s where id = %s",
                shown.keys, seen["id"], call["id"],
            )  # fmt: skip
        else:
            await self.end(call["id"], "completed")
        return Line(
            call["step"], shown.said, aloud(spoken, voice), voice,
            {key: does["label"] for key, does in shown.keys.items()}, over=not shown.keys,
        )  # fmt: skip

    # The end

    async def end(self, call_id: str, how: str, why: str = "") -> None:
        now = self.service.clock()
        async with db.transaction():
            call = await db.row(
                """update calls set status = 'ended', ended_at = %s, menu = null,
                          seconds = extract(epoch from %s - answered_at)
                   where id = %s and status <> 'ended' returning *""",
                now, now, call_id,
            )  # fmt: skip
            if not call:
                return
            cid, answered = call["conversation_id"], call["answered_at"] is not None
            how = "no-answer" if how == "completed" and not answered else how
            await self.service.log(cid, "call_ended", how=how, seconds=call["seconds"], why=why)
            self._tell(cid)
        if not answered:
            await self.service.nobody_answered(cid, call["started_at"])

    async def stop_ringing(self, cids: list[str]) -> None:
        """They said STOP. A call that is on its way to them must not arrive."""
        for ringing in await db.rows(
            "select id from calls where conversation_id = any(%s) and status = 'ringing'", cids
        ):
            await self.end(ringing["id"], "canceled")  # if they pick up now, we hang up
            # Read this only now: _dial stores it, and hangs up itself if the call has ended.
            call = await db.row("select provider_id from calls where id = %s", ringing["id"])
            if call["provider_id"]:
                await self._hang_up(call["provider_id"])

    def _tell(self, cid: str) -> None:
        db.on_commit(lambda: live.publish(live.chat(cid), "call"))


def _both(lang: str, *keys: str) -> tuple[list[str], str, str]:
    """The same few words to read and to hear."""
    shown, spoken = ([replies.render(k, each) for k in keys] for each in (lang, SPEAKS[lang]))
    return shown, " ".join(spoken), SPEAKS[lang]


def is_signed(path: str, form: list[tuple[str, str]], signature: str) -> bool:
    """Twilio signs the address it calls and every field it sends."""
    text = settings().public_url.rstrip("/") + path + "".join(k + v for k, v in sorted(form))
    ours = hmac.digest(settings().twilio_auth_token.encode(), text.encode(), "sha1")
    return hmac.compare_digest(base64.b64encode(ours), signature.encode())


def _error_code(r: httpx.Response) -> int:
    try:
        return r.json()["code"]
    except (ValueError, KeyError, TypeError):
        return r.status_code
