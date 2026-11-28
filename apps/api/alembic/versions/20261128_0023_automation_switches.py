"""Automation switches per organization (R1.7)

Revision ID: 0023_automation_switches
Revises: 0022_autopilot_settings
Create Date: 2026-11-28 12:00:00 UTC

`organizations`: `live_publishing_enabled`, `comment_automation_enabled`, `daily_plan_enabled`
(all false) and `daily_plan_hour` (6, CHECK 0-23). Admins change them in Settings; each is
ANDed with the server cap in the environment.

Existing rows: every switch starts OFF, so after the upgrade nothing is published or commented
until an admin turns it on in Settings, whatever the environment says.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0023_automation_switches"
down_revision: str | None = "0022_autopilot_settings"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ORG = "organizations"
FLAGS = ("live_publishing_enabled", "comment_automation_enabled", "daily_plan_enabled")


def upgrade() -> None:
    for name in FLAGS:
        op.add_column(ORG, sa.Column(name, sa.Boolean(), server_default=sa.false(), nullable=False))
    op.add_column(
        ORG, sa.Column("daily_plan_hour", sa.Integer(), server_default=sa.text("6"), nullable=False)
    )
    op.create_check_constraint(
        op.f("ck_organizations_daily_plan_hour_range"), ORG, "daily_plan_hour BETWEEN 0 AND 23"
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_organizations_daily_plan_hour_range"), ORG, type_="check")
    op.drop_column(ORG, "daily_plan_hour")
    for name in reversed(FLAGS):
        op.drop_column(ORG, name)
