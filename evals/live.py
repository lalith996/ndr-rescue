"""Plays customers over HTTP against a running app and the real TMS sandbox.

    python -m evals.live                              http://localhost:8000
    python -m evals.live https://my-app.onrender.com

Does what the judges do: starts a chat through the test hook, answers like a customer,
then opens the shipment in the TMS and checks it, including that nothing was booked twice.
"""

import asyncio
import sys
import time
from datetime import datetime, timedelta

import httpx

from app.agent.slots import IST, nearest
from app.config import settings

TODAY = datetime.now(IST)


def day(offset: int, slot: str) -> str:
    wanted = (TODAY + timedelta(days=offset)).date()
    return nearest(wanted, slot, TODAY).isoformat()


R, A, P = "REATTEMPT_SCHEDULED", "ADDRESS_UPDATED", "PAYMENT_LINK_SENT"
CASES = [
    ("en", "CUSTOMER_NOT_REACHABLE", ["Tomorrow evening works", "yes"], [R], day(1, "evening")),
    ("hinglish", "CUSTOMER_NOT_REACHABLE",
     ["bhai parso subah bhej do", "haan"], [R], day(2, "morning")),
    ("hi", "FUTURE_DELIVERY_REQUESTED", ["कल दोपहर को भेजिए", "हाँ"], [R], day(1, "afternoon")),
    ("ta", "FUTURE_DELIVERY_REQUESTED",
     ["நாளை மாலை வாருங்கள்", "சரி"], [R], day(1, "evening")),
    ("en", "ADDRESS_ISSUE",
     ["Flat 302, Shanti Apartments, near SBI ATM, 400021", "yes"], [A], None),
    ("hinglish", "ADDRESS_ISSUE",
     ["Makan 12, Gandhi Nagar, mandir ke paas, 781001", "400021", "haan sahi hai"], [A], None),
    ("hi", "COD_NOT_READY", ["ऑनलाइन पेमेंट कर दूँगा", "हाँ"], [P], None),
    ("ta", "CUSTOMER_REFUSED", ["வேண்டாம், திருப்பி அனுப்புங்கள்", "ஆமா"], ["RTO_CONFIRMED"], None),
    ("en", "CUSTOMER_NOT_REACHABLE", ["STOP", "tomorrow evening", "yes"],
     ["CUSTOMER_OPTED_OUT"], None),
    ("hinglish", "CUSTOMER_NOT_REACHABLE", ["discount do tabhi lunga", "nahi chalega"], [], None),
]  # fmt: skip


async def play(app: httpx.AsyncClient, tms: httpx.AsyncClient, key: str, case) -> tuple[bool, str]:
    lang, reason, turns, expected, date = case
    body = {"reason_code": reason, "language": lang, "customer_name": "Kavya Sharma"}
    awb = (await tms.post("/v1/sandbox/ndr", json=body)).raise_for_status().json()["awb"]
    r = await app.post("/api/eval/conversations", json={"awb": awb, "tms_api_key": key})
    started = r.raise_for_status().json()
    lines, slowest = [f"   agent: {m['text']}" for m in started["messages"]], 0.0
    for turn in turns:
        before = time.monotonic()
        path = f"/api/eval/conversations/{started['conversation_id']}/messages"
        r = await app.post(path, json={"text": turn})
        slowest = max(slowest, time.monotonic() - before)
        lines.append(f"customer: {turn}")
        lines += [f"   agent: {m['text']}" for m in r.raise_for_status().json()["messages"]]
    for _ in range(5):  # the sandbox fails some reads on purpose
        r = await tms.get(f"/v1/shipments/{awb}")
        if r.status_code == 200:
            break
        await asyncio.sleep(1)
    ship = r.raise_for_status().json()
    events = [e["event"] for e in ship["timeline"] if e["event"] in (R, A, P)
              or e["event"] in ("RTO_CONFIRMED", "CUSTOMER_OPTED_OUT")]  # fmt: skip
    booked = (ship["next_attempt"] or {}).get("date")
    ok = events == expected and (not date or booked == date)
    head = (
        f"{'pass' if ok else 'FAIL'}  {lang:<9}{reason:<27}{events} {booked or ''} {slowest:.1f}s"
    )
    return ok, head if ok else "\n".join([head, *lines])


async def main() -> None:
    base = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8000"
    async with (
        httpx.AsyncClient(base_url=base, timeout=150) as app,
        httpx.AsyncClient(base_url=settings().tms_base_url, timeout=20) as tms_a,
        httpx.AsyncClient(base_url=settings().tms_base_url, timeout=20) as tms_b,
        httpx.AsyncClient(base_url=settings().tms_base_url, timeout=20) as tms_c,
    ):
        keys = []
        for tms in (tms_a, tms_b, tms_c):  # three keys, because each allows 30 calls a minute
            r = await tms.post("/v1/sandbox/tenants", json={"name": "ndr-rescue-live-check"})
            keys.append(r.raise_for_status().json()["api_key"])
            tms.headers["Authorization"] = f"Bearer {keys[-1]}"
        pairs = list(zip((tms_a, tms_b, tms_c), keys, strict=True))
        results = await asyncio.gather(
            *(play(app, *pairs[i % 3], case) for i, case in enumerate(CASES))
        )
    print("\n".join(text for _, text in results))
    passed = sum(ok for ok, _ in results)
    print(f"{passed}/{len(CASES)}")
    sys.exit(passed != len(CASES))


if __name__ == "__main__":
    asyncio.run(main())
