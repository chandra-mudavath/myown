"""index login-attempt lookup by IP and time

Revision ID: f9a1c3e5b7d2
Revises: d1f3a5c7e9b2
Create Date: 2026-12-08

"""
from alembic import op
import sqlalchemy as sa


revision = "f9a1c3e5b7d2"
down_revision = "d1f3a5c7e9b2"
branch_labels = None
depends_on = None


INDEX_NAME = "ix_auth_login_attempts_ip_success_created"


def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "auth_login_attempts" not in inspector.get_table_names():
        return
    existing = {index["name"] for index in inspector.get_indexes("auth_login_attempts")}
    if INDEX_NAME not in existing:
        op.create_index(
            INDEX_NAME,
            "auth_login_attempts",
            ["ip_address", "success", "created_at"],
        )


def downgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "auth_login_attempts" not in inspector.get_table_names():
        return
    existing = {index["name"] for index in inspector.get_indexes("auth_login_attempts")}
    if INDEX_NAME in existing:
        op.drop_index(INDEX_NAME, table_name="auth_login_attempts")
