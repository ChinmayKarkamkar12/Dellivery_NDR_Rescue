# Discovery note

> **Draft.** The client brief, kick-off transcript and pilot data have not been reviewed yet. Everything here is an early assumption. Items marked _TBC_ must not be treated as findings.

## Problem

About 18% of COD orders fail on the first delivery attempt, and each return to origin (RTO) costs ₹150–200 (_TBC_ against the brief). Today ops staff call customers by hand.

## Users

| User | Needs |
| --- | --- |
| Customer | Fix a failed delivery quickly, in their own language |
| Ops agent | See every rescue, step in when the bot can't help |
| Ops head | Know whether the pilot is reducing RTO, and that no wrong writes happen |
| Brand manager | Control tone and which actions are offered |

## Success metrics

| Metric | Baseline | Target |
| --- | --- | --- |
| RTO rate | _TBC_ | _TBC_ |
| Re-attempt success | _TBC_ | _TBC_ |
| Contact and reply rate | _TBC_ | _TBC_ |
| Median time to resolve | _TBC_ | _TBC_ |
| Wrong or duplicate TMS writes | _TBC_ | 0 |

## Data profile

_TBC._ Needs the 2,000 NDR events and 300 conversations: reason mix, language mix, abuse rate, pincode formats, duplicate AWBs.

## Scope

- **In:** NDR ingestion, multilingual web chat, confirmed write-back, reminders, ops console, evaluation.
- **Out for now:** real WhatsApp, voice calls (stretch goal).

## Open questions for the client

1. Which NDR reason codes exist, and which can a customer resolve?
2. What is the re-attempt window, and which days are non-working?
3. Does the TMS support idempotency keys, webhooks, updating a reschedule, and switching payment mode?
4. What hours may we message customers, and what consent do we have?
