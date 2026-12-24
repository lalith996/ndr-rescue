"""How anything gets written to the TMS: stored first, sent with a fixed key, then checked."""

import hashlib
import json
from datetime import date, timedelta

from psycopg.errors import UniqueViolation

from app import db
from app.agent.chat import LATE, Memory, Written
from app.agent.slots import problem
from app.tms import TmsError, TmsRejected, TmsUnavailable

Part = tuple[str, dict]  # an action and its body


UNWANTED = "the customer no longer wants it"
LANDS_WITHIN = timedelta(seconds=30)  # after that, a request without an answer is dead
# Nobody wants these any more, but they were sent and never answered.
MAY_LAND = "status in ('cancelled', 'skipped', 'rejected') and unanswered_at is not null"
NOT_SENT = ("found it on read-back", "could not read the shipment", "queue full")


class Outbox:
    def __init__(self, service, conversation: dict, ndr: dict, memory: Memory):
        self.service, self.c, self.ndr, self.memory = service, conversation, ndr, memory
        self.heard: list[int] = []  # finished writes the chat has just learned about

    async def check_pincode(self, pincode: str) -> str:
        tms = await self.service.tms(self.ndr["tenant_id"])
        try:
            found = await tms.pincode(pincode)
            state = "ok" if found["serviceable"] else "not_served" if found["valid"] else "invalid"
        except TmsUnavailable:
            state = "unknown"  # we do not claim that it is fine. The TMS checks it with the address
        except TmsRejected:
            state = "invalid"
        await self.service.log(self.c["id"], "pincode_checked", result=state)
        return state

    async def send(self, parts: list[Part], *, by_desk: bool = False) -> list[Written]:
        async with self._parcel():
            return await self._store(parts, by_desk) + await self._work()

    async def work(self) -> list[Written]:
        """Go on with what is stored already, for example after a restart."""
        async with self._parcel():
            return await self._work()

    async def withdraw(self) -> list[Written]:
        """Take back what has not landed. If the TMS cannot tell us, it stays pending."""
        async with self._parcel():
            waiting = [
                w for w in await self._open() if w["status"] == "pending" and not w["by_desk"]
            ]
            shipment = await self._shipment()
            for w in waiting:
                if shipment:
                    await self._settle(w, shipment, "skipped", UNWANTED)
                else:
                    await db.run("update writes set withdrawn = true where id = %s", w["id"])
            return await self._results()

    async def add(self, action: str, body: dict, *, by_desk: bool = False) -> None:
        """The key is fixed here, so no retry or restart can turn one wish into two writes."""
        count = await db.row("select count(*) as n from writes where ndr = %s", self.ndr["id"])
        wish = [self.ndr["tenant_id"], self.ndr["ndr_id"], action, _essence(body), count["n"]]
        key = hashlib.sha256(json.dumps(wish, sort_keys=True).encode()).hexdigest()[:32]
        await db.run(
            """insert into writes (conversation_id, ndr, action, body, idem_key, by_desk, created_at)
               values (%s, %s, %s, %s, %s, %s, %s)""",
            self.c["id"], self.ndr["id"], action, body, key, by_desk, self.service.clock(),
        )  # fmt: skip

    def _parcel(self):
        return self.service.locks[f"ndr {self.ndr['id']}"]  # one write per parcel at a time

    # Storing

    async def _store(self, parts: list[Part], by_desk: bool) -> list[Written]:
        """Store what was agreed. Returns the answers we can give without asking the TMS."""
        if not await self._make_room(parts):
            return _refuse(parts, "STILL_SAVING", by_desk)
        answers, new, again = [], [], []
        earlier, may_land = await self._earlier(), await self._may_land()
        for n, (action, body) in enumerate(parts):
            # Asking for the same thing twice is one write. Only the latest counts: an address
            # changed from A to B and back to A needs a third write, even if B got no answer.
            latest = next((w for w in earlier if w["action"] == action), None)
            same = latest and _essence(latest["body"]) == _essence(body)
            in_doubt = latest and any(
                w["action"] == action and w["id"] > latest["id"] for w in may_land
            )
            code = None
            if action != "rto" and any(
                (w["action"], w["status"]) == ("rto", "done") for w in earlier
            ):
                code = "RETURNED"
            elif same and latest["status"] == "mismatch":
                code = "STATE_DIFFERS"
            elif action == "reattempt" and latest and not same:
                code = "ALREADY_BOOKED"
                await self.service.log(self.c["id"], "double_booking_blocked", action=action)
            if code:
                answers += _refuse(parts[n:], code, by_desk, latest)
                break
            if not latest or not same or (in_doubt and latest["status"] == "done"):
                new.append((action, body))
            elif latest["status"] == "pending":
                again.append(latest["id"])
            else:
                answers.append(Written("done", None, latest["result"], action, body, by_desk))
        try:
            stored = not (new or again) or await self._store_all(new, again, by_desk)
        except UniqueViolation:  # one_reattempt_per_ndr, should two servers ever run at once
            return _refuse(parts, "ALREADY_BOOKED", by_desk)
        return answers if stored else _refuse(parts, "OPTED_OUT", by_desk)

    async def _store_all(self, new: list[Part], again: list[int], by_desk: bool) -> bool:
        """All of it in one step, together with the chat. A crash after this loses nothing they
        agreed to. False if the customer said STOP a moment ago."""
        async with db.transaction():
            cid = self.c["id"]
            allowed = await db.row(
                """update conversations set memory = %s, due_at = null
                   where id = %s and status <> 'opted_out' returning id""",
                {**self.memory.dump(), "saving": True}, cid,
            )  # fmt: skip
            if not allowed:
                return False
            for action, body in new:
                await self.add(action, body, by_desk=by_desk)
            await db.run(
                """update writes set withdrawn = false, by_desk = by_desk or %s
                   where id = any(%s)""",
                by_desk, again,
            )  # fmt: skip
            # Whatever goes wrong from here on, somebody comes back to these writes.
            db.on_commit(lambda: self.service.finish_later(cid))
        return True

    async def _make_room(self, parts: list[Part]) -> bool:
        """The newest decision wins, for example a return over a booking that is not through yet.
        First find out if the old one landed after all. False if the TMS cannot tell us."""
        replaced = [
            w
            for w in await self._earlier()
            if w["status"] == "pending"
            and (w["conversation_id"] != self.c["id"] or any(_replaces(p, w) for p in parts))
        ]
        if not replaced:
            return True
        shipment = await self._shipment()
        if not shipment:
            return False
        for w in replaced:
            await self._settle(w, shipment, "cancelled", "replaced by a newer request")
        return True

    async def _settle(self, row: dict, shipment: dict, otherwise: str, why: str) -> None:
        """Close a write that nobody wants any more, unless the TMS has already done it."""
        if _landed(row["action"], row["body"], shipment):
            await self._finish(row, "done", ["found it on read-back"], shipment=shipment)
        else:
            await self._finish(row, otherwise, [], error=why)

    # Sending

    async def _work(self) -> list[Written]:
        """Send what is waiting, oldest first, until something gets no answer."""
        while waiting := [w for w in await self._open() if w["status"] == "pending"]:
            if not await self._deliver(waiting[0]):
                break
        else:
            await self._look_back()
        return await self._results()

    async def _deliver(self, row: dict) -> bool:
        """Send one write. False if the TMS does not answer, and then the write stays pending."""
        action, body = row["action"], row["body"]  # a retry repeats the first body exactly
        if row["withdrawn"]:
            if shipment := await self._shipment():
                await self._settle(row, shipment, "cancelled", UNWANTED)
            return bool(shipment)
        if action != "opt_out":  # a STOP never waits
            landed = await self._look_back()
            if landed is None:
                await self._finish(row, "pending", [], error="an earlier request may still land")
                return False
            if landed:
                return True  # this one may be refused by now, so look again what is waiting
        if action == "reattempt" and (answered := await self._look_first(row)) is not None:
            return answered
        tms = await self.service.tms(self.ndr["tenant_id"])
        lose = self.c["lose_responses"] and row["attempts"] == 0
        try:
            shipment, tries = await tms.write(
                self.ndr["awb"],
                action,
                body,
                row["idem_key"],
                lose_response=lose,
                wanted=lambda: self._still_wanted(row),
            )
            # The TMS answers a repeated key with a copy of its first answer, which can be old.
            only = action if row["unanswered_at"] or row["attempts"] or len(tries) > 1 else None
        except TmsRejected as e:
            await self._finish(row, "rejected", e.tries, error=e.code)
            return True
        except TmsUnavailable as e:
            # The write has used up most of the wait. If two reads fail too, a later retry looks.
            shipment, tries, only = await self._shipment(max_tries=2), e.tries, None
            if not shipment or not _landed(action, body, shipment):
                await self._finish(row, "pending", tries, error="no answer from TMS")
                return False
            tries.append("found it on read-back")

        if action == "reattempt" and not _landed(action, body, shipment):
            # The TMS holds some other booking. Still counts as booked, so nobody adds another.
            error = "TMS shows a different slot"
            await self._finish(row, "mismatch", tries, shipment=shipment, error=error)
        else:
            await self._finish(row, "done", tries, shipment=shipment, only=only)
        return True

    async def _still_wanted(self, row: dict) -> bool:
        """Asked before each try. It also notes the time, so if we are cut off in the middle, the
        next write still knows that this one may be on its way."""
        return bool(await db.row(
            """update writes set unanswered_at = %s where id = %s and not withdrawn returning id""",
            self.service.clock(), row["id"],
        ))  # fmt: skip

    async def _look_back(self) -> list[dict] | None:
        """They changed their mind after a request that got no answer. The TMS may still be working
        on that one: an old booking, return or address would then come on top of the new wish. So
        wait a little, and then see what the parcel says. None while we have to wait, otherwise
        what did land."""
        old = await self._may_land()
        if not old:
            return []
        if max(w["unanswered_at"] for w in old) > self.service.clock() - LANDS_WITHIN:
            return None
        shipment = await self._shipment()
        if not shipment:
            return None
        landed = [w for w in old if await self._landed_late(w, shipment)]
        await db.run(
            "update writes set unanswered_at = null where id = any(%s)", [w["id"] for w in old]
        )
        return landed

    async def _landed_late(self, old: dict, shipment: dict) -> bool:
        """True if an old request went through, and what we do next has to change."""
        action = old["action"]
        going_back = action != "rto" and shipment.get("status") == "RTO_CONFIRMED"
        if going_back or not _landed(action, old["body"], shipment):
            return False
        earlier = await self._earlier()
        latest = next((w for w in earlier if w["action"] == action), None)
        same = latest and _essence(latest["body"]) == _essence(old["body"])
        if same and latest["status"] == "pending":  # they came back to it
            await self._finish(latest, "done", ["found it on read-back"], shipment=shipment)
            return True
        waiting = [w for w in earlier if w["status"] == "pending" and not w["withdrawn"]]
        if same or any(w["action"] in (action, "rto") for w in waiting):
            return False  # known already, or about to be replaced
        if action != "reattempt":  # what they agreed to since does not go together with this
            for w in [w for w in reversed(waiting) if w["action"] != "opt_out"][:1]:
                await self._finish(w, "rejected", [], shipment=shipment, error=LATE)
        await self._finish(old, "done", ["found it on read-back"], shipment=shipment, error=LATE)
        return True

    async def _look_first(self, row: dict) -> bool | None:
        """A second re-attempt gets the courier penalised, and the brand's own team can book in
        the TMS too. So check that the parcel still waits and the slot is still ahead of us.
        None means go ahead."""
        shipment, body = await self._shipment(), row["body"]
        if not shipment:
            await self._finish(
                row, "pending", ["could not read the shipment"], error="no answer from TMS"
            )
            return False
        code = None
        if _landed("reattempt", body, shipment):
            await self._finish(row, "done", ["found it on read-back"], shipment=shipment)
            return True
        if shipment["status"] != "NDR":
            code = "ALREADY_BOOKED" if shipment.get("next_attempt") else "NOT_WAITING"
        elif problem(date.fromisoformat(body["date"]), body["slot"], self.service.clock()):
            code = "BAD_DATE"
        if not code:
            return None
        await self._finish(row, "rejected", [], shipment=shipment, error=code)
        return True

    async def _finish(
        self,
        row: dict,
        status: str,
        tries: list[str],
        *,
        shipment: dict | None = None,
        error: str | None = None,
        only: str | None = None,
    ) -> None:
        sent = sum(t not in NOT_SENT for t in tries)
        unanswered = self.service.clock() if "no response" in tries else row["unanswered_at"]
        if status == "done" or (status == "rejected" and tries):
            unanswered = None  # the TMS has answered this key, so nothing new comes of it
        body, cid = row["body"], row["conversation_id"]
        async with db.transaction():
            await db.run(
                """update writes set status = %s, attempts = attempts + %s, error = %s, told = %s,
                          result = coalesce(%s, result), done_at = %s, unanswered_at = %s
                   where id = %s""",
                status, sent, error, status == "cancelled", shipment,
                self.service.clock() if status == "done" else None,
                unanswered, row["id"],
            )  # fmt: skip
            if status == "rejected" and not row["by_desk"]:
                await db.run(  # the customer said yes to all of it together
                    """update writes set status = 'skipped', error = 'an earlier part was refused'
                       where conversation_id = %s and id > %s and status = 'pending'
                         and not by_desk and not withdrawn and action <> 'opt_out'""",
                    cid, row["id"],
                )  # fmt: skip
            if unanswered and status != "pending":
                db.on_commit(lambda: self.service.finish_later(cid))  # see if it lands after all
            if shipment:
                await self._remember(shipment, only)
            what = f"{body['date']} {body['slot']}" if row["action"] == "reattempt" else None
            await self.service.log(
                cid, "tms_write", action=row["action"], status=status, tries=tries,
                key=row["idem_key"][:8], what=what, error=error,
            )  # fmt: skip

    async def _remember(self, shipment: dict, only: str | None) -> None:
        """Keep our copy of the parcel fresh. From an old answer take just what it changed."""
        changes = {
            "reattempt": {"tms_status", "next_attempt"},
            "rto": {"tms_status", "next_attempt"},
            "address": {"address"},
            "prepaid": {"payment_mode"},
            "opt_out": set(),
        }
        values = {
            "tms_status": shipment.get("status"),
            "next_attempt": shipment.get("next_attempt"),
            "address": shipment.get("address"),
            "payment_mode": shipment.get("payment_mode"),
        }
        if columns := [c for c in values if only is None or c in changes[only]]:
            await db.run(
                f"update ndrs set {', '.join(f'{c} = %s' for c in columns)} where id = %s",
                *(values[c] for c in columns), self.ndr["id"],
            )  # fmt: skip

    # Reading

    async def _shipment(self, max_tries: int | None = None) -> dict | None:
        try:
            tms = await self.service.tms(self.ndr["tenant_id"])
            return await tms.shipment(self.ndr["awb"], max_tries=max_tries)
        except TmsError:
            return None

    async def _earlier(self) -> list[dict]:
        return await db.rows(
            """select * from writes where ndr = %s and status in ('pending', 'done', 'mismatch')
               order by id desc""",
            self.ndr["id"],
        )

    async def _may_land(self) -> list[dict]:
        return await db.rows(
            f"select * from writes where ndr = %s and {MAY_LAND} order by id", self.ndr["id"]
        )

    async def _open(self) -> list[dict]:
        return await db.rows(
            """select * from writes where conversation_id = %s and (status = 'pending' or not told)
               order by action <> 'opt_out', id""",
            self.c["id"],
        )

    async def _results(self) -> list[Written]:
        """Everything the chat does not know yet, and what is still pending."""
        found = await self._open()
        self.heard = [w["id"] for w in found if w["status"] != "pending"]
        return [_written(w) for w in found]


