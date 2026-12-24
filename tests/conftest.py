import asyncio
import os
from datetime import datetime

import psycopg
import pytest
import pytest_asyncio
from dotenv import dotenv_values
from httpx import ASGITransport, AsyncClient

from app import db
from app.agent.slots import IST
from app.api import eval, guard
from app.config import ROOT, settings
from app.feed import Feed
from app.main import app
from app.service import Service
from app.tms import RateLimiter, Tms
from tests.fake_channels import FakeChannels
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


class TestService(Service):
    """Without the wait of a real 30-a-minute limit. test_tms.py covers the limiter itself."""

    __test__ = False

    def _client(self, api_key: str) -> Tms:
        client = super()._client(api_key)
        client.limiter = RateLimiter(per_minute=100_000)
        return client


class World:
    """The whole app on a fake TMS and a clock the test controls."""

    def __init__(self):
        self.now = TUESDAY
        self.tms = FakeTms(lambda: self.now)
        self.channels = FakeChannels()
        self.service = self._service()
        self.feed = Feed(self.service)

    def _service(self) -> Service:
        return TestService(self.tms, clock=lambda: self.now, channels=self.channels)

    async def chat(self, awb: str, *turns: str) -> tuple[str, list[str]]:
        """Play a customer through the test hooks, exactly as the judges do."""
        body = {"awb": awb, "tms_api_key": "judge-key"}
        started = (await self.http.post("/api/eval/conversations", json=body)).json()
        cid = started["conversation_id"].split(".")[0]  # without the signature
        heard = [m["text"] for m in started["messages"]]
        for turn in turns:
            heard += await self.say(cid, turn)
        return cid, heard

    def before_any_retry(self) -> asyncio.Lock:
        """Tests retry after 10 ms instead of 20 seconds. Hold this to be sure of being first."""
        return self.service.locks["catching up"]

    async def retries(self) -> None:
        """Let the background retries run until nothing is left to finish."""
        await asyncio.sleep(0.02)
        async with asyncio.timeout(3):
            while self.service.finishing:
                await asyncio.sleep(0.01)

    async def crash(self) -> None:
        """Kill the process in the middle of whatever it is doing and start a new one."""
        await self.service.stop()
        self.service = self._service()
        self.feed = Feed(self.service)
        app.state.service, app.state.feed = self.service, self.feed
        await self.service.start()
        await asyncio.sleep(0)

    async def say(self, cid: str, text: str) -> list[str]:
        r = await self.http.post(
            f"/api/eval/conversations/{eval._seal(cid)}/messages", json={"text": text}
        )
        assert r.status_code == 200, r.text
        return [m["text"] for m in r.json()["messages"]]


@pytest_asyncio.fixture
async def world(database):
    await db.run(
        """truncate tenants, ndrs, conversations, messages, events, writes, opt_outs, brands,
           llm_calls, whatsapp, calls restart identity cascade"""
    )
    guard._recent.clear()
    w = World()
    app.state.service, app.state.feed = w.service, w.feed
    async with AsyncClient(transport=ASGITransport(app), base_url="http://test") as w.http:
        yield w
    await w.service.stop()
