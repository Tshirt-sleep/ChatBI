"""Persist conversations and validated analysis turns.

Revision ID: 0004_analysis_conversations
Revises: 0003_semantic_mapping
Create Date: 2026-12-11
"""
from alembic import op
import sqlalchemy as sa


revision = "0004_analysis_conversations"
down_revision = "0003_semantic_mapping"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "conversations",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("owner_user_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("session_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("mode", sa.String(length=16), nullable=False),
        sa.Column("dataset_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("dataset_name_snapshot", sa.String(length=200), nullable=False),
        sa.Column("title", sa.String(length=240), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["owner_user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["session_id"], ["sessions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["dataset_id"], ["datasets.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_conversations_owner_user_id", "conversations", ["owner_user_id"])
    op.create_index("ix_conversations_session_id", "conversations", ["session_id"])
    op.create_index("ix_conversations_dataset_id", "conversations", ["dataset_id"])
    op.create_index("ix_conversations_updated_at", "conversations", ["updated_at"])
    op.create_index("ix_conversations_owner_updated", "conversations", ["owner_user_id", "updated_at"])
    op.create_table(
        "query_turns",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("conversation_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("question", sa.String(length=2000), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("plan", sa.JSON(), nullable=False),
        sa.Column("result_snapshot", sa.JSON(), nullable=False),
        sa.Column("answer", sa.String(length=12000), nullable=False),
        sa.Column("context_snapshot", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["conversation_id"], ["conversations.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("conversation_id", "sequence", name="uq_query_turn_sequence"),
    )
    op.create_index("ix_query_turns_conversation_id", "query_turns", ["conversation_id"])


def downgrade():
    op.drop_index("ix_query_turns_conversation_id", table_name="query_turns")
    op.drop_table("query_turns")
    op.drop_index("ix_conversations_owner_updated", table_name="conversations")
    op.drop_index("ix_conversations_updated_at", table_name="conversations")
    op.drop_index("ix_conversations_dataset_id", table_name="conversations")
    op.drop_index("ix_conversations_session_id", table_name="conversations")
    op.drop_index("ix_conversations_owner_user_id", table_name="conversations")
    op.drop_table("conversations")
