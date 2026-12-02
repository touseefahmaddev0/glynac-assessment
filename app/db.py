"""Engine/session setup + key provisioning. Schema lives in alembic/ (migrations); ledger + audit are append-only via DB triggers."""
import hashlib
import os
import secrets
from functools import lru_cache
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, event, select
from sqlalchemy.orm import Session

from .models import ApiKey, Firm


def db_path() -> str:
    return os.environ.get("LEDGER_DB", "ledger.db")


@lru_cache
def _engine(path: str) -> Engine:
    # isolation_level IMMEDIATE: sqlite3 takes the write lock at the first INSERT/UPDATE, so writers serialize.
    # Races between a read and that write are caught by the unique indexes (see ledger.ingest/reverse).
    eng = create_engine(f"sqlite:///{path}", connect_args={"timeout": 10, "isolation_level": "IMMEDIATE"})

    @event.listens_for(eng, "connect")
    def _pragmas(dbapi_conn, _):  # connection settings, not queries
        dbapi_conn.execute("PRAGMA journal_mode=WAL")
        dbapi_conn.execute("PRAGMA foreign_keys=ON")

    return eng


def engine() -> Engine:
    return _engine(db_path())


def init() -> None:
    """Apply migrations (alembic upgrade head); URL comes from LEDGER_DB via alembic/env.py."""
    command.upgrade(Config(str(Path(__file__).resolve().parent.parent / "alembic.ini")), "head")


def hash_key(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def create_key(firm: str, role: str, label: str = "") -> str:
    """Create firm if needed and return a new plaintext API key (only its hash is stored)."""
    key = secrets.token_urlsafe(32)
    with Session(engine()) as s:
        f = s.scalar(select(Firm).where(Firm.name == firm)) or Firm(name=firm)
        s.add(f)
        s.flush()
        s.add(ApiKey(key_hash=hash_key(key), firm_id=f.id, role=role, label=label or role))
        s.commit()
    return key
