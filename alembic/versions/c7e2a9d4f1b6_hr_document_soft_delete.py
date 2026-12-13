"""HR documents: soft delete (deleted_at, deleted_by_account_id) for offer letters

Revision ID: c7e2a9d4f1b6
Revises: f9a1c3e5b7d2
Create Date: 2026-12-13

"""
from alembic import op
import sqlalchemy as sa


revision = "c7e2a9d4f1b6"
down_revision = "f9a1c3e5b7d2"
branch_labels = None
depends_on = None


def _columns(bind) -> set[str] | None:
    inspector = sa.inspect(bind)
    if "hr_documents" not in inspector.get_table_names():
        return None
    return {c["name"] for c in inspector.get_columns("hr_documents")}


def upgrade():
    # main.py's create_all may already have made the table with these columns: add only what is missing
    columns = _columns(op.get_bind())
    if columns is None:
        return
    if "deleted_at" not in columns:
        op.add_column("hr_documents", sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True))
    if "deleted_by_account_id" not in columns:
        op.add_column("hr_documents", sa.Column("deleted_by_account_id", sa.String(36), nullable=True))
        op.create_foreign_key("fk_hr_documents_deleted_by", "hr_documents", "auth_accounts",
                              ["deleted_by_account_id"], ["id"], ondelete="SET NULL")


def downgrade():
    columns = _columns(op.get_bind())
    if columns is None:
        return
    if "deleted_by_account_id" in columns:
        op.drop_constraint("fk_hr_documents_deleted_by", "hr_documents", type_="foreignkey")
        op.drop_column("hr_documents", "deleted_by_account_id")
    if "deleted_at" in columns:
        op.drop_column("hr_documents", "deleted_at")
