# Architecture

```mermaid
flowchart LR
  TMS[(TMS)] -- NDRs: poll and webhook --> W[Worker]
  W --> DB[(Postgres)]
  C[Customer chat] --> API
  O[Ops console] --> API
  G[Eval hooks] --> API
  API[FastAPI] --> ORC[Orchestrator]
  ORC --> SAFE[Safety checks]
  ORC --> READ[Rules, then an LLM]
  ORC --> DB
  DB -- outbox --> W
  W -- paced, keyed writes --> TMS
  API --- R[(Redis: locks, limits, model key health)]
```

One image serves the API and the built frontend. The worker jobs (NDR polling, outbox, reminders) run as their own process, or inside the web process on a host with no free worker.

## One customer message

1. The conversation is locked, so two messages can't be handled at once.
2. STOP, abuse, pincode, date and yes/no are checked in code. Personal details are masked.
3. Rules read the message. Only if they can't, a model is asked to classify it and pull out fields. It never chooses the next step or calls the TMS.
4. `app/agent/policy.py` picks the next step.
5. The reply comes from a template in the customer's language and passes the output guard.
6. A write is offered only as a read-back. After the customer's yes, the outcome and an outbox row commit together.

## Writing back exactly once

The outbox row carries an idempotency key. A worker claims it with a lease and sends it. After a timeout, a 5xx or a lost answer it reads the shipment before trying again, because the write may have landed. One re-attempt per failed attempt is enforced here, since the TMS accepts a second booking with a different key. A write that still can't be confirmed is marked dead and the conversation goes to a person.

## Limits that shape the design

| Limit | How it is handled |
| --- | --- |
| 30 TMS calls a minute per key | A sliding window in Redis, shared by all processes, holding 28 a minute: 4 only for confirmed writes, and 8 that background work may not use |
| About 6% of TMS calls fail | Retries for safe calls, read-back for writes, a circuit breaker |
| Free LLM quotas | Rules first, a pool of keys and providers, rules-only replies when all are out |

## Code layout

| Path | Holds |
| --- | --- |
| `backend/app/agent` | Reading messages, policy, templates, brand settings, orchestrator |
| `backend/app/safety` | Screening, masking, output guard, opt-out |
| `backend/app/tms` | The only way to the TMS: pacing, retries, breaker |
| `backend/app/llm` | Providers, key pool, failover |
| `backend/app/workers` | NDR polling, outbox, reminders |
| `backend/app/api`, `app/console` | Routes and the console's queries |
| `frontend/src` | Home page, customer chat, ops console |
| `evals` | Accuracy and cost harness ([report](eval-report.md)) |
