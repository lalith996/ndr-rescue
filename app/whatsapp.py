"""The same chats on real WhatsApp, through Meta's Cloud API.

A phone joins by sending us the id of its chat, which is what the "Use WhatsApp" link
types for the customer. We never write first to a number from the TMS: sandbox parcels carry
strangers' numbers, and WhatsApp wants a template approved by Meta for that.

What we want to say waits in the messages table. Meta has no idempotency key, so a message is
marked before it is sent and is not sent again when Meta does not answer: rather one missing
than the same one twice.
"""

import asyncio
import hashlib
import hmac
import logging
import re
from datetime import UTC, datetime
from urllib.parse import quote

import httpx

from app import db
from app.agent.chat import Memory
from app.config import settings

log = logging.getLogger(__name__)

API = "https://graph.facebook.com/v23.0"
CHAT_ID = re.compile(r"(?<![\w-])[\w-]{16}(?![\w-])", re.ASCII)
LONGEST = 4000  # characters we read of one message
RETRY_AFTER = [1, 4, 15]  # seconds, when Meta says it is busy
NO_ANSWER = {"reaction", "system"}  # a thumbs-up is not a yes, but no reason to reply either
WHY = {
    131047: "more than 24 hours since the customer last wrote",
    131030: "this phone is not on the test number's list",
    131026: "this phone cannot receive it",
    190: "the access token has expired",
}


