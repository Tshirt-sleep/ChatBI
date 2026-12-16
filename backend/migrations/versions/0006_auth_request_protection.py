"""Persist authentication throttling events without storing raw identifiers.

Revision ID: 0006_auth_request_protection
Revises: 0005_dashboard_library_reports
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0006_auth_request_protection"
down_revision = "0005_dashboard_library_reports"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    uuid_type = postgresql.UUID(as_uuid=True) if bind.dialect.name == "postgresql" else sa.Uuid(as_uuid=True)
    op.create_table(
        "auth_attempts",
        sa.Column("id", uuid_type, primary_key=True, nullable=False),
        sa.Column("scope_hash", sa.String(length=64), nullable=False),
        sa.Column("purpose", sa.String(length=32), nullable=False),
        sa.Column("succeeded", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_auth_attempts_scope_created", "auth_attempts", ["scope_hash", "created_at"])
    op.create_index("ix_auth_attempts_created_at", "auth_attempts", ["created_at"])


def downgrade() -> None:
    op.drop_index("ix_auth_attempts_created_at", table_name="auth_attempts")
    op.drop_index("ix_auth_attempts_scope_created", table_name="auth_attempts")
    op.drop_table("auth_attempts")
