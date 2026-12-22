"""Runs conversations: loads them, lets the agent decide, stores the result, sends writes.

One process owns everything, so a lock per conversation is enough to keep turns in order.
Nothing here polls the database while idle (Neon bills for that); timers live in memory and
are rebuilt from the database on start.
"""

import asyncio
import base64
import hashlib
import json
import logging
import re
import secrets
from collections import defaultdict
from datetime import datetime, timedelta

from cryptography.fernet import Fernet
from psycopg.errors import UniqueViolation

from app import db, live, llm
from app.agent.chat import Brand, Case, Chat, Memory, Written
from app.agent.slots import IST
from app.agent.understand import understand
from app.config import settings
from app.tms import Tms, TmsRejected, TmsUnavailable

log = logging.getLogger(__name__)

RETRY_AFTER = [20, 60, 120, 300, 600, 900]  # seconds, for writes the TMS never answered
CHAT_HOURS = range(9, 21)  # IST. We do not start or remind outside these.


class Service:
    def __init__(self, transport=None, clock=lambda: datetime.now(IST), gemini=None):
        self.transport = transport  # a fake TMS in tests
        self.clock = clock
        self.gemini = gemini
        self.fernet = Fernet(_fernet_key(settings().secret_key))
        self.clients: dict[str, Tms] = {}
        self.locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        self.due: dict[str, datetime] = {}
        self.wake = asyncio.Event()
        self.tasks: set[asyncio.Task] = set()

    # Start and stop

    async def start(self) -> None:
        for c in await db.rows("select id, due_at from conversations where due_at is not null"):
            self.due[c["id"]] = c["due_at"]
        for w in await db.rows(
            "select distinct conversation_id from writes where status = 'pending'"
        ):
            self.spawn(self._finish_later(w["conversation_id"]))
        self.spawn(self._timers())

    async def stop(self) -> None:
        for task in self.tasks:
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        for client in self.clients.values():
            await client.close()

    def spawn(self, work) -> None:
        task = asyncio.create_task(work)
        self.tasks.add(task)
        task.add_done_callback(self._task_done)

    def _task_done(self, task: asyncio.Task) -> None:
        self.tasks.discard(task)
        if not task.cancelled() and task.exception():
            log.error("background task failed", exc_info=task.exception())

    # TMS tenants. Keys are stored encrypted and only their hash is ever logged.

    async def tenant(self, api_key: str, kind: str) -> str:
        tenant_id = hashlib.sha256(api_key.encode()).hexdigest()[:16]
        if tenant_id not in self.clients:
            await db.run(
                "insert into tenants (id, kind, api_key) values (%s, %s, %s) on conflict do nothing",
                tenant_id, kind, self.fernet.encrypt(api_key.encode()).decode(),
            )  # fmt: skip
            self.clients[tenant_id] = self._client(api_key)
        return tenant_id

    async def tms(self, tenant_id: str) -> Tms:
        if tenant_id not in self.clients:
            row = await db.row("select api_key from tenants where id = %s", tenant_id)
            api_key = self.fernet.decrypt(row["api_key"].encode()).decode()
            self.clients[tenant_id] = self._client(api_key)
        return self.clients[tenant_id]

    def _client(self, api_key: str) -> Tms:
        backoff = 0 if self.transport else 0.5
        return Tms(settings().tms_base_url, api_key, transport=self.transport, backoff=backoff)

    # Conversations

    async def open(
        self,
        tenant_id: str,
        awb: str,
        source: str,
        *,
        lose_responses: bool = False,
        background: bool = False,
    ) -> dict | None:
        """Start the conversation for a failed delivery, or return the one already running."""
        tms = await self.tms(tenant_id)
        async with self.locks[f"{tenant_id}:{awb}"]:
            ndr, shipment = await asyncio.gather(
                tms.ndr(awb, background), tms.shipment(awb, background)
            )
            if not ndr:
                return None
            ndr_row = await self.save_ndr(tenant_id, ndr, shipment)
            if existing := await self._running(ndr_row, source):
                return existing
            if source == "live" and shipment["status"] != "NDR":
                return None  # someone already sorted it out, so leave the customer alone

            case = _case(ndr_row)
            contact = _contact(ndr_row, source)
            opted_out = shipment["opted_out"] or await db.row(
                "select 1 from opt_outs where tenant_id = %s and contact = %s", tenant_id, contact
            )
            chat = Chat(case, await self.brand(case.brand), Memory(), None, self.clock())
            opening = None if opted_out else chat.open()
            if opted_out:
                chat.m.status = "opted_out"
            conversation = await db.row(
                """insert into conversations (id, ndr, source, status, outcome, lang, memory, lose_responses)
                   values (%s, %s, %s, %s, %s, %s, %s, %s) returning *""",
                secrets.token_urlsafe(12), ndr_row["id"], source, chat.m.status, chat.m.outcome,
                chat.m.lang, chat.m.dump(), lose_responses,
            )  # fmt: skip
            cid = conversation["id"]
            await self.log(
                cid, "ndr_received", reason=case.reason, remark=case.remark, source=source
            )
            if opening:
                await self._send(cid, "agent", opening)
                await self._set_due(cid, chat.m, reminded=False)
            else:
                await self.log(cid, "not_contacted", why="customer opted out earlier")
            live.publish("console", "conversation", id=cid)
            return conversation

    async def _running(self, ndr_row: dict, source: str) -> dict | None:
        found = await db.row(
            "select * from conversations where ndr = %s and not superseded", ndr_row["id"]
        )
        if not found or source != "eval" or found["status"] == "opted_out":
            return found
        # A test run that starts again on the same shipment expects a fresh chat.
        heard = await db.row(
            "select 1 from messages where conversation_id = %s and sender = 'customer' limit 1",
            found["id"],
        )
        if not heard:
            return found
        self.due.pop(found["id"], None)
        await db.run(
            "update conversations set superseded = true, due_at = null where id = %s", found["id"]
        )
        return None

    async def hear(self, cid: str, text: str) -> str | None:
        """One customer message in, at most one reply out, after any TMS write is finished."""
        async with self.locks[cid]:
            c = await self.load(cid)
            await self._send(cid, "customer", text)
            chat, before = await self._chat(c), c["status"]
            if before == "opted_out":
                return None
            reading, usage = await understand(text, chat.case, chat.m, self.clock(), self.gemini)
            if usage:
                await db.run(
                    """insert into llm_calls (conversation_id, model, tokens_in, tokens_out, ms, ok)
                       values (%s, %s, %s, %s, %s, %s)""",
                    cid, usage.model, usage.tokens_in, usage.tokens_out, usage.ms, usage.ok,
                )  # fmt: skip
            await self.log(cid, "understood", **reading.summary())
            if "never_came" in reading.wants:
                await self.log(cid, "courier_never_came")
            answer = await chat.hear(reading)
            await self._save(c, chat, answer)
            return answer

    async def load(self, cid: str) -> dict | None:
        return await db.row("select * from conversations where id = %s", cid)

    async def _chat(self, c: dict) -> Chat:
        ndr = await db.row("select * from ndrs where id = %s", c["ndr"])
        case, memory = _case(ndr), Memory(**c["memory"])
        desk = Outbox(self, c, ndr)
        return Chat(case, await self.brand(case.brand), memory, desk, self.clock())

    async def _save(self, c: dict, chat: Chat, answer: str | None) -> None:
        m, cid, now = chat.m, c["id"], self.clock()
        if answer:
            await self._send(cid, "agent", answer)
        done = m.status == "resolved" or m.outcome is not None
        await db.run(
            """update conversations set status = %s, outcome = %s, handoff_reason = %s, lang = %s,
                      memory = %s, updated_at = %s, replied_at = coalesce(replied_at, %s),
                      resolved_at = coalesce(resolved_at, %s)
               where id = %s""",
            m.status, m.outcome, m.handoff_reason, m.lang, m.dump(), now, now,
            now if done else None, cid,
        )  # fmt: skip
        if m.status != c["status"]:
            details = {"reason": m.handoff_reason} if m.status == "human" else {}
            await self.log(cid, f"now_{m.status}", outcome=m.outcome, **details)
        if m.status == "opted_out":
            ndr = await db.row("select * from ndrs where id = %s", c["ndr"])
            await db.run(
                "insert into opt_outs (tenant_id, contact) values (%s, %s) on conflict do nothing",
                ndr["tenant_id"], _contact(ndr, c["source"]),
            )  # fmt: skip
            await self._silence_other_chats(ndr, cid)
        await self._set_due(cid, m, reminded=c["reminded_at"] is not None)
        if chat.desk.unanswered:
            self.spawn(self._finish_later(cid))
        live.publish("console", "conversation", id=cid)

    async def _silence_other_chats(self, ndr: dict, cid: str) -> None:
        """STOP covers the person, so close their other open chats too."""
        others = await db.rows(
            """update conversations c set status = 'opted_out', due_at = null,
                      memory = memory || '{"status": "opted_out"}'
               from ndrs n where n.id = c.ndr and n.tenant_id = %s and n.phone = %s and n.phone <> ''
                    and c.source = 'live' and c.id <> %s and c.status <> 'opted_out'
                    and exists (select 1 from conversations where id = %s and source = 'live')
               returning c.id""",
            ndr["tenant_id"], ndr["phone"], cid, cid,
        )  # fmt: skip
        for other in others:
            self.due.pop(other["id"], None)
            await self.log(other["id"], "now_opted_out", why="said STOP in another chat")

    async def _send(self, cid: str, sender: str, text: str) -> None:
        message = await db.row(
            """insert into messages (conversation_id, sender, text, at) values (%s, %s, %s, %s)
               returning id, sender, text, at""",
            cid, sender, text, self.clock(),
        )  # fmt: skip
        live.publish(cid, "message", message={**message, "at": message["at"].isoformat()})

    async def log(self, cid: str, kind: str, **detail) -> None:
        detail = {k: v for k, v in detail.items() if v not in (None, "", [])}
        await db.run(
            "insert into events (conversation_id, kind, detail, at) values (%s, %s, %s, %s)",
            cid, kind, detail, self.clock(),
        )  # fmt: skip
        live.publish(cid, "event")

    async def brand(self, name: str) -> Brand:
        row = await db.row("select * from brands where name = %s", name)
        if not row:
            return Brand()
        return Brand(row["tone"], tuple(row["actions"]), tuple(row["languages"]))

    async def save_ndr(self, tenant_id: str, ndr: dict, shipment: dict | None = None) -> dict:
        ship = shipment or {}
        customer = ndr.get("customer") or {}
        return await db.row(
            """insert into ndrs (tenant_id, ndr_id, awb, brand, reason, remark, customer_name, phone,
                      language, address, item, payment_mode, cod_amount, attempt_no, failed_at,
                      tms_status, next_attempt)
               values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
               on conflict (tenant_id, ndr_id) do update set
                      address = excluded.address, payment_mode = excluded.payment_mode,
                      tms_status = excluded.tms_status, next_attempt = excluded.next_attempt
               returning *""",
            tenant_id, ndr["ndr_id"], ndr["awb"], ndr["brand"], ndr["reason_code"],
            ndr.get("courier_remark") or "", customer.get("name") or "", customer.get("phone") or "",
            customer.get("preferred_language"), ship.get("address") or ndr["address"],
            ", ".join(i["name"] for i in ndr.get("items") or []),
            ship.get("payment_mode") or ndr["payment_mode"], ndr["cod_amount"], ndr["attempt_no"],
            ndr["attempted_at"], ship.get("status") or "NDR", ship.get("next_attempt"),
        )  # fmt: skip

    # The desk

    async def take_over(self, cid: str, who: str) -> None:
        await self._desk_status(cid, "human", "taken_over", "desk_took_over", who)

    async def release(self, cid: str, who: str) -> None:
        await self._desk_status(cid, "open", None, "back_to_agent", who)

    async def _desk_status(self, cid, status, reason, event, who) -> None:
        async with self.locks[cid]:
            c = await self.load(cid)
            if c["status"] == "opted_out":
                return
            memory = Memory(**c["memory"])
            memory.status, memory.handoff_reason = status, reason
            await db.run(
                """update conversations set status = %s, handoff_reason = %s, memory = %s,
                          updated_at = %s where id = %s""",
                status, reason, memory.dump(), self.clock(), cid,
            )  # fmt: skip
            await self.log(cid, event, by=who)
            await self._set_due(cid, memory, reminded=c["reminded_at"] is not None)
            live.publish("console", "conversation", id=cid)

    async def desk_reply(self, cid: str, text: str, who: str) -> bool:
        """False if the customer opted out: the desk may not message them either."""
        if (await self.load(cid))["status"] == "opted_out":
            return False
        await self.take_over(cid, who)
        await self._send(cid, "desk", text)
        live.publish("console", "conversation", id=cid)
        return True

    async def desk_action(self, cid: str, action: str, body: dict, who: str) -> Written:
        """A booking, return or payment link made by a person, through the same outbox."""
        async with self.locks[cid]:
            c = await self.load(cid)
            chat = await self._chat(c)
            await self.log(cid, "desk_action", action=action, by=who)
            written = await chat.desk.write(action, body)
            if written.status == "done":
                _settle(chat.m, action, body)
            await self._save(c, chat, None)
            return written

    # Timers: one reminder, then a person

    async def _set_due(self, cid: str, m: Memory, *, reminded: bool) -> None:
        due = None
        if m.status == "open" and not m.saving:
            s = settings()
            minutes = s.handoff_minutes if reminded else s.reminder_minutes
            due = self.clock() + timedelta(minutes=minutes)
            due = due if reminded else _in_chat_hours(due)
        if due:
            self.due[cid] = due
        else:
            self.due.pop(cid, None)
        await db.run("update conversations set due_at = %s where id = %s", due, cid)
        self.wake.set()

    async def _timers(self) -> None:
        while True:
            self.wake.clear()
            now = self.clock()
            for cid in [c for c, due in self.due.items() if due <= now]:
                self.due.pop(cid, None)
                try:
                    await self.nudge(cid)
                except Exception:
                    log.exception("reminder failed for %s", cid)
                    self.due[cid] = now + timedelta(minutes=5)
            wait = (min(self.due.values()) - self.clock()).total_seconds() if self.due else None
            try:
                await asyncio.wait_for(self.wake.wait(), wait if wait is None else max(wait, 0.05))
            except TimeoutError:
                pass

    async def nudge(self, cid: str) -> None:
        """No reply yet: remind once, and the next time hand over to the desk."""
        async with self.locks[cid]:
            c = await self.load(cid)
            if c["status"] != "open" or not c["due_at"] or c["due_at"] > self.clock():
                return
            chat = await self._chat(c)
            if c["reminded_at"]:
                chat.m.status, chat.m.handoff_reason = "human", "no_reply"
                await db.run(
                    """update conversations set status = 'human', handoff_reason = 'no_reply',
                              memory = %s, updated_at = %s where id = %s""",
                    chat.m.dump(), self.clock(), cid,
                )  # fmt: skip
                await self.log(cid, "now_human", reason="no_reply")
            else:
                await self._send(cid, "agent", chat.remind())
                await self.log(cid, "reminder_sent")
                await db.run(
                    "update conversations set reminded_at = %s, memory = %s where id = %s",
                    self.clock(), chat.m.dump(), cid,
                )  # fmt: skip
            await self._set_due(cid, chat.m, reminded=True)
            live.publish("console", "conversation", id=cid)

    # Writes the TMS never answered

    async def _finish_later(self, cid: str) -> None:
        """Keep retrying with the same key, then tell the customer how it ended."""
        for delay in RETRY_AFTER:
            await asyncio.sleep(0.01 if self.transport else delay)
            async with self.locks[cid]:
                c = await self.load(cid)
                chat = await self._chat(c)
                answer = None
                if chat.m.saving:  # the customer is waiting for a confirmation
                    answer = await chat.carry_on()
                else:  # an opt-out, or something the desk did
                    for w in await db.rows(
                        "select * from writes where conversation_id = %s and status = 'pending'",
                        cid,
                    ):
                        written = await chat.desk.write(w["action"], w["body"])
                        if written.status == "done" and w["action"] != "opt_out":
                            _settle(chat.m, w["action"], w["body"])
                if not chat.desk.unanswered:
                    await self._save(c, chat, answer)
                    return
        async with self.locks[cid]:
            c = await self.load(cid)
            chat = await self._chat(c)
            chat.m.saving = False
            answer = None
            if chat.m.status == "open":
                answer = chat.give_up()
            await self._save(c, chat, answer)


