import time
from datetime import date

import pytest

from app import tms as tms_module
from app.tms import RateLimiter, Tms, TmsRejected, TmsUnavailable, time_limit
from tests.fake_tms import FakeTms

TOMORROW = {"date": "2026-12-23", "slot": "evening"}


@pytest.fixture
def fake(clock):
    return FakeTms(clock)


@pytest.fixture
def tms(fake):
    return Tms("https://tms.test", "key", transport=fake, backoff=0)


async def test_lost_response_books_once(fake, tms):
    awb = fake.add()
    fake.faults = ["lost", "lost"]
    shipment, tries = await tms.write(awb, "reattempt", TOMORROW, "k1")
    assert shipment["next_attempt"] == TOMORROW
    assert tries == ["no response", "no response", "ok"]
    assert fake.events(awb) == ["REATTEMPT_SCHEDULED"]
    assert {key for _, _, key in fake.requests} == {"k1"}


@pytest.mark.parametrize("fault", ["500", "500_after", "429"])
async def test_server_errors_are_retried_with_the_same_key(fake, tms, fault):
    awb = fake.add()
    fake.faults = [fault]
    await tms.write(awb, "reattempt", TOMORROW, "k1")
    assert fake.events(awb) == ["REATTEMPT_SCHEDULED"]


async def test_rejection_is_not_retried(fake, tms):
    awb = fake.add()
    with pytest.raises(TmsRejected) as err:
        await tms.write(awb, "reattempt", {"date": "2026-12-27", "slot": "morning"}, "k1")
    assert err.value.code == "BAD_DATE"
    assert date(2026, 12, 27).weekday() == 6  # it was a Sunday
    assert len(fake.requests) == 1


async def test_gives_up_after_max_tries(fake, tms):
    awb = fake.add()
    fake.faults = ["500"] * 9
    with pytest.raises(TmsUnavailable) as err:
        await tms.write(awb, "reattempt", TOMORROW, "k1")
    assert len(err.value.tries) == tms.max_tries


async def test_demo_switch_drops_one_response_after_the_write_landed(fake, tms):
    awb = fake.add()
    _, tries = await tms.write(awb, "reattempt", TOMORROW, "k1", lose_response=True)
    assert tries == ["no response", "ok"]
    assert fake.events(awb) == ["REATTEMPT_SCHEDULED"]


async def test_feed_reads_every_page(fake, tms):
    for _ in range(120):
        fake.add()
    fake.read_faults = ["500"]
    pages = [p async for p in tms.open_ndrs()]
    assert [len(p["data"]) for p in pages] == [50, 50, 20]
    assert len({n["awb"] for p in pages for n in p["data"]}) == 120


async def test_limiter_keeps_room_for_live_chats(monkeypatch):
    waits = []

    async def fake_sleep(seconds):
        waits.append(seconds)
        limiter.sent.clear()

    limiter = RateLimiter(per_minute=30, for_chats=12)
    monkeypatch.setattr(tms_module.asyncio, "sleep", fake_sleep)
    limiter.sent.extend([time.monotonic()] * 18)
    await limiter.wait()  # a chat still gets through
    assert not waits
    await limiter.wait(background=True)  # the poller has used its share
    assert 59 < waits[0] <= 60


async def test_time_in_the_queue_does_not_use_up_the_retries(fake, monkeypatch):
    clock = [1000.0]

    async def fake_sleep(seconds):
        clock[0] += seconds

    monkeypatch.setattr(tms_module.asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(tms_module.time, "monotonic", lambda: clock[0])
    tms = Tms("https://tms.test", "key", transport=fake)
    tms.limiter.sent.extend([clock[0]] * 30)  # this minute is used up
    awb = fake.add()
    fake.faults = ["500"]
    _, tries = await tms.write(awb, "reattempt", TOMORROW, "k1")
    assert tries == ["error 500", "ok"]


async def test_a_tms_that_only_says_wait_does_not_hold_a_customer_for_ever(fake, monkeypatch):
    clock = [1000.0]

    async def fake_sleep(seconds):
        clock[0] += seconds

    monkeypatch.setattr(tms_module.asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(tms_module.time, "monotonic", lambda: clock[0])
    tms, awb = Tms("https://tms.test", "key", transport=fake), fake.add()
    fake.faults, fake.retry_after = ["429"] * 5000, "5"
    with pytest.raises(TmsUnavailable):
        await tms.write(awb, "reattempt", TOMORROW, "k1")
    assert clock[0] - 1000 < 60


async def test_a_queue_that_is_too_long_is_refused_early(monkeypatch):
    clock = [1000.0]

    async def fake_sleep(seconds):
        clock[0] += seconds
        limiter.sent.extend([clock[0]] * 30)  # others were faster again

    monkeypatch.setattr(tms_module.asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(tms_module.time, "monotonic", lambda: clock[0])
    limiter = RateLimiter()
    limiter.sent.extend([clock[0]] * 30)
    with pytest.raises(TmsUnavailable):
        await limiter.wait()
    assert clock[0] - 1000 <= tms_module.LONGEST_WAIT


async def test_a_quick_look_gives_up_after_two_tries(fake, tms):
    awb = fake.add()
    fake.read_faults = ["500"] * 5
    with pytest.raises(TmsUnavailable) as e:
        await tms.shipment(awb, max_tries=2)
    assert e.value.tries == ["error 500", "error 500"]


async def test_a_crowd_of_reads_leaves_room_for_the_writes():
    limiter = RateLimiter()
    with time_limit(1):
        for _ in range(26):
            await limiter.wait()
        with pytest.raises(TmsUnavailable):
            await limiter.wait()
        for _ in range(4):
            await limiter.wait(write=True)


async def test_all_calls_of_one_message_share_the_time(fake, monkeypatch):
    clock = [1000.0]

    async def fake_sleep(seconds):
        clock[0] += seconds

    monkeypatch.setattr(tms_module.asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(tms_module.time, "monotonic", lambda: clock[0])
    tms, awb = Tms("https://tms.test", "key", transport=fake), fake.add()
    fake.faults, fake.read_faults, fake.retry_after = ["429"] * 5000, ["429"] * 5000, "20"
    with time_limit(75):
        for _ in range(3):
            with pytest.raises(TmsUnavailable):
                await tms.write(awb, "reattempt", TOMORROW, "k1")
    assert clock[0] - 1000 <= 75
