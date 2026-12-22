import os
from datetime import datetime

import psycopg
import pytest
import pytest_asyncio
from dotenv import dotenv_values
from httpx import ASGITransport, AsyncClient

from app import db
from app.agent.slots import IST
from app.config import ROOT, settings
from app.feed import Feed
from app.main import app
from app.service import Service
from tests.fake_tms import FakeTms

settings().eval_enabled = True

# A Tuesday, 11:00 in India. The window is Tue 22 to Fri 25 Dec.
TUESDAY = datetime(2026, 12, 22, 11, 0, tzinfo=IST)

TEST_DB = (
    os.environ.get("TEST_DATABASE_URL")
    or dotenv_values(ROOT / ".env").get("TEST_DATABASE_URL")
    or "postgresql://localhost/ndr_rescue_test"
)


@pytest.fixture
def clock():
    return lambda: TUESDAY


@pytest_asyncio.fixture(scope="session")
async def database():
    assert "test" in TEST_DB.rsplit("/", 1)[-1], "tests wipe the database they run on"
    try:
        with psycopg.connect(TEST_DB, autocommit=True) as conn:
            conn.execute("drop schema public cascade; create schema public")
    except psycopg.OperationalError:
        pytest.skip("no test database, set TEST_DATABASE_URL")
    await db.connect(TEST_DB)
    yield
    await db.close()


class World:
    """The whole app on a fake TMS and a clock the test controls."""

    def __init__(self):
        self.now = TUESDAY
        self.tms = FakeTms(lambda: self.now)
        self.service = Service(transport=self.tms, clock=lambda: self.now)
        self.feed = Feed(self.service)

    async def chat(self, awb: str, *turns: str) -> tuple[str, list[str]]:
        """Play a customer through the test hooks, exactly as the judges do."""
        body = {"awb": awb, "tms_api_key": "judge-key"}
        started = (await self.http.post("/api/eval/conversations", json=body)).json()
        cid, heard = started["conversation_id"], [m["text"] for m in started["messages"]]
        for turn in turns:
            heard += await self.say(cid, turn)
        return cid, heard

    async def say(self, cid: str, text: str) -> list[str]:
        r = await self.http.post(f"/api/eval/conversations/{cid}/messages", json={"text": text})
        assert r.status_code == 200, r.text
        return [m["text"] for m in r.json()["messages"]]


@pytest_asyncio.fixture
async def world(database):
    await db.run(
        """truncate tenants, ndrs, conversations, messages, events, writes, opt_outs, brands,
           llm_calls restart identity cascade"""
    )
    w = World()
    app.state.service, app.state.feed = w.service, w.feed
    async with AsyncClient(transport=ASGITransport(app), base_url="http://test") as w.http:
        yield w
    await w.service.stop()
