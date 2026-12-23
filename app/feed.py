"""Brings failed deliveries in from the TMS.

The webhook is fast but drops events, so a full read of the open feed runs every few
minutes as well. Both end in the same place, and the database keeps one chat per NDR, so
seeing an event twice is harmless.
"""

import asyncio
import logging
from datetime import datetime, timedelta

from app import db
from app.agent.slots import IST
from app.config import settings
from app.service import CHAT_HOURS, Service
from app.tms import Tms, TmsError, TmsRejected, TmsUnavailable

log = logging.getLogger(__name__)

FRESH = timedelta(hours=24)  # we do not start a chat about an older failure on our own


class Feed:
    def __init__(self, service: Service):
        self.service = service
        self.desk: str | None = None  # tenant ids
        self.demo: str | None = None
        self.known: set[str] = set()
        self.waiting: set[str] = set()  # AWBs to contact as soon as chat hours allow
        self.imported = False  # the backlog has been read once
        self.first_sync = asyncio.Event()

    async def start(self) -> None:
        self.desk = await self._own_tenant("desk", settings().tms_api_key)
        self.demo = await self._own_tenant("demo")
        tenant = await db.row("select imported_at from tenants where id = %s", self.desk)
        self.imported = tenant["imported_at"] is not None
        for n in await db.rows("select ndr_id from ndrs where tenant_id = %s", self.desk):
            self.known.add(n["ndr_id"])
        fresh = await db.rows(
            """select awb from ndrs n
               where tenant_id = %s and (desk_asked or (failed_at > %s and not backlog))
                 and not exists (select 1 from conversations where ndr = n.id)""",
            self.desk, self.service.clock() - FRESH,
        )  # fmt: skip
        self.waiting = {n["awb"] for n in fresh}
        self.service.spawn(self._register_webhook())
        self.service.spawn(self._poll())

    async def _own_tenant(self, kind: str, api_key: str = "") -> str:
        if api_key:
            return await self.service.tenant(api_key, kind)
        found = await db.row(
            "select id from tenants where kind = %s order by created_at limit 1", kind
        )
        if found:
            return found["id"]
        anonymous = Tms(settings().tms_base_url, "none", transport=self.service.transport)
        try:
            api_key = await anonymous.new_sandbox_tenant(f"ndr-rescue-{kind}")
        finally:
            await anonymous.close()
        return await self.service.tenant(api_key, kind)

    async def _register_webhook(self) -> None:
        url = settings().public_url.rstrip("/")
        if not url:
            return
        url = f"{url}{settings().webhook_path()}"
        row = await db.row("select webhook_url from tenants where id = %s", self.desk)
        if row["webhook_url"] != url:
            await (await self.service.tms(self.desk)).register_webhook(url)
            await db.run("update tenants set webhook_url = %s where id = %s", url, self.desk)

    async def _poll(self) -> None:
        while True:
            try:
                await self.sync()
            except TmsError as e:
                log.warning("feed read stopped early: %s", e.code)
            except Exception:  # e.g. the database was asleep. The next round catches up.
                log.exception("feed read failed")
            await asyncio.sleep(settings().poll_minutes * 60)

    async def sync(self) -> int:
        """Read the whole open feed and store what we have not seen. Returns how many.

        The very first read brings in days of old failures. Those are backlog: the desk
        chooses when to contact them, so going live does not message 850 people at once.
        """
        tms, added = await self.service.tms(self.desk), 0
        backlog = not self.imported  # still true if a restart cut the first read short
        async for page in tms.open_ndrs():
            new = [n for n in page["data"] if n["ndr_id"] not in self.known]
            if not new:
                continue  # leaves the database asleep when nothing has changed
            await db.run(BULK_INSERT, self.desk, backlog, {"ndrs": new})
            self.known.update(n["ndr_id"] for n in new)
            added += len(new)
            if backlog:
                continue
            self.waiting.update(n["awb"] for n in new if self._is_fresh(n))
        if backlog:
            await db.run(
                "update tenants set imported_at = %s where id = %s", self.service.clock(), self.desk
            )
            self.imported = True
        self.first_sync.set()
        await self.contact_waiting()
        return added

    async def webhook(self, payload: dict) -> None:
        """We only take the AWB from the event and read the rest from the TMS ourselves."""
        awb = _find_awb(payload)
        if not awb:
            return
        ndr = await (await self.service.tms(self.desk)).ndr(awb, background=True)
        # Seen before: contacted, waiting, or backlog that only the desk may start.
        if not ndr or ndr["ndr_id"] in self.known or not self._is_fresh(ndr):
            return
        self.waiting.add(awb)
        await self.contact_waiting()

    def _is_fresh(self, ndr: dict) -> bool:
        return datetime.fromisoformat(ndr["attempted_at"]) > self.service.clock() - FRESH

    def in_chat_hours(self) -> bool:
        return self.service.clock().astimezone(IST).hour in CHAT_HOURS

    async def contact_waiting(self) -> None:
        if not self.in_chat_hours():
            return
        failed = set()
        try:
            while self.waiting:
                awb = self.waiting.pop()
                try:
                    await self.service.open(self.desk, awb, "live", background=True)
                except TmsRejected as e:
                    log.warning("the TMS refused to show a failed delivery: %s", e.code)
                except Exception as e:
                    failed.add(awb)
                    log.warning("could not start a chat, will retry: %s", type(e).__name__)
                    if isinstance(e, TmsUnavailable):
                        break  # the others would fail as well
        finally:
            self.waiting |= failed

    async def contact_backlog(self, count: int) -> int:
        """Start chats for the most recent failures nobody has contacted yet. Outside chat hours
        they wait for the morning, also if we restart before that."""
        rows = await db.rows(
            """update ndrs set desk_asked = true where id in
                   (select id from ndrs n where tenant_id = %s and tms_status = 'NDR'
                        and not desk_asked and not exists
                            (select 1 from conversations where ndr = n.id)
                    order by failed_at desc limit %s)
               returning awb""",
            self.desk, count,
        )  # fmt: skip
        self.waiting.update(r["awb"] for r in rows)
        self.service.spawn(self.contact_waiting())
        return len(rows)


BULK_INSERT = """
insert into ndrs (tenant_id, backlog, ndr_id, awb, brand, reason, remark, customer_name, phone, language,
                  address, item, payment_mode, cod_amount, attempt_no, failed_at)
select %s, %s, n->>'ndr_id', n->>'awb', n->>'brand', n->>'reason_code',
       coalesce(n->>'courier_remark', ''), coalesce(n->'customer'->>'name', ''),
       coalesce(n->'customer'->>'phone', ''), n->'customer'->>'preferred_language', n->'address',
       coalesce(n->'items'->0->>'name', ''), n->>'payment_mode', (n->>'cod_amount')::numeric,
       (n->>'attempt_no')::int, (n->>'attempted_at')::timestamptz
from jsonb_array_elements(%s::jsonb->'ndrs') n
on conflict (tenant_id, ndr_id) do nothing
"""


def _find_awb(payload) -> str | None:
    """The event format is not documented, so look for "awb" wherever it is."""
    if isinstance(payload, dict):
        if isinstance(payload.get("awb"), str):
            return payload["awb"]
        payload = list(payload.values())
    if isinstance(payload, list):
        return next((awb for item in payload if (awb := _find_awb(item))), None)
    return None
