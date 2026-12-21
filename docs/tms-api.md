# Dellivery TMS API (sandbox)

- **Base URL:** `https://d1koyi9gmfyw6w.cloudfront.net`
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

Writes accept an `Idempotency-Key` header. Re-attempt dates: today to 3 days ahead (IST), not Sunday.
