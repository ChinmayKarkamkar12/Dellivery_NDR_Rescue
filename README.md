# NDR Rescue

A chat agent that rescues failed cash-on-delivery orders. It takes non-delivery reports (NDRs) from a transport management system, agrees a next step with the customer in English, Hindi, Hinglish or Tamil, and writes the outcome back.

**Status:** early build. The project skeleton, health checks, database layer and TMS client exist.

## Run it

You need Docker.

```sh
docker compose up --build
```

- Frontend: http://127.0.0.1:5173
- API docs: http://127.0.0.1:8000/docs
- Health: `/healthz` (process is up) and `/readyz` (Postgres and Redis are reachable)

## Develop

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
| Frontend with reload | `pnpm --dir frontend dev` |
| Backend tests (needs Postgres and Redis) | `uv run pytest` |
| Unit tests only | `uv run pytest tests/unit` |
| New migration | `uv run --env-file .env alembic revision --autogenerate -m "what changed"`, then review it |
| Load pilot data from `data/` | `uv run --env-file .env python scripts/seed.py` |
| Check the client against the TMS sandbox | `uv run --env-file .env python scripts/verify_tms.py` (creates a key in `.env` if there is none) |
| Lint, format, types | `uv run ruff check`, `uv run ruff format`, `uv run mypy` |
| Frontend checks | `pnpm --dir frontend lint`, `typecheck`, `test`, `build` |

Stop the `web` and `frontend` containers before running those two outside Docker, because they use the same ports.

## Data protection

Phone numbers, names, street addresses, message text and TMS keys are encrypted before they reach the database. Phone lookups use a keyed hash. The shipment timeline is append-only, enforced by a database trigger.

## Configuration

Settings come from environment variables, listed in [.env.example](.env.example). The app won't start if a required one is missing. The two `PII_` keys in the example are LOCAL ONLY: staging and production refuse to start with them and read real keys from environment variables. Never commit `.env`, API keys or client data; put client files in `data/`, which git ignores.
