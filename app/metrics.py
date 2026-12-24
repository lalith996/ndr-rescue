"""The numbers Ritu asked for on Friday: rescued, how fast, and what each one costs."""

from app import db

# Assumptions behind the cost figure. Shown on the Insights page next to the result.
WHATSAPP_RUPEES = 0.145  # per message we send, highest utility rate quoted for India
RUPEES_PER_DOLLAR = 95
GEMINI_IN, GEMINI_OUT = 0.30, 2.50  # dollars per million tokens, paid tier
# A started minute to an Indian mobile ($0.0496), and about 1,000 characters of speech in it.
CALL_RUPEES = 8
RTO_RUPEES = 175  # middle of the 150 to 200 in the brief

# A parcel that fails again after we rescued it gets a second chat. It was not rescued the first
# time after all, so only its latest chat counts.
PICKED = """
with picked as (
    select c.*, n.reason, n.brand, n.failed_at,
           exists (select 1 from messages where conversation_id = c.id and sender = 'agent') as contacted,
           c.outcome in ('reattempt', 'address', 'prepaid') and c.id = first_value(c.id)
               over (partition by n.tenant_id, n.awb order by c.created_at desc) as rescued
    from conversations c join ndrs n on n.id = c.ndr
    where not c.superseded and (%(source)s = '' or c.source = %(source)s)
)
"""

SUMMARY = f"""{PICKED}
select count(*) filter (where contacted)::int as contacted,
       count(replied_at)::int as replied,
       count(*) filter (where outcome is not null)::int as resolved,
       count(*) filter (where rescued)::int as rescued,
       count(*) filter (where outcome = 'reattempt')::int as reattempts,
       count(*) filter (where outcome = 'rto')::int as returned,
       count(*) filter (where status = 'human')::int as with_desk,
       count(*) filter (where status = 'opted_out')::int as opted_out,
       percentile_cont(0.5) within group (order by extract(epoch from resolved_at - created_at))
           filter (where resolved_at is not null and replied_at is not null
                   and source in ('live', 'demo')) as median_seconds,
       percentile_cont(0.5) within group (order by extract(epoch from created_at - failed_at))
           filter (where source = 'live' and failed_at > created_at - interval '1 day') as reach_seconds
from picked
"""

BY = """{picked}
select {column} as name, count(*)::int as chats,
       count(*) filter (where rescued)::int as rescued,
       count(*) filter (where outcome = 'rto')::int as returned,
       count(*) filter (where status = 'human')::int as desk
from picked group by 1 order by 2 desc
"""

USAGE = """
select (select count(*)::int from messages m join conversations c on c.id = m.conversation_id
        where m.sender <> 'customer' and not c.superseded
          and (%(source)s = '' or c.source = %(source)s)) as messages,
       (select count(*)::int from messages m join conversations c on c.id = m.conversation_id
        where m.sender = 'customer' and not c.superseded
          and (%(source)s = '' or c.source = %(source)s)) as heard,
       count(l.id)::int as llm_calls, coalesce(sum(l.tokens_in), 0)::int as tokens_in,
       coalesce(sum(l.tokens_out), 0)::int as tokens_out
from llm_calls l join conversations c on c.id = l.conversation_id
where not c.superseded and (%(source)s = '' or c.source = %(source)s)
"""

CALLS = """
select count(*)::int as made, count(answered_at)::int as answered,
       coalesce(sum(greatest(ceil(l.seconds / 60.0), 1)) filter (where answered_at is not null), 0)::int
           as minutes
from calls l join conversations c on c.id = l.conversation_id
where not c.superseded and (%(source)s = '' or c.source = %(source)s)
"""

