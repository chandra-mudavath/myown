"""Gateway events: result, amount, gateway object id, error and "handled" on payment_events, for Admin > Gateway events

Revision ID: c3e5a7b9d1f2
Revises: a2c4e6f8b0d1
Create Date: 2026-12-26

"""
from alembic import op
import sqlalchemy as sa


revision = "c3e5a7b9d1f2"
down_revision = "a2c4e6f8b0d1"
branch_labels = None
depends_on = None

COLUMNS = [
    sa.Column("result", sa.String(20), nullable=False, server_default="applied"),
    sa.Column("amount", sa.Numeric(12, 2), nullable=True),
    sa.Column("currency", sa.String(3), nullable=True),
    sa.Column("object_id", sa.String(100), nullable=True),
    sa.Column("error", sa.String(255), nullable=True),
    sa.Column("handled_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("handled_by_account_id", sa.String(36), nullable=True),
    sa.Column("handled_note", sa.String(500), nullable=True),
]


def upgrade():
    inspector = sa.inspect(op.get_bind())
    if "payment_events" not in inspector.get_table_names():
        return  # main.py's create_all makes the whole table, new columns included, on the next start
    have = {c["name"] for c in inspector.get_columns("payment_events")}
    added = []
    for column in COLUMNS:
        if column.name not in have:
            op.add_column("payment_events", column.copy())
            added.append(column.name)
    if "handled_by_account_id" in added:
        op.create_foreign_key("fk_payment_events_handled_by", "payment_events", "auth_accounts",
                              ["handled_by_account_id"], ["id"], ondelete="SET NULL")
    if "result" in added:
        # Rows from before this kept no result: one tied to a payment was applied, the rest weren't ours
        op.execute("UPDATE payment_events SET result = 'ignored' WHERE payment_id IS NULL")
    if "ix_payment_events_received_at" not in {i["name"] for i in inspector.get_indexes("payment_events")}:
        op.create_index("ix_payment_events_received_at", "payment_events", ["received_at"])


def downgrade():
    inspector = sa.inspect(op.get_bind())
    if "payment_events" not in inspector.get_table_names():
        return
    if "ix_payment_events_received_at" in {i["name"] for i in inspector.get_indexes("payment_events")}:
        op.drop_index("ix_payment_events_received_at", table_name="payment_events")
    if "fk_payment_events_handled_by" in {f["name"] for f in inspector.get_foreign_keys("payment_events")}:
        op.drop_constraint("fk_payment_events_handled_by", "payment_events", type_="foreignkey")
    have = {c["name"] for c in inspector.get_columns("payment_events")}
    for column in reversed(COLUMNS):
        if column.name in have:
            op.drop_column("payment_events", column.name)
