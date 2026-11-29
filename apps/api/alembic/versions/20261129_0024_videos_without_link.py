"""Post videos without an affiliate link, per Page (R1.8)

Revision ID: 0024_videos_without_link
Revises: 0023_automation_switches
Create Date: 2026-11-29 12:00:00 UTC

`social_accounts`: `post_videos_without_link` (false) and `no_link_caption_template` (NULL).
Existing Pages keep posting only videos with a product link until an admin turns it on.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0024_videos_without_link"
down_revision: str | None = "0023_automation_switches"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

A = "social_accounts"


def upgrade() -> None:
    op.add_column(
        A,
        sa.Column(
            "post_videos_without_link", sa.Boolean(), server_default=sa.false(), nullable=False
        ),
    )
    op.add_column(A, sa.Column("no_link_caption_template", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column(A, "no_link_caption_template")
    op.drop_column(A, "post_videos_without_link")
