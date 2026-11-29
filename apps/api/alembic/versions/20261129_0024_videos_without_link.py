"""Caption template for videos posted without an affiliate link (R1.8)

Revision ID: 0024_videos_without_link
Revises: 0023_automation_switches
Create Date: 2026-11-29 12:00:00 UTC

`social_accounts`: `no_link_caption_template` (NULL = the video's title). The affiliate link is
optional from R1.8: autopilot also posts approved videos without one, after product videos.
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
    op.add_column(A, sa.Column("no_link_caption_template", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column(A, "no_link_caption_template")
