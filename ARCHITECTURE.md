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

## Data model

Postgres. Columns ending in `_encrypted` are encrypted by the app; the rest hold no names, phone numbers or street addresses.

```mermaid
erDiagram
  tms_accounts ||--o{ shipments : has
  brands ||--o{ shipments : sells
  brands ||--o{ brand_config_changes : audits
  shipments ||--o{ ndr_events : fails
  ndr_events ||--o| conversations : opens
  shipments ||--o{ conversations : about
  conversations ||--o{ messages : holds
  conversations ||--o{ outcomes : proposes
  conversations ||--o{ outbox : queues
  outcomes |o--o{ outbox : sends
  ndr_events ||--o{ outbox : limits
  shipments ||--o{ timeline_events : records
  conversations |o--o{ timeline_events : adds
  conversations |o--o{ llm_calls : costs

  tms_accounts {
    string api_key_hash UK
    string api_key_encrypted
  }
  brands {
    string name UK
    string tone
    json allowed_actions
    json languages
  }
  shipments {
    string awb "unique per account"
    string phone_hash
    string phone_encrypted
    string customer_name_encrypted
    string address_encrypted
    int cod_amount_paise
    datetime opted_out_at
  }
  ndr_events {
    string reason_code
    int attempt_no "unique per shipment"
    string raw_payload_encrypted
  }
  conversations {
    uuid id PK
    string state
    string language
    bool needs_human
    bool bot_paused
    datetime reminder_due_at
    string draft_encrypted
  }
  messages {
    string direction
    string sender
    string text_encrypted
    string masked_text
  }
  outcomes {
    string action
    string payload_encrypted
    datetime confirmed_at
  }
  outbox {
    string idempotency_key UK
    string status
    int attempts
    datetime next_attempt_at
  }
  timeline_events {
    string type
    json data "append-only"
  }
  llm_calls {
    string provider
    string model
    string key_id "a label, never the key"
    decimal cost_usd
  }
```

The database enforces the rules that matter most:

| Rule | How |
| --- | --- |
| One conversation per failed attempt | `conversations.ndr_event_id` is unique |
| One re-attempt per failed attempt | Partial unique index on `outbox` |
| One reminder per conversation | Partial unique index on `timeline_events` |
| The timeline is never edited | A trigger rejects `UPDATE`, `DELETE` and `TRUNCATE` |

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

## Trade-offs

| Choice | What it buys | What it costs |
| --- | --- | --- |
| Rules read first, the model only classifies | Predictable, testable, cheap; no model can trigger a write | New phrasings can be missed, especially with no model quota |
| Every reply is a template | No invented promises; four languages stay consistent | Replies sound fixed and can't answer open questions |
| Outbox instead of writing during the request | A write survives crashes and lost answers, and isn't sent twice | A reply may have to say "in progress"; more moving parts |
| Read the shipment before the first send | No write to a returned or already booked shipment | One extra TMS call per write, out of 30 a minute |
| Postgres as the work queue | The decision and its write commit together; no extra broker | Workers poll |
| Polling, with the webhook only as a wake-up | No NDR is lost when the unsigned webhook drops events | Steady background calls against the rate limit |
| One image, worker inside the web process on the free host | Runs for free | One instance only; a sleeping host also pauses reminders and writes |
| Free model tiers | No spend | A daily quota; after it, rules only |
| Opt-out per shipment, like the TMS | The customer's other parcels still get updates | STOP does not silence every message to that phone |
| Server-Sent Events, not WebSockets | Plain HTTP, with a polling fallback | Customer messages go as separate requests |

## Code layout

| Path | Holds |
| --- | --- |
| `backend/app/agent` | Reading messages, policy, templates, brand settings, orchestrator |
| `backend/app/safety` | Screening, masking, output guard, opt-out |
| `backend/app/tms` | The only way to the TMS: pacing, retries, breaker |
| `backend/app/llm` | Providers, key pool, failover |
| `backend/app/workers` | NDR polling, outbox, reminders |
| `backend/app/api`, `app/console` | Routes and the console's queries |
| `backend/app/voice` | The optional phone call |
| `frontend/src` | Home page, customer chat, ops console |
| `evals` | Accuracy and cost harness ([report](docs/eval-report.md)) |
