"""A localization may wait for a person to approve its estimated cost (ADR 0026, amended)

Revision ID: 0040_localization_cost_approval
Revises: 0039_media_storage_samples
Create Date: 2026-12-14 08:00:00 UTC

- `studio_localizations.state` may be `awaiting_approval`.
- `studio_localizations.cost_approved_micro_usd`, `cost_approved_by_user_id`,
  `cost_approved_at`: what a person allowed this version to cost, who, when. Written by the
  server; the worker's account reads them (it has SELECT on the table) and needs no new grant.

Additive. The downgrade cancels the localizations still waiting for approval (they can be
tried again) and drops the three columns: who approved what is then lost.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0040_localization_cost_approval"
down_revision: str | None = "0039_media_storage_samples"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

STATE = "ck_studio_localizations_localization_state"
OLD_STATES = ("waiting", "processing", "ready", "needs_attention", "failed", "cancelled")
NEW_STATES = (
    "waiting",
    "processing",
    "awaiting_approval",
    "ready",
    "needs_attention",
    "failed",
    "cancelled",
)
USER_FK = "fk_studio_localizations_cost_approved_by_user_id_users"


def _states(values: tuple[str, ...]) -> str:
    return "state IN ({})".format(", ".join(f"'{value}'" for value in values))


def upgrade() -> None:
    op.drop_constraint(op.f(STATE), "studio_localizations", type_="check")
    op.create_check_constraint(op.f(STATE), "studio_localizations", _states(NEW_STATES))
    op.add_column(
        "studio_localizations",
        sa.Column("cost_approved_micro_usd", sa.BigInteger(), nullable=True),
    )
    op.add_column(
        "studio_localizations",
        sa.Column("cost_approved_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.add_column(
        "studio_localizations",
        sa.Column("cost_approved_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_foreign_key(
        op.f(USER_FK),
        "studio_localizations",
        "users",
        ["cost_approved_by_user_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.execute(
        sa.text(
            "UPDATE studio_localizations SET state = 'cancelled', finished_at = now() "
            "WHERE state = 'awaiting_approval'"
        )
    )
    op.drop_constraint(op.f(USER_FK), "studio_localizations", type_="foreignkey")
    op.drop_column("studio_localizations", "cost_approved_at")
    op.drop_column("studio_localizations", "cost_approved_by_user_id")
    op.drop_column("studio_localizations", "cost_approved_micro_usd")
    op.drop_constraint(op.f(STATE), "studio_localizations", type_="check")
    op.create_check_constraint(op.f(STATE), "studio_localizations", _states(OLD_STATES))
