"""A long Vietnamese version cut into parts (C1, ADR 0027)

Revision ID: 0042_studio_cut_plans
Revises: 0041_auto_localization_any_cost
Create Date: 2026-12-14 12:00:00 UTC

- `studio_cut_plans`: one plan per localization and revision: its state, the parts proposed
  or confirmed, and the edit of each part. Written by the server only; the Studio worker's
  account needs no grant on it (it renders the parts as the edits they are).

Additive: one table. The downgrade drops it; the parts already rendered stay as the finals
they are, and only the record of which version they were cut from is lost.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0042_studio_cut_plans"
down_revision: str | None = "0041_auto_localization_any_cost"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

STATES = ("asked", "proposed", "cutting", "done", "failed", "cancelled")
TABLE = "studio_cut_plans"


def _uuid(name: str, *, nullable: bool = False) -> sa.Column:
    return sa.Column(name, postgresql.UUID(as_uuid=True), nullable=nullable)


def _when(name: str, *, default: bool = False) -> sa.Column:
    return sa.Column(
        name,
        sa.DateTime(timezone=True),
        nullable=not default,
        server_default=sa.text("now()") if default else None,
    )


def _jsonb_list(name: str) -> sa.Column:
    return sa.Column(
        name,
        postgresql.JSONB(astext_type=sa.Text()),
        server_default=sa.text("'[]'::jsonb"),
        nullable=False,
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
        _when("created_at", default=True),
        _when("updated_at", default=True),
        _uuid("organization_id"),
        _uuid("workspace_id"),
        _uuid("localization_id"),
        sa.Column("revision", sa.Integer(), nullable=False),
        _uuid("edit_id"),
        sa.Column("state", sa.String(length=32), nullable=False),
        sa.Column("auto", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("origin", sa.String(length=16), nullable=True),
        _jsonb_list("parts"),
        _jsonb_list("edit_ids"),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("attempt", sa.Integer(), server_default="0", nullable=False),
        _when("next_attempt_at"),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("cost_micro_usd", sa.BigInteger(), server_default="0", nullable=False),
        _uuid("asked_by_user_id", nullable=True),
        _uuid("confirmed_by_user_id", nullable=True),
        _when("proposed_at"),
        _when("confirmed_at"),
        _when("finished_at"),
        sa.CheckConstraint(
            "state IN ({})".format(", ".join(f"'{state}'" for state in STATES)),
            name=op.f("ck_studio_cut_plans_cut_state"),
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_studio_cut_plans_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_studio_cut_plans_workspace_id_workspaces"),
        ),
        sa.ForeignKeyConstraint(
            ["localization_id"],
            ["studio_localizations.id"],
            name=op.f("fk_studio_cut_plans_localization_id_studio_localizations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["edit_id"],
            ["studio_edits.id"],
            name=op.f("fk_studio_cut_plans_edit_id_studio_edits"),
        ),
        sa.ForeignKeyConstraint(
            ["asked_by_user_id"],
            ["users.id"],
            name=op.f("fk_studio_cut_plans_asked_by_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["confirmed_by_user_id"],
            ["users.id"],
            name=op.f("fk_studio_cut_plans_confirmed_by_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_studio_cut_plans")),
        sa.UniqueConstraint(
            "localization_id", "revision", name="uq_studio_cut_plans_localization_revision"
        ),
    )
    op.create_index(op.f("ix_studio_cut_plans_workspace_id"), TABLE, ["workspace_id"])
    op.create_index(op.f("ix_studio_cut_plans_localization_id"), TABLE, ["localization_id"])
    op.create_index(
        "ix_studio_cut_plans_state_next_attempt_at", TABLE, ["state", "next_attempt_at"]
    )


def downgrade() -> None:
    op.drop_index("ix_studio_cut_plans_state_next_attempt_at", table_name=TABLE)
    op.drop_index(op.f("ix_studio_cut_plans_localization_id"), table_name=TABLE)
    op.drop_index(op.f("ix_studio_cut_plans_workspace_id"), table_name=TABLE)
    op.drop_table(TABLE)