def _settle(m: Memory, action: str, body: dict) -> None:
    """Record what a person at the desk did."""
    m.outcome = action
    if action == "prepaid":
        return
    m.status, m.handoff_reason, m.plan = "resolved", None, {}
    if action == "reattempt":
        m.booked = {"date": body["date"], "slot": body["slot"]}


class Outbox:
    """How the agent writes to the TMS: stored first, sent with a fixed key, then checked."""

    def __init__(self, service: Service, conversation: dict, ndr: dict):
        self.service, self.c, self.ndr = service, conversation, ndr
        self.unanswered = False  # a write we have to finish later

    async def check_pincode(self, pincode: str) -> str:
        tms = await self.service.tms(self.ndr["tenant_id"])
        try:
            found = await tms.pincode(pincode)
        except TmsUnavailable:
            return "ok"  # the TMS checks again when we write the address
        except TmsRejected:
            return "invalid"
        state = "ok" if found["serviceable"] else "not_served" if found["valid"] else "invalid"
        await self.service.log(self.c["id"], "pincode_checked", result=state)
        return state

    async def write(self, action: str, body: dict) -> Written:
        cid, awb = self.c["id"], self.ndr["awb"]
        tms = await self.service.tms(self.ndr["tenant_id"])
        # The same wish always gets the same key, so no retry, restart or repeated
        # message can turn it into a second TMS write.
        wish = json.dumps(
            [self.ndr["tenant_id"], self.ndr["ndr_id"], action, _essence(body)], sort_keys=True
        )
        key = hashlib.sha256(wish.encode()).hexdigest()[:32]
        try:
            row = await db.row(
                """insert into writes (conversation_id, ndr, action, body, idem_key)
                   values (%s, %s, %s, %s, %s)
                   on conflict (idem_key) do update set status =
                       case when writes.status = 'rejected' then 'pending' else writes.status end
                   returning *""",
                cid, self.ndr["id"], action, body, key,
            )  # fmt: skip
        except UniqueViolation:  # one_reattempt_per_ndr
            await self.service.log(cid, "double_booking_blocked", action=action)
            return Written("rejected", "ALREADY_BOOKED")
        if row["status"] == "done":
            return Written("done", shipment=row["result"])
        if row["status"] == "mismatch":
            return Written("rejected", "STATE_DIFFERS")
        body = row["body"]  # a retry must repeat the first body exactly

        lose = self.c["lose_responses"] and row["attempts"] == 0
        try:
            shipment, tries = await tms.write(awb, action, body, key, lose_response=lose)
        except TmsRejected as e:
            await self._finish(row, "rejected", e.tries, error=e.code)
            return Written("rejected", e.code)
        except TmsUnavailable as e:
            shipment, tries = await self._read_back(tms, action, body), e.tries
            if not shipment:
                self.unanswered = True
                await self._finish(row, "pending", tries, error="no answer from TMS")
                return Written("pending")
            tries.append("found it on read-back")

        if action == "reattempt" and not _landed(action, body, shipment):
            # The TMS holds some other booking. Still counts as booked, so nobody adds another.
            await self._finish(row, "mismatch", tries, error="TMS shows a different slot")
            return Written("rejected", "STATE_DIFFERS")
        await self._finish(row, "done", tries, shipment=shipment)
        return Written("done", shipment=shipment)

    async def _read_back(self, tms: Tms, action: str, body: dict) -> dict | None:
        try:
            shipment = await tms.shipment(self.ndr["awb"])
        except (TmsUnavailable, TmsRejected):
            return None
        return shipment if _landed(action, body, shipment) else None

    async def _finish(self, row, status, tries, *, shipment=None, error=None) -> None:
        sent = sum(t != "found it on read-back" for t in tries)
        await db.run(
            """update writes set status = %s, attempts = attempts + %s, result = %s, error = %s,
                      done_at = %s where id = %s""",
            status, sent, shipment, error, self.service.clock() if status == "done" else None, row["id"],
        )  # fmt: skip
        if shipment:
            await db.run(
                """update ndrs set tms_status = %s, next_attempt = %s, address = %s, payment_mode = %s
                   where id = %s""",
                shipment.get("status"), shipment.get("next_attempt"), shipment.get("address"),
                shipment.get("payment_mode"), self.ndr["id"],
            )  # fmt: skip
        body = row["body"]
        what = f"{body['date']} {body['slot']}" if row["action"] == "reattempt" else None
        await self.service.log(
            self.c["id"], "tms_write", action=row["action"], status=status, tries=tries,
            key=row["idem_key"][:8], what=what, error=error,
        )  # fmt: skip


