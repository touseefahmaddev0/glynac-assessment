# Tenant Ledger

1. Setup: install [uv](https://docs.astral.sh/uv/), run `uv sync`. The schema is applied by Alembic (`alembic/`) on app start, or manually with `uv run alembic upgrade head`.
2. Create an API key (printed once, stored hashed): `uv run python -m app.cli "Northbridge Advisory" write` — roles `support` (balance only), `read` (+ summary, transactions, audit), `write` (+ post/reverse).
3. Run: `uv run uvicorn app.main:app`, docs at `/docs`; send the key as `X-API-Key`; SQLite file is `ledger.db` (override with `LEDGER_DB`).
4. Test: `uv run pytest`
5. API: `POST /transactions/bulk` (rows: `client_ref,type,amount,currency,occurred_at[,external_id]`), `POST /transactions/{id}/reverse`, `GET /clients/{ref}/balance[?as_of=&known_at=]`, `/summary`, `/transactions`, `GET /audit`

---

## Full walkthrough

### 1. Setup and keys

```bash
cd /path/to/glynac
uv sync
```

Keys are stored as SHA-256 hashes and shown **only once** when created. A lost key cannot be recovered; create a new one. Create one key per role, plus a second firm to check tenant isolation:

```bash
export W=$(uv run python -m app.cli "Northbridge Advisory" write 2>/dev/null)     # write: full access
export S=$(uv run python -m app.cli "Northbridge Advisory" support 2>/dev/null)   # support: balance only
export O=$(uv run python -m app.cli "Other Firm" write 2>/dev/null)               # a different tenant
echo "$W"    # one ~43-character token
```

Exported variables only exist in the terminal where you ran them; use the same terminal for the `curl` commands below.

### 2. Start the server

```bash
uv run uvicorn app.main:app --port 8000
```

Interactive docs: <http://localhost:8000/docs> (use *Authorize* to paste a key).

### 3. Walk through the flow

#### Bulk post: one bad row does not block the rest

```bash
curl -s -XPOST localhost:8000/transactions/bulk -H "X-API-Key: $W" -H 'content-type: application/json' -d '[
{"client_ref":"client-1","type":"deposit","amount":"1000.00","currency":"USD","occurred_at":"2024-03-15T10:00:00Z","external_id":"c-1"},
{"client_ref":"client-1","type":"withdrawal","amount":"250.50","currency":"USD","occurred_at":"2024-04-02T09:00:00Z","external_id":"c-2"},
{"client_ref":"client-1","type":"fee","amount":"10","currency":"USD","occurred_at":"2024-04-03T09:00:00Z"},
{"client_ref":"client-1","type":"deposit","amount":"-5","currency":"USD","occurred_at":"2024-04-03T09:00:00Z"}]'
```

Expected: `created: 3, rejected: 1` (reason `amount must be positive`).

#### Re-send the same file (duplicate detection)

Run the same bulk command again. Rows with an `external_id` come back as `duplicate` with their original ids and nothing is created twice. The fee row has no `external_id`, so it is stored again and flagged `possible_duplicate`.

#### Reverse a transaction (correct a mistake without editing history)

```bash
curl -s -XPOST localhost:8000/transactions/2/reverse -H "X-API-Key: $W" -H 'content-type: application/json' -d '{"reason":"wrong amount"}'
```

Expected: `{"id":4,"reverses":2}`. Running it a second time returns `409` (already reversed).

#### Balances, current and as of a date (support key is enough)

```bash
curl -s localhost:8000/clients/client-1/balance -H "X-API-Key: $S"
curl -s "localhost:8000/clients/client-1/balance?as_of=2024-03-31" -H "X-API-Key: $S"
```

Expected: `990.00` now, `1000.00` at quarter-end (`as_of` with a date is inclusive of that whole day, UTC). Add `known_at=<ISO time>` to see the ledger as it was recorded at that moment, ignoring later corrections: the quarter-end balance as you believed it then, versus as corrected now.

#### Monthly summary (needs `read` or `write`)

```bash
curl -s localhost:8000/clients/client-1/summary -H "X-API-Key: $W"
```

Expected: 2024-03 inflows `1000.00`, net `1000.00`; 2024-04 outflows `0.00` (the withdrawal was reversed), fees `10.00`, net `-10.00`.

#### Roles and tenant isolation

```bash
curl -s -o /dev/null -w "%{http_code}\n" localhost:8000/clients/client-1/summary -H "X-API-Key: $S"   # 403: support cannot read summaries
curl -s localhost:8000/clients/client-1/balance -H "X-API-Key: $O"                                     # empty balances: other firm sees nothing
```

#### Audit trail: who changed what, and when

```bash
curl -s localhost:8000/audit -H "X-API-Key: $W"
```

Expected: three `create` entries and one `reverse` entry ("reverses 2: wrong amount"), each with actor and UTC timestamp. Amounts in the audit `detail` are in minor units (`100000` = 1000.00 USD). Rejected rows are not stored, so they have no audit entry.

### 4. Run the tests

```bash
uv run pytest
```

Covers bad rows, idempotent re-sends, a concurrent-resend race, a query-count check against N+1, tenant isolation, roles, reversals, append-only ledger and audit, as-of balances and summaries, and key creation. A `StarletteDeprecationWarning` about `httpx` is harmless (test client only).

### 5. Start over with a clean database

Stop the server **first**, otherwise it keeps using the deleted file and rejects the new keys as `invalid api key`:

```bash
rm -f ledger.db ledger.db-wal ledger.db-shm
```

Then start the server again and create new keys (step 1).

### Troubleshooting `{"detail":"invalid api key"}`

- `$W` is empty or was set in another terminal: `echo "$W"`.
- The server was started before the database was deleted/recreated: restart it.
- Key and server use different databases (different folder or `LEDGER_DB`): run both from the project root with `LEDGER_DB` unset.
