"""Client for Dellivery's TMS: 30 requests a minute, random 500s, sometimes a lost response.

Every write needs an idempotency key. A retry always reuses the same key and body, so a
write that landed but whose response got lost is replayed by the TMS, not booked twice.
"""

import asyncio
import random
import time
from collections import deque
from collections.abc import AsyncIterator

import httpx

ACTIONS = {
    "reattempt": "reattempt",
    "address": "address",
    "prepaid": "payment-mode",
    "rto": "rto",
    "opt_out": "opt-out",
}


class TmsError(Exception):
    def __init__(self, code: str, tries: list[str]):
        super().__init__(code)
        self.code = code
        self.tries = tries


class TmsRejected(TmsError):
    """The TMS understood the request and said no. Retrying will not help."""


class TmsUnavailable(TmsError):
    """We gave up waiting. After a write, this means the outcome is unknown."""


LONGEST_QUEUE = 75  # seconds. A full window clears in 60; a customer should not wait longer.


class RateLimiter:
    """Sliding 60-second window. Background reads leave room for live conversations."""

    def __init__(self, per_minute: int = 30, reserved_for_chats: int = 12):
        self.per_minute = per_minute
        self.background_limit = per_minute - reserved_for_chats
        self.sent: deque[float] = deque()
        self.paused_until = 0.0

    async def wait(self, background: bool = False) -> float:
        """Wait for our turn. Returns how long that took, in seconds."""
        limit = self.background_limit if background else self.per_minute
        joined = time.monotonic()
        while True:
            now = time.monotonic()
            while self.sent and self.sent[0] <= now - 60:
                self.sent.popleft()
            if now < self.paused_until:
                free_at = self.paused_until
            elif len(self.sent) >= limit:
                free_at = self.sent[len(self.sent) - limit] + 60
            else:
                self.sent.append(now)
                return now - joined
            if not background and free_at - joined > LONGEST_QUEUE:
                raise TmsUnavailable("queue full", ["queue full"])
            await asyncio.sleep(free_at - now)

    def pause(self, seconds: float) -> None:
        self.paused_until = max(self.paused_until, time.monotonic() + seconds)


class Tms:
    def __init__(
        self,
        base_url: str,
        api_key: str,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        max_tries: int = 5,
        backoff: float = 0.5,
        patience: float = 45,
    ):
        self.http = httpx.AsyncClient(
            base_url=base_url,
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=httpx.Timeout(6, connect=4),
            transport=transport,
        )
        self.limiter = RateLimiter()
        self.max_tries = max_tries
        self.backoff = backoff
        self.patience = patience

    async def close(self) -> None:
        await self.http.aclose()

    # Reads

    async def open_ndrs(self, first_page: int = 1) -> AsyncIterator[dict]:
        """Yield the open NDR feed one page at a time, in ndr_id order."""
        page = first_page
        while page:
            params = {"status": "open", "page": page, "per_page": 50}
            data, _ = await self._request("GET", "/v1/ndr", params=params, background=True)
            yield data
            page = data["next_page"]

    async def ndr(self, awb: str, background: bool = False) -> dict | None:
        params = {"awb": awb}
        data, _ = await self._request("GET", "/v1/ndr", params=params, background=background)
        return data["data"][0] if data["data"] else None

    async def shipment(
        self, awb: str, background: bool = False, max_tries: int | None = None
    ) -> dict:
        data, _ = await self._request(
            "GET", f"/v1/shipments/{awb}", background=background, max_tries=max_tries
        )
        return data

    async def pincode(self, pincode: str) -> dict:
        data, _ = await self._request("GET", f"/v1/pincodes/{pincode}")
        return data

    # Writes

    async def write(
        self, awb: str, action: str, body: dict, key: str, *, lose_response: bool = False
    ) -> tuple[dict, list[str]]:
        """Send one write until the TMS answers. Returns the shipment and a log of the tries."""
        path = f"/v1/shipments/{awb}/{ACTIONS[action]}"
        return await self._request("POST", path, json=body, key=key, lose_response=lose_response)

    async def create_test_ndr(self, reason: str, language: str, name: str) -> dict:
        body = {"reason_code": reason, "language": language, "customer_name": name}
        data, _ = await self._request("POST", "/v1/sandbox/ndr", json=body)
        return data

    async def register_webhook(self, url: str) -> None:
        await self._request("POST", "/v1/webhooks", json={"url": url})

    async def new_sandbox_tenant(self, name: str) -> str:
        data, _ = await self._request("POST", "/v1/sandbox/tenants", json={"name": name})
        return data["api_key"]

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict | None = None,
        json: dict | None = None,
        key: str | None = None,
        background: bool = False,
        lose_response: bool = False,
        max_tries: int | None = None,
    ) -> tuple[dict, list[str]]:
        headers = {"Idempotency-Key": key} if key else {}
        give_up_at = time.monotonic() + self.patience
        tries: list[str] = []

        while True:
            waited = await self.limiter.wait(background)
            if not tries:
                give_up_at += waited  # queueing for our first turn is not the TMS failing
            delay = self.backoff * 2 ** len(tries) * random.uniform(0.7, 1.3)
            try:
                r = await self.http.request(method, path, params=params, json=json, headers=headers)
                if lose_response:  # demo switch: the write landed, pretend we never heard back
                    lose_response = False
                    raise httpx.ReadTimeout("response dropped on purpose")
                if r.status_code < 400:
                    data = r.json()
                    tries.append("ok")
                    return data, tries
            except (httpx.TransportError, ValueError):
                tries.append("no response")
            else:
                if r.status_code == 429:
                    self.limiter.pause(_retry_after(r))
                    tries.append("rate limited")
                    delay = 0
                elif r.status_code >= 500:
                    tries.append(f"error {r.status_code}")
                else:
                    raise TmsRejected(_error_code(r), tries)

            failures = sum(t != "rate limited" for t in tries)
            if failures >= (max_tries or self.max_tries) or time.monotonic() + delay > give_up_at:
                raise TmsUnavailable(tries[-1], tries)
            await asyncio.sleep(delay)


def _retry_after(r: httpx.Response) -> float:
    try:
        return min(float(r.headers["Retry-After"]), 60)
    except (KeyError, ValueError):
        return 5


def _error_code(r: httpx.Response) -> str:
    try:
        return r.json()["error"]["code"]
    except (ValueError, KeyError, TypeError):
        return f"HTTP_{r.status_code}"
