"""HR signatures: saved signer names and signature images for offer letters

Revision ID: e4b8d1a6c3f9
Revises: c7e2a9d4f1b6
Create Date: 2026-12-13

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql


revision = "e4b8d1a6c3f9"
down_revision = "c7e2a9d4f1b6"
branch_labels = None
depends_on = None


def upgrade():
    # main.py's create_all may already have made it
    if "hr_signatures" in sa.inspect(op.get_bind()).get_table_names():
        return
    op.create_table(
        "hr_signatures",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("image", sa.Text().with_variant(mysql.MEDIUMTEXT(), "mysql"), nullable=False),
        sa.Column("created_by_account_id", sa.String(36), sa.ForeignKey("auth_accounts.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade():
    if "hr_signatures" in sa.inspect(op.get_bind()).get_table_names():
        op.drop_table("hr_signatures")
