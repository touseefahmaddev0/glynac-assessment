"""SQLite storage. Ledger + audit tables are append-only (enforced by triggers)."""
import hashlib
import os
import secrets
import sqlite3

SCHEMA = """
CREATE TABLE IF NOT EXISTS firms (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE);
CREATE TABLE IF NOT EXISTS api_keys (
  key_hash TEXT PRIMARY KEY, firm_id INTEGER NOT NULL REFERENCES firms(id),
  role TEXT NOT NULL CHECK (role IN ('support','read','write')), label TEXT);
CREATE TABLE IF NOT EXISTS transactions (
  id INTEGER PRIMARY KEY,
  firm_id INTEGER NOT NULL REFERENCES firms(id),
  client_ref TEXT NOT NULL,
  type TEXT NOT NULL CHECK (type IN ('deposit','withdrawal','fee','reversal')),
  category TEXT NOT NULL CHECK (category IN ('deposit','withdrawal','fee')),
  amount INTEGER NOT NULL CHECK (amount > 0),   -- minor units
  delta INTEGER NOT NULL,                       -- signed effect on balance, minor units
  currency TEXT NOT NULL,
  occurred_at TEXT NOT NULL,                    -- UTC 'YYYY-MM-DDTHH:MM:SS'
  external_id TEXT,
  reverses_id INTEGER REFERENCES transactions(id),
  flags TEXT NOT NULL DEFAULT '',
  created_by TEXT NOT NULL,
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%f','now')));
CREATE UNIQUE INDEX IF NOT EXISTS ux_tx_external ON transactions(firm_id, external_id) WHERE external_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS ux_tx_reverses ON transactions(reverses_id) WHERE reverses_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS ix_tx_client ON transactions(firm_id, client_ref, occurred_at);
CREATE TABLE IF NOT EXISTS audit_log (
  id INTEGER PRIMARY KEY, firm_id INTEGER NOT NULL, actor TEXT NOT NULL, action TEXT NOT NULL,
  entity_id INTEGER, detail TEXT, at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%f','now')));
CREATE INDEX IF NOT EXISTS ix_audit_firm ON audit_log(firm_id, id);
CREATE TRIGGER IF NOT EXISTS tx_no_update BEFORE UPDATE ON transactions BEGIN SELECT RAISE(ABORT,'ledger is append-only'); END;
CREATE TRIGGER IF NOT EXISTS tx_no_delete BEFORE DELETE ON transactions BEGIN SELECT RAISE(ABORT,'ledger is append-only'); END;
CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON audit_log BEGIN SELECT RAISE(ABORT,'audit is append-only'); END;
CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON audit_log BEGIN SELECT RAISE(ABORT,'audit is append-only'); END;
"""


def db_path() -> str:
    return os.environ.get("LEDGER_DB", "ledger.db")


def connect() -> sqlite3.Connection:
    # isolation_level=None: we issue BEGIN IMMEDIATE ourselves so writers serialize.
    conn = sqlite3.connect(db_path(), isolation_level=None, timeout=10, check_same_thread=False)  # one conn per request, never shared
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init() -> None:
    conn = connect()
    conn.executescript(SCHEMA)
    conn.close()


def hash_key(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def create_key(conn: sqlite3.Connection, firm: str, role: str, label: str = "") -> str:
    """Create firm if needed and return a new plaintext API key (only its hash is stored)."""
    conn.execute("INSERT OR IGNORE INTO firms(name) VALUES (?)", (firm,))
    firm_id = conn.execute("SELECT id FROM firms WHERE name=?", (firm,)).fetchone()["id"]
    key = secrets.token_urlsafe(32)
    conn.execute("INSERT INTO api_keys VALUES (?,?,?,?)", (hash_key(key), firm_id, role, label or role))
    return key
