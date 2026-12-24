# Architecture

One Python process, one Postgres database, one page app. The whole thing fits in your head, which matters more in a pilot than scale: 400 failed deliveries a day is one every three and a half minutes.

```mermaid
flowchart LR
    TMS[(Dellivery TMS)]
    subgraph app [NDR Rescue, one FastAPI process]
        Feed[Feed<br/>webhook + full read<br/>every 10 min]
        Service[Service<br/>one lock per chat<br/>reminders, hand-offs]
        Understand[Understand<br/>phrase lists first<br/>Gemini if unsure]
        Chat[Chat<br/>plan, read back, yes]
        Outbox[Outbox<br/>store, send, read back]
        Client[TMS client<br/>30 a minute, retries]
    end
    DB[(Postgres)]
    Gemini[Gemini Flash-Lite<br/>masked text only]
    Customer([Customer<br/>web chat, WhatsApp,<br/>phone call])
    Channels[WhatsApp and calls<br/>Meta, Twilio]
    Desk([NDR desk<br/>console])

    TMS -- ndr.created --> Feed
    Feed --> Service
    Customer <--> Service
    Customer <--> Channels <--> Service
    Desk <--> Service
    Service --> Understand --> Chat --> Outbox --> Client <--> TMS
    Understand -. unsure .-> Gemini
    Service <--> DB
    Outbox <--> DB
```

## Where to look

| File | Job |
|---|---|
| `app/tms.py` | TMS client: rate limit, retries, pagination, idempotency keys |
| `app/feed.py` | Brings NDRs in, by webhook and by reading the full feed |
| `app/service.py` | Runs chats: locks, reminders, opt-outs, desk takeover, late retries |
| `app/outbox.py` | The write-back: store, look, send, check |
| `app/agent/chat.py` | The conversation: what to ask, what to confirm, what to write. No network, no database |
| `app/agent/rules.py` | Turns a message into a `Reading`: intents, day, slot, address, how clear a yes is |
| `app/agent/consent.py`, `refusal.py`, `stop.py` | The three readings that cost the most when wrong: yes, return, STOP |
| `app/agent/conditions.py` | What only sounds like one of those three: "call first or don't come", "yes, but not yet", "stop for a minute" |
| `app/agent/when.py`, `clock.py`, `address.py`, `pincode.py` | Dates, times and addresses out of mixed-language text |
| `app/agent/text.py`, `phrases.toml` | Spelling variants, and most phrases the rules know, grouped by meaning |
| `app/agent/replies.toml` | Every sentence the agent can say, in four languages |
| `app/agent/understand.py`, `app/llm.py` | Masking, and Gemini as a second opinion |
| `app/whatsapp.py` | The same chats on WhatsApp: linking a phone, sending what waits |
| `app/calls.py`, `app/agent/call.py` | Phone calls: running one, and what is said and what each key means |
| `app/api/` | Test hooks, customer chat, desk console, webhooks from Meta and Twilio |
| `evals/` | 300 pilot samples, 680 unseen conversations, and a live check against a deployment |

## A write, step by step

This is the part that must not go wrong, so it is boring on purpose.

1. The customer says yes to a summary. `Chat` asks the outbox to write, say, a new address and `reattempt 2026-12-23 evening`.
2. The outbox stores every part as `pending`, each with its key, in one transaction with the chat itself. A crash after this point loses nothing the customer agreed to. The key comes from what is asked for (tenant, NDR, action, date, slot) and a count of this parcel's earlier writes. It is fixed in that row, so a retry, a restart or a second "yes" uses the same one, while changing an address from A to B and back to A is a third write.
3. Before a re-attempt goes out it reads the shipment. If someone at the brand has already booked one in the TMS, or the parcel is on its way back, or the slot has passed while the customer was thinking, nothing is sent. A unique index is the last line of defence: one live re-attempt per failed delivery.
4. No answer, a 500 or a 429: retry with the same key and the same body. The TMS replays the first result instead of booking again.
5. Still no answer: read the shipment. If it shows the change, the write landed and only the reply was lost.
6. Still unknown after about a minute: tell the customer we are saving it, and keep retrying, after 5, 15 and 31 seconds and then less and less often. After half an hour the desk is told, and the retries go on every 30 minutes. A restart picks up every unfinished write. The test hook waits for these retries for another 40 seconds before it answers, because whoever called it reads the shipment next.
7. The customer changes their mind while a write is unknown: first find out if it landed. If it did, the new wish goes to the desk. If not, it is cancelled and the new one takes its place, but not before 30 seconds have passed since the last try without an answer. A slow TMS may still be working on that one, and then we would book twice, promise a delivery on a parcel that goes back, or end up with the old address. The time is stored before each try, so a crash in the middle of one does not lose it. The retry after 31 seconds sends the new wish. If the TMS still does not answer, a person takes over. We look even if nothing new follows: half a minute after the last try the parcel is read once more. An old booking that did land is told as booked. If an old return, address or payment switch landed, nothing that clashes with it is sent, the customer is told, and a person takes over.
8. STOP does not wait in line behind a slow write. Before every single try the outbox asks whether the customer still wants it, so a STOP during a retry means that nothing more is sent.

