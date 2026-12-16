"""Scope managed PostgreSQL sources to their owning ChatBI account.

Revision ID: 0008_user_owned_postgres_sources
Revises: 0007_managed_postgres_source
"""
from alembic import op
import sqlalchemy as sa

revision = "0008_user_owned_postgres_sources"
down_revision = "0007_managed_postgres_source"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("managed_postgres_sources") as batch:
        batch.add_column(sa.Column("owner_user_id", sa.Uuid(as_uuid=True), nullable=True))
        batch.create_foreign_key(
            "fk_managed_postgres_sources_owner_user_id_users",
            "users",
            ["owner_user_id"],
            ["id"],
            ondelete="CASCADE",
        )
        batch.create_index("ix_managed_postgres_sources_owner_user_id", ["owner_user_id"])
    op.execute(
        "UPDATE managed_postgres_sources "
        "SET owner_user_id = created_by_user_id "
        "WHERE owner_user_id IS NULL AND created_by_user_id IS NOT NULL"
    )


def downgrade() -> None:
    with op.batch_alter_table("managed_postgres_sources") as batch:
        batch.drop_index("ix_managed_postgres_sources_owner_user_id")
        batch.drop_constraint("fk_managed_postgres_sources_owner_user_id_users", type_="foreignkey")
        batch.drop_column("owner_user_id")