def _essence(body: dict) -> dict:
    """The part of a write that makes it the same wish. A changed courier note does not."""
    return {k: v for k, v in body.items() if k not in ("note", "reason")}


def _landed(action: str, body: dict, shipment: dict) -> bool:
    """Does the shipment show what we asked for?"""
    match action:
        case "reattempt":
            return shipment.get("next_attempt") == {"date": body["date"], "slot": body["slot"]}
        case "address":
            address = shipment.get("address") or {}
            return (
                address.get("pincode") == body["pincode"] and address.get("line1") == body["line1"]
            )
        case "prepaid":
            return shipment.get("payment_mode") != "COD"
        case "rto":
            return shipment.get("status") == "RTO_CONFIRMED"
        case "opt_out":
            return bool(shipment.get("opted_out"))
    return False


def _case(ndr: dict) -> Case:
    return Case(
        awb=ndr["awb"],
        brand=ndr["brand"],
        reason=ndr["reason"],
        remark=ndr["remark"],
        name=ndr["customer_name"],
        item=ndr["item"],
        amount=int(ndr["cod_amount"]),
        language=ndr["language"],
        address=ndr["address"],
        prepaid=ndr["payment_mode"] != "COD",
        failed_at=ndr["failed_at"],
        status=ndr["tms_status"],
        next_attempt=ndr["next_attempt"],
    )


def _contact(ndr: dict, source: str) -> str:
    """Who opted out. A phone number for real customers, but every sandbox NDR shares one
    phone, so test chats opt out per shipment."""
    phone = re.sub(r"\D", "", ndr["phone"])[-10:]
    person = phone if source == "live" and phone else ndr["awb"]
    return hashlib.sha256(f"{settings().secret_key}:{person}".encode()).hexdigest()


def _in_chat_hours(at: datetime) -> datetime:
    at = at.astimezone(IST)
    if at.hour in CHAT_HOURS:
        return at
    morning = at.replace(hour=CHAT_HOURS.start, minute=0, second=0, microsecond=0)
    return morning if at.hour < CHAT_HOURS.start else morning + timedelta(days=1)


def _fernet_key(secret: str) -> bytes:
    return base64.urlsafe_b64encode(hashlib.sha256(secret.encode()).digest())


def create() -> Service:
    return Service(gemini=llm.from_settings())
