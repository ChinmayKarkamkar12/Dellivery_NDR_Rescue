<div align="center">

# NDR Rescue

**Failed cash-on-delivery orders, rescued in the customer's own language.**

[Live demo](https://dellivery-ndr-rescue-qfw5.onrender.com) · [Customer chat](https://dellivery-ndr-rescue-qfw5.onrender.com/chat) · [Ops console](https://dellivery-ndr-rescue-qfw5.onrender.com/console)

![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![React](https://img.shields.io/badge/React-19-61DAFB?logo=react&logoColor=black)
![TypeScript](https://img.shields.io/badge/TypeScript-strict-3178C6?logo=typescript&logoColor=white)
![Postgres 16](https://img.shields.io/badge/Postgres-16-4169E1?logo=postgresql&logoColor=white)
![Redis 7](https://img.shields.io/badge/Redis-7-DC382D?logo=redis&logoColor=white)

<img src="docs/images/home.gif" alt="The home page, with a sample conversation playing until the re-attempt is booked" width="800">

</div>

## What it does

About 18% of COD shipments fail on the first attempt, and each parcel returned to the seller costs ₹150–200. NDR Rescue takes non-delivery reports (NDRs) from a transport management system (TMS), agrees a next step with the customer in English, Hindi, Hinglish or Tamil, and writes the outcome back exactly once. Ops staff watch and can take over.

<div align="center"><img src="docs/images/workflow.svg" alt="Delivery fails, message, understand, read back, write once, rescued" width="100%"></div>

To try it without installing anything, open `/chat` on the live site, pick a reason and a language, and answer as the customer would. The free host sleeps when idle, so the first request after a quiet spell takes about a minute.

> The screenshots and recordings below come from a local copy running on a fake TMS with no language model. All names, brands and numbers in them are made up.

## Feature status

| Feature | Status | Notes |
|---|---|---|
| NDR ingestion (polling, sweep, webhook wake-up) | Working | Webhook delivery from the real TMS not verified |
| Chat in English, Hindi, Hinglish and Tamil | Working | Hindi and Tamil wording not reviewed by a native speaker |
| Rules and LLM reading with key failover | Working | Free quotas; rules only when they run out |
| STOP, abuse, masking, output guard | Working | |
| Confirmed, exactly-once write-back | Working | Checked on the TMS sandbox with lost answers |
| Reminder, then `NO_RESPONSE` | Working | Checked locally against the sandbox, not timed on the live host |
| Customer chat | Working | Not yet tried on a real phone over 4G |
| Ops console, takeover, metrics, brand settings | Working | |
| Eval hooks | Working | |
| Voice demo in the browser | Working | Needs a speech voice on the device |
| Real phone call (Twilio) | Partial | One live trial call worked; the automatic call and the Hindi and Tamil voices are untried |
| Load test (50 customers) | Partial | Run locally on a fake TMS, not on the live host |

Limits of the free hosting: the app sleeps when idle, and the database has to be replaced every 30 days.

## The customer chat

<table>
<tr>
<td width="42%" align="center"><img src="docs/images/chat-booking.gif" alt="A Hinglish chat: the customer asks for tomorrow evening, changes it to morning and confirms" width="300"></td>
<td>

**Nothing is booked without a clear yes.**

1. The customer asks for a day and time in their own words.
2. The assistant reads it back.
3. A correction (“nahi, subah kar do”) is applied at once.
4. Only after “haan” is it written to the TMS.

Tap-to-answer chips, a confirm card, a typing indicator and live updates work on a phone.

</td>
</tr>
</table>

| English: address fix | Hindi: not reachable | Hinglish: refused | Tamil: cash not ready |
|:---:|:---:|:---:|:---:|
| <img src="docs/images/chat-en.png" alt="English address correction" width="200"> | <img src="docs/images/chat-hi.png" alt="Hindi re-delivery booking" width="200"> | <img src="docs/images/chat-hinglish.png" alt="Hinglish refused parcel" width="200"> | <img src="docs/images/chat-ta.png" alt="Tamil switch to online payment" width="200"> |

| Pick a scenario | Voice call demo |
|:---:|:---:|
| <img src="docs/images/chat-picker.png" alt="Choosing what went wrong and the language" width="240"> | <img src="docs/images/voice-call.png" alt="The voice call demo with keypad choices" width="240"> |

## The ops console

**Demo sign-in** for the [live console](https://dellivery-ndr-rescue-qfw5.onrender.com/console): user `ops`, password `12345678`. It is public and holds sandbox test data only.

A person can take over at any moment. The bot stays quiet until the conversation is handed back.

<img src="docs/images/takeover.gif" alt="Left: the agent takes over and replies. Right: the customer's phone receives the reply" width="100%">

| Live rescues | One conversation, details masked |
|:---:|:---:|
| <img src="docs/images/console-live.png" alt="Live list of conversations with key numbers"> | <img src="docs/images/console-conversation.png" alt="Chat, masked shipment details and timeline"> |
| **Metrics** | **Brand settings** |
| <img src="docs/images/console-metrics.png" alt="Funnel, rescue rates and cost"> | <img src="docs/images/console-brands.png" alt="Per-brand tone, offers and languages"> |

## Architecture

```mermaid
flowchart LR
  subgraph People
    C([Customer chat])
    O([Ops console])
    G([Eval hooks])
  end
  subgraph App[One Docker service]
    API[FastAPI]
    ORC[Orchestrator]
    SAFE[Safety checks]
    READ[Rules, then an LLM]
    W[Worker: NDR polling, outbox, reminders]
  end
  DB[(Postgres)]
  R[(Redis: locks, limits, model key health)]
  TMS[(TMS)]
  LLM[Gemini and OpenRouter]

  C --> API
  O --> API
  G --> API
  API --> ORC
  ORC --> SAFE
  ORC --> READ
  READ -. masked text only .-> LLM
  ORC --> DB
  API --- R
  TMS -- NDRs: poll and webhook --> W
  W --> DB
  DB -- outbox --> W
  W -- paced, keyed writes --> TMS
```

The language model only classifies what the customer meant. Code decides every next step and every write. The data model and trade-offs are in [ARCHITECTURE.md](ARCHITECTURE.md).

## Workflow

```mermaid
sequenceDiagram
  autonumber
  participant T as TMS
  participant W as Worker
  participant A as Agent
  participant C as Customer
  W->>T: read new NDRs
  W->>A: open one conversation per NDR
  A->>C: first message, in their language
  C->>A: kal shaam ko bhej do
  A->>A: STOP and abuse checks, masking, rules, LLM if needed
  A->>C: read-back: tomorrow evening, shall I book it?
  C->>A: haan
  A->>A: save outcome and outbox row together
  W->>T: read shipment, then write with an idempotency key
  T-->>W: accepted
  A->>C: booked
```

### Conversation states

```mermaid
stateDiagram-v2
  [*] --> NEW
  NEW --> OPENED
  OPENED --> COLLECTING
  OPENED --> CONFIRMING
  COLLECTING --> CONFIRMING
  CONFIRMING --> COLLECTING: customer says no
  CONFIRMING --> WRITING_BACK: customer says yes
  WRITING_BACK --> RESOLVED
  WRITING_BACK --> RTO_CONFIRMED: return
  COLLECTING --> NO_RESPONSE: silent after a reminder
  COLLECTING --> ESCALATED: needs a person
  COLLECTING --> CLOSED_ABUSE
  COLLECTING --> OPTED_OUT: STOP
  NO_RESPONSE --> COLLECTING: writes back
```

The main paths only: STOP is honoured from every state, and any active conversation can be escalated.

## How it works

<details>
<summary><b>How NDRs get in</b></summary>

- Every 30 seconds the worker reads the last page of the TMS list, where new NDRs always appear. That is usually one call.
- Every 30 minutes it sweeps the whole list, last page first, in case something was missed. Progress is saved after each page.
- A webhook (`POST /api/webhooks/tms/<TMS_WEBHOOK_TOKEN>`) makes it look straight away. The TMS doesn't sign webhooks, so their content is ignored.
- Each NDR opens exactly one conversation, with a priority from its value, attempt number and reason.

</details>

<details>
<summary><b>How messages are understood</b></summary>

- Rules read what must never depend on an LLM: yes/no answers, pincodes, the address itself, and days and times. "kal shaam", "next Monday", "25 Dec", "24 tarikh", "நாளை மாலை 6 மணிக்கு", "after 5" all resolve to a date in IST and a slot (morning 9-1, afternoon 1-5, evening 5-9); a time outside 9 am to 9 pm gets a clear answer. A day that is turned down ("aaj nahi") or in the past tense ("kal ghar pe nahi tha") doesn't count. A plain "yes" or a bare pincode never reaches an LLM.
- Everything else goes to an LLM, which only classifies the intent and reads the day and slot into a fixed schema. When the rules found exactly one day or slot, theirs wins; the LLM fills in only when the rules found none or two. A request to stop, worded in a way the keyword list doesn't know, is caught by the LLM too, and "unclear" from the LLM never erases what the keywords read. Code decides what happens next.
- The LLM sees masked text (see Safety below).
- Calls try every Gemini key in turn, then OpenRouter's free models, within 2.5 s per attempt and 2.8 s per turn. A key that hits a rate limit, runs out of daily quota or fails authentication is skipped by every process until it recovers. If nothing answers in time, the rules' reading is used, so a conversation never stalls.
- Every attempt is stored in `llm_calls` with a label for the key, never the key itself.

</details>

<details>
<summary><b>How a conversation runs</b></summary>

Each NDR reason has a playbook: an unreachable customer is asked if they still want the parcel and when; an address problem asks for the address line with a house number, a landmark and the 6-digit pincode (all three required by the desk; the pincode is checked with the TMS, and one that doesn't fit the parcel's city is pointed out in the read-back); a later-delivery request asks for a day and a slot; a refusal or missing cash offers another delivery, online payment or a return. Every reply comes from a template in the customer's language and script (English, Hindi in Devanagari, Hinglish in Latin script, Tamil in Tamil script, also for romanised Tamil), which follows whatever they last wrote in; a message too short to tell, like "ok", keeps the current language.

The code, not the LLM, decides the next step, and nothing is written to the TMS until the customer says yes to a read-back of exactly what will be written. "No" goes back to collecting (a correction in the same message, like "no, make it evening", is read at once); the third "no" hands the conversation to a person, who is told why. The write goes into an outbox in the same transaction as the decision; the outbox sends it once (reading the shipment back after any doubt), and the reply waits for it within a budget. If it hasn't landed in time, the reply says it is in progress, never that it is done. Turns on one conversation run one at a time.

Before a write is first sent, the shipment is read once: the TMS itself accepts a re-attempt after a return, and a second booking, so a write to a returned or delivered shipment, or a booking over one someone else already made, is not sent; the customer is told and a person takes over. A write the outbox gives up on (after 6 tries, or a refusal) is listed for the console and handed to a person. Every TMS call, retry and reconcile is on the shipment's timeline.

A customer who goes quiet after the bot's question gets one reminder after `REMINDER_DELAY_S` (2 hours; 60 s for a demo). If they stay quiet for the same again, the conversation becomes `NO_RESPONSE` and is marked as needing a person. A conversation gets one reminder at most, ever: a unique index on the timeline refuses a second one, even with several workers sweeping at once. There's no reminder after an opt-out, an abusive message, a written outcome, or while a person has taken over.

Each shipment's timeline is append-only and records every step: the NDR, each message in and out (by id, never the text), what the reader understood, the proposed and confirmed outcome, every TMS call, the reminder, and how it closed.

</details>

<details>
<summary><b>Customer chat</b></summary>

`/chat` starts a demo: pick what went wrong and the customer's language, and the app makes a fresh failed delivery on the TMS sandbox and opens its chat (needs `DEMO_CHAT_ENABLED=true` and `TMS_API_KEY`; 30 demo chats an hour per address). A chat lives at `/chat/<token>`: the token is signed, so a guessed AWB opens nothing. The page shows the bot's messages, tap-to-answer chips in the customer's language (every chip is text the rules read without an LLM), a card to confirm the read-back, and a typing indicator. It follows the conversation over Server-Sent Events and falls back to polling. Noto Sans Devanagari and Noto Sans Tamil are bundled, not loaded from Google.

- `GET /api/chat/{token}?after=&lang=`, `POST /api/chat/{token}/messages`, `GET /api/chat/{token}/stream` (SSE), `POST /api/chat/demo`.

</details>

<details>
<summary><b>Voice</b></summary>

In the customer chat, **Try it as a voice call** reads the assistant's messages aloud with the browser's speech engine and takes answers as keypad digits, through the same path as typed replies. No call is placed, and which languages can be spoken depends on the voices installed on the device.

**Real call after silence (optional).** With Twilio set up, a customer who ignores the chat and its one reminder gets a phone call. It reads the last messages and takes keypad answers, through the same read-back and confirmation as the chat. The console also has a **Call the demo phone** button.

- Every call rings the one number in `VOICE_CALL_TO`, never the number on the shipment, because sandbox customers are made up.
- One call per conversation, `VOICE_CALLS_PER_DAY` in total (default 5), and automatic calls only from 9 am to 9 pm IST.
- The script's address carries a signed pass for that one conversation, valid for 15 minutes. The call's messages, which can include an address being confirmed, pass through Twilio.
- Settings: `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `TWILIO_FROM_NUMBER`, `VOICE_CALL_TO`, and `PUBLIC_BASE_URL` (Render provides its own). With any missing, nothing calls.

A trial Twilio account calls only verified numbers. Calling real customers would need a paid account and compliance with India's calling rules.

</details>

<details>
<summary><b>Ops console</b></summary>

`/console`, signed in as `CONSOLE_USER` (default `ops`) with `CONSOLE_PASSWORD` (8+ characters; without it the console's API is off). The demo sign-in is under [The ops console](#the-ops-console).

- **Live:** every conversation, updating over Server-Sent Events, with filters for brand, NDR reason, status, language, needs human and date, AWB search, sorting and keyboard shortcuts (`/` search, `j`/`k` move, Enter open).
- **Conversation:** the chat, the shipment and the timeline. Names, phones, addresses and message text are masked until **Reveal**, which is written to the timeline first.
- **Take over:** pauses the bot, and waits for any turn in progress, so no bot message follows it. A person's reply passes the same output guard as the bot's and is refused if it promises money or a delivery time. STOP is still honoured. **Hand back** resumes the bot.
- **Metrics:** funnel, outcomes and rescue rate by day, reason, language and brand, plus model failovers and cost. *Contacted* means we sent a message; *rescued* means the TMS accepted a re-attempt, address or prepaid write (returns don't count); *rescued %* is rescued over contacted; *time to resolve* runs from the NDR reaching us to that write; savings are ₹150–200 per rescue; *cost per rescue* is the model calls at list price plus an assumed price per message (`MESSAGE_COST_INR`), over the rescued ones.
- **Alerts:** writes that were given up on, and model keys out of use.

The sign-in is a signed, HttpOnly, SameSite=Strict cookie that lasts 12 hours; changing the password ends every session.

</details>

<details>
<summary><b>Brand settings</b></summary>

The console's **Brands** page sets, per brand: the name used in messages, a friendly or formal tone, whether online payment and returns are offered, the languages, how many days ahead can be booked (1 to 3) and the reminder delay. A change applies from the next message, with no deploy, and is logged with who made it.

A choice that is switched off is left out of every message and button, and refused if the customer asks for it; someone who wants to return an order is also marked for a person. A new delivery, an address fix and stopping messages can't be switched off, and English or Hindi must stay on, so no combination leaves a conversation with nothing to offer. New brands start with everything on.

</details>

<details>
<summary><b>Eval hooks</b></summary>

Off unless `EVAL_HOOKS_ENABLED=true` (404 otherwise). Both use the same engine as real chat.

- `POST /api/eval/conversations` with `{"awb", "tms_api_key"}` returns `{"conversation_id", "messages": [{"text"}]}`.
- `POST /api/eval/conversations/{id}/messages` with `{"text"}` returns `{"messages": [{"text"}]}` once any write-back has finished.

</details>

<details>
<summary><b>Ops endpoints</b></summary>

Off unless `ADMIN_TOKEN` is set (404 otherwise); send `Authorization: Bearer <ADMIN_TOKEN>`.

- `GET /api/shipments/{awb}/timeline?after=0&limit=100` returns the shipment's events, oldest first. Pass `next_after` back as `after` for the next page. `shipment_id` picks one if two tenants share an AWB.
- `GET /api/conversations/{id}/chat-link` returns the customer's chat link for a conversation.
- `POST /api/admin/reminders/sweep` sends any due reminders now, instead of waiting up to `REMINDER_SWEEP_S` for the worker.

</details>

## Accuracy and cost

| Measure (scripted customers, fake TMS) | Result |
|---|---|
| Unseen wording, rules and live model | **77%** |
| Unseen wording, rules only | 57% |
| Cost per rescued shipment | about ₹0.7 |
| Bookings in the load test, none written twice | 2,810 |

After fixing what those runs exposed, the same cases pass, so those later scores are fitted and are not quoted here. [Full report](docs/eval-report.md).

```sh
uv run python -m evals.run --show-misses     # rules only: free and repeatable
```

## Safety, security and data protection

- **Before the LLM**, every message is screened. STOP and its variants in all four languages opt the customer out: one confirmation, the opt-out recorded for that parcel (its later delivery attempts included; the customer's other parcels are unaffected, as in the TMS) and sent to the TMS, reminders cancelled, and nothing more sent about that parcel. A bare "stop" inside an insult ("stop wasting my time") counts as abuse, as the client asked.
- **Abuse** closes the conversation politely on the first abusive message, hands it to a human and writes nothing to the TMS.
- **Personal data** never reaches an LLM or a log. Names, phone numbers (any format, including Devanagari and Tamil digits), emails and addresses become tokens such as `<PHONE_1>`, kept encrypted per conversation and restored only in the outgoing message. A log filter masks phone, email and card numbers on every line, tracebacks included.
- **Nothing promises money.** Every outbound message passes an output guard that blocks refunds, discounts, freebies, compensation and guaranteed delivery times in all four languages, while allowing refusals ("we can't offer a discount"). A blocked reply is replaced with a safe one and recorded on the timeline.
- **Customer text is data.** It is quoted in the prompt, can't close the quotes, and the LLM can only answer with a fixed schema.

<details>
<summary><b>Security and data protection</b></summary>

- Public endpoints are rate limited (the eval hooks far above what a test run needs); a chat opens only with its signed link. An eval hook saves a TMS key only after the TMS has accepted it.
- The ops API needs a bearer token or a console session, and is absent when neither is configured.
- No cross-origin access: the pages and the API share one origin. Responses set a content security policy and forbid framing and referrers.
- API docs are off in production.

Phone numbers, names, street addresses, message text and TMS keys are encrypted before they reach the database. Phone lookups use a keyed hash. The shipment timeline is append-only, enforced by a database trigger.

</details>

## Run it

You need Docker.

```sh
cp .env.example .env
curl -X POST https://em6eedf3kv.ap-south-1.awsapprunner.com/v1/sandbox/tenants \
  -H "Content-Type: application/json" -d '{"name": "local-test"}'
```

In `.env`, set `TMS_API_KEY` to the `api_key` in the answer, `DEMO_CHAT_ENABLED=true`, and a `CONSOLE_PASSWORD` of 8 or more characters. LLM keys are optional. Then:

```sh
docker compose up --build
```

- Customer chat demo: http://127.0.0.1:5173/chat
- Ops console: http://127.0.0.1:5173/console (user `ops`)

- Frontend: http://127.0.0.1:5173
- API docs: http://127.0.0.1:8000/docs
- Worker: turns new NDRs into conversations. It needs `TMS_API_KEY` in `.env`; without it, it stays idle
- Health: `/healthz` (process is up) and `/readyz` (Postgres and Redis are reachable)

## Develop

<details>
<summary><b>Commands for development, checks and tests</b></summary>

You need [uv](https://docs.astral.sh/uv/), Node 24 and pnpm 10. Run these from the repo root.

```sh
uv sync
pnpm --dir frontend install
uv run pre-commit install
docker compose up -d --wait postgres redis
cp .env.example .env
uv run --env-file .env alembic upgrade head
```

| Task | Command |
| --- | --- |
| Backend with reload | `uv run uvicorn app.main:create_app --factory --app-dir backend --reload` |
| Worker | `uv run --env-file .env python -m app.workers` with `PYTHONPATH=backend` |
| Frontend with reload | `pnpm --dir frontend dev` |
| Backend tests (needs Postgres and Redis) | `uv run pytest` |
| Unit tests only | `uv run pytest tests/unit` |
| New migration | `uv run --env-file .env alembic revision --autogenerate -m "what changed"`, then review it |
| Load pilot data from `data/` | `uv run --env-file .env python scripts/seed.py` |
| Check the client against the TMS sandbox | `uv run --env-file .env python scripts/verify_tms.py` (creates a key in `.env` if there is none) |
| Check the running worker against the TMS sandbox | `uv run --env-file .env python scripts/verify_ingestion.py` (15 minutes, creates test NDRs) |
| Check the LLM router against the real providers | `uv run --env-file .env python scripts/verify_llm.py --calls 100` (`--bad-key-first` proves failover; uses `data/`) |
| Eval hooks against the real sandbox (app running with `EVAL_HOOKS_ENABLED=true`) | `uv run python scripts/eval_smoke.py --base-url http://127.0.0.1:8000` |
| Red-team the safety layer against the live LLM | `uv run --env-file .env python scripts/verify_safety.py` (checks what reached the providers and the logs) |
| Accuracy of the rules-only reading on the pilot samples | `uv run python scripts/check_rules.py` |
| Load test: 50 customers at once, on the fake TMS (needs Postgres and Redis; starts the rest itself) | `uv run python scripts/load_test.py` with `PYTHONPATH` set to `backend` and the repo root |
| Extraction accuracy per language on the held-out set (add `--llm` for the live LLM) | `uv run python scripts/check_extraction.py` |
| The chat and the console in real browser engines, against the app on the fake TMS (starts everything itself) | `pnpm --dir frontend exec playwright test` (first time: `pnpm --dir frontend exec playwright install chromium webkit`) |
| Write-back on the sandbox with lost write answers: one change per shipment | `uv run --env-file .env python scripts/verify_writeback.py --conversations 30 --lose 0.5` |
| Lint, format, types | `uv run ruff check`, `uv run ruff format`, `uv run mypy` |
| Frontend checks | `pnpm --dir frontend lint`, `typecheck`, `test`, `build` |

Stop the `web`, `frontend` or `worker` container before running the same thing outside Docker.

</details>

## Deploy

<details>
<summary><b>Deploy on Render</b></summary>

One Docker web service from `backend/Dockerfile` (build context: the repo root) serves everything: the API and the built frontend. The image runs database migrations at start and listens on `PORT`; leave the start command empty. Add a Postgres and a Key Value (Redis) in the same region, then set:

- `ENV=production`, `DATABASE_URL` (Render's internal URL with `postgresql://` changed to `postgresql+asyncpg://`), `REDIS_URL`
- `PII_ENCRYPTION_KEY` (a Fernet key: `uv run python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`), `PII_HASH_KEY` and `ADMIN_TOKEN` (32+ random characters)
- `CONSOLE_PASSWORD` to switch on the ops console
- `TMS_API_KEY`, `GEMINI_API_KEYS`, `OPENROUTER_API_KEYS`
- `EVAL_HOOKS_ENABLED=true`, `DEMO_CHAT_ENABLED=true`, and `WORKER_IN_WEB=true` when there is no separate worker service (Render's free plan has none). Run one web instance with it; with a paid worker, run `python -m app.workers` there instead and leave it off.

Settings come from environment variables, listed in [.env.example](.env.example). The app won't start if a required one is missing. The two `PII_` keys in the example are LOCAL ONLY: staging and production refuse to start with them and read real keys from environment variables. Never commit `.env`, API keys or client data; put client files in `data/`, which git ignores.

</details>

## AI usage log

**Building it.** The code, tests and docs were written with Claude Code, an AI coding agent, working from the client's brief and pilot data one feature at a time.

**Decisions made by the developer** include: free model tiers only, hosting on Render, committing straight to `main`, and opt-out per shipment.

**Inside the product.** Gemini, with OpenRouter free models as backup, classifies what the customer meant and reads the day and slot. Code decides every step and every write, and personal data is masked first.

**How the output was checked.** Unit, integration, fault-injection and browser tests in CI; scripts against the TMS sandbox and the live models; a red-team set; a load test.

**Where the AI got it wrong, and how it was caught:**

| Date | Mistake | Caught by |
|---|---|---|
| 21 Dec | A forward sync could skip NDRs when others closed during it | Reviewing it while building the ingestion worker |
| 22 Dec | "afternoon" was read as "day after" | Tests with more phrasings |
| 22 Dec | "No problem, we'll give you a refund" passed the output guard | Red-team cases |
| 22 Dec | The "our team will contact you" message was never sent | A timeline test |
| 23 Dec | Under load on one TMS key, confirmed bookings were starved (0 of 132 written) | The load test |
| 23 Dec | Opt-outs in unfamiliar wording were missed (0 of 4) | Evaluation on unseen messages |

## More

- [Architecture](ARCHITECTURE.md)
- [Runbook](docs/runbook.md)
- [Accuracy and cost](docs/eval-report.md)
- [Discovery note](docs/discovery.md)
