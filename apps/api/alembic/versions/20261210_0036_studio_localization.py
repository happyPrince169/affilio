"""Studio localization: requests, provider calls, voice tracks (S1.2)

Revision ID: 0036_studio_localization
Revises: 0035_studio_edits
Create Date: 2026-12-10 02:30:00 UTC

- `studio_localizations`: one Vietnamese version of one source per policy, and its queue.
- `studio_provider_calls`: every request to a provider, written before it is made.
- `studio_edits.voice_artifact_id`: the voice track of a version 2 recipe.
- `studio_artifacts.kind` accepts transcript, script, voice_line, voice_track.
- `organizations.auto_localization_enabled`: the organization's switch, off (ADR 0021).

Additive: two new tables, two nullable or defaulted columns, one wider CHECK. The downgrade
drops them and removes the artifact rows of the new kinds (their files stay in the Studio
folder); it refuses while an edit still uses a voice track.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0036_studio_localization"
down_revision: str | None = "0035_studio_edits"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

KIND = "ck_studio_artifacts_artifact_kind"
OLD_KINDS = ("subtitles", "render")
NEW_KINDS = ("transcript", "script", "voice_line", "voice_track")


def _kinds(values: tuple[str, ...]) -> str:
    return f"kind IN ({', '.join(repr(v) for v in values)})"


def upgrade() -> None:
    op.create_table(
        "studio_localizations",
        sa.Column("source_asset_id", sa.UUID(), nullable=False),
        sa.Column("policy_version", sa.Integer(), nullable=False),
        sa.Column(
            "state",
            sa.Enum(
                "waiting",
                "processing",
                "ready",
                "needs_attention",
                "failed",
                "cancelled",
                name="localization_state",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column(
            "stage",
            sa.Enum(
                "queued",
                "prepared",
                "transcribed",
                "scripted",
                "voiced",
                "mixed",
                "requested",
                name="localization_stage",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("reason", sa.String(length=64), nullable=True),
        sa.Column(
            "notes",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "cancel_requested", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("max_attempts", sa.Integer(), nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "queued_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column("worker_id", sa.String(length=120), nullable=True),
        sa.Column("worker_host", sa.String(length=120), nullable=True),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column(
            "stats",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("cost_micro_usd", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("edit_id", sa.UUID(), nullable=True),
        sa.Column("organization_id", sa.UUID(), nullable=False),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["edit_id"],
            ["studio_edits.id"],
            name=op.f("fk_studio_localizations_edit_id_studio_edits"),
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_studio_localizations_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["source_asset_id"],
            ["studio_assets.id"],
            name=op.f("fk_studio_localizations_source_asset_id_studio_assets"),
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_studio_localizations_workspace_id_workspaces"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_studio_localizations")),
        sa.UniqueConstraint(
            "source_asset_id",
            "policy_version",
            name=op.f("uq_studio_localizations_source_asset_id_policy_version"),
        ),
    )
    op.create_index(
        op.f("ix_studio_localizations_edit_id"), "studio_localizations", ["edit_id"], unique=False
    )
    op.create_index(
        op.f("ix_studio_localizations_source_asset_id"),
        "studio_localizations",
        ["source_asset_id"],
        unique=False,
    )
    op.create_index(
        "ix_studio_localizations_state_next_attempt_at",
        "studio_localizations",
        ["state", "next_attempt_at"],
        unique=False,
    )
    op.create_index(
        "ix_studio_localizations_workspace_created",
        "studio_localizations",
        ["workspace_id", "created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_studio_localizations_workspace_id"),
        "studio_localizations",
        ["workspace_id"],
        unique=False,
    )
    op.create_table(
        "studio_provider_calls",
        sa.Column("organization_id", sa.UUID(), nullable=False),
        sa.Column("localization_id", sa.UUID(), nullable=False),
        sa.Column("stage", sa.String(length=32), nullable=False),
        sa.Column("provider", sa.String(length=64), nullable=False),
        sa.Column("model", sa.String(length=128), nullable=False),
        sa.Column("input_key", sa.String(length=64), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "started",
                "succeeded",
                "failed",
                name="provider_call_status",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column(
            "units",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("cost_micro_usd", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["localization_id"],
            ["studio_localizations.id"],
            name=op.f("fk_studio_provider_calls_localization_id_studio_localizations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_studio_provider_calls_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_studio_provider_calls")),
    )
    op.create_index(
        "ix_studio_provider_calls_localization",
        "studio_provider_calls",
        ["localization_id"],
        unique=False,
    )
    op.add_column(
        "organizations",
        sa.Column(
            "auto_localization_enabled",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
    )
    op.add_column("studio_edits", sa.Column("voice_artifact_id", sa.UUID(), nullable=True))
    op.create_foreign_key(
        op.f("fk_studio_edits_voice_artifact_id_studio_artifacts"),
        "studio_edits",
        "studio_artifacts",
        ["voice_artifact_id"],
        ["id"],
    )
    op.drop_constraint(op.f(KIND), "studio_artifacts", type_="check")
    op.create_check_constraint(op.f(KIND), "studio_artifacts", _kinds(OLD_KINDS + NEW_KINDS))


def downgrade() -> None:
    bind = op.get_bind()
    if bind.execute(
        sa.text("SELECT 1 FROM studio_edits WHERE voice_artifact_id IS NOT NULL LIMIT 1")
    ).first():
        raise RuntimeError(
            "an edit still uses a voice track: remove those edits before downgrading"
        )
    op.execute(
        sa.text("DELETE FROM studio_artifacts WHERE kind = ANY(:kinds)").bindparams(
            kinds=list(NEW_KINDS)
        )
    )
    op.drop_constraint(op.f(KIND), "studio_artifacts", type_="check")
    op.create_check_constraint(op.f(KIND), "studio_artifacts", _kinds(OLD_KINDS))
    op.drop_constraint(
        op.f("fk_studio_edits_voice_artifact_id_studio_artifacts"),
        "studio_edits",
        type_="foreignkey",
    )
    op.drop_column("studio_edits", "voice_artifact_id")
    op.drop_column("organizations", "auto_localization_enabled")
    op.drop_index("ix_studio_provider_calls_localization", table_name="studio_provider_calls")
    op.drop_table("studio_provider_calls")
    op.drop_index(op.f("ix_studio_localizations_workspace_id"), table_name="studio_localizations")
    op.drop_index("ix_studio_localizations_workspace_created", table_name="studio_localizations")
    op.drop_index(
        "ix_studio_localizations_state_next_attempt_at", table_name="studio_localizations"
    )
    op.drop_index(
        op.f("ix_studio_localizations_source_asset_id"), table_name="studio_localizations"
    )
    op.drop_index(op.f("ix_studio_localizations_edit_id"), table_name="studio_localizations")
    op.drop_table("studio_localizations")
