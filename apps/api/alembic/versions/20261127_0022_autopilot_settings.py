"""Autopilot settings per Page and planning fields on publications (R1.1)

Revision ID: 0022_autopilot_settings
Revises: 0021_link_delivery
Create Date: 2026-11-27 12:00:00 UTC

- `social_accounts`: `autopilot_enabled` (false), `auto_approve` (false), `daily_post_limit` (3),
  `posting_window_start_hour` (8), `posting_window_end_hour` (22), `caption_template` (NULL),
  with CHECKs for the limit range, the window order and "auto_approve needs autopilot".
- `publication_jobs`: `planned_by` (NULL or 'autopilot'), `planned_for` (date), partial index
  on (social_account_id, planned_for).

Existing rows: every Page starts with autopilot OFF; every existing publication has NULL planning
fields. Nothing changes behaviour until an admin switches a Page on.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0022_autopilot_settings"
down_revision: str | None = "0021_link_delivery"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

A = "social_accounts"
J = "publication_jobs"


def upgrade() -> None:
    op.add_column(
        A, sa.Column("autopilot_enabled", sa.Boolean(), server_default=sa.false(), nullable=False)
    )
    op.add_column(
        A, sa.Column("auto_approve", sa.Boolean(), server_default=sa.false(), nullable=False)
    )
    op.add_column(
        A,
        sa.Column("daily_post_limit", sa.Integer(), server_default=sa.text("3"), nullable=False),
    )
    op.add_column(
        A,
        sa.Column(
            "posting_window_start_hour", sa.Integer(), server_default=sa.text("8"), nullable=False
        ),
    )
    op.add_column(
        A,
        sa.Column(
            "posting_window_end_hour", sa.Integer(), server_default=sa.text("22"), nullable=False
        ),
    )
    op.add_column(A, sa.Column("caption_template", sa.Text(), nullable=True))
    op.create_check_constraint(
        op.f("ck_social_accounts_daily_post_limit_range"), A, "daily_post_limit BETWEEN 1 AND 30"
    )
    op.create_check_constraint(
        op.f("ck_social_accounts_posting_window_order"),
        A,
        "posting_window_start_hour >= 0 AND posting_window_end_hour <= 24 "
        "AND posting_window_start_hour < posting_window_end_hour",
    )
    op.create_check_constraint(
        op.f("ck_social_accounts_auto_approve_needs_autopilot"),
        A,
        "NOT auto_approve OR autopilot_enabled",
    )

    op.add_column(J, sa.Column("planned_by", sa.String(length=32), nullable=True))
    op.add_column(J, sa.Column("planned_for", sa.Date(), nullable=True))
    op.create_check_constraint(
        op.f("ck_publication_jobs_planned_by"), J, "planned_by IN ('autopilot')"
    )
    op.create_index(
        "ix_publication_jobs_social_account_id_planned_for",
        J,
        ["social_account_id", "planned_for"],
        postgresql_where=sa.text("planned_for IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_publication_jobs_social_account_id_planned_for", table_name=J)
    op.drop_constraint(op.f("ck_publication_jobs_planned_by"), J, type_="check")
    op.drop_column(J, "planned_for")
    op.drop_column(J, "planned_by")
    op.drop_constraint(op.f("ck_social_accounts_auto_approve_needs_autopilot"), A, type_="check")
    op.drop_constraint(op.f("ck_social_accounts_posting_window_order"), A, type_="check")
    op.drop_constraint(op.f("ck_social_accounts_daily_post_limit_range"), A, type_="check")
    for column in (
        "caption_template",
        "posting_window_end_hour",
        "posting_window_start_hour",
        "daily_post_limit",
        "auto_approve",
        "autopilot_enabled",
    ):
        op.drop_column(A, column)
