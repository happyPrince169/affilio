"""A video can be sent to a Page from the video list (R1E, ADR 0030)

Revision ID: 0045_video_target
Revises: 0044_reup_source_target
Create Date: 2026-12-15 16:00:00 UTC

- `media_assets` gains `target_account_id` and `target_set_at`: the Page a person chose on
  the video itself. It comes before the Page of the Reup source the video was made from, and
  it is the only way a video the shop filmed has a Page.

Additive. The downgrade drops the two columns; posts already planned keep their Page.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0045_video_target"
down_revision: str | None = "0044_reup_source_target"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "media_assets",
        sa.Column("target_account_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.add_column(
        "media_assets", sa.Column("target_set_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.create_foreign_key(
        op.f("fk_media_assets_target_account_id_social_accounts"),
        "media_assets",
        "social_accounts",
        ["target_account_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        op.f("ix_media_assets_target_account_id"), "media_assets", ["target_account_id"]
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_media_assets_target_account_id"), table_name="media_assets")
    op.drop_constraint(
        op.f("fk_media_assets_target_account_id_social_accounts"),
        "media_assets",
        type_="foreignkey",
    )
    op.drop_column("media_assets", "target_set_at")
    op.drop_column("media_assets", "target_account_id")
