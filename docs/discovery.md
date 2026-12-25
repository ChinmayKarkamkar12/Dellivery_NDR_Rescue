# Discovery note

Based on the client brief, the kick-off call, the TMS API notes and the pilot data: 2,000 NDR events and 300 labelled conversations. Reproduce the data figures with `uv run python scripts/profile_pack.py`.

## Problem

About 18% of COD shipments fail on the first attempt. A 40-person desk calls customers from a spreadsheet and reaches about 35%, usually after the courier has already marked the shipment for return. Each return to origin (RTO) costs the brand ₹150–200.

## Users

| User | Needs |
| --- | --- |
| Customer | Fix a failed delivery quickly, in their own language |
| NDR desk agent | See every conversation, take over, receive the silent ones |
| Head of operations | Rescue count, cost per rescue, no double bookings |
| Brand | Lower RTO, and no promises made on its behalf |

## Success metrics

| Metric | Baseline | Target |
| --- | --- | --- |
| RTO rate on pilot brands | 31% | below 24% in 4 weeks |
| Customers reached | about 35% | every NDR messaged within 30 minutes |
| Re-attempt success | not given | above 70% |
| Median time to resolve | not given | under 2 hours |
| Cost per rescued shipment | not given | ₹10 or less |
| Duplicate re-attempts | has happened | 0 |

## What the data says

| NDR reason | Share | Main outcome in labelled conversations |
| --- | --- | --- |
| Customer not reachable | 37.9% | New slot |
| Address issue | 23.1% | Corrected address |
| Future delivery requested | 13.5% | New slot |
| Customer refused | 13.3% | Return |
| COD not ready | 12.2% | Switch to prepaid |

- **Slots matter most.** The two slot-driven reasons are 51% of NDRs.
- **Language is often unknown.** 31% of events have no preferred language, and the field has no Hinglish value, though 29% of sample conversations are Hinglish. The bot must adapt from the first reply.
- **Half are on their second attempt** (51%), so there is little room for another failure.
- **Bad pincodes are common.** 11 of 55 address corrections (20%) first give a 5-digit pincode.
- **7% never reply,** and about 7% are abusive.
- **"Stop" alone is not an opt-out signal.** 4 of the 19 messages containing it are abuse ("stop wasting my time"), labelled as a polite close.
- **The data is clean:** no duplicate shipments and no malformed phones or pincodes. Volume is about 400 NDRs a day.

The samples are short and repeat a few phrasings, so a high score on them won't prove the agent handles real messages.

### Measured so far

On scripted customers and a fake TMS, not on real ones ([evaluation](eval-report.md)):

- **Cost per rescued shipment:** about ₹0.7 (target ₹10 or less), almost all of it the assumed price of messages.
- **Duplicate re-attempts:** none in 2,810 bookings under load.
- **Unseen wording:** 56.7% handled correctly by rules alone and 76.7% with the model, before fixes. This is the number to watch against the 70% re-attempt success target.
- **Capacity:** one TMS key allows about 6 conversations a minute; the pilot needs well under 1.

RTO rate, reach and time to resolve need real traffic. In the first week, compare them on two pilot brands against the current desk.

## Rules from the client

- Re-attempts: today to 3 days ahead (IST), never Sunday; morning, afternoon or evening.
- Address fixes need house number, landmark and pincode. Check serviceability before writing.
- One reminder for silent customers, then hand over to the desk.
- If a customer insists they didn't order, mark it for return. Don't argue.
- Abuse: end politely, offer the desk's contact, write nothing.
- STOP: confirm once, record it in the TMS, never message again.
- Never promise refunds, discounts or free delivery.
- No customer phone numbers or addresses sent to third-party AI services.

## Scope

- **In:** NDR ingestion, web chat in four languages, confirmed write-back, one reminder, desk console with takeover, metrics, evaluation.
- **Out for now:** real WhatsApp. Voice calls after silence are optional, to one demo number only.

## Risks

| Risk | Response |
| --- | --- |
| A retried write books twice | Idempotency key on every write, and read back before retrying |
| 30 requests a minute; one full NDR sync takes 40 | New NDRs always join the end of the list, so read only the last page every 30 s. Sweep everything every 30 min. Webhook for speed, live chats first |
| Address sent to an AI service in a customer's message | Extract and mask addresses before any LLM call |

## Open questions for the client

1. After an address fix, should we also book a re-attempt, or does the courier retry automatically?
2. Can a booked re-attempt be changed? The API has no update or cancel call.
3. Which hours may we message customers, and what consent do we have?
4. What contact details should the bot give for the desk?
5. What hours do the three slots cover, and what is the cut-off for "today"?
