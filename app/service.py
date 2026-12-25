"""Runs conversations: loads them, lets the agent decide, stores the result, sends writes.

One process owns everything, so a lock per conversation is enough to keep turns in order.
Nothing here polls the database while idle (Neon bills for that); timers live in memory and
are rebuilt from the database on start.

A turn can break off anywhere: the TMS is silent, the database drops a connection, the process
restarts. So messages and writes are stored before anything is done with them, each step that
belongs together is one transaction, and _catch_up finishes whatever is left over.
"""

import asyncio
import base64
import hashlib
import logging
import re
import secrets
import time
from collections import Counter, defaultdict
from collections.abc import Callable
from contextlib import asynccontextmanager, nullcontext, suppress
from datetime import datetime, timedelta
from functools import partial
from itertools import chain, repeat
from math import ceil

import psycopg
from cryptography.fernet import Fernet

from app import db, live, llm
from app.agent.chat import Brand, Case, Chat, Memory, Written
from app.agent.reading import Reading
from app.agent.rules import read
from app.agent.slots import IST
from app.agent.understand import understand
from app.calls import Calls
from app.config import settings
from app.outbox import MAY_LAND, Outbox, is_same
from app.tms import LONGEST_WAIT, Tms, time_limit
from app.whatsapp import WhatsApp

log = logging.getLogger(__name__)

# Seconds between the retries of a write. The third comes after 31, when a new wish no longer has to
# wait for an old request to land (outbox.LANDS_WITHIN).
RETRY_AFTER = [5, 10, 16, 30, 60, 120, 300, 600, 900]
THEN_EVERY = 1800  # a person knows by now, but the write is still ours to finish
TELL_A_PERSON_AFTER = timedelta(minutes=30)
RETRY_WITHIN = 20  # seconds, because a customer who writes meanwhile has to wait for it
FINISH_WITHIN = 40  # seconds, how much longer the test hook waits for a write to land
TEST_IS_QUIET = 45  # seconds without a message, and the desk may step into a test chat
CHAT_HOURS = range(9, 21)  # IST. We do not start or remind outside these.

UNFINISHED = """
select conversation_id as id from writes where status = 'pending' or not told
union select conversation_id from messages where not handled
union select id from conversations where memory->>'saving' = 'true'
"""