A customer's message is stored before it is read, too, and marked as handled together with the answer. If the process dies in between, it is answered after the restart. If only that one turn broke off, it is answered before the next message is. Otherwise "no, make it Thursday" could get lost, and the "yes" after it would book the old day. If our own code fails on a message, trying again would fail again and block the chat, so a person gets it and the customer is told.

The customer is told "booked" only after the TMS has confirmed it.

## Understanding a message

Rules read every message first. They cover the common ways people say the dozen things that matter here, they cost nothing, answer in a millisecond, and send nothing to anyone. They also know when they are unsure: a message with words they cannot place is marked as such.

A yes has to be a plain yes. "Ok, but only if it is free", "yes?" and "ok, I am driving" are not, so the agent answers and reads the plan back again. That costs a message now and then. A wrong booking costs a courier trip. People add words we do not know, though, so a yes also counts when it agrees twice: "haan bhai, likh lo" is a "yes" and a "write it down". Repeating the day or slot we just read back counts as agreeing too.

A condition is not a refusal, and a pause is not a yes. "Call me first or don't come" wants the parcel. The "or don't come" is taken out before anything looks for a refusal, and the agent says what it can and cannot promise and reads the plan back. After that a "yes" books. An "ok" does not yet, because it may only mean "I have read that". The same goes after "take your time", and after a message with several words we do not know: a bare "ok" confirms only what we have understood whole. A yes is also read to its end: "yes, book it. Hmm, I am in Pune tomorrow" takes it back, and "yes, bring it to my office" is about another address. That rule costs a question now and then, and it is the one that keeps a condition nobody thought of from turning into a booking or a return.

A pincode is checked before an address is read back. If the TMS does not answer, we say that it is not checked yet, and do not call it fine. The TMS checks it again with the address.

Only unsure messages go to Gemini, as a masked copy, and it can only fill in a form: intents, day, slot. Masking works from a list of what may leave: everyday words in four languages. Every other word becomes `[WORD]`, and every number except a clock time becomes `[NUMBER]`, so a name or a street we have never heard of is hidden too. Gemini's answer adds to what the rules found and never replaces it. It may settle a yes that came with unknown words, but the customer has to have said one, and it has no say in a return, which cannot be undone. An opt-out that only Gemini saw becomes a question. It may always add doubt: a pause or a condition it finds stops a yes, and turns a refusal into a question. If Gemini is down or no key is set, the rules' reading stands.

Replies are fixed sentences, not generated text. That is what lets us tell Ritu the agent **cannot** offer a discount, rather than that it has been asked not to.

## WhatsApp and phone calls

They are other ways into the same chat, not other agents.

**WhatsApp.** A phone joins a chat by sending its id, which the "Use WhatsApp" link types for them. We never write first to a number from the TMS. Answers wait in the `messages` table and go out in order. Meta has no idempotency key, so when it does not answer we do not send again: rather one message missing than the same one twice. The desk sees which one is in doubt.

**Calls.** If a customer does not answer the one reminder, and the brand wants it, the assistant calls once. It reads out where the chat stands and offers keys. A key goes back into the chat as a message whose meaning is already known, so the read-back, the yes and the write are the same code as in writing, and the parcel is still booked once.

- Every request names its step. The network can repeat one, and it counts once.
- If the customer also wrote something while the call was reading out a plan, "1" for yes no longer counts, and the plan is read out again.
- Twilio wants an answer within seconds and the TMS can need longer, so the caller hears "one moment". After three of those the call ends, and the chat confirms it later.
- It never says a name, an address or a link. Somebody else may have picked up.
- STOP hangs up a phone that is still ringing. Nobody is called from 9 pm to 9 am, and one person gets at most one automatic call a day, however many parcels they have.
- In the demo it rings in the browser. Demo and test chats can never ring a real phone.

