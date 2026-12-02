"""SQLAlchemy engine + key provisioning. Schema lives in alembic/ (migrations); ledger + audit are append-only via triggers."""
import hashlib
import os
import secrets
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import Connection, Engine, create_engine, event, insert, select
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from .models import api_keys, firms


def db_path() -> str:
    return os.environ.get("LEDGER_DB", "ledger.db")


@lru_cache
def _engine(path: str) -> Engine:
    eng = create_engine(f"sqlite:///{path}", connect_args={"timeout": 10})

    @event.listens_for(eng, "connect")
    def _setup(dbapi_conn, _):
        dbapi_conn.isolation_level = None  # we choose when a transaction begins (see write())
        dbapi_conn.execute("PRAGMA journal_mode=WAL")
        dbapi_conn.execute("PRAGMA foreign_keys=ON")

    return eng


def engine() -> Engine:
    return _engine(db_path())


@contextmanager
def write(conn: Connection):
    """BEGIN IMMEDIATE takes SQLite's write lock up front, so check-then-insert is race-free."""
    conn.exec_driver_sql("BEGIN IMMEDIATE")
    try:
        yield conn
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


def init() -> None:
    """Apply migrations (alembic upgrade head); URL comes from LEDGER_DB via alembic/env.py."""
    command.upgrade(Config(str(Path(__file__).resolve().parent.parent / "alembic.ini")), "head")


def hash_key(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def create_key(firm: str, role: str, label: str = "") -> str:
    """Create firm if needed and return a new plaintext API key (only its hash is stored)."""
    key = secrets.token_urlsafe(32)
    with engine().connect() as conn, write(conn):
        conn.execute(sqlite_insert(firms).values(name=firm).on_conflict_do_nothing())
        firm_id = conn.execute(select(firms.c.id).where(firms.c.name == firm)).scalar_one()
        conn.execute(insert(api_keys).values(key_hash=hash_key(key), firm_id=firm_id, role=role, label=label or role))
    return key
