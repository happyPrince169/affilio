"""Daily size and free space of the media volumes (L1, ADR 0025)

Revision ID: 0039_media_storage_samples
Revises: 0038_page_profiles
Create Date: 2026-12-12 09:00:00 UTC

- `media_storage_samples`: one row per media root and day, written by the worker's
  maintenance from a `statvfs`. Growth between samples gives the runway of the volume.

Additive: one table. The downgrade drops it; the samples are measurements and can be
collected again, nothing else refers to them.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0039_media_storage_samples"
down_revision: str | None = "0038_page_profiles"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "media_storage_samples",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("media_root_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("sampled_on", sa.Date(), nullable=False),
        sa.Column("total_bytes", sa.BigInteger(), nullable=False),
        sa.Column("free_bytes", sa.BigInteger(), nullable=False),
        sa.CheckConstraint(
            "total_bytes >= 0 AND free_bytes >= 0",
            name=op.f("ck_media_storage_samples_bytes_non_negative"),
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_media_storage_samples_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["media_root_id"],
            ["media_roots.id"],
            name=op.f("fk_media_storage_samples_media_root_id_media_roots"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_media_storage_samples")),
        sa.UniqueConstraint(
            "media_root_id", "sampled_on", name="uq_media_storage_samples_root_day"
        ),
    )
    op.create_index(
        "ix_media_storage_samples_organization_id",
        "media_storage_samples",
        ["organization_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_media_storage_samples_organization_id", table_name="media_storage_samples")
    op.drop_table("media_storage_samples")
