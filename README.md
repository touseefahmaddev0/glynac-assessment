# Tenant Ledger
1. Setup: install [uv](https://docs.astral.sh/uv/), run `uv sync`. The schema is applied by Alembic (`alembic/`) on app start, or manually with `uv run alembic upgrade head`.
2. Create an API key (printed once, stored hashed): `uv run python -m app.cli "Northbridge Advisory" write` — roles `support` (balance only), `read` (+ summary, transactions, audit), `write` (+ post/reverse).
3. Run: `uv run uvicorn app.main:app`, docs at `/docs`; send the key as `X-API-Key`; SQLite file is `ledger.db` (override with `LEDGER_DB`).
4. Test: `uv run pytest`
5. API: `POST /transactions/bulk` (rows: `client_ref,type,amount,currency,occurred_at[,external_id]`), `POST /transactions/{id}/reverse`, `GET /clients/{ref}/balance[?as_of=]`, `/summary`, `/transactions`, `GET /audit`
