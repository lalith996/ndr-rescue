-- One row per TMS key: the desk's own feed, the public demo, and keys from the test hooks.
create table if not exists tenants (
    id          text primary key,               -- hash of the key, safe to log
    kind        text not null,                  -- desk | demo | eval
    api_key     text not null,                  -- encrypted
    webhook_url text,                           -- where the TMS sends ndr.created events
    imported_at timestamptz,                    -- when the first full read of the feed finished
    created_at  timestamptz not null default now()
);

-- One row per failed delivery attempt.
create table if not exists ndrs (
    id            bigserial primary key,
    tenant_id     text not null references tenants(id),
    ndr_id        text not null,
    awb           text not null,
    brand         text not null,
    reason        text not null,
    remark        text not null default '',
    customer_name text not null default '',
    phone         text not null default '',
    language      text,
    address       jsonb not null default '{}',
    item          text not null default '',
    payment_mode  text not null default 'COD',
    cod_amount    numeric not null default 0,
    attempt_no    int not null default 1,
    failed_at     timestamptz,
    tms_status    text not null default 'NDR',
    next_attempt  jsonb,
    backlog       boolean not null default false, -- older than our first import: the desk decides
    desk_asked    boolean not null default false, -- and has decided to contact this customer
    first_seen_at timestamptz not null default now(),
    unique (tenant_id, ndr_id)
);
create index if not exists ndrs_awb on ndrs (tenant_id, awb);

create table if not exists conversations (
    id             text primary key,            -- random, doubles as the customer chat link
    ndr            bigint not null references ndrs(id),
    source         text not null,               -- live | eval | demo | replay
    status         text not null default 'open',-- open | human | resolved | closed | opted_out
    outcome        text,                        -- reattempt | address | prepaid | rto
    handoff_reason text,
    lang           text not null default 'en',
    memory         jsonb not null default '{}', -- the agent's notes between turns
    lose_responses boolean not null default false, -- demo switch: drop the first TMS response
    superseded     boolean not null default false, -- a test run started over on this shipment
    reminded_at    timestamptz,
    due_at         timestamptz,                 -- when the next reminder or hand-off fires
    created_at     timestamptz not null default now(),
    replied_at     timestamptz,                 -- first customer reply
    resolved_at    timestamptz,
    updated_at     timestamptz not null default now()
);
create unique index if not exists one_chat_per_ndr on conversations (ndr) where not superseded;
create index if not exists conversations_recent on conversations (updated_at desc);
create index if not exists conversations_due on conversations (due_at) where due_at is not null;

create table if not exists messages (
    id              bigserial primary key,
    conversation_id text not null references conversations(id),
    sender          text not null,              -- customer | agent | desk
    text            text not null,
    handled         boolean not null default true, -- false: from the customer, and not answered yet
    at              timestamptz not null default now()
);
alter table messages add column if not exists meaning jsonb;      -- known without reading: a key on a call
alter table messages add column if not exists whatsapp text;      -- waiting | sending | sent | failed
alter table messages add column if not exists whatsapp_id text;   -- Meta's id, because it repeats itself
create unique index if not exists messages_whatsapp_id on messages (whatsapp_id);
create index if not exists messages_to_deliver on messages (conversation_id)
    where whatsapp in ('waiting', 'sending');
create index if not exists messages_by_conversation on messages (conversation_id, id);
create index if not exists messages_to_do on messages (conversation_id) where not handled;

-- Phones that wrote to us on WhatsApp, and the chat each one is in now. A phone gets here only by
-- sending us the id of a chat, never from the TMS.
create table if not exists whatsapp (
    contact         text primary key,           -- hash of the number
    address         text not null,              -- the number, encrypted
    conversation_id text not null references conversations(id),
    linked_at       timestamptz not null        -- when they sent it, by WhatsApp's clock
);
create index if not exists whatsapp_by_conversation on whatsapp (conversation_id);

-- Calls to customers who do not answer messages.
create table if not exists calls (
    id              text primary key,           -- random, part of the address Twilio calls back
    conversation_id text not null references conversations(id),
    way             text not null,              -- phone | browser
    asked_by        text,                       -- who at the desk, or null for the agent
    status          text not null default 'ringing', -- ringing | talking | ended
    step            int not null default 0,     -- goes up with every key, so a repeat is noticed
    view            text,                       -- "days", or a day whose slots we read out
    menu            jsonb,                      -- what each key means right now
    seen            bigint,                     -- the last message we knew of when we said so
    misses          int not null default 0,     -- no key, or a wrong one, how often in a row
    provider_id     text,
    started_at      timestamptz not null default now(),
    answered_at     timestamptz,
    ended_at        timestamptz,
    seconds         int
);
create unique index if not exists one_call_at_a_time on calls (conversation_id) where status <> 'ended';
create index if not exists calls_by_conversation on calls (conversation_id);

-- The shipment timeline. Never holds phone numbers or address text.
create table if not exists events (
    id              bigserial primary key,
    conversation_id text not null references conversations(id),
    kind            text not null,
    detail          jsonb not null default '{}',
    at              timestamptz not null default now()
);
create index if not exists events_by_conversation on events (conversation_id, id);

-- Outbox. Everything a customer agreed to is stored here in one step, each write with its key,
-- before the first one is sent to the TMS. Retries work from these rows and nothing else.
create table if not exists writes (
    id              bigserial primary key,
    conversation_id text not null references conversations(id),
    ndr             bigint not null references ndrs(id),
    action          text not null,              -- reattempt | address | prepaid | rto | opt_out
    body            jsonb not null,
    idem_key        text not null unique,
    -- pending | done | rejected | mismatch | cancelled | skipped (not sent after all)
    status          text not null default 'pending',
    by_desk         boolean not null default false,
    withdrawn       boolean not null default false, -- no longer wanted: only find out if it landed
    told            boolean not null default false, -- the chat has taken in how it ended
    attempts        int not null default 0,
    result          jsonb,
    error           text,
    created_at      timestamptz not null default now(),
    done_at         timestamptz
);
alter table writes add column if not exists unanswered_at timestamptz; -- sent then, and no answer so far
create index if not exists writes_by_conversation on writes (conversation_id, id);
create index if not exists writes_to_do on writes (conversation_id) where status = 'pending' or not told;

-- Last line of defence against double-booking: the database refuses a second live
-- re-attempt for the same failed delivery, whoever asks for it.
create unique index if not exists one_reattempt_per_ndr
    on writes (ndr) where action = 'reattempt' and status in ('pending', 'done', 'mismatch');

create table if not exists opt_outs (
    tenant_id text not null references tenants(id),
    contact   text not null,                    -- hash of the phone (live) or the AWB (tests)
    at        timestamptz not null default now(),
    primary key (tenant_id, contact)
);

create table if not exists brands (
    name      text primary key,
    tone      text not null default 'friendly', -- friendly | formal
    actions   text[] not null default '{reattempt,address,prepaid,rto}',
    languages text[] not null default '{en,hinglish,hi,ta}'
);
alter table brands add column if not exists calls boolean not null default false; -- one call if no reply

create table if not exists llm_calls (
    id              bigserial primary key,
    conversation_id text references conversations(id),
    model           text not null,
    tokens_in       int not null default 0,
    tokens_out      int not null default 0,
    ms              int not null default 0,
    ok              boolean not null,
    at              timestamptz not null default now()
);

-- Until 25 December every customer who stopped answering was filed under "no_reply".
update conversations set handoff_reason = case when outcome is null then 'went_quiet' else 'no_day' end
    where handoff_reason = 'no_reply' and (outcome is not null or replied_at is not null);
