"""Plays pilot conversations through the real pipeline, so a new console has data to show.

The customers' lines come from the 300 anonymised pilot samples; the failed deliveries and
the write-backs are real ones in our TMS sandbox. These chats carry source = 'replay' and
the console labels them as simulated everywhere, including in the numbers. The TMS has no
language called Hinglish, so those customers get a parcel whose language it does not know.
"""

import json
import logging

from app import db
from app.config import ROOT, settings
from app.feed import Feed
from app.service import Service
from app.tms import TmsError

log = logging.getLogger(__name__)

SAMPLES = ROOT / "evals" / "sample_conversations.jsonl"


async def fill_empty_console(service: Service, feed: Feed) -> None:
    count = settings().replay_samples
    done = await db.row("select count(*)::int as n from conversations where source = 'replay'")
    if done["n"] >= count:
        return
    await feed.first_sync.wait()
    samples = [json.loads(line) for line in SAMPLES.read_text().splitlines()]
    for sample in samples[:: max(len(samples) // count, 1)][done["n"] : count]:
        ndr = await db.row(
            """select awb from ndrs n where tenant_id = %s and backlog and tms_status = 'NDR'
                   and reason = %s and language is not distinct from nullif(%s, 'hinglish')
                   and not exists (select 1 from conversations where ndr = n.id)
               order by failed_at desc limit 1""",
            feed.desk, sample["reason_code"], sample["language"],
        )  # fmt: skip
        if not ndr:
            log.warning("replay found no %s parcel (%s)", sample["reason_code"], sample["language"])
            continue
        try:
            chat = await service.open(feed.desk, ndr["awb"], "replay", background=True)
            for turn in sample["customer_turns"]:
                await service.hear(chat["id"], turn)
        except TmsError as e:
            log.warning("replay skipped one conversation: %s", e.code)
