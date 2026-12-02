"""Table definitions for query building. Schema/constraints/triggers are owned by alembic/versions/."""
from sqlalchemy import Column, ForeignKey, Integer, MetaData, Table, Text

metadata = MetaData()

firms = Table("firms", metadata, Column("id", Integer, primary_key=True), Column("name", Text, unique=True))
api_keys = Table("api_keys", metadata, Column("key_hash", Text, primary_key=True),
                 Column("firm_id", Integer, ForeignKey("firms.id")), Column("role", Text), Column("label", Text))
transactions = Table(
    "transactions", metadata,
    Column("id", Integer, primary_key=True), Column("firm_id", Integer), Column("client_ref", Text),
    Column("type", Text), Column("category", Text), Column("amount", Integer), Column("delta", Integer),
    Column("currency", Text), Column("occurred_at", Text), Column("external_id", Text),
    Column("reverses_id", Integer), Column("flags", Text), Column("created_by", Text), Column("created_at", Text))
audit_log = Table(
    "audit_log", metadata,
    Column("id", Integer, primary_key=True), Column("firm_id", Integer), Column("actor", Text),
    Column("action", Text), Column("entity_id", Integer), Column("detail", Text), Column("at", Text))
