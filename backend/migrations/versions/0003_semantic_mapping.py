"""Add evidence based mappings, field cardinality and personal aliases.

Revision ID: 0003_semantic_mapping
Revises: 0002_datasets_and_assets
Create Date: 2026-12-11
"""
from alembic import op
import sqlalchemy as sa


revision = "0003_semantic_mapping"
down_revision = "0002_datasets_and_assets"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("dataset_fields", sa.Column("distinct_count", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("dataset_fields", sa.Column("distinct_count_capped", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("dataset_metric_mappings", sa.Column("candidate_details", sa.JSON(), nullable=False, server_default=sa.text("'{}'")))
    op.create_table(
        "user_metric_aliases",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("owner_user_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("metric_key", sa.String(length=40), nullable=False),
        sa.Column("alias", sa.String(length=120), nullable=False),
        sa.Column("normalized_alias", sa.String(length=160), nullable=False),
        sa.Column("source_dataset_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["owner_user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["source_dataset_id"], ["datasets.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("owner_user_id", "metric_key", "normalized_alias", name="uq_user_metric_alias"),
    )
    op.create_index("ix_user_metric_aliases_owner_user_id", "user_metric_aliases", ["owner_user_id"])
    op.create_index("ix_user_metric_aliases_source_dataset_id", "user_metric_aliases", ["source_dataset_id"])


def downgrade():
    op.drop_index("ix_user_metric_aliases_source_dataset_id", table_name="user_metric_aliases")
    op.drop_index("ix_user_metric_aliases_owner_user_id", table_name="user_metric_aliases")
    op.drop_table("user_metric_aliases")
    op.drop_column("dataset_metric_mappings", "candidate_details")
    op.drop_column("dataset_fields", "distinct_count_capped")
    op.drop_column("dataset_fields", "distinct_count")
