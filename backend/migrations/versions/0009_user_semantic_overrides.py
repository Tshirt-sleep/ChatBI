"""Per-principal semantic presentation and vocabulary overrides.

Revision ID: 0009_user_semantic_overrides
Revises: 0008_user_owned_postgres_sources
"""
from alembic import op
import sqlalchemy as sa

revision = "0009_user_semantic_overrides"
down_revision = "0008_user_owned_postgres_sources"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "user_semantic_overrides",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
        sa.Column("scope_key", sa.String(length=100), nullable=False),
        sa.Column("owner_user_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("session_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("source_id", sa.String(length=80), nullable=False),
        sa.Column("config", sa.JSON(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["owner_user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["session_id"], ["sessions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("scope_key", "source_id", name="uq_semantic_override_scope_source"),
    )
    op.create_index("ix_user_semantic_overrides_scope_key", "user_semantic_overrides", ["scope_key"])
    op.create_index("ix_user_semantic_overrides_owner_user_id", "user_semantic_overrides", ["owner_user_id"])
    op.create_index("ix_user_semantic_overrides_session_id", "user_semantic_overrides", ["session_id"])


def downgrade() -> None:
    op.drop_index("ix_user_semantic_overrides_session_id", table_name="user_semantic_overrides")
    op.drop_index("ix_user_semantic_overrides_owner_user_id", table_name="user_semantic_overrides")
    op.drop_index("ix_user_semantic_overrides_scope_key", table_name="user_semantic_overrides")
    op.drop_table("user_semantic_overrides")
