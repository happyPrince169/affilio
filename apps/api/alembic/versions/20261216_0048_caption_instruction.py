"""What a person asked AI to change in a post's caption (owner 2026-12-16)

Revision ID: 0048_caption_instruction
Revises: 0047_page_products
Create Date: 2026-12-16 18:00:00 UTC

- `publication_jobs.caption_instruction`: the words a person gave with "AI rewrite" on Today
  ("shorter", "do not mention the product"). The worker reads it when it writes the caption.

Additive. The downgrade drops the column; captions already written stay.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0048_caption_instruction"
down_revision: str | None = "0047_page_products"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("publication_jobs", sa.Column("caption_instruction", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("publication_jobs", "caption_instruction")
