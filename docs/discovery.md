# Discovery note: NDR rescue pilot at Dellivery

From the client brief, the kick-off call, the 2,000 pilot NDR events and tests against the TMS sandbox.

## Who this is for

| Who | What they need |
|---|---|
| **Customer** whose cash-on-delivery parcel failed | To fix it in two or three messages, in their language, without being chased |
| **Fatima's NDR desk**, 40 people | Only the chats that need a person, with the full story and a safe way to act |
| **Ritu**, head of last-mile operations | How many were rescued, how fast, at what cost |
| **Karan's TMS team** | A client that keeps to 30 calls a minute and never books twice |
| **Brands** | Fewer returns, and no promise made in their name |

## What happens today

A courier marks a delivery as failed and it lands in a spreadsheet. The desk calls down the list and reaches about 35% of customers, often too late. About 18% of cash-on-delivery shipments fail the first attempt. Each return costs the brand ₹150 to ₹200.

The pilot events add:

- **38% are "could not reach customer".** A message can be answered later. A call cannot.
- **23% are address problems**, and the remark says which part is wrong. We ask for that part first.
- **Half are already on their second attempt**, so there is often no third chance.
- **31% have no language on file**, so we follow what the customer writes in.
- **6.5% say "I never ordered this".** Sometimes a brother did. We ask once, then return it.

## What we will build

An agent that writes to the customer as soon as the NDR arrives. It agrees a new slot, a corrected address, online payment or a return, reads the plan back, and writes it to the TMS after a clear yes. The desk sees every chat live, can take over at any point, and gets what the agent cannot settle.

## How we will know it works

| Measure | Now | Target, week 4 | Source |
|---|---|---|---|
| RTO rate on pilot brands | 31% | below 24% | Courier outcome per shipment. **Not in the sandbox, so we need it from Karan** |
| Re-attempt success | not measured | above 70% | Same feed: delivered ÷ re-attempts booked |
| Failure to first message | hours | 30 minutes | NDR time to first message, and the share that made it |
| Median time to resolve | not measured | under 2 hours | First message to confirmed write |
| Cost per rescued parcel | not measured | under ₹10 | Messages, AI and calls ÷ rescued |
| Double bookings, unwanted returns | has happened | **zero** | TMS timeline against our log |

"Rescued" means the TMS has confirmed the change. That is a leading sign, not a delivery, and we will not report it as RTO reduction.

## Scope

**In:** failed COD deliveries for the pilot brands, in English, Hinglish, Hindi and Tamil. A web chat that can continue on WhatsApp. One reminder, then one call if the brand wants it. A desk console with takeover, and settings per brand.

**Out, and why:**

- **Writing first on WhatsApp.** Meta has to approve templates, which takes longer than the build.
- **Calling first.** People not picking up is the problem we were given.
- **Moving a booked slot.** The TMS can only add another, which is how the last vendor double-booked. The desk does it.
- **Refunds, discounts and waivers.** The agent has no way to grant one.

## Risks

| Risk | What we do |
|---|---|
| The TMS saves a booking, the reply is lost, and a retry books twice | One fixed key per write, stored before sending. Read the shipment before booking, and again if there is no answer |
| The agent misreads someone | Nothing is written without a read-back and a plain yes. "Call first or don't come" is a condition, not a refusal, so it is asked again |
| The webhook drops events | A full read of the feed every 10 minutes |
| Personal data reaches an AI vendor | Most messages never leave our server. In the rest, every word not on our list of everyday words is masked |
| We annoy people | One reminder, nothing from 9 pm to 9 am, and STOP ends it for that person |

## Questions still open

1. **Karan:** can we get the delivered or returned outcome per shipment? Without it we cannot prove the 24%.
2. **Karan:** what are the real slot hours? We assume noon, 4 pm and 8 pm as the ends.
3. **Karan:** after a timeout, how long can a request still go through? We assume 30 seconds before we book another slot.
4. **Ritu:** should STOP cover all brands? We assume yes, because the message comes from Dellivery.
5. **Ritu:** who owns a chat that reaches the desk after 9 pm?