def _written(row: dict) -> Written:
    status = "rejected" if row["status"] == "mismatch" else row["status"]
    code = "STATE_DIFFERS" if row["status"] == "mismatch" else row["error"]
    return Written(
        status,
        code if status == "rejected" or code == LATE else None,
        row["result"] or {},
        row["action"],
        row["body"],
        row["by_desk"],
        row["withdrawn"],
    )


def _refuse(
    parts: list[Part], code: str, by_desk: bool, latest: dict | None = None
) -> list[Written]:
    """The first part gets a no, and without it the others are not sent either."""
    shipment = (latest or {}).get("result") or {}
    (action, body), *rest = parts
    refused = Written("rejected", code, shipment, action, body, by_desk)
    return [refused] + [Written("skipped", None, {}, a, b, by_desk) for a, b in rest]


def _essence(body: dict) -> dict:
    """The part of a write that makes it the same wish. A changed courier note does not."""
    return {k: v for k, v in body.items() if k not in ("note", "reason")}


def is_same(written: Written, action: str, body: dict) -> bool:
    return written.action == action and _essence(written.body) == _essence(body)


def _replaces(part: Part, old: dict) -> bool:
    """A changed address replaces the last one, and a return and a booking rule each other out."""
    action, body = part
    if old["action"] == action:
        return _essence(old["body"]) != _essence(body)
    return "rto" in (action, old["action"]) and old["action"] != "opt_out"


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
