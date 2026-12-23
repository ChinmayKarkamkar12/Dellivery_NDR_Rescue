# Runbook

Logs are JSON with a request id. `/healthz` says the process is up; `/readyz` says Postgres and Redis answer. The timeline of one shipment is at `GET /api/shipments/{awb}/timeline` with `Authorization: Bearer <ADMIN_TOKEN>`.

## The TMS is down or slow

**Signs:** `outbox_retry` in the logs; demo chats answer "TMS unavailable".

**What happens by itself:** the breaker stops calls for a short while after several failures in a row. Confirmed outcomes stay in the outbox and are retried with growing delays. The customer is not told a change is booked until it is.

**Do:** nothing for a short outage. Waiting for a free rate-limit slot doesn't count. A write that fails 6 times, over roughly 8 minutes, then marked `dead`: those conversations show as needing a person. For each, check the shipment's timeline in the TMS before booking anything by hand, because the write may have landed.

```sql
select id, conversation_id, action, attempts, last_error from outbox where status = 'dead';
```

## LLM keys are exhausted or refused

**Signs:** `llm_attempt_failed` with `quota_exhausted`, or `llm_key_disabled`.

**What happens by itself:** the router moves to the next key and provider. With none left, replies come from the rules alone: chips, dates, yes/no, STOP and abuse work as before, and more free-form wording gets a clarifying question. Gemini quotas return at midnight US Pacific time, OpenRouter's free ones at midnight UTC.

**Do:** for a disabled key, replace it in `GEMINI_API_KEYS` or `OPENROUTER_API_KEYS` and restart. More keys from the same Google project add no quota.

## The outbox is backing up

**Signs:** this returns old rows.

```sql
select status, count(*), min(next_attempt_at) from outbox
where status in ('pending', 'in_progress') group by status;
```

**Check, in order:** the worker is running (`worker_started` in the logs; with no separate worker, `WORKER_IN_WEB=true`); the TMS is up; the key is not at its limit. One TMS key allows about 6 full conversations a minute, so a large batch drains slowly by design. `outbox_waiting_for_slot` in the logs means exactly that.

## Chats or demos are being refused (429)

Demo chats are limited to 30 an hour per visitor and 200 an hour in total; one chat accepts 20 messages a minute; 30 wrong console passwords from one address (100 in total) pause sign-in for five minutes. The counters expire on their own.

## Database expiry and keys

A free Render database is deleted 30 days after it is made. Before then, create a new one, point `DATABASE_URL` at it (scheme `postgresql+asyncpg://`) and redeploy; migrations run at start. Data does not move by itself: dump and restore it if it matters.

Changing `PII_ENCRYPTION_KEY` or `PII_HASH_KEY` makes stored details unreadable, so keep them across a database move.
