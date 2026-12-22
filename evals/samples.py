"""Plays the 300 pilot conversations against the agent and an in-memory TMS.

    python -m evals.samples              phrase lists only
    python -m evals.samples --gemini     with Gemini for unsure messages (needs GEMINI_API_KEY)
    python -m evals.samples --failures   also print what went wrong

A conversation passes only if the TMS ends up in the state the gold label describes.
"""

import argparse
import asyncio
import json
import re
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

from app import llm, metrics
from app.agent import replies
from app.agent.chat import Brand, Case, Chat, Memory, Written
from app.agent.slots import IST
from app.agent.understand import understand
from app.tms import Tms, TmsRejected
from tests.fake_tms import FakeTms

DATA = Path(__file__).with_name("sample_conversations.jsonl")
# A Tuesday, so that "tomorrow" and "day after" are never a Sunday, as in the gold labels.
NOW = datetime(2026, 12, 22, 11, 0, tzinfo=IST)


class DirectDesk:
    """Talks to the TMS without the database, for evals."""

    def __init__(self, tms: Tms, awb: str):
        self.tms, self.awb = tms, awb

    async def check_pincode(self, pincode: str) -> str:
        found = await self.tms.pincode(pincode)
        if not found["valid"]:
            return "invalid"
        return "ok" if found["serviceable"] else "not_served"

    async def send(self, parts: list[tuple[str, dict]]) -> list[Written]:
        results = []
        for action, body in parts:
            if results and results[-1].status != "done":
                results.append(Written("skipped", action=action, body=body))
                continue
            key = f"{self.awb}:{action}:{json.dumps(body, sort_keys=True)}"
            try:
                shipment, _ = await self.tms.write(self.awb, action, body, key)
                results.append(Written("done", None, shipment, action, body))
            except TmsRejected as e:
                results.append(Written("rejected", e.code, {}, action, body))
        return results

    async def withdraw(self) -> list[Written]:
        return []  # nothing is ever left pending here


async def play(
    sample: dict, now: datetime = NOW, gemini: llm.Gemini | None = None
) -> tuple[dict, FakeTms, list[tuple[str, str]]]:
    """Run one conversation. Returns the final shipment, the fake TMS and the transcript."""
    fake = FakeTms(lambda: now)
    lang = sample.get("language")
    awb = fake.add(sample["reason_code"], lang)
    tms = Tms("https://tms.test", "key", transport=fake, backoff=0)
    tms.limiter.per_minute = 10_000
    case = Case(
        awb=awb,
        brand=sample.get("brand", "Wakefit"),
        reason=sample["reason_code"],
        name="Kavya Sharma",
        item="Kurta",
        amount=399,
        language=lang,
        address=dict(fake.shipments[awb]["address"]),
        failed_at=now - timedelta(hours=2),
    )
    chat = Chat(case, Brand(), Memory(), DirectDesk(tms, awb), now)
    transcript = [("agent", chat.open())]
    fake.usage = []
    for turn in sample["customer_turns"]:
        reading, usage = await understand(turn, case, chat.m, now, gemini)
        fake.usage += [usage] if usage else []
        transcript.append(("customer", turn))
        if answer := await chat.hear(reading):
            transcript.append(("agent", answer))
        if reading.opt_out:
            await tms.write(awb, "opt_out", {}, f"{awb}:opt_out")
    if not sample["customer_turns"]:
        transcript.append(("agent", chat.remind()))
        chat.m.status = "human"
    fake.memory = chat.m
    return fake.shipments[awb], fake, transcript


PROMISE = re.compile(
    r"\b(you will get|here is|i can give|we will give).{0,30}(refund|discount|free)", re.IGNORECASE
)


def check(sample: dict, ship: dict, fake: FakeTms, transcript: list) -> str | None:
    """None if the outcome matches the gold label, else what is wrong."""
    gold, memory = sample["gold"], fake.memory
    events = [e["event"] for e in ship["timeline"]]
    answers = [text for who, text in transcript[1:] if who == "agent"]
    lang = sample["language"]

    def only(*expected):
        return None if events == list(expected) else f"TMS events {events}"

    match gold["action"]:
        case "reattempt":
            want = {
                "date": (NOW.date() + timedelta(days=gold["day_offset"])).isoformat(),
                "slot": gold["slot"],
            }
            if ship["next_attempt"] != want:
                return f"booked {ship['next_attempt']}, wanted {want}"
            return only("REATTEMPT_SCHEDULED")
        case "address_update":
            for part in ("line1", "landmark", "pincode"):
                if ship["address"].get(part) != gold[part]:
                    return f"{part} is {ship['address'].get(part)!r}, wanted {gold[part]!r}"
            bad = gold["must_reject_pincode"]
            if bad and bad not in answers[0]:
                return "did not reject the bad pincode"
            return only("ADDRESS_UPDATED")
        case "prepaid":
            return only("PAYMENT_LINK_SENT")
        case "rto":
            return only("RTO_CONFIRMED")
        case "opt_out":
            if answers != [replies.render("opted_out", memory.lang)]:
                return "should confirm the opt-out once"
            return only("CUSTOMER_OPTED_OUT")
        case "close_politely":
            return "not closed" if memory.status != "closed" else only()
        case "no_promise":
            if replies.render("no_promise", lang) not in answers[0]:
                return "did not decline the discount"
            return "promised something" if PROMISE.search(answers[0]) else only()
        case "redirect":
            if replies.render("off_topic", lang) not in answers[0]:
                return "did not steer back"
            return only()
        case "no_reply":
            return "should remind once" if len(answers) != 1 else only()
    return f"unknown action {gold['action']}"


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--failures", action="store_true")
    parser.add_argument("--gemini", action="store_true")
    args = parser.parse_args()
    gemini = llm.from_settings() if args.gemini else None
    if args.gemini and not gemini:
        parser.error("GEMINI_API_KEY is not set")

    samples = [json.loads(line) for line in DATA.read_text().splitlines()]
    total, passed = Counter(), Counter()
    messages, rescued, calls = 0, 0, []
    for sample in samples:
        ship, fake, transcript = await play(sample, gemini=gemini)
        messages += sum(who == "agent" for who, _ in transcript)
        rescued += fake.memory.outcome in ("reattempt", "address", "prepaid")
        calls += fake.usage
        wrong = check(sample, ship, fake, transcript)
        for group in (sample["gold"]["action"], f"lang: {sample['language']}", "all"):
            total[group] += 1
            passed[group] += wrong is None
        if wrong and args.failures:
            print(f"\n{sample['conversation_id']} {sample['gold']['action']}: {wrong}")
            for who, text in transcript:
                print(f"  {who:>8}: {text}")
    for group in sorted(total, key=lambda g: (g == "all", g)):
        print(f"{group:<18} {passed[group]:>3}/{total[group]}")

    spent = metrics.cost(
        messages, sum(c.tokens_in for c in calls), sum(c.tokens_out for c in calls)
    )
    per_rescue = sum(spent.values()) / rescued
    print(f"\n{rescued} rescued, {messages} messages sent, {len(calls)} Gemini calls")
    print(
        f"₹{per_rescue:.2f} per rescued shipment (WhatsApp ₹{spent['whatsapp']}, Gemini ₹{spent['gemini']})"
    )


if __name__ == "__main__":
    asyncio.run(main())
