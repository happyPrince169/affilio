"""AI captions and multi-day plans (R1.11)

Revision ID: 0027_ai_captions_horizon
Revises: 0026_video_published_deletion
Create Date: 2026-11-30 18:00:00 UTC

- `organizations`: `plan_horizon_days` (3, CHECK 1-14), `ai_captions_enabled` (false).
- `social_accounts`: `caption_voice` (NULL).
- `publication_jobs`: `caption_source` (NULL; CHECK template|pending_ai|ai|human),
  `caption_attempts` (0).
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0027_ai_captions_horizon"
down_revision: str | None = "0026_video_published_deletion"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "organizations",
        sa.Column("plan_horizon_days", sa.Integer(), server_default=sa.text("3"), nullable=False),
    )
    op.add_column(
        "organizations",
        sa.Column("ai_captions_enabled", sa.Boolean(), server_default=sa.false(), nullable=False),
    )
    op.create_check_constraint(
        op.f("ck_organizations_plan_horizon_days_range"),
        "organizations",
        "plan_horizon_days BETWEEN 1 AND 14",
    )
    op.add_column("social_accounts", sa.Column("caption_voice", sa.Text(), nullable=True))
    op.add_column(
        "publication_jobs", sa.Column("caption_source", sa.String(length=32), nullable=True)
    )
    op.create_check_constraint(
        op.f("ck_publication_jobs_caption_source"),
        "publication_jobs",
        "caption_source IN ('template', 'pending_ai', 'ai', 'human')",
    )
    op.add_column(
        "publication_jobs",
        sa.Column("caption_attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
    )


def downgrade() -> None:
    op.drop_column("publication_jobs", "caption_attempts")
    op.drop_constraint(op.f("ck_publication_jobs_caption_source"), "publication_jobs", "check")
    op.drop_column("publication_jobs", "caption_source")
    op.drop_column("social_accounts", "caption_voice")
    op.drop_constraint(op.f("ck_organizations_plan_horizon_days_range"), "organizations", "check")
    op.drop_column("organizations", "ai_captions_enabled")
    op.drop_column("organizations", "plan_horizon_days")
