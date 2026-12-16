"""Dashboard content, favorites and saved reports.

Revision ID: 0005_dashboard_library_reports
Revises: 0004_analysis_conversations
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0005_dashboard_library_reports"
down_revision = "0004_analysis_conversations"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    uuid_type = postgresql.UUID(as_uuid=True) if bind.dialect.name == "postgresql" else sa.Uuid(as_uuid=True)
    json_type = postgresql.JSONB(astext_type=sa.Text()) if bind.dialect.name == "postgresql" else sa.JSON()
    with op.batch_alter_table("query_turns") as batch:
        batch.add_column(sa.Column("is_favorite", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.create_table(
        "saved_reports",
        sa.Column("id", uuid_type, primary_key=True, nullable=False),
        sa.Column("owner_user_id", uuid_type, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=True),
        sa.Column("session_id", uuid_type, sa.ForeignKey("sessions.id", ondelete="CASCADE"), nullable=True),
        sa.Column("mode", sa.String(length=16), nullable=False),
        sa.Column("dataset_id", uuid_type, sa.ForeignKey("datasets.id", ondelete="SET NULL"), nullable=True),
        sa.Column("dataset_name_snapshot", sa.String(length=200), nullable=False),
        sa.Column("source_turn_id", uuid_type, sa.ForeignKey("query_turns.id", ondelete="SET NULL"), nullable=True),
        sa.Column("title", sa.String(length=240), nullable=False),
        sa.Column("content", json_type, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_saved_reports_owner_user_id", "saved_reports", ["owner_user_id"])
    op.create_index("ix_saved_reports_session_id", "saved_reports", ["session_id"])
    op.create_index("ix_saved_reports_dataset_id", "saved_reports", ["dataset_id"])
    op.create_index("ix_saved_reports_updated_at", "saved_reports", ["updated_at"])
    op.create_index("ix_reports_owner_updated", "saved_reports", ["owner_user_id", "updated_at"])


def downgrade() -> None:
    op.drop_index("ix_reports_owner_updated", table_name="saved_reports")
    op.drop_index("ix_saved_reports_updated_at", table_name="saved_reports")
    op.drop_index("ix_saved_reports_dataset_id", table_name="saved_reports")
    op.drop_index("ix_saved_reports_session_id", table_name="saved_reports")
    op.drop_index("ix_saved_reports_owner_user_id", table_name="saved_reports")
    op.drop_table("saved_reports")
    with op.batch_alter_table("query_turns") as batch:
        batch.drop_column("is_favorite")
