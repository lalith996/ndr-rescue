# Discovery note: NDR rescue pilot at Dellivery

From the client brief, the kick-off call, the 2,000 pilot NDR events and tests against the TMS sandbox.

## Who this is for

| Who | What they need |
|---|---|
| **Customer** whose cash-on-delivery parcel failed | To fix it in two or three messages, in their language, without being chased |
| **Fatima's NDR desk**, 40 people in Gurugram | Only the chats that need a person, with the full story, and a safe way to act |
| **Ritu**, head of last-mile operations | How many were rescued, how fast, and what each one cost |
| **Karan's TMS team** | A client that keeps to 30 calls a minute and never books a courier twice |
| **Brands** | Fewer returns, and no promise made in their name |

## What happens today

A courier marks a delivery as failed. The NDR lands in a spreadsheet. The desk calls down the list and reaches about 35% of customers, often after the parcel is already marked for return. About 18% of cash-on-delivery shipments fail the first attempt, and each return costs the brand ₹150 to ₹200.

What the pilot events add:

- **All 2,000 are cash on delivery**, about 400 a day, average order ₹926. Half are already on their second attempt, so there is often no third chance.
- **38% are "could not reach customer".** A message can be answered later. A call cannot.
- **23% are address problems**: wrong pincode (9%), no house number (8%), no landmark (7%). The remark says which, so that is what we ask for first.
- **31% have no language on file**, so we follow whatever the customer writes in.
- **6.5% are "I never ordered this".** Sometimes a brother did. We ask once, then return it.

## What we will build

A chat agent that writes to the customer as soon as the NDR arrives. It agrees a new slot, a corrected address or online payment, or else a return. It reads the plan back and writes it to the TMS after a clear yes. The desk sees every chat live, can take over at any point, and gets what the agent cannot settle.

## How we will know it works

| Measure | Now | Target, week 4 | Where it comes from |
|---|---|---|---|
| RTO rate on pilot brands | 31% | below 24% | Courier outcome per shipment. **The sandbox does not send this, so we need it from Karan** |
| Re-attempt success | not measured | above 70% | Same feed: delivered ÷ re-attempts we booked |
| Failure to first message | hours | 30 minutes | NDR time to first message |
| Median time to resolve | not measured | under 2 hours | First message to confirmed TMS write |
| Cost per rescued parcel | not measured | under ₹10 | Messages plus AI calls ÷ rescued |
| Double bookings | has happened | **zero** | TMS timeline against our own log |

The console counts a parcel as "rescued" when the change is confirmed in the TMS. That is a leading sign, not a delivery, and we will not report it as RTO reduction.

## Scope

**In:** failed COD deliveries for the pilot brands, in English, Hinglish, Hindi and Tamil. A web chat that can continue on WhatsApp. New slot, address, prepaid, return, opt-out. One phone call after the reminder, if the brand wants it. A desk console with takeover. Settings per brand.

**Out, and why:**

- **Writing first on WhatsApp.** It needs templates approved by Meta, which takes longer than the pilot build.
- **Calling first.** The problem in the brief is that people do not pick up. A call is the last try, not the first.
- **Moving a booked slot.** The TMS can only book another one, which is how the last vendor double-booked. These go to the desk.
- **Refunds, discounts and waivers.** The agent has no way to grant one.

## Risks

| Risk | What we do |
|---|---|
| The TMS saves a booking but the reply is lost, and a retry books it twice | One fixed key per write, stored before sending. Read the shipment before booking, and again if there is no answer |
| The webhook drops events | A full read of the feed every 10 minutes finds what it missed |
| The agent misreads someone and writes the wrong thing | Nothing is written without a read-back and a plain yes. Three unclear messages in a row go to a person |
| Personal data reaches an AI vendor | Most messages never leave our server. In the rest, every word that is not on our list of everyday words is masked |
| We annoy people | One reminder. We start no chat and send no reminder from 9 pm to 9 am. STOP ends everything for that person |
| Customers say yes just to be left alone | In week 1, compare re-attempt success for these parcels with the others |

## Questions still open

1. **Karan:** can we get the delivered or returned outcome per shipment? Without it we cannot prove the 24%.
2. **Karan:** what are the real slot hours? We assume morning ends at 12:00, afternoon at 16:00, evening at 20:00.
3. **Ritu:** should STOP cover all brands? We assume yes, because the message comes from Dellivery.
4. **Ritu:** who owns a chat that reaches the desk after 9 pm?