class Service:
    def __init__(self, transport=None, clock=lambda: datetime.now(IST), gemini=None, channels=None):
        self.transport = transport  # a fake TMS in tests
        self.whatsapp = WhatsApp(self, channels)  # a fake Meta and Twilio
        self.calls = Calls(self, channels)
        self.clock = clock
        self.gemini = gemini
        self.fernet = Fernet(_fernet_key(settings().secret_key))
        self.clients: dict[str, Tms] = {}
        self.stored: set[str] = set()  # tenants we know to be in the database
        self.locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        self.due: dict[str, datetime] = {}
        self.finish_within = 0 if transport else FINISH_WITHIN  # tests set their own
        self.wake = asyncio.Event()
        self.tasks: set[asyncio.Task] = set()
        self.finishing: dict[str, asyncio.Event] = {}  # chats somebody has to come back to
        self.in_hand: set[int] = set()  # messages whose own request is still going to answer them
        # What the test hook hears while it waits, one list for each request
        self.listening: defaultdict[str, list[list[str]]] = defaultdict(list)
        self.hearing: Counter[str] = Counter()  # chats with a customer waiting for an answer
        self.stopping = False

    # Start and stop

    async def start(self) -> None:
        self.stopping = False
        for c in await db.rows("select id, due_at from conversations where due_at is not null"):
            self.due[c["id"]] = c["due_at"]
        late = f"select conversation_id from writes where {MAY_LAND}"
        for c in await db.rows(f"{UNFINISHED} union {late}"):
            self.finish_later(c["id"])
        await self.whatsapp.start()
        await self.calls.start()
        self.spawn(self._timers())

    async def stop(self) -> None:
        self.stopping = True
        tasks = list(self.tasks)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        for client in self.clients.values():
            await client.close()
        await self.whatsapp.http.aclose()
        await self.calls.http.aclose()

    def spawn(self, work) -> asyncio.Task:
        task = asyncio.create_task(work)
        self.tasks.add(task)
        task.add_done_callback(self._task_done)
        return task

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
        async with self.locks[f"tenant {tenant_id}"]:
            if tenant_id not in self.stored:
                await db.run(
                    """insert into tenants (id, kind, api_key) values (%s, %s, %s)
                       on conflict do nothing""",
                    tenant_id, kind, self.fernet.encrypt(api_key.encode()).decode(),
                )  # fmt: skip
                self.stored.add(tenant_id)
        return tenant_id

    async def forget_tenant(self, tenant_id: str) -> None:
        """The TMS does not know this key, so do not keep it."""
        self.clients.pop(tenant_id, None)
        self.stored.discard(tenant_id)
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
            async with self._old_chat_rests(tenant_id, awb, source) as resting:
                ndr, shipment = await asyncio.gather(
                    tms.ndr(awb, background), tms.shipment(awb, background)
                )
                if not ndr:
                    return None
                ndr_row = await self.save_ndr(tenant_id, ndr, shipment)
                # Still holding the old chat: a "yes" waiting in it would book after our read.
                if existing := await self._running(ndr_row, source, resting):
                    return existing
            if source == "live" and shipment["status"] != "NDR":
                return None  # someone already sorted it out, so leave the customer alone

            case, contact = _case(ndr_row), _contact(ndr_row, source)
            chat = Chat(case, await self.brand(case.brand, source), Memory(), None, self.clock())
            # The lock keeps a STOP in another chat from slipping in between the check and the
            # first message.
            async with self.locks[contact], db.transaction():
                opted_out = shipment["opted_out"] or await db.row(
                    "select 1 from opt_outs where tenant_id = %s and contact = %s",
                    tenant_id, contact,
                )  # fmt: skip
                opening = None if opted_out else chat.open()
                if opted_out:
                    chat.m.status = "opted_out"
                conversation = await db.row(
                    """insert into conversations
                              (id, ndr, source, status, outcome, lang, memory, lose_responses,
                               created_at)
                       values (%s, %s, %s, %s, %s, %s, %s, %s, %s) returning *""",
                    secrets.token_urlsafe(12), ndr_row["id"], source, chat.m.status,
                    chat.m.outcome, chat.m.lang, chat.m.dump(), lose_responses, self.clock(),
                )  # fmt: skip
                cid = conversation["id"]
                await self.log(cid, "ndr_received", reason=case.reason, source=source)
                if opening:
                    await self._send(cid, "agent", opening)
                    await self.set_due(cid, chat.m, reminded=False)
                else:
                    await self.log(cid, "not_contacted", why="customer opted out earlier")
                self._changed(cid)
            return conversation

    @asynccontextmanager
    async def _old_chat_rests(self, tenant_id: str, awb: str, source: str):
        """A booking on its way right now should be in the parcel when we read and store it."""
        old = source == "eval" and await db.row(
            """select c.id from conversations c join ndrs n on n.id = c.ndr
               where n.tenant_id = %s and n.awb = %s and not c.superseded
               order by c.created_at desc limit 1""",
            tenant_id, awb,
        )  # fmt: skip
        if old:
            async with self.locks[old["id"]]:
                yield old["id"]
        else:
            yield None

    async def _running(self, ndr_row: dict, source: str, resting: str | None) -> dict | None:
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
        held = found["id"] == resting
        async with nullcontext() if held else self.locks[found["id"]]:  # let a running turn finish
            self.due.pop(found["id"], None)
            async with db.transaction():
                await db.run(
                    """update conversations set superseded = true, due_at = null,
                              memory = memory || '{"saving": false}' where id = %s""",
                    found["id"],
                )
                await db.run(
                    """update writes set withdrawn = true
                       where conversation_id = %s and status = 'pending'""",
                    found["id"],
                )
        return None

    async def hear(
        self,
        cid: str,
        text: str,
        *,
        meaning: dict | None = None,
        whatsapp_id: str | None = None,
        stored: Callable[[], None] = lambda: None,
    ) -> str | None:
        """One customer message in, at most one reply to it out, after any TMS write is finished."""
        self.hearing[cid] += 1
        mine = None
        try:
            with time_limit(LONGEST_WAIT):
                c = await self.load(cid)
                if meaning:
                    reading = Reading.known(meaning)
                else:
                    reading, _ = read(text, Memory(**c["memory"]).asked, self.clock())
                message = {"text": text, "meaning": meaning, "whatsapp_id": whatsapp_id}
                if reading.opt_out:  # does not queue: the turn before it may be stuck on the TMS
                    return await self._stop(c, reading, message, stored)
                message = await self._send(cid, "customer", **message)
                stored()
                if not message:
                    return None  # WhatsApp told us twice
                mine = message["id"]
                self.in_hand.add(mine)
                async with self._turn(cid):
                    await self._answer_older(cid, message)
                    return await self._answer(cid, message)
        finally:
            self.hearing[cid] -= 1
            self.in_hand.discard(mine)

    async def hear_out(self, cid: str, text: str) -> list[str]:
        """For the test hook: everything we say until the writes are through. Normally that is one
        answer. If the TMS was too slow, "I will message you" and what the retry then tells them."""
        said: list[str] = []
        self.listening[cid].append(said)
        try:
            if answer := await self.hear(cid, text):
                said.append(answer)
            with suppress(psycopg.Error):  # the answer above is worth more than a complete list
                await self._finished(cid)
            return said
        finally:
            self.listening[cid] = [other for other in self.listening[cid] if other is not said]

    async def _finished(self, cid: str) -> None:
        """Wait until nothing is left to write in this chat. If the TMS is still down by then, the
        retries go on without anybody waiting."""
        until = time.monotonic() + self.finish_within
        while cid in self.finishing and time.monotonic() < until:
            if not await db.row(f"select id from ({UNFINISHED}) u where id = %s", cid):
                return
            await asyncio.sleep(0.1)

    def _also_said(self, cid: str, text: str | None) -> None:
        """Something that answers no request, so the longest waiting one takes it along."""
        if text and self.listening[cid]:
            self.listening[cid][0].append(text)

    async def hear_soon(self, cid: str, text: str, **more) -> None:
        """For webhooks: returns once the message is stored, and answers after that."""
        stored = asyncio.Event()
        turn = self.spawn(self.hear(cid, text, stored=stored.set, **more))
        waiting = asyncio.create_task(stored.wait())
        await asyncio.wait({turn, waiting}, return_when=asyncio.FIRST_COMPLETED)
        waiting.cancel()
        if turn.done():
            turn.result()  # it broke before anything was stored, so whoever sent it must know

    @asynccontextmanager
    async def _turn(self, cid: str):
        """One thing at a time in each chat. If it breaks off, somebody comes back to it."""
        async with self.locks[cid]:
            try:
                yield
            except BaseException:
                self.finish_later(cid)
                raise

    async def _answer_older(self, cid: str, message: dict) -> None:
        """Earlier messages whose turn broke off come first, or the "yes" that follows would agree
        to a plan they had just changed."""
        older = await db.rows(
            """select * from messages where conversation_id = %s and not handled and id < %s
               order by id""",
            cid, message["id"],
        )  # fmt: skip
        for m in older:
            if m["id"] not in self.in_hand:  # else its own request is about to answer
                self._also_said(cid, await self._answer(cid, m))

    async def _answer(self, cid: str, message: dict) -> str | None:
        try:
            return await self._understand_and_act(cid, message)
        except (psycopg.Error, OSError):  # the database is away, so a retry will do
            raise
        except Exception:
            if self.stopping:  # our own connections are closing. The next start answers it
                raise
            # Trying again would break again, and hold up everything they write after it.
            log.exception("could not handle a message in chat %s", _short(cid))
            c = await self.load(cid)
            chat = await self.agent(c)
            answer = chat.ask_a_person("agent_failed")
            return answer if await self._save(c, chat, answer, message=message["id"]) else None

    async def _understand_and_act(self, cid: str, message: dict) -> str | None:
        c = await self.load(cid)
        if c["status"] == "opted_out" or c["superseded"]:
            await self._tick_off(cid, message=message["id"])
            return None
        chat = await self.agent(c)
        if message["meaning"]:
            clear = not await self._talked_past(cid, message)
            reading, usage = Reading.known(message["meaning"], clear), None
        else:
            reading, usage = await understand(
                message["text"], chat.case, chat.m, self.clock(), self.gemini
            )
        if usage:
            await db.run(
                """insert into llm_calls (conversation_id, model, tokens_in, tokens_out, ms, ok)
                   values (%s, %s, %s, %s, %s, %s)""",
                cid, usage.model, usage.tokens_in, usage.tokens_out, usage.ms, usage.ok,
            )  # fmt: skip
        if reading.opt_out:
            return await self._stop(c, reading)
        await self.log(cid, "understood", **reading.summary())
        if "never_came" in reading.wants:
            await self.log(cid, "courier_never_came")
        answer = await chat.hear(reading)
        return answer if await self._save(c, chat, answer, message=message["id"]) else None

    async def _talked_past(self, cid: str, message: dict) -> bool:
        """They pressed a key for what the call had read out. If they also wrote something in
        between, "yes" may be to an older plan, so it is not clear enough to act on."""
        return bool(await db.row(
            """select 1 from messages where conversation_id = %s and id > %s and id < %s limit 1""",
            cid, message["meaning"].get("after", message["id"]), message["id"],
        ))  # fmt: skip

    async def load(self, cid: str) -> dict | None:
        if "\0" in cid:  # Postgres cannot even look for it
            return None
        return await db.row("select * from conversations where id = %s", cid)

    async def agent(self, c: dict) -> Chat:
        ndr = await db.row("select * from ndrs where id = %s", c["ndr"])
        case, memory = _case(ndr), Memory(**c["memory"])
        desk = Outbox(self, c, ndr, memory)
        return Chat(case, await self.brand(case.brand, c["source"]), memory, desk, self.clock())

    async def _save(
        self, c: dict, chat: Chat, answer: str | None, *, message: int | None = None
    ) -> bool:
        """Send the answer and store the state, in one step. False if they said STOP meanwhile."""
        async with db.transaction():
            # The chat first, then its messages: _stop locks them in this order too.
            await db.row("select 1 from conversations where id = %s for no key update", c["id"])
            await self._tick_off(c["id"], chat.desk.heard, message)
            if answer and not await self._send(c["id"], "agent", answer):
                return False
            return await self._keep(c, chat.m, replied=message is not None)

    async def _tick_off(self, cid: str, writes: list[int] = (), message: int | None = None) -> None:
        """These are dealt with, so _catch_up can leave them alone."""
        if writes:
            await db.run("update writes set told = true where id = any(%s)", writes)
        if message:
            await db.run(
                "update messages set handled = true where conversation_id = %s and id = %s",
                cid, message,
            )  # fmt: skip

    async def _keep(
        self, c: dict, m: Memory, *, replied: bool = False, reminded: bool = False
    ) -> bool:
        """Store where a chat stands. After a STOP nothing can change that any more."""
        cid, now = c["id"], self.clock()
        done = m.status == "resolved" or m.outcome is not None
        saved = await db.row(
            """update conversations set status = %s, outcome = %s, handoff_reason = %s, lang = %s,
                      memory = %s, updated_at = %s, replied_at = coalesce(replied_at, %s),
                      resolved_at = coalesce(resolved_at, %s), reminded_at = coalesce(%s, reminded_at)
               where id = %s and status <> 'opted_out' returning reminded_at""",
            m.status, m.outcome, m.handoff_reason, m.lang, m.dump(), now, now if replied else None,
            now if done else None, now if reminded else None, cid,
        )  # fmt: skip
        if not saved:
            return False
        if m.status != c["status"]:
            details = {"reason": m.handoff_reason} if m.status == "human" else {}
            await self.log(cid, f"now_{m.status}", outcome=m.outcome, **details)
        await self.set_due(cid, m, reminded=saved["reminded_at"] is not None)
        self._changed(cid)
        return True

    async def _stop(
        self,
        c: dict,
        reading: Reading,
        message: dict | None = None,
        stored: Callable[[], None] = lambda: None,
    ) -> str | None:
        """STOP covers the person, not the parcel. One step silences all their chats, cancels what
        was not sent yet and stores the opt-out for the TMS. A slow TMS or a restart cannot undo
        it. Returns the goodbye, or None if they had said STOP before."""
        cid, chat = c["id"], await self.agent(c)
        ndr, contact = chat.desk.ndr, _contact(chat.desk.ndr, c["source"])
        phone = _digits(ndr["phone"]) if c["source"] == "live" else ""
        if reading.lang in chat.brand.languages:
            chat.m.lang = reading.lang
        goodbye = chat.goodbye()
        async with self.locks[contact], db.transaction():
            db.on_commit(stored)
            if message:
                await self._send(cid, "customer", **message)
            await db.run("update messages set handled = true where conversation_id = %s", cid)
            await self.log(cid, "understood", **reading.summary())
            last = await self._send(cid, "agent", goodbye)
            await db.run(
                "insert into opt_outs (tenant_id, contact) values (%s, %s) on conflict do nothing",
                ndr["tenant_id"], contact,
            )  # fmt: skip
            await db.run(
                """update conversations set lang = %s, updated_at = %s,
                          replied_at = coalesce(replied_at, %s) where id = %s""",
                chat.m.lang, self.clock(), self.clock(), cid,
            )  # fmt: skip
            silenced = await db.rows(
                """update conversations c set status = 'opted_out', due_at = null,
                          memory = memory || '{"status": "opted_out", "plan": {}, "saving": false}'
                   from ndrs n where n.id = c.ndr and c.status <> 'opted_out' and (n.id = %s
                        or (%s <> '' and c.source = 'live' and n.tenant_id = %s
                            and right(regexp_replace(n.phone, '\\D', '', 'g'), 10) = %s))
                   returning c.id""",
                ndr["id"], phone, ndr["tenant_id"], phone,
            )  # fmt: skip
            ids = [other["id"] for other in silenced]
            await db.run(
                """update messages set whatsapp = null
                   where conversation_id = any(%s) and whatsapp = 'waiting' and id <> %s""",
                ids, last["id"] if last else 0,
            )  # fmt: skip
            # One of these may be on its way right now, so they stay open until we know.
            unwanted = await db.rows(
                """update writes set withdrawn = true
                   where conversation_id = any(%s) and status = 'pending' and action <> 'opt_out'
                   returning conversation_id as id""",
                ids,
            )
            for other in ids:
                why = None if other == cid else "said STOP in another chat"
                await self.log(other, "now_opted_out", why=why)
                self._changed(other)
            db.on_commit(lambda: [self.due.pop(other, None) for other in ids])
            db.on_commit(lambda: self.spawn(self.calls.stop_ringing(ids)))
            told_tms = await db.row(
                """select 1 from writes where ndr = %s and action = 'opt_out'
                       and status in ('pending', 'done')""",
                ndr["id"],
            )
            if not told_tms:
                await chat.desk.add("opt_out", {})
            for chat_id in {cid, *(w["id"] for w in unwanted)}:
                db.on_commit(partial(self.finish_later, chat_id))
        await chat.desk.work()
        await self._tick_off(cid, chat.desk.heard)
        return goodbye if last else None

    async def _send(
        self,
        cid: str,
        sender: str,
        text: str,
        meaning: dict | None = None,
        whatsapp_id: str | None = None,
    ) -> dict | None:
        """The only way a message gets out. After STOP it lets nothing pass."""
        from_customer = sender == "customer"
        message = await db.row(
            """insert into messages (conversation_id, sender, text, at, handled, meaning,
                                     whatsapp_id, whatsapp)
               select id, %s, %s, %s, %s, %s::jsonb, %s::text,
                      (select 'waiting' from whatsapp where conversation_id = c.id and not %s
                       limit 1)
               from conversations c
               where id = %s and (status <> 'opted_out' or %s) for no key update of c
               on conflict (whatsapp_id) do nothing
               returning id, sender, text, at, meaning, whatsapp""",
            sender, text, self.clock(), not from_customer, meaning, whatsapp_id, from_customer,
            cid, from_customer,
        )  # fmt: skip
        if message:
            shown = {k: message[k] for k in ("id", "sender", "text")}
            shown["at"] = message["at"].isoformat()
            db.on_commit(lambda: live.publish(live.chat(cid), "message", message=shown))
            if message["whatsapp"]:
                db.on_commit(lambda: self.whatsapp.deliver_soon(cid))
        return message

    def _changed(self, cid: str) -> None:
        """Tell the console, once it is stored."""
        db.on_commit(lambda: live.publish(live.CONSOLE, "conversation", id=cid))

    async def log(self, cid: str, kind: str, **detail) -> None:
        detail = {k: v for k, v in detail.items() if v not in (None, "", [])}
        await db.run(
            "insert into events (conversation_id, kind, detail, at) values (%s, %s, %s, %s)",
            cid, kind, detail, self.clock(),
        )  # fmt: skip
        db.on_commit(lambda: live.publish(live.chat(cid), "event"))

    async def brand(self, name: str, source: str) -> Brand:
        """The desk login is public, so its settings must not change how a scripted test runs."""
        if source == "eval":
            return Brand()
        row = await db.row("select * from brands where name = %s", name)
        if not row:
            return Brand()
        return Brand(row["tone"], tuple(row["actions"]), tuple(row["languages"]), row["calls"])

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

    async def test_running(self, cid: str) -> int:
        """Seconds until the desk may touch this chat, or 0. Anybody can sign in to the demo desk,
        and nobody should be able to silence the agent in the middle of a scripted test."""
        c = await db.row(
            """select c.source, c.status, greatest(c.created_at, max(m.at)) as last from conversations c
               left join messages m on m.conversation_id = c.id where c.id = %s group by c.id""",
            cid,
        )
        # Booked is not over: the test reads the parcel next, or its customer changes their mind.
        if not c or c["source"] != "eval" or c["status"] in ("human", "opted_out"):
            return 0
        if self.hearing[cid]:
            return TEST_IS_QUIET
        return max(0, ceil(TEST_IS_QUIET - (self.clock() - c["last"]).total_seconds()))

    async def take_over(self, cid: str, who: str) -> None:
        async with self._turn(cid):
            await self._change_hands(await self.load(cid), "human", "desk_took_over", who)

    async def release(self, cid: str, who: str) -> None:
        async with self._turn(cid):
            c = await self.load(cid)
            if c["status"] == "human":
                await self._change_hands(c, "open", "back_to_agent", who)

    async def _change_hands(self, c: dict, status: str, event: str, who: str) -> None:
        m = Memory(**c["memory"])
        if status == "open" and m.is_settled:
            status = "resolved"  # booked or returned: nothing left to ask this customer
        m.status, m.handoff_reason = status, "taken_over" if status == "human" else None
        async with db.transaction():
            if await self._keep({**c, "status": status}, m):
                await self.log(c["id"], event, by=who)

    async def desk_reply(self, cid: str, text: str, who: str) -> bool:
        """False if the customer opted out: the desk may not message them either."""
        if (await self.load(cid))["status"] == "opted_out":
            return False
        async with self._turn(cid):
            c = await self.load(cid)
            if c["handoff_reason"] != "taken_over":
                await self._change_hands(c, "human", "desk_took_over", who)
            sent = await self._send(cid, "desk", text)
            self._changed(cid)
            return bool(sent)

    async def desk_action(self, cid: str, action: str, body: dict, who: str) -> Written:
        """A booking, return or payment link made by a person, through the same outbox."""
        opted_out = Written("rejected", "OPTED_OUT")
        async with self._turn(cid):
            c = await self.load(cid)
            if c["status"] == "opted_out":
                return opted_out
            if c["superseded"]:
                return Written("rejected", "NEWER_CHAT")
            chat = await self.agent(c)
            await self.log(cid, "desk_action", action=action, by=who)
            with time_limit(LONGEST_WAIT):
                results = await chat.desk.send([(action, body)], by_desk=True)
            # Unfinished business of the customer can come back in the same go.
            own = next((w for w in reversed(results) if is_same(w, action, body)), opted_out)
            await self._save(c, chat, chat.desk_acted(results, own))
            return own

    async def call(self, cid: str, who: str) -> str | None:
        """The desk lets the assistant ring this customer. Returns why not, or None."""
        async with self._turn(cid):
            c = await self.load(cid)
            m = Memory(**c["memory"])
            if c["status"] == "opted_out":
                return "OPTED_OUT"
            if c["superseded"]:
                return "NEWER_CHAT"
            if m.saving:
                return "STILL_SAVING"
            if m.is_settled:
                return "NOT_WAITING"
            if refused := await self.calls.ring(c, who):
                return refused
            if c["status"] != "open":  # the agent has to answer the keys
                await self._change_hands(c, "open", "back_to_agent", who)
            return None

    # Timers: one reminder, one call if the brand wants it, then a person

    def in_chat_hours(self) -> bool:
        return self.clock().astimezone(IST).hour in CHAT_HOURS

    async def set_due(self, cid: str, m: Memory, *, reminded: bool) -> None:
        due = None
        if m.status == "open" and not m.saving and not m.is_settled:
            s = settings()
            minutes = s.handoff_minutes if reminded else s.reminder_minutes
            due = self.clock() + timedelta(minutes=minutes)
            due = due if reminded else _in_chat_hours(due)
        await db.run("update conversations set due_at = %s where id = %s", due, cid)
        db.on_commit(lambda: self._wake_at(cid, due))

    def _wake_at(self, cid: str, due: datetime | None) -> None:
        self.due.pop(cid, None)
        if due:
            self.due[cid] = due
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
                    log.exception("reminder failed in chat %s", _short(cid))
                    self.due[cid] = now + timedelta(minutes=5)
            wait = (min(self.due.values()) - self.clock()).total_seconds() if self.due else None
            try:
                await asyncio.wait_for(self.wake.wait(), wait if wait is None else max(wait, 0.05))
            except TimeoutError:
                pass

    async def nudge(self, cid: str, *, at_once: bool = False) -> None:
        """No reply yet: remind once, and the next time call them or hand over to the desk."""
        async with self._turn(cid):
            c = await self.load(cid)
            if c["status"] != "open" or not c["due_at"] or c["memory"].get("saving"):
                return
            now = self.clock()
            # After a restart a reminder can be hours late. It still waits for the morning.
            due = c["due_at"] if c["due_at"] > now or c["reminded_at"] else _in_chat_hours(now)
            if due > now and not at_once:
                return self._wake_at(cid, due)
            chat = await self.agent(c)
            if c["reminded_at"]:
                if await self._first_call(c, chat.brand):
                    return await self.set_due(cid, chat.m, reminded=True)
                return await self._give_up(c, chat.m)
            async with db.transaction():
                if await self._send(cid, "agent", chat.remind()):
                    await self.log(cid, "reminder_sent")
                    await self._keep(c, chat.m, reminded=True)

    async def _first_call(self, c: dict, brand: Brand) -> bool:
        """One call, and only for brands that want it. Somebody with three failed parcels still
        gets one a day. The demo shows what it is like."""
        if not (brand.calls or c["source"] == "demo"):
            return False
        if await db.row(
            """select 1 from conversations c join ndrs n on n.id = c.ndr, calls l
                   join conversations o on o.id = l.conversation_id join ndrs m on m.id = o.ndr
               where c.id = %s and (o.id = c.id or (l.way = 'phone' and l.started_at > %s
                   and m.tenant_id = n.tenant_id and right(regexp_replace(m.phone, '\\D', '', 'g'), 10)
                       = right(regexp_replace(n.phone, '\\D', '', 'g'), 10))) limit 1""",
            c["id"], self.clock() - timedelta(days=1),
        ):  # fmt: skip
            return False
        return await self.calls.ring(c) is None

    async def nobody_answered(self, cid: str, since: datetime) -> None:
        """The call was the last thing to try, unless they have written meanwhile."""
        async with self._turn(cid):
            c = await self.load(cid)
            wrote = await db.row(
                """select 1 from messages
                   where conversation_id = %s and sender = 'customer' and at >= %s limit 1""",
                cid, since,
            )  # fmt: skip
            if c["status"] == "open" and not wrote:
                await self._give_up(c, Memory(**c["memory"]))

    async def _give_up(self, c: dict, m: Memory) -> None:
        # Each of these needs something else from the desk: a day, a look at the chat, or a call.
        why = "no_day" if m.outcome else "went_quiet" if c["replied_at"] else "no_reply"
        m.status, m.handoff_reason = "human", why
        await self._keep(c, m)

    # Whatever a turn could not finish

    def finish_later(self, cid: str) -> None:
        """Come back to this chat soon, and again until nothing is left to do."""
        if self.stopping:
            return
        if cid in self.finishing:
            self.finishing[cid].set()  # something new, so start again with the short waits
        else:
            self.finishing[cid] = asyncio.Event()
            self.spawn(self._finish_later(cid))

    async def _finish_later(self, cid: str) -> None:
        news, waits = self.finishing[cid], _waits()
        try:
            while True:
                wait = 0.01 if self.transport else next(waits)
                try:
                    await asyncio.wait_for(news.wait(), wait)
                    news.clear()
                    waits = _waits()
                    continue
                except TimeoutError:
                    pass
                if self.hearing[cid]:  # that turn may be sending the write, so come back soon after
                    waits = _waits()
                    continue
                try:
                    # One at a time, or a crowd of them would use up each other's calls.
                    async with self.locks["catching up"]:
                        with time_limit(RETRY_WITHIN):
                            finished = await self._catch_up(cid)
                    if finished and not news.is_set():
                        return
                except Exception:  # one lost database connection must not end the retries
                    log.exception("catching up failed in chat %s", _short(cid))
        finally:
            self.finishing.pop(cid, None)

    async def _catch_up(self, cid: str) -> bool:
        """Answer what was not answered and send what was not sent. True if nothing is left."""
        async with self.locks[cid]:
            unheard = await db.rows(
                "select * from messages where conversation_id = %s and not handled order by id", cid
            )
            if not self.hearing[cid]:  # else their own request is about to answer
                for message in unheard:
                    self._also_said(cid, await self._answer(cid, message))
            c = await self.load(cid)
            chat = await self.agent(c)
            results = await chat.desk.work()
            pending = await db.row(
                f"""select min(created_at) filter (where status = 'pending') as since,
                           count(*) filter (where {MAY_LAND}) as may_land
                    from writes where conversation_id = %s""",
                cid,
            )
            since = pending["since"]
            if c["superseded"] or c["status"] == "opted_out":
                await self._tick_off(cid, chat.desk.heard)
            elif results or chat.m.saving:
                too_slow = since is not None and since < self.clock() - TELL_A_PERSON_AFTER
                news = chat.heard_late(results, too_slow=too_slow)
                if await self._save(c, chat, news):
                    self._also_said(cid, news)
            nothing_left = since is None and not pending["may_land"]
            return nothing_left and not (unheard and self.hearing[cid])


def _waits():
    return chain(RETRY_AFTER, repeat(THEN_EVERY))


def _short(cid: str) -> str:
    """For the logs. The whole id is the link to the chat."""
    return cid[:6]


NO_ADDRESS = dict.fromkeys(("line1", "landmark", "city", "pincode"), "")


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
        address={**NO_ADDRESS, **{k: v for k, v in ndr["address"].items() if v is not None}},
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
