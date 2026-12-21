# NDR Rescue

A chat agent that rescues failed cash-on-delivery orders. It takes non-delivery reports (NDRs) from a transport management system, agrees a next step with the customer in English, Hindi, Hinglish or Tamil, and writes the outcome back.

**Status:** early build. Only the project skeleton and health checks exist.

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
```

| Task | Command |
| --- | --- |
| Backend with reload | `cp .env.example .env`, then `uv run uvicorn app.main:create_app --factory --app-dir backend --reload` |
| Frontend with reload | `pnpm --dir frontend dev` |
| Backend tests (needs Postgres and Redis) | `uv run pytest` |
| Unit tests only | `uv run pytest tests/unit` |
| Lint, format, types | `uv run ruff check`, `uv run ruff format`, `uv run mypy` |
| Frontend checks | `pnpm --dir frontend lint`, `typecheck`, `test`, `build` |

Stop the `web` and `frontend` containers before running those two outside Docker, because they use the same ports.

## Configuration

Settings come from environment variables, listed in [.env.example](.env.example). The app won't start if a required one is missing. Never commit `.env`, API keys or client data; put client files in `data/`, which git ignores.
