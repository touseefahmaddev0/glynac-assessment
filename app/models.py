"""ORM models. The same schema is created by alembic/versions/; keep them in step (`alembic check`)."""
from sqlalchemy import CheckConstraint, ForeignKey, Index, Text, text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    type_annotation_map = {str: Text}


NOW = text("(strftime('%Y-%m-%dT%H:%M:%f','now'))")


class Firm(Base):
    __tablename__ = "firms"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(unique=True)


class ApiKey(Base):
    __tablename__ = "api_keys"
    __table_args__ = (CheckConstraint("role IN ('support','read','write')"),)
    key_hash: Mapped[str] = mapped_column(primary_key=True)
    firm_id: Mapped[int] = mapped_column(ForeignKey("firms.id"))
    role: Mapped[str]
    label: Mapped[str | None]


class Transaction(Base):
    __tablename__ = "transactions"
    __table_args__ = (
        CheckConstraint("type IN ('deposit','withdrawal','fee','reversal')"),
        CheckConstraint("category IN ('deposit','withdrawal','fee')"),
        CheckConstraint("amount > 0"),
        Index("ux_tx_external", "firm_id", "external_id", unique=True, sqlite_where=text("external_id IS NOT NULL")),
        Index("ux_tx_reverses", "reverses_id", unique=True, sqlite_where=text("reverses_id IS NOT NULL")),
        Index("ix_tx_client", "firm_id", "client_ref", "occurred_at"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    firm_id: Mapped[int] = mapped_column(ForeignKey("firms.id"))
    client_ref: Mapped[str]
    type: Mapped[str]
    category: Mapped[str]
    amount: Mapped[int]  # minor units
    delta: Mapped[int]  # signed effect on balance, minor units
    currency: Mapped[str]
    occurred_at: Mapped[str]  # UTC 'YYYY-MM-DDTHH:MM:SS'
    external_id: Mapped[str | None]
    reverses_id: Mapped[int | None] = mapped_column(ForeignKey("transactions.id"))
    flags: Mapped[str] = mapped_column(server_default="")
    created_by: Mapped[str]
    created_at: Mapped[str] = mapped_column(server_default=NOW)


class AuditLog(Base):
    __tablename__ = "audit_log"
    __table_args__ = (Index("ix_audit_firm", "firm_id", "id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    firm_id: Mapped[int]
    actor: Mapped[str]
    action: Mapped[str]
    entity_id: Mapped[int | None]
    detail: Mapped[str | None]
    at: Mapped[str] = mapped_column(server_default=NOW)