## Data model

```mermaid
erDiagram
    tenants ||--o{ ndrs : "TMS key"
    ndrs ||--o{ conversations : "one active chat"
    conversations ||--o{ messages : ""
    conversations ||--o{ events : "timeline"
    conversations ||--o{ writes : "outbox"
    conversations ||--o{ llm_calls : "cost"
    conversations ||--o{ calls : "one at a time"
    conversations ||--o{ whatsapp : "linked phones"
    tenants ||--o{ opt_outs : "hashed contact"
    brands
```

- `conversations.memory` is the agent's notes as JSON (what it asked, the plan so far). `status` and `outcome` are columns because the console filters on them.
- `messages.handled` says whether a customer's message has been answered.
- `writes` is `pending`, `done`, `rejected`, `mismatch` (the TMS shows something else), or never sent: `cancelled` (a newer wish replaced it, or a STOP) or `skipped` (an earlier part of the same plan was refused, or the customer took it back). It has a unique `idem_key`, plus the partial unique index `one_reattempt_per_ndr`.
- `messages.whatsapp` is where an answer stands on its way out: `waiting`, `sending`, `sent` or `failed`.
- `calls.step` and `calls.menu` say which keys count right now, so a restart does not end a call.
- `events` never holds a name, a phone number or address text.
- TMS keys and WhatsApp numbers are encrypted. Opt-outs store a hash of the phone number.

## Trade-offs

| Chose | Over | Because | It would change when |
|---|---|---|---|
| Phrase lists first, LLM second | LLM for everything | Privacy by default, near-zero cost, the same answer every time, and tests that mean something | We add languages faster than we can write phrases |
| Fixed replies | Generated replies | No invented promises. A brand can sign off every sentence | Never, for money. Perhaps for small talk |
| Read back, then write | Writing on the first clear message | One more message, but a wrong re-attempt costs a courier trip and trust | Data shows confirmations almost never change anything |
| A change after booking goes to the desk | Booking again | The TMS can only add a re-attempt, not move one | The TMS gets a reschedule call |
| 30 TMS calls a minute shared by queueing | Failing fast | Live chats go first, reading the feed keeps to 18 a minute | One key serves more than about 15 new chats a minute |
| One process with in-memory locks and timers | Redis and a worker queue | 400 chats a day. Fewer parts to fail or explain | We need a second instance: move the locks to Postgres advisory locks |
| Keys on a call | Speech recognition | It understands every key in every language, and nobody's voice goes to an AI service | Customers get stuck in the menu |
| A call only if the brand wants it | Calling everyone who is silent | Ritu asked for one reminder and no spam, and a call costs more than ten chats | The pilot shows that calls save parcels which chats do not |
| Meta's Cloud API | WhatsApp through Twilio | Free test number, free text for 24 hours after the customer writes, no middleman | |
| Polling plus webhook | Webhook only | Karan told us it drops events | |
| Backlog stays with the desk | Messaging everyone at go-live | The first read brings in days of old failures | |

## Security

- The console needs a login. The session is a signed, http-only, same-site cookie.
- A customer's chat link contains a random 96-bit id. There is no list of chats without the desk login.
- STOP is stored for the whole person before we call the TMS. One function sends every message, and it refuses anyone who has opted out, whether the sender is the agent, a late retry or the desk.
- The TMS does not sign its webhook, so the address we register contains a secret. The body is still not trusted: we take the AWB from it and read the NDR from the TMS ourselves.
- Meta and Twilio sign what they send, and we check it. Anything unsigned is refused.
- Logs hide phone numbers, pincodes, keys and the text of errors, and leave out request lines, because those contain chat links.
- The login, the demo and the test hooks are rate limited per visitor, and messages per chat.
- The demo's desk login is public, so it must not reach into a scripted test. The id that the test hook hands out carries a signature, and the hook refuses an id without it, because the desk shows the plain ones. Test chats ignore the brand settings, and the desk can act on one only after 45 quiet seconds, booked or not, or once it needs a person. A WhatsApp phone cannot join a test chat, and a second phone cannot join a chat that has one. In a pilot the login would be private and per person.
- The test hooks are off unless `EVAL_ENABLED=1` is set. `render.yaml` sets it, because the live copy is for judges.
