"""A Page, and a post, say whether the video is made with AI (owner 2026-12-16)

Revision ID: 0049_ai_label
Revises: 0048_caption_instruction
Create Date: 2026-12-16 20:00:00 UTC

- `social_accounts.ai_content`: the Page's videos are made with AI, so its Reels are
  published with Facebook's AI label asked for.
- `publication_jobs.ai_generated`: a person's choice for one post. NULL: as the Page says.
  Once the publish request is sent it holds what was sent.

Additive. The downgrade drops both columns; posts already published keep their label on
Facebook.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0049_ai_label"
down_revision: str | None = "0048_caption_instruction"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "social_accounts",
        sa.Column("ai_content", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )
    op.add_column("publication_jobs", sa.Column("ai_generated", sa.Boolean(), nullable=True))


def downgrade() -> None:
    op.drop_column("publication_jobs", "ai_generated")
    op.drop_column("social_accounts", "ai_content")
