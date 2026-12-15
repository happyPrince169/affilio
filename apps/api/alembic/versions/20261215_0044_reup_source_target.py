"""A Reup source is for one Page (R1E, ADR 0030)

Revision ID: 0044_reup_source_target
Revises: 0043_ai_job_choices
Create Date: 2026-12-15 12:00:00 UTC

- `studio_assets` gains the Page a Reup source is for (`target_account_id`), who chose it
  (`target_origin`), when, and whether AI was asked (`target_ai_state`). Every final made
  from the source inherits the Page by lineage; nothing is added to finals.
- `ai_job_choices.job` accepts `page_choice`, the job that chooses a Page.

Additive. The downgrade drops the columns (the Pages chosen are lost; posts already planned
keep their Page) and removes any `page_choice` row before narrowing the check.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0044_reup_source_target"
down_revision: str | None = "0043_ai_job_choices"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_JOBS = ("caption", "source_category", "script", "screen_text", "cut")
NEW_JOBS = ("caption", "source_category", "page_choice", "script", "screen_text", "cut")


def _jobs(names: tuple[str, ...]) -> str:
    return "job IN ({})".format(", ".join(f"'{name}'" for name in names))


def upgrade() -> None:
    op.add_column(
        "studio_assets",
        sa.Column("target_account_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.add_column("studio_assets", sa.Column("target_origin", sa.String(length=32), nullable=True))
    op.add_column(
        "studio_assets", sa.Column("target_set_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column(
        "studio_assets", sa.Column("target_ai_state", sa.String(length=32), nullable=True)
    )
    op.create_foreign_key(
        op.f("fk_studio_assets_target_account_id_social_accounts"),
        "studio_assets",
        "social_accounts",
        ["target_account_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        op.f("ix_studio_assets_target_account_id"), "studio_assets", ["target_account_id"]
    )
    op.create_check_constraint(
        op.f("ck_studio_assets_target_origin"),
        "studio_assets",
        "target_origin IN ('import', 'ai', 'operator')",
    )
    op.create_check_constraint(
        op.f("ck_studio_assets_target_ai_state"),
        "studio_assets",
        "target_ai_state IN ('pending', 'failed')",
    )
    op.drop_constraint(op.f("ck_ai_job_choices_job"), "ai_job_choices", type_="check")
    op.create_check_constraint(op.f("ck_ai_job_choices_job"), "ai_job_choices", _jobs(NEW_JOBS))


def downgrade() -> None:
    op.execute("DELETE FROM ai_job_choices WHERE job = 'page_choice'")
    op.drop_constraint(op.f("ck_ai_job_choices_job"), "ai_job_choices", type_="check")
    op.create_check_constraint(op.f("ck_ai_job_choices_job"), "ai_job_choices", _jobs(OLD_JOBS))
    op.drop_constraint(op.f("ck_studio_assets_target_ai_state"), "studio_assets", type_="check")
    op.drop_constraint(op.f("ck_studio_assets_target_origin"), "studio_assets", type_="check")
    op.drop_index(op.f("ix_studio_assets_target_account_id"), table_name="studio_assets")
    op.drop_constraint(
        op.f("fk_studio_assets_target_account_id_social_accounts"),
        "studio_assets",
        type_="foreignkey",
    )
    op.drop_column("studio_assets", "target_ai_state")
    op.drop_column("studio_assets", "target_set_at")
    op.drop_column("studio_assets", "target_origin")
    op.drop_column("studio_assets", "target_account_id")
