1. **Chose**: bad-row isolation (per-row results), idempotent re-sends (`external_id`, conflicting reuse rejected), reversals, audit, as-of balances, monthly summaries, tenant isolation, roles — the money/trust failures from the brief.
2. **Isolation**: firm comes only from the API key (hashed); every query filters `firm_id`; cross-tenant reverse returns 404. `support` role sees balance only.
3. **History**: ledger + audit are append-only (SQLite triggers). Corrections are offsetting `reversal` rows dated like the original, so past period balances become correct; `created_at` shows when.
4. **Concurrency**: writes use `BEGIN IMMEDIATE`, so check-then-insert is atomic; unique indexes are the backstop (tested with 8 racing resends).
5. **Money**: integer minor units, Decimal parsing, per-currency decimals (JPY=0), no floats; future dates/unknown currencies/non-positive amounts rejected.
6. **Risks**: no-`external_id` duplicates are only *flagged* (`possible_duplicate`), not blocked, since identical real transactions exist; flat "large amount" threshold; no overdraft check.
7. **Skipped**: auto-generated migrations (queries still use plain sqlite3, not an ORM); concurrent-worker migration locking; transfers, FX/cross-currency totals, rate limiting, CSV export, key rotation/revocation, pagination on summary, per-firm thresholds.
8. **At 100×**: SQLite's single writer is the ceiling → Postgres (row/advisory locks, same unique indexes); summaries become monthly rollup/materialized view; audit table partitioned; `/audit` keyset-paginated already.
