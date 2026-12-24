# NDR Rescue

When a courier cannot deliver a cash-on-delivery parcel, NDR Rescue messages the customer in their own language, agrees a new slot, a corrected address, online payment or a return, and writes it to Dellivery's TMS exactly once. The NDR desk watches every chat live and can step in at any point.

**Live:** https://ndr-rescue-3h46.onrender.com

| Try this | Where |
|---|---|
| Be the customer: pick why the delivery failed and a language, then chat | [Start page](https://ndr-rescue-3h46.onrender.com/) |
| Be the desk: read chats, take over, book, see the numbers | [Desk](https://ndr-rescue-3h46.onrender.com/desk), user `ops`, password `dellivery-demo` |
| Do not reply, and get a call | Start a chat, press "Skip 30 minutes" twice, and answer with the keys |
| See a lost TMS response handled | Tick "Drop the TMS's first reply" on the start page, book a slot, and read the timeline beside the chat |
| Run your own customers | `POST https://ndr-rescue-3h46.onrender.com/api/eval/conversations`, see [Test hooks](#test-hooks) |

The app sits on free hosting. If it has been idle, the first page can take about a minute.

More: [discovery note](docs/discovery.md), [architecture](ARCHITECTURE.md).

## Run it

Needs Python 3.12+, [uv](https://docs.astral.sh/uv/), Node 20+ and Postgres.

```bash
createdb ndr_rescue && createdb ndr_rescue_test
cp .env.example .env            # set SECRET_KEY and OPS_PASSWORD
uv sync
(cd web && npm install && npm run build)
uv run uvicorn app.main:app --port 8000
```

Open http://localhost:8000. With no `TMS_API_KEY`, the app makes its own sandbox tenant on first start and begins reading its feed. With no `GEMINI_API_KEY`, it runs on phrase lists alone.

For work on the web app, `npm run dev` in `web/` gives hot reload and passes API calls to port 8000.

## Check it

```bash
uv run pytest                   # agent, write-back faults, crashes, reminders, STOP, calls, WhatsApp
uv run python -m evals.samples  # the 300 pilot conversations, with cost per rescue
uv run python -m evals.unseen   # 440 conversations whose authors had not seen the parser
uv run python -m evals.live     # plays customers over HTTP, then checks the real TMS
```

`pytest` runs on an in-memory TMS that fails on purpose: lost replies, 500s, 429s, and a crash after each step. The two offline evals use the same TMS without faults, because they test understanding. Only `evals.live` needs the network.

**How well does it understand people it has not met?** All 300 pilot conversations pass, but I built against those, so that number only shows nothing broke. The fair test is a set of conversations written by someone who has not seen the parser, played once:

| Set | Conversations | First run | After fixing what it showed |
|---|---|---|---|
| 1, half used while building | 60 | 44 (73%) | 60 |
| 1, half kept aside | 60 | 41 (68%) | 60 |
| 2 | 80 | 55 (69%) | 80 |
| 3 | 60 | 51 (85%) | 60 |
| 4 | 60 | 58 (97%) | 60 |
| 5 | 60 | 58 (97%) | 60 |
| 6 | 60 | 57 (95%) | 60 |

All of this is without Gemini. Sets 4 to 6 by language, first run: English 43 of 45, Hinglish 41, Hindi 44, Tamil 45. The customers in all six sets were written by AI agents from the client brief, not by real people, so expect real customers to score lower. That is the first thing to measure in a pilot.

**Cost:** ₹0.65 per rescued parcel on the pilot conversations (183 rescued, 820 messages at an assumed ₹0.145, no Gemini calls). The target was under ₹10. A phone call adds about ₹8 for every started minute, so a rescue that needs a two-minute call goes over the target. That is one reason why calls are off until a brand switches them on.

## Deploy it

One Docker image serves the API and the web app. `render.yaml` describes the free web service, and any Postgres works. The live version uses a free Neon database in the same region.

1. Create a Postgres database and copy its connection string.
2. In Render, choose New, then Blueprint, and pick this repository.
3. Fill in `DATABASE_URL`, and `GEMINI_API_KEY` if you have one. Render makes the `SECRET_KEY` and tells the app its own address.

On first start the app creates its tables and a sandbox tenant, registers its webhook, reads the feed, and plays 60 of the pilot conversations against sandbox shipments so that the console is not empty. Those are labelled "Simulated customer". While it runs, it calls its own address often enough that the free service does not go to sleep.

## Connect WhatsApp and phone calls

Both are optional, and the app hides what is not set up. The call in the public demo rings in the browser and needs no account.

**WhatsApp**, through Meta's Cloud API. Meta gives a free test number that can write to five phones you list.

1. On [developers.facebook.com](https://developers.facebook.com/), create an app for WhatsApp and add your phone to the test number's list.
2. Set `WHATSAPP_TOKEN` (from a system user, the one on the start page lasts a day), `WHATSAPP_PHONE_ID`, `WHATSAPP_NUMBER` (the test number, digits only), `WHATSAPP_APP_SECRET`, and a `WHATSAPP_VERIFY_TOKEN` you make up.
3. Set the webhook to `https://YOUR-APP/webhooks/whatsapp` with the same verify token, and subscribe to `messages`. If nothing arrives, publish the app: Meta holds some events back until then. The privacy page it asks for is `/privacy.html`.

Every chat then has a "Use WhatsApp" link. It opens WhatsApp with the chat's id already typed, and once that is sent, the chat goes on there.

**Phone calls**, through Twilio.

1. Sign up with an Indian mobile number. A trial can only call the country of that number, and only numbers you have verified. Allow India under Voice, Geographic permissions.
2. Set `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN` and `TWILIO_NUMBER`.
3. Set `CALL_TO`. A number like `+919800000000` means that only this phone ever rings, and only when somebody on the desk presses "Let the assistant call". `customer` means the phone on the parcel. **Do not use `customer` with the sandbox**: its parcels carry numbers of people we do not know.

## Test hooks

On when `EVAL_ENABLED=1`. `APP` is the address, for example `http://localhost:8000`.

```bash
curl -X POST $APP/api/eval/conversations \
  -H 'Content-Type: application/json' -d '{"awb": "DLV...", "tms_api_key": "..."}'
# {"conversation_id": "...", "messages": [{"text": "..."}]}

curl -X POST $APP/api/eval/conversations/CONVERSATION_ID/messages \
  -H 'Content-Type: application/json' -d '{"text": "kal shaam ko bhej do"}'
# {"messages": [{"text": "..."}]}
```

- The second call returns after the TMS has confirmed the write. If the TMS does not answer, or its 30 calls a minute are used up, it returns "still saving" after at most about 75 seconds, and the app keeps trying in the background. `messages` is empty when the agent stays silent on purpose: after STOP, or while a person has the chat.
- Starting again on the same AWB returns the same chat until a customer has written in it, then a fresh one.
- One TMS key allows 30 calls a minute, and starting a chat takes two. A whole rescue takes four, so from about seven rescues a minute on one key, calls wait their turn. A start that would wait more than 75 seconds gets a 503 with `Retry-After`.
- STOP in a test chat covers that AWB. For real customers it covers the phone number, but all shipments made with the sandbox's own test call share one phone.

## What works

| | Status |
|---|---|
| **M1** Discovery note | Done, [two pages](docs/discovery.md) |
| **M2** TMS client: retries, 30 a minute, pagination, idempotent writes | Done |
| **M3** Conversation for each failure reason, four languages, confirm before writing, one reminder, polite close | Done |
| **M4** Write-back and a timeline per shipment | Done. Each try of each write is on the timeline |
| **M5** Console: live list, filters, takeover, numbers | Done. The desk can also book, send a payment link or return, with the same double-booking guard |
| **M6** Masked data, no promises, STOP | Done |
| **G1** Eval harness and cost per rescue | Done |
| **G2** Settings per brand: tone, allowed actions, languages | Done |
| **Bonus** Pincode check before an address is written | Done |
| **Bonus** Replies in Hindi and Tamil script | Done |
| **Bonus** Outbound voice call for customers who do not reply | Works in the public demo, where it rings in the browser. Calling a real phone through Twilio is built, but has only been tested against a stand-in for Twilio |
| **Extra** The same chat on real WhatsApp | Built, but needs a Meta account to switch on. Only tested against a stand-in for Meta |

Also there, because the desk will ask for it: customers who say "nobody came" are counted as possible fake delivery attempts.

## Known limits

- New wording is misread now and then. See the table above.
- Gemini runs in the live version, but it has seen few real messages so far. An answer usually takes one to four seconds. After six the phrase lists decide alone, and the app works without it. What a wrong answer from it can do is tested with a stand-in that is wrong on purpose.
- Without the Meta settings above, customers chat on a web page that looks like WhatsApp. With them, the customer has to write first. Starting a chat on WhatsApp, or answering after 24 hours of silence, needs message templates approved by Meta, and those are not built.
- WhatsApp and Twilio follow the providers' documents and have not met the real services yet. The first real message or call may show something the documents do not.
- From Twilio, calls to India come from a foreign number, and key presses are "not guaranteed" there. For a pilot I would look for an Indian provider. The customer has to have agreed to be called.
- On a call the customer can only press keys, not talk. Correcting an address needs the chat.
- "Rescued" means the change is in the TMS. The sandbox does not say whether the parcel was then delivered.
- Slot hours (12:00, 16:00, 20:00) are an assumption. They decide which slot "5 baje" falls in, and how late a slot can still be booked for today.
- A booking that the TMS confirms late is told to the customer when it lands, even at night. Only first messages and reminders wait for 9 am.
- Moving a slot that is already booked goes to the desk, because the TMS can only add a second booking.
- One instance only. Locks and timers live in memory, and are rebuilt from the database on restart.
- The cost figure uses WhatsApp rates from vendor price pages, not a Dellivery contract.

## AI usage log

This project was built with AI coding tools, and most of the code, tests and documents were written by them.

| Tool | Where | What for |
|---|---|---|
| Claude Code (Claude Opus 5.6) | This whole repo | Probed the TMS sandbox, wrote the backend, web app, tests, evals and documents, and checked them in a browser |
| Claude agents, one or two languages each, six times | `evals/unseen_cases.json` | Wrote 440 test conversations from the client brief, before seeing the parser |
| Twenty separate Claude agents | Review, in six rounds | Some of them wrote sets 4 to 6 first. Then they tried to break the conversations, the write-back, the public pages and the safety rules. What they found was fixed and turned into tests |
| Codex | Not in this repo | A first attempt on 21 December, in another folder. I started again and carried no code over |
| Gemini 3.5 Flash-Lite | In the running app, optional | Reads masked messages that the phrase lists are not sure about |

I chose the track, the goals, the model and the hosting.

Mistakes the AI made, and how they were caught:

- The first idempotency key left out the tenant, so the same NDR id under two TMS keys would have clashed. Found in review, now covered by a test.
- The first read of the feed would have messaged every old failure at once. Old ones now wait for the desk.
- After I had fixed set 1, the tests were all green and the next unseen set still scored 69%. The fixes had been phrases, not rules. The rules that replaced them (two signs of agreement make a yes, spellings fold into one word) took the third set to 85%, and the next three to 95% or more.
- "14/2 Lakshmi Nivas" was read as 14 February, and the visit it offered was booked. A date now has to be near, and a number in front of a building name is a house.
- "Ok, but I will pay only 300" was taken as a yes and booked, and "my phone was off, I got no message" as STOP. A yes must now be a plain yes, and STOP is read from the whole sentence.
- A slow write that finished after STOP still sent the customer "your delivery is booked". Every message now passes one check.
- A STOP that came in the second between dialling and Twilio's answer ended the call on our side, but the phone would still have rung. Found by reading the code again, now covered by a test.
- An address changed from A to B and back to A was reported as saved but never sent, because its key was already used.
- The Gemini library loads itself on first use. On the free server that took six seconds after every restart, and every chat waited. Found by timing messages on the live link. It now loads at startup.
- Masking looked for private words and missed names, areas and split phone numbers. It now lets only everyday words through.
- "Time to settle" counted scripted customers and parcels the desk settled alone. It now counts only customers who answered.
- "Day after day after day after" kept the server busy for minutes, and so did a long "yes, cash, cash, cash". Both came from rules that tried every way to split a sentence. I then ran every phrase we know, repeated to 1,000 characters, and kept the worst ones as tests.
