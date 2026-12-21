"""Notification reads: which notification rows each staff member / admin has opened

Revision ID: a2c4e6f8b0d1
Revises: e4b8d1a6c3f9
Create Date: 2026-12-20

"""
from alembic import op
import sqlalchemy as sa


revision = "a2c4e6f8b0d1"
down_revision = "e4b8d1a6c3f9"
branch_labels = None
depends_on = None


def upgrade():
    # main.py's create_all may already have made it
    if "notification_reads" in sa.inspect(op.get_bind()).get_table_names():
        return
    op.create_table(
        "notification_reads",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("account_id", sa.String(36), sa.ForeignKey("auth_accounts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("event_key", sa.String(80), nullable=False),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("account_id", "event_key", name="uq_notification_reads_account_event"),
    )
    op.create_index("ix_notification_reads_account_id", "notification_reads", ["account_id"])


def downgrade():
    if "notification_reads" in sa.inspect(op.get_bind()).get_table_names():
        op.drop_table("notification_reads")
