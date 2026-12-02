"""SQLite access. Schema lives in migrations/ (alembic); ledger + audit are append-only via triggers."""
import hashlib
import os
import secrets
import sqlite3
from pathlib import Path

from alembic import command
from alembic.config import Config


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
    """Apply migrations (alembic upgrade head)."""
    cfg = Config()
    cfg.set_main_option("script_location", str(Path(__file__).resolve().parent.parent / "migrations"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path()}")
    command.upgrade(cfg, "head")


def hash_key(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def create_key(conn: sqlite3.Connection, firm: str, role: str, label: str = "") -> str:
    """Create firm if needed and return a new plaintext API key (only its hash is stored)."""
    conn.execute("INSERT OR IGNORE INTO firms(name) VALUES (?)", (firm,))
    firm_id = conn.execute("SELECT id FROM firms WHERE name=?", (firm,)).fetchone()["id"]
    key = secrets.token_urlsafe(32)
    conn.execute("INSERT INTO api_keys VALUES (?,?,?,?)", (hash_key(key), firm_id, role, label or role))
    return key
