"""Published counter and delete request on media assets (Videos tabs, delete)

Revision ID: 0026_video_published_deletion
Revises: 0025_link_per_comment
Create Date: 2026-11-30 12:00:00 UTC

`media_assets`: `published_count` (0), `first_published_at`, `deletion_requested_at`,
`deletion_requested_by`, and a partial index on pending deletions. Backfilled from published
publications so existing videos land in the Published tab.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0026_video_published_deletion"
down_revision: str | None = "0025_link_per_comment"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

T = "media_assets"


def upgrade() -> None:
    op.add_column(
        T, sa.Column("published_count", sa.Integer(), server_default=sa.text("0"), nullable=False)
    )
    op.add_column(T, sa.Column("first_published_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(T, sa.Column("deletion_requested_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(T, sa.Column("deletion_requested_by", sa.String(length=255), nullable=True))
    op.create_index(
        "ix_media_assets_deletion_requested_at",
        T,
        ["deletion_requested_at"],
        postgresql_where=sa.text("deletion_requested_at IS NOT NULL"),
    )
    op.execute(
        """
        UPDATE media_assets m
        SET published_count = s.n, first_published_at = s.first_at
        FROM (
            SELECT media_asset_id, count(*) AS n,
                   min(coalesce(published_at, status_changed_at)) AS first_at
            FROM publication_jobs
            WHERE status = 'published'
            GROUP BY media_asset_id
        ) s
        WHERE m.id = s.media_asset_id
        """
    )


def downgrade() -> None:
    op.drop_index("ix_media_assets_deletion_requested_at", table_name=T)
    op.drop_column(T, "deletion_requested_by")
    op.drop_column(T, "deletion_requested_at")
    op.drop_column(T, "first_published_at")
    op.drop_column(T, "published_count")