class WhatsApp:
    def __init__(self, service, transport: httpx.AsyncBaseTransport | None = None):
        self.service = service
        self.http = httpx.AsyncClient(timeout=15, transport=transport)
        self.backoff = 0 if transport else 1

    @property
    def on(self) -> bool:
        s = settings()
        return all(
            (s.whatsapp_token, s.whatsapp_phone_id, s.whatsapp_number, s.whatsapp_app_secret)
        )

    def link(self, cid: str) -> str | None:
        """Opens WhatsApp with the message that connects this chat already typed."""
        if not self.on:
            return None
        number = re.sub(r"\D", "", settings().whatsapp_number)
        return f"https://wa.me/{number}?text={quote(f'My delivery chat: {cid}')}"

    async def start(self) -> None:
        """Pick up what a restart left behind."""
        for m in await db.rows(
            """update messages set whatsapp = 'failed' where whatsapp = 'sending'
               returning conversation_id as id"""
        ):
            await self._failed(m["id"], "we restarted while sending it")
        for c in await db.rows(
            "select distinct conversation_id as id from messages where whatsapp = 'waiting'"
        ):
            self.deliver_soon(c["id"])

    # From the customer

    def is_signed(self, body: bytes, signature: str) -> bool:
        ours = hmac.new(settings().whatsapp_app_secret.encode(), body, "sha256").hexdigest()
        return hmac.compare_digest(f"sha256={ours}".encode(), signature.encode())

    async def receive(self, payload: dict) -> None:
        """Returns once everything is stored. If it raises, Meta sends the same again."""
        for entry in payload.get("entry", []):
            for change in entry.get("changes", []):
                value = change.get("value", {})
                if value.get("metadata", {}).get("phone_number_id") != settings().whatsapp_phone_id:
                    continue
                for message in value.get("messages", []):
                    await self._hear(message)
                for status in value.get("statuses", []):
                    if status["status"] == "failed":
                        await self._came_back(status)

    async def _hear(self, message: dict) -> None:
        kind = message["type"]
        phone = message.get("from") or message.get("from_user_id")  # some people hide their number
        if kind in NO_ANSWER or not phone:
            return
        text = (message.get(kind) or {}).get("body") or (message.get(kind) or {}).get("caption")
        text = _storable(text or "").strip()[:LONGEST]
        if (code := CHAT_ID.search(text)) and await self._connect(phone, code.group(), message):
            return
        found = await db.row(
            "select conversation_id from whatsapp where contact = %s", _hash(phone)
        )
        if not found:
            return  # somebody who has no parcel with us, or has not used their link
        meaning = None if text else {"wants": ["not_text"], "by": "attachment"}
        await self.service.hear_soon(
            found["conversation_id"],
            text or f"[{kind}]",
            meaning=meaning,
            whatsapp_id=message["id"],
        )

    async def _connect(self, phone: str, cid: str, message: dict) -> bool:
        """Move this phone to the chat it sent us the id of. False if there is no such chat, or if
        it is not theirs: a scripted test, or a chat another phone already continues."""
        c = await self.service.load(cid)
        if not c or c["superseded"] or c["source"] == "eval":
            return False
        if await db.row(
            "select 1 from whatsapp where conversation_id = %s and contact <> %s limit 1",
            cid, _hash(phone),
        ):  # fmt: skip
            return False
        sent_at = datetime.fromtimestamp(int(message["timestamp"]), UTC)
        async with db.transaction():
            # Meta can repeat a message days later. That must not move the phone back.
            linked = await db.row(
                """insert into whatsapp (contact, address, conversation_id, linked_at)
                   values (%s, %s, %s, %s) on conflict (contact) do update
                      set address = excluded.address, conversation_id = excluded.conversation_id,
                          linked_at = excluded.linked_at
                      where whatsapp.linked_at < excluded.linked_at
                   returning contact""",
                _hash(phone), self.service.fernet.encrypt(phone.encode()).decode(), cid, sent_at,
            )  # fmt: skip
            if not linked or c["status"] == "opted_out":
                return True
            # Nothing new to say. They see on WhatsApp what we said last.
            await db.run(
                """update messages set whatsapp = 'waiting' where id =
                       (select max(id) from messages where conversation_id = %s
                            and sender <> 'customer')""",
                cid,
            )
            await self.service.log(cid, "whatsapp_connected")
            await self.service.set_due(
                cid, Memory(**c["memory"]), reminded=c["reminded_at"] is not None
            )
            db.on_commit(lambda: self.deliver_soon(cid))
        return True

    # To the customer

    def deliver_soon(self, cid: str) -> None:
        if self.on:
            self.service.spawn(self._deliver(cid))

    async def _deliver(self, cid: str) -> None:
        """Send what is waiting in this chat, in order."""
        async with self.service.locks[f"whatsapp {cid}"]:
            while message := await db.row(
                """update messages set whatsapp = 'sending' where id =
                       (select min(id) from messages
                        where conversation_id = %s and whatsapp = 'waiting')
                   returning id, text""",
                cid,
            ):
                phone = await db.row(
                    """select address from whatsapp where conversation_id = %s
                       order by linked_at desc limit 1""",
                    cid,
                )
                if not phone:  # they have moved on to another chat
                    await db.run("update messages set whatsapp = null where id = %s", message["id"])
                    continue
                address = self.service.fernet.decrypt(phone["address"].encode()).decode()
                sent, why = await self._post(address, message["text"])
                await db.run(
                    "update messages set whatsapp = %s, whatsapp_id = %s where id = %s",
                    "sent" if sent else "failed", sent, message["id"],
                )  # fmt: skip
                if not sent:
                    await self._failed(cid, why)

    async def _post(self, address: str, text: str) -> tuple[str | None, str]:
        """Meta's id for the message, or None and what went wrong."""
        s = settings()
        body = {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to" if address.isdigit() else "recipient": address,
            "type": "text",
            "text": {"body": text, "preview_url": False},
        }
        why = ""
        for wait in [0, *RETRY_AFTER]:
            await asyncio.sleep(wait * self.backoff)
            try:
                r = await self.http.post(
                    f"{API}/{s.whatsapp_phone_id}/messages",
                    json=body,
                    headers={"Authorization": f"Bearer {s.whatsapp_token}"},
                )
            except (httpx.ConnectError, httpx.ConnectTimeout):
                why = "no connection to WhatsApp"
                continue
            except httpx.HTTPError:
                return None, "WhatsApp did not answer, so we do not know if it arrived"
            if r.is_success:
                return r.json()["messages"][0]["id"], ""
            code = _error_code(r)
            why = WHY.get(code, f"WhatsApp error {code}")
            if r.status_code != 429 and r.status_code < 500:
                break
        return None, why

    async def _came_back(self, status: dict) -> None:
        """Accepted at first, and then not delivered after all."""
        message = await db.row(
            """update messages set whatsapp = 'failed' where whatsapp_id = %s and whatsapp = 'sent'
               returning conversation_id""",
            status["id"],
        )
        if message:
            code = next((e.get("code") for e in status.get("errors", [])), None)
            await self._failed(message["conversation_id"], WHY.get(code, f"WhatsApp error {code}"))

    async def _failed(self, cid: str, why: str) -> None:
        log.warning("a WhatsApp message was not delivered: %s", why)
        await self.service.log(cid, "whatsapp_failed", why=why)


def _error_code(r: httpx.Response) -> int:
    try:
        return r.json()["error"]["code"]
    except (ValueError, KeyError, TypeError):
        return r.status_code


def _hash(phone: str) -> str:
    return hashlib.sha256(f"{settings().secret_key}:whatsapp:{phone}".encode()).hexdigest()


def _storable(text: str) -> str:
    return re.sub("[\x00\ud800-\udfff]", "", text)
