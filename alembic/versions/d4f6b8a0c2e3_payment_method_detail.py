"""payments.method_detail: the exact way a payment was made (card brand + last 4, Apple / Google Pay, bank, UPI ID)

Revision ID: d4f6b8a0c2e3
Revises: c3e5a7b9d1f2
Create Date: 2026-12-31

"""
from alembic import op
import sqlalchemy as sa


revision = "d4f6b8a0c2e3"
down_revision = "c3e5a7b9d1f2"
branch_labels = None
depends_on = None


def upgrade():
    inspector = sa.inspect(op.get_bind())
    if "payments" not in inspector.get_table_names():
        return  # main.py's create_all makes the whole table on the next start
    if "method_detail" not in {c["name"] for c in inspector.get_columns("payments")}:
        op.add_column("payments", sa.Column("method_detail", sa.String(80), nullable=True))


def downgrade():
    op.drop_column("payments", "method_detail")
