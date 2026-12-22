# Dellivery TMS API (sandbox)

- **Base URL:** `https://d2fx6o52qv8n2b.cloudfront.net`
- **Auth:** `Authorization: Bearer <key>`. Get a key with `POST /v1/sandbox/tenants` `{"name"}`.
- **Limits:** 30 requests per minute per key (429 + `Retry-After`). The service is flaky; retry 5xx.

| Method | Path | Body or query | Purpose |
| --- | --- | --- | --- |
| GET | `/v1/ndr` | `?status=open\|closed&page=1&per_page=50` | NDR events, paginated (`next_page` is null at the end); `?awb=` for one |
| GET | `/v1/shipments/{awb}` | | Shipment, status and timeline |
| POST | `/v1/shipments/{awb}/reattempt` | `{"date":"YYYY-MM-DD","slot":"morning\|afternoon\|evening","note"}` | Book a re-attempt |
| POST | `/v1/shipments/{awb}/address` | `{"line1","landmark","city","pincode"}` | Correct the address |
| POST | `/v1/shipments/{awb}/payment-mode` | `{"mode":"prepaid"}` | Switch to prepaid |
| POST | `/v1/shipments/{awb}/rto` | `{"reason"}` | Return to origin |
| POST | `/v1/shipments/{awb}/opt-out` | `{}` | Stop messaging the customer |
| GET | `/v1/pincodes/{pincode}` | | Serviceability |
| POST | `/v1/webhooks` | `{"url"}` | Receive `ndr.created` events |
| POST | `/v1/sandbox/ndr` | `{"reason_code","language","customer_name"}` | Create a fresh NDR for testing |

## Seen in the sandbox (2026-12-21)

- `GET /v1/ndr` returns `{"data", "page", "per_page", "total", "next_page"}`.
- **New NDRs join at the end of the open list, and an NDR leaves it when it closes, for example after a booking.** Later NDRs then move up a place, so reading the pages forwards can skip some. Read them backwards.
- `per_page` is capped at 50.
- `POST /v1/webhooks` echoes the body back and gives no secret, so webhooks can't be verified. It accepts any value as a URL. Events have not been received yet, so their shape is unknown.
- A shipment has `awb`, `brand`, `status`, `payment_mode`, `cod_amount`, `address`, `next_attempt` (`{"date", "slot"}` or null), `opted_out` and `timeline` (`{"at", "event", "detail"}`). Writes return the updated shipment without the timeline, plus `payment_link`.
- Statuses: `NDR`, `REATTEMPT_SCHEDULED`, `RTO_CONFIRMED`. Payment modes: `COD`, `PREPAID_PENDING`.
- Errors are `{"error": {"code", "message"}}`. Codes: `BAD_DATE`, `BAD_PINCODE`, `NOT_SERVICEABLE` (422), `OPTED_OUT` (409), `NOT_FOUND` (404).
- Pincodes return `{"pincode", "valid", "serviceable"}`.
- Repeating a key returns the first answer with an `idempotent-replay: true` header, even if the body changed.
- **Every NDR made with `POST /v1/sandbox/ndr` has the same phone number** (checked 2026-12-22, across names and keys). Seeded NDRs are separate. Since our opt-out covers every parcel of a phone number, one STOP silences all later sandbox-made NDRs on that key.
- **The TMS keeps opt-out per shipment:** after `opt-out` on one shipment, another shipment with the same phone still shows `opted_out: false` and accepts a booking.
- **The TMS does not stop double bookings.** A second re-attempt with a new key is accepted, and so is a re-attempt after an RTO.

## Rules

Writes accept an `Idempotency-Key` header. Re-attempt dates: today to 3 days ahead (IST), not Sunday.
