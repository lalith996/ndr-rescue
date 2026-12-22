"""Runs conversations: loads them, lets the agent decide, stores the result, sends writes.

One process owns everything, so a lock per conversation is enough to keep turns in order.
Nothing here polls the database while idle (Neon bills for that); timers live in memory and
are rebuilt from the database on start.
"""

import asyncio
import base64
import hashlib
import logging
import re
import secrets
from collections import defaultdict
from datetime import datetime, timedelta
from itertools import chain, repeat

from cryptography.fernet import Fernet

from app import db, live, llm
from app.agent.chat import Brand, Case, Chat, Memory, Written
from app.agent.slots import IST
from app.agent.understand import understand
from app.config import settings
from app.outbox import Outbox
from app.tms import Tms

log = logging.getLogger(__name__)

RETRY_AFTER = [20, 60, 120, 300, 600, 900]  # seconds, for writes the TMS never answered
THEN_EVERY = 1800  # a person knows by now, but the write is still ours to finish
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
        self.finishing: set[str] = set()  # chats with unfinished writes

    # Start and stop

    async def start(self) -> None:
        for c in await db.rows("select id, due_at from conversations where due_at is not null"):
            self.due[c["id"]] = c["due_at"]
        for c in await db.rows(
            """select conversation_id as id from writes where status = 'pending'
               union select id from conversations where memory->>'saving' = 'true'"""
        ):
            self.spawn(self._finish_later(c["id"]))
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
            # No await before this line: two clients for one key would double its rate limit.
            self.clients[tenant_id] = self._client(api_key)
            await db.run(
                "insert into tenants (id, kind, api_key) values (%s, %s, %s) on conflict do nothing",
                tenant_id, kind, self.fernet.encrypt(api_key.encode()).decode(),
            )  # fmt: skip
        return tenant_id

    async def forget_tenant(self, tenant_id: str) -> None:
        """The TMS does not know this key, so do not keep it."""
        self.clients.pop(tenant_id, None)
        await db.run(
            """delete from tenants t where id = %s
                   and not exists (select 1 from ndrs where tenant_id = t.id)""",
            tenant_id,
        )

    async def tms(self, tenant_id: str) -> Tms:
        if tenant_id not in self.clients:
            row = await db.row("select api_key from tenants where id = %s", tenant_id)
            api_key = self.fernet.decrypt(row["api_key"].encode()).decode()
            if tenant_id not in self.clients:  # someone else may have made it meanwhile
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
            await self.log(cid, "ndr_received", reason=case.reason, source=source)
            if opening:
                await self._send(cid, "agent", opening)
                await self._set_due(cid, chat.m, reminded=False)
            else:
                await self.log(cid, "not_contacted", why="customer opted out earlier")
            live.publish(live.CONSOLE, "conversation", id=cid)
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
        async with self.locks[found["id"]]:  # let a turn that is still running finish first
            self.due.pop(found["id"], None)
            await db.run(
                """update conversations set superseded = true, due_at = null,
                          memory = memory || '{"saving": false}' where id = %s""",
                found["id"],
            )
        return None

    async def hear(self, cid: str, text: str) -> str | None:
        """One customer message in, at most one reply out, after any TMS write is finished."""
        async with self.locks[cid]:
            c = await self.load(cid)
            await self._send(cid, "customer", text)
            if c["status"] == "opted_out":
                return None
            chat = await self._chat(c)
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
            if reading.opt_out:
                await self._silence(c)
            answer = await chat.hear(reading)
            return answer if await self._save(c, chat, answer, replied=True) else None

    async def load(self, cid: str) -> dict | None:
        return await db.row("select * from conversations where id = %s", cid)

    async def _chat(self, c: dict) -> Chat:
        ndr = await db.row("select * from ndrs where id = %s", c["ndr"])
        case, memory = _case(ndr), Memory(**c["memory"])
        desk = Outbox(self, c, ndr, memory)
        return Chat(case, await self.brand(case.brand), memory, desk, self.clock())

    async def _save(
        self, c: dict, chat: Chat, answer: str | None, *, replied: bool = False
    ) -> bool:
        """Send the answer and store the state. False if the customer has said STOP."""
        m, cid, now = chat.m, c["id"], self.clock()
        goodbye = m.status == "opted_out" and c["status"] != "opted_out"
        if answer and not await self._send(cid, "agent", answer, goodbye=goodbye):
            return False
        done = m.status == "resolved" or m.outcome is not None
        saved = await db.row(
            """update conversations set status = %s, outcome = %s, handoff_reason = %s, lang = %s,
                      memory = %s, updated_at = %s, replied_at = coalesce(replied_at, %s),
                      resolved_at = coalesce(resolved_at, %s)
               where id = %s and (status <> 'opted_out' or %s) returning id""",
            m.status, m.outcome, m.handoff_reason, m.lang, m.dump(), now, now if replied else None,
            now if done else None, cid, m.status == "opted_out",
        )  # fmt: skip
        if not saved:
            return False
        if m.status != c["status"]:
            details = {"reason": m.handoff_reason} if m.status == "human" else {}
            await self.log(cid, f"now_{m.status}", outcome=m.outcome, **details)
        await self._set_due(cid, m, reminded=c["reminded_at"] is not None)
        if chat.desk.unanswered:
            self.spawn(self._finish_later(cid))
        live.publish(live.CONSOLE, "conversation", id=cid)
        return True

    async def _silence(self, c: dict) -> None:
        """STOP covers the person, not the parcel. It is stored for all their chats before we
        call the TMS, so a slow TMS or a restart cannot undo it."""
        cid, ndr = c["id"], await db.row("select * from ndrs where id = %s", c["ndr"])
        await db.run(
            "insert into opt_outs (tenant_id, contact) values (%s, %s) on conflict do nothing",
            ndr["tenant_id"], _contact(ndr, c["source"]),
        )  # fmt: skip
        phone = _digits(ndr["phone"]) if c["source"] == "live" else ""
        silenced = await db.rows(
            """update conversations c set status = 'opted_out', due_at = null,
                      memory = memory || '{"status": "opted_out", "plan": {}, "saving": false}'
               from ndrs n where n.id = c.ndr and c.status <> 'opted_out' and (c.id = %s
                    or (%s <> '' and c.source = 'live' and n.tenant_id = %s
                        and right(regexp_replace(n.phone, '\\D', '', 'g'), 10) = %s))
               returning c.id""",
            cid, phone, ndr["tenant_id"], phone,
        )  # fmt: skip
        ids = [other["id"] for other in silenced]
        await db.run(
            """update writes set status = 'cancelled', error = 'customer said STOP'
               where conversation_id = any(%s) and status = 'pending' and action <> 'opt_out'""",
            ids,
        )
        for other in ids:
            self.due.pop(other, None)
            if other != cid:
                await self.log(other, "now_opted_out", why="said STOP in another chat")
                live.publish(live.CONSOLE, "conversation", id=other)

    async def _send(self, cid: str, sender: str, text: str, *, goodbye: bool = False) -> bool:
        """The only way a message gets out. After STOP it lets nothing pass but the goodbye."""
        message = await db.row(
            """insert into messages (conversation_id, sender, text, at)
               select id, %s, %s, %s from conversations
               where id = %s and (status <> 'opted_out' or %s) returning id, sender, text, at""",
            sender, text, self.clock(), cid, goodbye or sender == "customer",
        )  # fmt: skip
        if message:
            live.publish(
                live.chat(cid), "message", message={**message, "at": message["at"].isoformat()}
            )
        return bool(message)

    async def log(self, cid: str, kind: str, **detail) -> None:
        detail = {k: v for k, v in detail.items() if v not in (None, "", [])}
        await db.run(
            "insert into events (conversation_id, kind, detail, at) values (%s, %s, %s, %s)",
            cid, kind, detail, self.clock(),
        )  # fmt: skip
        live.publish(live.chat(cid), "event")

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
        async with self.locks[cid]:
            await self._change_hands(await self.load(cid), "human", "desk_took_over", who)

    async def release(self, cid: str, who: str) -> None:
        async with self.locks[cid]:
            await self._change_hands(await self.load(cid), "open", "back_to_agent", who)

    async def _change_hands(self, c: dict, status: str, event: str, who: str) -> None:
        if c["status"] == "opted_out":
            return
        cid, m = c["id"], Memory(**c["memory"])
        if status == "open" and m.is_settled:
            status = "resolved"  # booked or returned: nothing left to ask this customer
        m.status, m.handoff_reason = status, "taken_over" if status == "human" else None
        await db.run(
            """update conversations set status = %s, handoff_reason = %s, memory = %s,
                      updated_at = %s where id = %s and status <> 'opted_out'""",
            m.status, m.handoff_reason, m.dump(), self.clock(), cid,
        )  # fmt: skip
        await self.log(cid, event, by=who)
        await self._set_due(cid, m, reminded=c["reminded_at"] is not None)
        live.publish(live.CONSOLE, "conversation", id=cid)

    async def desk_reply(self, cid: str, text: str, who: str) -> bool:
        """False if the customer opted out: the desk may not message them either."""
        if (await self.load(cid))["status"] == "opted_out":
            return False
        async with self.locks[cid]:
            c = await self.load(cid)
            if c["handoff_reason"] != "taken_over":
                await self._change_hands(c, "human", "desk_took_over", who)
            sent = await self._send(cid, "desk", text)
            live.publish(live.CONSOLE, "conversation", id=cid)
            return sent

    async def desk_action(self, cid: str, action: str, body: dict, who: str) -> Written:
        """A booking, return or payment link made by a person, through the same outbox."""
        async with self.locks[cid]:
            c = await self.load(cid)
            if c["status"] == "opted_out":
                return Written("rejected", "OPTED_OUT")
            chat = await self._chat(c)
            await self.log(cid, "desk_action", action=action, by=who)
            written = await chat.desk.write(action, body)
            told = chat.desk_did(action, written.shipment) if written.status == "done" else None
            await self._save(c, chat, told)
            return written

    # Timers: one reminder, then a person

    async def _set_due(self, cid: str, m: Memory, *, reminded: bool) -> None:
        due = None
        if m.status == "open" and not m.saving and not m.is_settled:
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
                if self.due.get(cid, now) > now:
                    continue  # the customer wrote while we were busy with another reminder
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
            if c["status"] != "open" or not c["due_at"]:
                return
            now = self.clock()
            # After a restart a reminder can be hours late. It still waits for the morning.
            due = c["due_at"] if c["due_at"] > now or c["reminded_at"] else _in_chat_hours(now)
            if due > now:
                self.due[cid] = due
                return self.wake.set()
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
            live.publish(live.CONSOLE, "conversation", id=cid)

    # Writes the TMS never answered

    async def _finish_later(self, cid: str) -> None:
        """Try again with the same key until the TMS answers. After half an hour a person is told."""
        if cid in self.finishing:
            return
        self.finishing.add(cid)
        try:
            for n, delay in enumerate(chain(RETRY_AFTER, repeat(THEN_EVERY)), start=1):
                await asyncio.sleep(0.01 if self.transport else delay)
                try:
                    if await self._finish_writes(cid, give_up=n == len(RETRY_AFTER)):
                        return
                except Exception:  # one lost database connection must not end the retries
                    log.exception("retry failed for %s", cid)
        finally:
            self.finishing.discard(cid)

    async def _finish_writes(self, cid: str, give_up: bool) -> bool:
        async with self.locks[cid]:
            c = await self.load(cid)
            if c["superseded"]:
                return True
            chat, said = await self._chat(c), []
            if chat.m.saving:  # the customer said yes, so finish everything they agreed to
                said.append(await chat.carry_on())
            for w in await db.rows(  # an opt-out, or something the desk did
                "select * from writes where conversation_id = %s and status = 'pending' order by id",
                cid,
            ):
                if chat.desk.unanswered:
                    break
                written = await chat.desk.write(w["action"], w["body"])
                if written.status == "done" and w["action"] != "opt_out":
                    said.append(chat.landed_late(w["action"], written.shipment))
            unanswered = chat.desk.unanswered
            if unanswered and give_up:
                said.append(chat.give_up())
            await self._save(c, chat, "\n\n".join(filter(None, said)) or None)
            return not unanswered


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
    phone = _digits(ndr["phone"])
    person = phone if source == "live" and phone else ndr["awb"]
    return hashlib.sha256(f"{settings().secret_key}:{person}".encode()).hexdigest()


def _digits(phone: str) -> str:
    """The same number arrives as 9167021521 and as +91 91670 21521."""
    return re.sub(r"\D", "", phone)[-10:]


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
