"""What a caption was written from, so a changed Page setting rewrites it (owner 2026-12-17)

Revision ID: 0050_caption_settings_key
Revises: 0049_ai_label
Create Date: 2026-12-17 21:30:00 UTC

- `publication_jobs.caption_settings_key`: a short digest of the Page's caption settings (its
  instructions for AI and both templates) and the built-in caption rules at the time the
  caption was written. When the plan is made again and the Page's digest differs, AI writes
  the caption of a waiting post again. NULL on posts planned before: they are rewritten once.

Additive. The downgrade drops the column; captions stay as they are.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0050_caption_settings_key"
down_revision: str | None = "0049_ai_label"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "publication_jobs", sa.Column("caption_settings_key", sa.String(length=64), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("publication_jobs", "caption_settings_key")
