"""Plays 120 conversations written without sight of the parser, 30 per language.

    python -m evals.unseen --half dev        used while building
    python -m evals.unseen --half holdout    kept aside for the final score

The cases came from four separate AI agents that only saw the client brief. They include
Sundays, dates out of range, changed minds, wrong pincodes and mixed requests.
"""

import argparse
import asyncio
import json
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path

from app.agent.slots import IST, WINDOW_DAYS
from evals.samples import play

DATA = Path(__file__).with_name("unseen_cases.json")


def part_of(case: dict) -> str:
    number = int(case["id"].rsplit("-", 1)[1])
    if number > 100:
        return "second"
    return "dev" if number % 2 else "holdout"


def check(case: dict, ship: dict, memory) -> str | None:
    want = case["expect"]
    events = [e["event"] for e in ship["timeline"]]
    if want.get("status") and ship["status"] != want["status"]:
        return f"status {ship['status']}, wanted {want['status']}"
    if (booked := events.count("REATTEMPT_SCHEDULED")) != want.get("reattempt_events", booked):
        return f"{booked} bookings, wanted {want['reattempt_events']}"
    if want.get("next_attempt") and ship["next_attempt"] != want["next_attempt"]:
        return f"booked {ship['next_attempt']}, wanted {want['next_attempt']}"
    if ship["next_attempt"]:
        day, today = (
            date.fromisoformat(ship["next_attempt"]["date"]),
            date.fromisoformat(case["today"]),
        )
        if not today <= day <= today + timedelta(days=WINDOW_DAYS) or day.weekday() == 6:
            return f"booked an impossible day {day}"
    if address := want.get("address"):
        for part in ("line1", "landmark"):
            wanted = (address.get(f"{part}_contains") or "").lower()
            if wanted not in (ship["address"].get(part) or "").lower():
                return f"{part} is {ship['address'].get(part)!r}, wanted {wanted!r}"
        if address.get("pincode") and ship["address"]["pincode"] != address["pincode"]:
            return f"pincode {ship['address']['pincode']}, wanted {address['pincode']}"
    elif "ADDRESS_UPDATED" in events:
        return "changed the address without being asked"
    if want.get("payment_mode") and ship["payment_mode"] != want["payment_mode"]:
        return f"payment {ship['payment_mode']}, wanted {want['payment_mode']}"
    if ship["opted_out"] != bool(want.get("opted_out")):
        return f"opted_out is {ship['opted_out']}"
    if want.get("handoff") is not None and (memory.status == "human") != want["handoff"]:
        return f"chat is {memory.status}, wanted handoff={want['handoff']}"
    return None


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--part", choices=["dev", "holdout", "second", "all"], default="all")
    parser.add_argument("--failures", action="store_true")
    args = parser.parse_args()

    total, passed = Counter(), Counter()
    for case in json.loads(DATA.read_text()):
        if args.part not in ("all", part_of(case)):
            continue
        now = datetime.combine(date.fromisoformat(case["today"]), datetime.min.time(), IST)
        sample = {**case, "customer_turns": case["turns"]}
        ship, fake, transcript = await play(sample, now + timedelta(hours=10))
        wrong = check(case, ship, fake.memory)
        kind = "open to debate" if case.get("disputable") else "clear"
        for group in (f"lang: {case['language']}", kind, "all"):
            total[group] += 1
            passed[group] += wrong is None
        if wrong and args.failures:
            print(f"\n{case['id']} [{case['today']}] {case['tests']}\n  >> {wrong}")
            for who, text in transcript[1:]:
                print(f"  {who:>8}: {text}")
    for group in sorted(total, key=lambda g: (g == "all", g)):
        print(f"{group:<18} {passed[group]:>3}/{total[group]}")


if __name__ == "__main__":
    asyncio.run(main())
