"""Meta and Twilio, as far as we use them. Request and error shapes are from their docs."""

import asyncio
import json
from urllib.parse import parse_qs

import httpx


class FakeChannels(httpx.AsyncBaseTransport):
    def __init__(self):
        self.sent: list[tuple[str, str]] = []  # WhatsApp: (to, text)
        self.calls: list[dict] = []  # Twilio: the form of each new call
        self.hung_up: list[str] = []
        # Each entry hits one request: "timeout" does it and drops the answer, "refused" never
        # gets there, a number is an error code (429 and 5xx also as the HTTP status).
        self.faults: list = []
        self.gate: asyncio.Event | None = None  # holds every answer back until it is set

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        fault = self.faults.pop(0) if self.faults else None
        if fault == "refused":
            raise httpx.ConnectError("refused", request=request)
        if isinstance(fault, int):
            status = fault if fault in (429, 500, 503) else 400
            return httpx.Response(status, json={"code": fault, "error": {"code": fault}})
        answer = self._meta(request) if "facebook" in request.url.host else self._twilio(request)
        if self.gate:
            await self.gate.wait()
        if fault == "timeout":
            raise httpx.ReadTimeout("no answer", request=request)
        return answer

    def _meta(self, request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Bearer meta-token"
        body = json.loads(request.content)
        self.sent.append((body.get("to") or body["recipient"], body["text"]["body"]))
        return httpx.Response(200, json={"messages": [{"id": f"wamid.out{len(self.sent)}"}]})

    def _twilio(self, request: httpx.Request) -> httpx.Response:
        form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        if "Status" in form:
            self.hung_up.append(request.url.path.split("/")[-1].removesuffix(".json"))
            return httpx.Response(200, json={})
        self.calls.append(form)
        return httpx.Response(201, json={"sid": f"CA{len(self.calls)}"})
