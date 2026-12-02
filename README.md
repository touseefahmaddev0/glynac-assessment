# Tenant Ledger
1. Install [uv](https://docs.astral.sh/uv/), then `uv sync` (schema is applied by Alembic migrations on startup; or run `uv run alembic upgrade head`; scaffolded with `alembic init`)
2. Create a key: `uv run python -m app.cli "Northbridge Advisory" write` (roles: `support` | `read` | `write`)
3. Run: `uv run uvicorn app.main:app` (docs at `/docs`; send the key as `X-API-Key`; DB file via `LEDGER_DB`, default `ledger.db`)
4. Test: `uv run pytest`
5. Endpoints: `POST /transactions/bulk`, `POST /transactions/{id}/reverse`, `GET /clients/{ref}/balance?as_of=`, `/summary`, `/transactions`, `GET /audit`
