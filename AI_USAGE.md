# AI usage
- **Tool**: Claude Code (Sonnet), used for scaffolding, code and tests; I reviewed and can explain every line.
- **Key prompts**: "design a multi-tenant ledger from this brief, SQLite + FastAPI + uv, minimal"; "write tests for bad rows, idempotency, races, tenant isolation, reversals".
- **Corrected**: test failed on SQLite cross-thread use under FastAPI's threadpool → `check_same_thread=False` with one connection per request; a summary-ordering assertion in my own test (JPY sorts before USD); pytest couldn't import `app` → `pythonpath`.
- **Rejected**: overdraft rejection (would block legitimate out-of-order custodian files), content-hash dedupe that blocks (false positives → flag only), float amounts, ORM / extra deps.
