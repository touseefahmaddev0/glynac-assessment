"""initial schema: tenants, keys, append-only ledger and audit

Revision ID: 0001
Revises:
"""
import sqlalchemy as sa
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

NOW = sa.text("(strftime('%Y-%m-%dT%H:%M:%f','now'))")


def upgrade() -> None:
    op.create_table("firms", sa.Column("id", sa.Integer, primary_key=True),
                    sa.Column("name", sa.Text, nullable=False, unique=True))
    op.create_table("api_keys",
                    sa.Column("key_hash", sa.Text, primary_key=True),
                    sa.Column("firm_id", sa.Integer, sa.ForeignKey("firms.id"), nullable=False),
                    sa.Column("role", sa.Text, nullable=False),
                    sa.Column("label", sa.Text),
                    sa.CheckConstraint("role IN ('support','read','write')"))
    op.create_table("transactions",
                    sa.Column("id", sa.Integer, primary_key=True),
                    sa.Column("firm_id", sa.Integer, sa.ForeignKey("firms.id"), nullable=False),
                    sa.Column("client_ref", sa.Text, nullable=False),
                    sa.Column("type", sa.Text, nullable=False),
                    sa.Column("category", sa.Text, nullable=False),
                    sa.Column("amount", sa.Integer, nullable=False),  # minor units
                    sa.Column("delta", sa.Integer, nullable=False),   # signed effect on balance, minor units
                    sa.Column("currency", sa.Text, nullable=False),
                    sa.Column("occurred_at", sa.Text, nullable=False),  # UTC 'YYYY-MM-DDTHH:MM:SS'
                    sa.Column("external_id", sa.Text),
                    sa.Column("reverses_id", sa.Integer, sa.ForeignKey("transactions.id")),
                    sa.Column("flags", sa.Text, nullable=False, server_default=""),
                    sa.Column("created_by", sa.Text, nullable=False),
                    sa.Column("created_at", sa.Text, nullable=False, server_default=NOW),
                    sa.CheckConstraint("type IN ('deposit','withdrawal','fee','reversal')"),
                    sa.CheckConstraint("category IN ('deposit','withdrawal','fee')"),
                    sa.CheckConstraint("amount > 0"))
    op.create_index("ux_tx_external", "transactions", ["firm_id", "external_id"], unique=True,
                    sqlite_where=sa.text("external_id IS NOT NULL"))
    op.create_index("ux_tx_reverses", "transactions", ["reverses_id"], unique=True,
                    sqlite_where=sa.text("reverses_id IS NOT NULL"))
    op.create_index("ix_tx_client", "transactions", ["firm_id", "client_ref", "occurred_at"])
    op.create_table("audit_log",
                    sa.Column("id", sa.Integer, primary_key=True),
                    sa.Column("firm_id", sa.Integer, nullable=False),
                    sa.Column("actor", sa.Text, nullable=False),
                    sa.Column("action", sa.Text, nullable=False),
                    sa.Column("entity_id", sa.Integer),
                    sa.Column("detail", sa.Text),
                    sa.Column("at", sa.Text, nullable=False, server_default=NOW))
    op.create_index("ix_audit_firm", "audit_log", ["firm_id", "id"])
    # Alembic has no trigger API, so these two lines are the only raw SQL left.
    for table, msg in (("transactions", "ledger"), ("audit_log", "audit")):
        for verb in ("UPDATE", "DELETE"):
            op.execute(f"CREATE TRIGGER {table}_no_{verb.lower()} BEFORE {verb} ON {table} "
                       f"BEGIN SELECT RAISE(ABORT,'{msg} is append-only'); END")


def downgrade() -> None:
    for table in ("audit_log", "transactions", "api_keys", "firms"):
        op.drop_table(table)  # drops its indexes and triggers too
