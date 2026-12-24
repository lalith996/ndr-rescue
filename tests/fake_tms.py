"""In-memory copy of the TMS sandbox, with faults we can switch on.

The rules (dates, pincodes, idempotency, error codes) match what the real sandbox did when
probed on 21 and 22 Dec. The one thing the sandbox never did for us is lose a response, so
`faults` can.
"""

import asyncio
import json
from datetime import date, datetime, timedelta

import httpx

from app.agent.slots import IST, SLOTS

SERVED = {
    "400021", "411021", "560038", "226010", "800012", "641012", "600020", "110016", "500032", "400013", "302012",
}  # fmt: skip


class FakeTms(httpx.AsyncBaseTransport):
    def __init__(self, now=lambda: datetime.now(IST)):
        self.now = now
        self.ndrs: dict[str, dict] = {}
        self.shipments: dict[str, dict] = {}
        self.replays: dict[str, dict] = {}
        self.requests: list[tuple[str, str, str | None]] = []
        # Each entry hits one write: "lost" commits and drops the response,
        # "500" fails before committing, "500_after" commits and then fails.
        self.faults: list[str] = []
        self.read_faults: list[str] = []
        self.retry_after = "0"
        self.known_keys: set[str] | None = None  # None accepts every API key
        self.gate: asyncio.Event | None = None  # when set, writes wait here
        self.read_gate: asyncio.Event | None = None  # and reads here

    def add(self, reason="CUSTOMER_NOT_REACHABLE", language="en", **extra) -> str:
        n = len(self.ndrs) + 1
        awb = extra.pop("awb", f"DLVT{n:06d}")
        ndr = {
            "ndr_id": f"NDRT{n:06d}",
            "awb": awb,
            "brand": "Wakefit",
            "reason_code": reason,
            "courier_remark": "Phone switched off, no answer at door",
            "attempt_no": 1,
            "attempted_at": "2026-12-22T05:30:00.000Z",
            "payment_mode": "COD",
            "cod_amount": 399,
            "customer": {
                "name": "Kavya Sharma",
                "phone": "9167021521",
                "preferred_language": language,
            },
            "address": {"line1": "108, Civil Lines", "city": "Mumbai", "pincode": "400013"},
            "items": [{"sku": "SKU1", "name": "Kurta", "qty": 1}],
            "status": "open",
            **extra,
        }
        self.ndrs[awb] = ndr
        self.shipments[awb] = {
            "awb": awb,
            "brand": ndr["brand"],
            "status": "NDR",
            "payment_mode": "COD",
            "cod_amount": ndr["cod_amount"],
            "address": dict(ndr["address"]),
            "next_attempt": None,
            "opted_out": False,
            "timeline": [],
        }
        return awb

    def events(self, awb: str) -> list[str]:
        return [e["event"] for e in self.shipments[awb]["timeline"]]

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        path, key = request.url.path, request.headers.get("Idempotency-Key")
        self.requests.append((request.method, path, key))
        api_key = request.headers.get("Authorization", "").removeprefix("Bearer ")
        if self.known_keys is not None and api_key not in self.known_keys:
            return _error(401, "UNAUTHORIZED")
        if request.method == "GET":
            if self.read_gate:
                await self.read_gate.wait()
            if self.read_faults and (fault := self.read_faults.pop(0)) != "ok":
                return self._fault(fault)
            return self._read(path, request.url.params)

        if self.gate:
            await self.gate.wait()
        fault = self.faults.pop(0) if self.faults else None
        if fault in ("500", "429"):
            return self._fault(fault)
        response = self._write(path, json.loads(request.content or b"{}"), key)
        if fault == "lost":
            raise httpx.ReadTimeout("response lost", request=request)
        return self._fault("500") if fault == "500_after" else response

    def _fault(self, kind: str) -> httpx.Response:
        if kind == "429":
            return httpx.Response(429, headers={"Retry-After": self.retry_after}, json={})
        return _error(500, "INTERNAL")

    def _read(self, path: str, params) -> httpx.Response:
        if path.startswith("/v1/pincodes/"):
            pin = path.rsplit("/", 1)[1]
            valid = len(pin) == 6 and pin.isdigit()
            return httpx.Response(
                200, json={"pincode": pin, "valid": valid, "serviceable": pin in SERVED}
            )
        if path.startswith("/v1/shipments/"):
            shipment = self.shipments.get(path.rsplit("/", 1)[1])
            return httpx.Response(200, json=shipment) if shipment else _error(404, "NOT_FOUND")
        found = sorted(self.ndrs.values(), key=lambda n: n["ndr_id"])
        if awb := params.get("awb"):
            found = [n for n in found if n["awb"] == awb]
        else:
            found = [n for n in found if n["status"] == params.get("status", "open")]
        page, size = int(params.get("page", 1)), min(int(params.get("per_page", 50)), 50)
        return httpx.Response(
            200,
            json={
                "data": found[(page - 1) * size : page * size],
                "page": page,
                "per_page": size,
                "total": len(found),
                "next_page": page + 1 if page * size < len(found) else None,
            },
        )

    def _write(self, path: str, body: dict, key: str | None) -> httpx.Response:
        if key and key in self.replays:
            return httpx.Response(200, json=self.replays[key])
        if path == "/v1/webhooks":
            return httpx.Response(201, json={"url": body["url"]})
        if path == "/v1/sandbox/ndr":
            awb = self.add(body["reason_code"], body["language"])
            return httpx.Response(201, json=self.ndrs[awb])

        _, _, _, awb, action = path.split("/")
        ship = self.shipments.get(awb)
        if not ship:
            return _error(404, "NOT_FOUND")
        if ship["opted_out"] and action != "opt-out":
            return _error(409, "OPTED_OUT")
        if rejected := getattr(self, "_" + action.replace("-", "_"))(ship, body):
            return _error(422, rejected)
        done = json.loads(json.dumps(ship))
        if key:
            self.replays[key] = done
        return httpx.Response(200, json=done)

    def _log(self, ship: dict, event: str, detail: str = "") -> None:
        ship["timeline"].append({"at": self.now().isoformat(), "event": event, "detail": detail})

    def _reattempt(self, ship: dict, body: dict) -> str | None:
        day, today = date.fromisoformat(body["date"]), self.now().astimezone(IST).date()
        if not today <= day <= today + timedelta(days=3) or day.weekday() == 6:
            return "BAD_DATE"
        if body["slot"] not in SLOTS:
            return "BAD_SLOT"
        ship.update(
            status="REATTEMPT_SCHEDULED", next_attempt={"date": body["date"], "slot": body["slot"]}
        )
        self._log(ship, "REATTEMPT_SCHEDULED", f"{body['date']} {body['slot']}")

    def _address(self, ship: dict, body: dict) -> str | None:
        if not (len(body["pincode"]) == 6 and body["pincode"].isdigit()):
            return "BAD_PINCODE"
        if body["pincode"] not in SERVED:
            return "NOT_SERVICEABLE"
        ship["address"] = {k: body.get(k) for k in ("line1", "landmark", "city", "pincode")}
        self._log(ship, "ADDRESS_UPDATED")

    def _payment_mode(self, ship: dict, body: dict) -> None:
        ship["payment_mode"] = "PREPAID_PENDING"
        ship["payment_link"] = f"https://pay.dellivery.example/{ship['awb']}"
        self._log(ship, "PAYMENT_LINK_SENT")

    def _rto(self, ship: dict, body: dict) -> None:
        ship["status"] = "RTO_CONFIRMED"
        self.ndrs[ship["awb"]]["status"] = "closed"
        self._log(ship, "RTO_CONFIRMED")

    def _opt_out(self, ship: dict, body: dict) -> None:
        ship["opted_out"] = True
        self._log(ship, "CUSTOMER_OPTED_OUT")


def _error(status: int, code: str) -> httpx.Response:
    return httpx.Response(status, json={"error": {"code": code, "message": code}})
