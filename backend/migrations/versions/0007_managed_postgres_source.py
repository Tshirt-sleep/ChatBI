"""Add the administrator-managed PostgreSQL source and conversation binding.

Revision ID: 0007_managed_postgres_source
Revises: 0006_auth_request_protection
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0007_managed_postgres_source"
down_revision = "0006_auth_request_protection"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    uuid_type = postgresql.UUID(as_uuid=True) if bind.dialect.name == "postgresql" else sa.Uuid(as_uuid=True)
    json_type = postgresql.JSONB(astext_type=sa.Text()) if bind.dialect.name == "postgresql" else sa.JSON()
    with op.batch_alter_table("conversations") as batch:
        batch.add_column(sa.Column("data_source_id", sa.String(length=80), nullable=True))
    op.create_index("ix_conversations_data_source_id", "conversations", ["data_source_id"])
    op.create_table(
        "managed_postgres_sources",
        sa.Column("id", sa.String(length=80), primary_key=True, nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("schema_name", sa.String(length=63), nullable=False),
        sa.Column("connection_ciphertext", sa.String(length=4096), nullable=False),
        sa.Column("approved_relation", sa.String(length=63), nullable=True),
        sa.Column("semantic_mapping", json_type, nullable=False, server_default=sa.text("'{}'")),
        sa.Column("mapping_confirmed", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("query_enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_by_user_id", uuid_type, sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("managed_postgres_sources")
    op.drop_index("ix_conversations_data_source_id", table_name="conversations")
    with op.batch_alter_table("conversations") as batch:
        batch.drop_column("data_source_id")
