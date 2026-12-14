"""Which provider and model does each AI job, per organization (AI1, ADR 0029)

Revision ID: 0043_ai_job_choices
Revises: 0042_studio_cut_plans
Create Date: 2026-12-15 09:00:00 UTC

- `ai_job_choices`: one row per organization and job that chose a provider:model pair from
  the server's list. No row means the server's default. Written by the server only, on an
  admin's request; the Studio worker's account needs no grant on it. No key and no price is
  stored: those are the server's settings.

Additive: one table. The downgrade drops it, and every job goes back to the server's default.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0043_ai_job_choices"
down_revision: str | None = "0042_studio_cut_plans"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JOBS = ("caption", "source_category", "script", "screen_text", "cut")
TABLE = "ai_job_choices"


def _when(name: str) -> sa.Column:
    return sa.Column(
        name, sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
    )


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        _when("created_at"),
        _when("updated_at"),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("job", sa.String(length=32), nullable=False),
        sa.Column("choice", sa.String(length=128), nullable=False),
        sa.Column("changed_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        _when("changed_at"),
        sa.CheckConstraint(
            "job IN ({})".format(", ".join(f"'{job}'" for job in JOBS)),
            name=op.f("ck_ai_job_choices_job"),
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_ai_job_choices_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["changed_by_user_id"],
            ["users.id"],
            name=op.f("fk_ai_job_choices_changed_by_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ai_job_choices")),
        sa.UniqueConstraint("organization_id", "job", name="uq_ai_job_choices_organization_id_job"),
    )
    op.create_index(
        op.f("ix_ai_job_choices_organization_id"), TABLE, ["organization_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_ai_job_choices_organization_id"), table_name=TABLE)
    op.drop_table(TABLE)
