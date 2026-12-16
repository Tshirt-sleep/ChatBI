"""Add private datasets, import metadata, mappings, and current selection.

Revision ID: 0002_datasets_and_assets
Revises: 0001_auth_sessions
Create Date: 2026-12-11
"""
from alembic import op
import sqlalchemy as sa


revision = "0002_datasets_and_assets"
down_revision = "0001_auth_sessions"
branch_labels = None
depends_on = None


def uuid_type():
    return sa.Uuid(as_uuid=True)


def upgrade():
    op.create_table(
        "datasets",
        sa.Column("id", uuid_type(), nullable=False),
        sa.Column("owner_user_id", uuid_type(), nullable=True),
        sa.Column("source_type", sa.String(length=16), nullable=False),
        sa.Column("demo_key", sa.String(length=64), nullable=True),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("original_filename", sa.String(length=255), nullable=False),
        sa.Column("file_format", sa.String(length=8), nullable=False),
        sa.Column("mime_type", sa.String(length=160), nullable=False),
        sa.Column("byte_size", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("selected_sheet", sa.String(length=255), nullable=True),
        sa.Column("workbook_sheets", sa.JSON(), nullable=False),
        sa.Column("encoding", sa.String(length=40), nullable=True),
        sa.Column("delimiter", sa.String(length=8), nullable=True),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("row_count", sa.Integer(), nullable=True),
        sa.Column("column_count", sa.Integer(), nullable=True),
        sa.Column("duplicate_rows", sa.Integer(), nullable=False),
        sa.Column("preview_rows", sa.JSON(), nullable=False),
        sa.Column("quality_warnings", sa.JSON(), nullable=False),
        sa.Column("error_message", sa.String(length=500), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["owner_user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("demo_key", name="uq_datasets_demo_key"),
    )
    op.create_index("ix_datasets_owner_user_id", "datasets", ["owner_user_id"])
    op.create_index("ix_datasets_owner_updated", "datasets", ["owner_user_id", "updated_at"])

    op.create_table(
        "dataset_assets",
        sa.Column("id", uuid_type(), nullable=False),
        sa.Column("dataset_id", uuid_type(), nullable=False),
        sa.Column("asset_kind", sa.String(length=16), nullable=False),
        sa.Column("storage_key", sa.String(length=500), nullable=False),
        sa.Column("byte_size", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("file_format", sa.String(length=16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["dataset_id"], ["datasets.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("dataset_id", "asset_kind", name="uq_dataset_assets_kind"),
        sa.UniqueConstraint("storage_key"),
    )
    op.create_index("ix_dataset_assets_dataset_id", "dataset_assets", ["dataset_id"])

    op.create_table(
        "dataset_fields",
        sa.Column("id", uuid_type(), nullable=False),
        sa.Column("dataset_id", uuid_type(), nullable=False),
        sa.Column("field_key", sa.String(length=16), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=512), nullable=False),
        sa.Column("data_type", sa.String(length=24), nullable=False),
        sa.Column("inferred_type", sa.String(length=24), nullable=False),
        sa.Column("type_counts", sa.JSON(), nullable=False),
        sa.Column("sample_values", sa.JSON(), nullable=False),
        sa.Column("missing_count", sa.Integer(), nullable=False),
        sa.Column("anomaly_count", sa.Integer(), nullable=False),
        sa.Column("format_candidates", sa.JSON(), nullable=False),
        sa.Column("format_config", sa.JSON(), nullable=False),
        sa.ForeignKeyConstraint(["dataset_id"], ["datasets.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("dataset_id", "field_key", name="uq_dataset_fields_key"),
    )
    op.create_index("ix_dataset_fields_dataset_id", "dataset_fields", ["dataset_id"])

    op.create_table(
        "dataset_metric_mappings",
        sa.Column("id", uuid_type(), nullable=False),
        sa.Column("dataset_id", uuid_type(), nullable=False),
        sa.Column("metric_key", sa.String(length=40), nullable=False),
        sa.Column("field_id", uuid_type(), nullable=True),
        sa.Column("suggested_field_id", uuid_type(), nullable=True),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("confirmed", sa.Boolean(), nullable=False),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["dataset_id"], ["datasets.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["field_id"], ["dataset_fields.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["suggested_field_id"], ["dataset_fields.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("dataset_id", "metric_key", name="uq_dataset_metric_mapping"),
    )
    op.create_index("ix_dataset_metric_mappings_dataset_id", "dataset_metric_mappings", ["dataset_id"])

    op.create_table(
        "user_preferences",
        sa.Column("user_id", uuid_type(), nullable=False),
        sa.Column("current_dataset_id", uuid_type(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["current_dataset_id"], ["datasets.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("user_id"),
    )


def downgrade():
    op.drop_table("user_preferences")
    op.drop_index("ix_dataset_metric_mappings_dataset_id", table_name="dataset_metric_mappings")
    op.drop_table("dataset_metric_mappings")
    op.drop_index("ix_dataset_fields_dataset_id", table_name="dataset_fields")
    op.drop_table("dataset_fields")
    op.drop_index("ix_dataset_assets_dataset_id", table_name="dataset_assets")
    op.drop_table("dataset_assets")
    op.drop_index("ix_datasets_owner_updated", table_name="datasets")
    op.drop_index("ix_datasets_owner_user_id", table_name="datasets")
    op.drop_table("datasets")
