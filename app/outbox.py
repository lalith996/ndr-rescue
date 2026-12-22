"""How anything gets written to the TMS: stored first, sent with a fixed key, then checked."""

import hashlib
import json
from datetime import date

from psycopg.errors import UniqueViolation

from app import db
from app.agent.chat import Memory, Written
from app.agent.slots import problem
from app.tms import TmsError, TmsRejected, TmsUnavailable


class Outbox:
    def __init__(self, service, conversation: dict, ndr: dict, memory: Memory):
        self.service, self.c, self.ndr, self.memory = service, conversation, ndr, memory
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
        async with self.service.locks[f"ndr {self.ndr['id']}"]:  # one write per parcel at a time
            return await self._write(action, body)

    async def _write(self, action: str, body: dict) -> Written:
        earlier = await db.rows(
            """select * from writes where ndr = %s and status in ('pending', 'done', 'mismatch')
               order by id desc""",
            self.ndr["id"],
        )
        if action not in ("rto", "opt_out") and _find(earlier, "rto", "done"):
            return Written("rejected", "RETURNED")

        # Asking for the same thing twice is one write. Only the latest counts: an address
        # changed from A to B and back to A needs a third write.
        latest = next((w for w in earlier if w["action"] == action), None)
        if latest and _essence(latest["body"]) == _essence(body):
            if latest["status"] == "pending":
                return await self._deliver(latest)
            if latest["status"] == "mismatch":
                return Written("rejected", "STATE_DIFFERS")
            return Written("done", shipment=latest["result"])

        # Something else is unfinished that this one replaces, e.g. a return after a booking.
        replaced = [
            w
            for w in earlier
            if w["status"] == "pending"
            and (w["action"] == action or "rto" in (w["action"], action))
        ]
        if replaced:
            for w in replaced:
                if not await self._replace(w):
                    return Written("rejected", "STILL_SAVING")
            return await self._write(action, body)

        if action == "reattempt" and latest:
            await self.service.log(self.c["id"], "double_booking_blocked", action=action)
            return Written("rejected", "ALREADY_BOOKED", latest["result"] or {})
        try:
            row = await self._store(action, body)
        except UniqueViolation:  # one_reattempt_per_ndr, should two servers ever run at once
            return Written("rejected", "ALREADY_BOOKED")
        return await self._deliver(row)

    async def _store(self, action: str, body: dict) -> dict:
        """The key is fixed here, so no retry or restart can turn one wish into two writes.

        The chat's memory goes in with the same statement. A crash after this line loses
        nothing the customer agreed to.
        """
        count = await db.row("select count(*) as n from writes where ndr = %s", self.ndr["id"])
        wish = [self.ndr["tenant_id"], self.ndr["ndr_id"], action, _essence(body), count["n"]]
        key = hashlib.sha256(json.dumps(wish, sort_keys=True).encode()).hexdigest()[:32]
        return await db.row(
            """with saved as (update conversations set memory = %s where id = %s)
               insert into writes (conversation_id, ndr, action, body, idem_key)
               values (%s, %s, %s, %s, %s) returning *""",
            self.memory.dump(), self.c["id"], self.c["id"], self.ndr["id"], action, body, key,
        )  # fmt: skip

    async def _deliver(self, row: dict) -> Written:
        action, body = row["action"], row["body"]  # a retry repeats the first body exactly
        if action == "reattempt" and (answer := await self._look_first(row)):
            return answer
        tms = await self.service.tms(self.ndr["tenant_id"])
        lose = self.c["lose_responses"] and row["attempts"] == 0
        try:
            shipment, tries = await tms.write(
                self.ndr["awb"], action, body, row["idem_key"], lose_response=lose
            )
        except TmsRejected as e:
            await self._finish(row, "rejected", e.tries, error=e.code)
            return Written("rejected", e.code)
        except TmsUnavailable as e:
            shipment, tries = await self._shipment(), e.tries
            if not shipment or not _landed(action, body, shipment):
                return await self._pending(row, tries)
            tries.append("found it on read-back")

        if action == "reattempt" and not _landed(action, body, shipment):
            # The TMS holds some other booking. Still counts as booked, so nobody adds another.
            await self._finish(
                row, "mismatch", tries, shipment=shipment, error="TMS shows a different slot"
            )
            return Written("rejected", "STATE_DIFFERS")
        await self._finish(row, "done", tries, shipment=shipment)
        return Written("done", shipment=shipment)

    async def _look_first(self, row: dict) -> Written | None:
        """A second re-attempt gets the courier penalised, and the brand's own team can book in
        the TMS too. So check that the parcel still waits and the slot is still ahead of us."""
        shipment, body = await self._shipment(), row["body"]
        if not shipment:
            return await self._pending(row, ["could not read the shipment"])
        if _landed("reattempt", body, shipment):
            await self._finish(row, "done", ["found it on read-back"], shipment=shipment)
            return Written("done", shipment=shipment)
        code = None
        if shipment["status"] != "NDR":
            code = "ALREADY_BOOKED" if shipment.get("next_attempt") else "NOT_WAITING"
        elif problem(date.fromisoformat(body["date"]), body["slot"], self.service.clock()):
            code = "BAD_DATE"
        if not code:
            return None
        await self._finish(row, "rejected", [], error=code)
        return Written("rejected", code, shipment)

    async def _replace(self, row: dict) -> bool:
        """Close an unfinished write that a newer one replaces. False if it may have landed."""
        shipment = await self._shipment()
        if not shipment:
            return False
        if _landed(row["action"], row["body"], shipment):
            await self._finish(row, "done", ["found it on read-back"], shipment=shipment)
        else:
            await self._finish(row, "cancelled", [], error="replaced by a newer request")
        return True

    async def _shipment(self) -> dict | None:
        try:
            return await (await self.service.tms(self.ndr["tenant_id"])).shipment(self.ndr["awb"])
        except TmsError:
            return None

    async def _pending(self, row: dict, tries: list[str]) -> Written:
        self.unanswered = True
        await self._finish(row, "pending", tries, error="no answer from TMS")
        return Written("pending")

    async def _finish(self, row, status, tries, *, shipment=None, error=None) -> None:
        sent = sum(t not in ("found it on read-back", "could not read the shipment") for t in tries)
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


def _find(writes: list[dict], action: str, status: str) -> dict | None:
    return next((w for w in writes if (w["action"], w["status"]) == (action, status)), None)


def _essence(body: dict) -> dict:
    """The part of a write that makes it the same wish. A changed courier note does not."""
    return {k: v for k, v in body.items() if k not in ("note", "reason")}


def _landed(action: str, body: dict, shipment: dict) -> bool:
    """Does the shipment show what we asked for?"""
    match action:
        case "reattempt":
            return shipment.get("next_attempt") == {"date": body["date"], "slot": body["slot"]}
        case "address":
            # Often only the landmark is new, so every part has to match.
            address = shipment.get("address") or {}
            parts = ("line1", "landmark", "city", "pincode")
            return all((address.get(p) or "") == (body.get(p) or "") for p in parts)
        case "prepaid":
            return shipment.get("payment_mode") != "COD"
        case "rto":
            return shipment.get("status") == "RTO_CONFIRMED"
        case "opt_out":
            return bool(shipment.get("opted_out"))
    return False
