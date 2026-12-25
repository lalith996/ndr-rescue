"""Gemini on a bad day: a small local server stands in for Google."""

import asyncio
import json
import time
from contextlib import asynccontextmanager

import pytest
from google import genai

from app import llm

FORM = {"intents": ["deliver"], "day": "2026-12-25", "slot": "morning", "language": "en"}
ANSWER = {
    "id": "1",
    "status": "completed",
    "steps": [{"type": "model_output", "content": [{"type": "text", "text": json.dumps(FORM)}]}],
    "usage": {"total_input_tokens": 500, "total_output_tokens": 40},
}


@asynccontextmanager
async def google(*plan):
    """Answers with this plan, one step per request: "503", "429", "hang" or "ok"."""
    steps, asked = list(plan), []

    async def serve(reader, writer):
        await reader.readuntil(b"\r\n\r\n")
        step = steps.pop(0)
        asked.append(step)
        if step == "hang":
            await asyncio.sleep(5)
        body = json.dumps(ANSWER).encode() if step == "ok" else b'{"error": {"code": 503}}'
        status = b"200 OK" if step == "ok" else b"503 Service Unavailable"
        if step == "429":
            status = b"429 Too Many Requests\r\nRetry-After: 40"
        head = b"HTTP/1.1 %s\r\nContent-Type: application/json\r\nConnection: close\r\n" % status
        writer.write(head + b"Content-Length: %d\r\n\r\n" % len(body) + body)
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    gemini = llm.Gemini("no-key", "no-model")
    options = gemini.client._api_client._http_options
    client = genai.Client(
        api_key="no-key",
        http_options={
            "base_url": f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}",
            "retry_options": options.retry_options,
        },
    )
    gemini.interactions = client.aio.interactions
    yield gemini, asked
    server.close()


async def test_one_overloaded_answer_is_asked_again(clock):
    async with google("503", "ok") as (gemini, asked):
        reading, usage = await gemini.read("friday sounds sensible", "when", clock())
    assert asked == ["503", "ok"]
    assert (reading.day.isoformat(), reading.slot, usage.ok) == ("2026-12-25", "morning", True)


@pytest.mark.parametrize("plan", [["503", "503"], ["hang"]])
async def test_the_customer_never_waits_long_for_gemini(clock, monkeypatch, plan):
    monkeypatch.setattr(llm, "LONGEST_WAIT", 1.5)
    started = time.monotonic()
    async with google(*plan) as (gemini, asked):
        reading, usage = await gemini.read("friday sounds sensible", "when", clock())
    assert (reading, usage.ok) == (None, False)
    assert time.monotonic() - started < 3


async def test_after_too_many_questions_nobody_waits(clock):
    """Google asks us to come back in 40 seconds. The library would sleep that long."""
    started = time.monotonic()
    async with google("429", "ok") as (gemini, asked):
        reading, usage = await gemini.read("friday sounds sensible", "when", clock())
        assert (reading, usage.ok, asked) == (None, False, ["429"])
        assert gemini.resting
        gemini.back_at = 0.0
        reading, usage = await gemini.read("friday sounds sensible", "when", clock())
        assert usage.ok and not gemini.resting
    assert time.monotonic() - started < 2
