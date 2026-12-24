"""The public edge: what a stranger, a broken client or a curious browser can get."""

import json
import logging
import sys

import pytest

from app import db, live
from app.api import eval, guard
from app.config import settings
from app.main import PrivateFormatter
from tests.test_service import DESK_KEY, live_chat


async def test_a_chat_link_cannot_open_the_console_stream(world):
    assert (await world.http.get("/api/chat/console/stream")).status_code == 404
    assert (await world.http.get("/api/console/stream")).status_code == 401
    cid = await live_chat(world)
    assert live.chat(cid) != live.CONSOLE != live.chat("console")


async def test_only_the_secret_webhook_address_works(world):
    world.feed.desk = await world.service.tenant(DESK_KEY, "desk")
    awb = world.tms.add()
    for path in ("/webhooks/tms", "/webhooks/tms/guess"):
        for _ in range(130):  # guesses must not use up the limit for real events either
            assert (await world.http.post(path, json={"awb": awb})).status_code in (404, 405)
    assert await db.rows("select 1 from conversations") == []
    r = await world.http.post(settings().webhook_path(), json={"awb": awb})
    assert r.status_code == 202


async def test_the_webhook_is_registered_with_its_secret(world, monkeypatch):
    world.feed.desk = await world.service.tenant(DESK_KEY, "desk")
    monkeypatch.setattr(settings(), "public_url", "https://ndr.example/")
    await world.feed._register_webhook()
    saved = await db.row("select webhook_url from tenants where kind = 'desk'")
    assert saved["webhook_url"] == f"https://ndr.example{settings().webhook_path()}"


async def test_a_made_up_forwarded_address_does_not_reset_the_limit(world):
    wrong = {"user": "ops", "password": "nope"}
    codes = [
        (await world.http.post("/api/login", json=wrong, headers={"x-forwarded-for": f"1.2.3.{n}"}))
        for n in range(12)
    ]
    assert [r.status_code for r in codes].count(429) == 2


async def test_a_key_the_tms_does_not_know_is_not_kept(world):
    world.tms.known_keys = {"judge-key"}
    awb = world.tms.add()
    r = await world.http.post("/api/eval/conversations", json={"awb": awb, "tms_api_key": "junk"})
    assert r.status_code == 401
    assert await db.rows("select 1 from tenants") == [] and not world.service.clients
    await world.chat(awb)


@pytest.mark.parametrize("text", ['"tomorrow\\u0000 evening"', '"\\ud83d tomorrow evening"'])
async def test_odd_characters_in_a_message_are_dropped(world, text):
    cid, _ = await world.chat(world.tms.add())
    r = await world.http.post(
        f"/api/eval/conversations/{eval._seal(cid)}/messages",
        content=f'{{"text": {text}}}',
        headers={"content-type": "application/json"},
    )
    assert "Is that right?" in r.json()["messages"][0]["text"]


@pytest.mark.parametrize("body", [
    {"awb": "DLV1", "tms_api_key": "kéy"}, {"awb": "DLV 1", "tms_api_key": "key"},
    {"awb": "", "tms_api_key": "key"}, {"awb": "DLV\ud83d é", "tms_api_key": "key"}, {},
])  # fmt: skip
async def test_bad_input_is_a_422_and_not_a_crash(world, body):
    r = await world.http.post(
        "/api/eval/conversations",
        content=json.dumps(body),
        headers={"content-type": "application/json"},
    )
    assert r.status_code == 422


async def test_desk_booking_without_a_day_is_a_422(world, monkeypatch):
    monkeypatch.setattr(settings(), "ops_password", "test-password")
    await world.http.post("/api/login", json={"user": "ops", "password": "test-password"})
    cid = await live_chat(world)
    for day in ("", None, "tomorrow", "2026-12-27"):
        body = {"action": "reattempt", "date": day, "slot": "morning"}
        r = await world.http.post(f"/api/console/conversations/{cid}/action", json=body)
        assert r.status_code == 422


async def test_the_couriers_remark_stays_out_of_the_timeline(world):
    awb = world.tms.add(courier_remark="Flat 12 locked, called 9167021521, Kavya said later")
    await world.chat(awb)
    assert "Kavya" not in str(await db.rows("select detail from events"))


def test_logs_hide_numbers_in_any_grouping_and_the_text_of_errors():
    show = PrivateFormatter("%(message)s").format

    def record(message, error=None):
        return logging.LogRecord("app", logging.ERROR, "", 0, message, None, error)

    for number in ("9167021521", "+91 91670 21521", "98765-43210", "(987) 654-3210", "400021"):
        assert show(record(f"called {number} now")) == "called [masked] now"
    assert show(record("read 850 rows in 12 s")) == "read 850 rows in 12 s"
    customer = "Kavya"
    try:
        raise ValueError(f"{customer} lives in Flat 12")
    except ValueError:
        text = show(record("failed", sys.exc_info()))
    assert "ValueError" in text and "test_web.py" in text and customer not in text


def test_the_limiter_forgets_old_callers(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(guard.time, "monotonic", lambda: clock[0])
    for n in range(5001):
        guard.limit_calls(f"visitor {n}", 5)
    clock[0] = 100
    guard.limit_calls("one more", 5)
    assert len(guard._recent) < 10


async def test_a_huge_upload_is_refused(world):
    huge = {"awb": "A" * 100_000, "tms_api_key": "judge-key"}
    for path in ("/api/eval/conversations", settings().webhook_path(), "/api/login"):
        assert (await world.http.post(path, json=huge)).status_code == 413


async def test_a_busy_tms_tells_the_caller_when_to_come_back(world):
    awb = world.tms.add()
    world.tms.read_faults = ["500"] * 20
    r = await world.http.post(
        "/api/eval/conversations", json={"awb": awb, "tms_api_key": "judge-key"}
    )
    assert (r.status_code, r.headers["retry-after"]) == (503, "60")


async def test_ready_means_the_database_answers(world, monkeypatch):
    r = await world.http.get("/readyz")
    assert r.status_code == 200 and r.json()["database"] == "up"

    async def broken(*_):
        raise OSError("connection refused to db.internal")

    monkeypatch.setattr(db, "row", broken)
    r = await world.http.get("/readyz")
    assert r.status_code == 503 and "internal" not in r.text
    assert (await world.http.get("/healthz")).json() == {"ok": True}  # the process is fine


async def test_a_database_that_went_to_sleep_costs_no_message(world):
    """Neon drops every connection when it suspends."""
    awb = world.tms.add()
    cid, _ = await world.chat(awb, "tomorrow evening")
    await db.run(
        """select pg_terminate_backend(pid) from pg_stat_activity
           where datname = current_database() and pid <> pg_backend_pid()"""
    )
    assert "booked" in (await world.say(cid, "yes"))[0]
    assert world.tms.events(awb) == ["REATTEMPT_SCHEDULED"]