TMS_HEALTH = """
select count(*)::int as writes,
       count(*) filter (where w.status = 'done')::int as done,
       count(*) filter (where w.status = 'done' and w.attempts > 1)::int as recovered,
       count(*) filter (where w.status = 'pending')::int as pending,
       (select count(*)::int from events e join conversations c on c.id = e.conversation_id
        where e.kind = 'double_booking_blocked' and (%(source)s = '' or c.source = %(source)s)) as blocked
from writes w join conversations c on c.id = w.conversation_id
where (%(source)s = '' or c.source = %(source)s)
"""

HANDOFFS = """
select handoff_reason as name, count(*)::int as chats from conversations
where status = 'human' and not superseded and (%(source)s = '' or source = %(source)s)
group by 1 order by 2 desc
"""

NEVER_CAME = """
select count(distinct e.conversation_id)::int as n from events e
join conversations c on c.id = e.conversation_id
where e.kind = 'courier_never_came' and not c.superseded
  and (%(source)s = '' or c.source = %(source)s)
"""


# Do we get to everybody? Failures from before we went live are the desk's to start, so they are
# counted apart. Left out: who opted out earlier (a chat without a message), and parcels that the
# brand's own team settled in the TMS before we wrote.
REACH = """
select count(*) filter (where not n.backlog and not silent)::int as new,
       count(*) filter (where not n.backlog and c.id is not null and not silent)::int as new_contacted,
       count(*) filter (where not n.backlog and not silent
                          and c.created_at - n.failed_at <= interval '30 minutes')::int as in_time,
       count(*) filter (where n.backlog and not silent)::int as old,
       count(*) filter (where n.backlog and c.id is not null and not silent)::int as old_contacted
from ndrs n join tenants t on t.id = n.tenant_id
left join lateral (
    select id, created_at from conversations
    where ndr = n.id and source in ('live', 'demo') order by created_at limit 1
) c on true
cross join lateral (
    select c.id is not null and not exists
        (select 1 from messages where conversation_id = c.id and sender = 'agent') as silent
) s
where (c.id is not null or n.tms_status = 'NDR') and t.kind = any(case %(source)s when 'live' then array['desk'] when 'demo' then array['demo']
                   when '' then array['desk', 'demo'] else array[]::text[] end)
"""


def cost(messages: int, tokens_in: int, tokens_out: int) -> dict:
    whatsapp = messages * WHATSAPP_RUPEES
    gemini = (tokens_in * GEMINI_IN + tokens_out * GEMINI_OUT) / 1e6 * RUPEES_PER_DOLLAR
    return {"whatsapp": round(whatsapp, 2), "gemini": round(gemini, 2)}


async def summary(source: str) -> dict:
    picked = {"source": source}

    async def one(sql: str) -> dict:
        return (await db.named(sql, picked))[0]

    totals, usage, calls = await one(SUMMARY), await one(USAGE), await one(CALLS)
    spent = cost(usage["messages"], usage["tokens_in"], usage["tokens_out"])
    spent["calls"] = calls["minutes"] * CALL_RUPEES
    rescued = totals["rescued"]
    return {
        **totals,
        "by_reason": await db.named(BY.format(picked=PICKED, column="reason"), picked),
        "by_brand": await db.named(BY.format(picked=PICKED, column="brand"), picked),
        "by_language": await db.named(BY.format(picked=PICKED, column="lang"), picked),
        "handoffs": await db.named(HANDOFFS, picked),
        "never_came": (await one(NEVER_CAME))["n"],
        "reach": await one(REACH),
        "tms": await one(TMS_HEALTH),
        "usage": usage,
        "calls": calls,
        "cost": {
            **spent,
            "per_rescue": round(sum(spent.values()) / rescued, 2) if rescued else None,
            "freight_saved": rescued * RTO_RUPEES,
            "assumptions": {
                "whatsapp_rupees": WHATSAPP_RUPEES,
                "rupees_per_dollar": RUPEES_PER_DOLLAR,
                "gemini_in": GEMINI_IN,
                "gemini_out": GEMINI_OUT,
                "call_rupees": CALL_RUPEES,
                "rto_rupees": RTO_RUPEES,
            },
        },
    }
