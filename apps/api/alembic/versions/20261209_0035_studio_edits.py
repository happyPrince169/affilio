"""Studio edits: recipes, tracks, the render queue, runs, artifacts (S1.1)

Revision ID: 0035_studio_edits
Revises: 0034_source_categories
Create Date: 2026-12-09 15:40:00 UTC

- `studio_recipes`, `studio_tracks`: immutable, named by content (ADR 0020).
- `studio_edits`: one render of one source, and its place in the queue; `studio_edit_runs`:
  its attempts; `studio_artifacts`: files a stage made in the Studio root.
- `media_assets.ingest_source` accepts `studio`; `media_final_sources.method` accepts `render`.

Additive: five new tables and two wider CHECK constraints (short locks). The downgrade drops the
tables and narrows the constraints again; it refuses while a final rendered by Studio exists,
because the older code cannot read those rows. Rendered files stay on disk either way.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0035_studio_edits"
down_revision: str | None = "0034_source_categories"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CHECKS = (
    (
        "media_assets",
        "ck_media_assets_ingest_source",
        "ingest_source",
        ("scan", "upload"),
        "studio",
    ),
    (
        "media_final_sources",
        "ck_media_final_sources_lineage_method",
        "method",
        ("declared", "content_match"),
        "render",
    ),
)


def _in_list(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def upgrade() -> None:
    op.create_table(
        "studio_recipes",
        sa.Column("organization_id", sa.UUID(), nullable=False),
        sa.Column("recipe_id", sa.String(length=64), nullable=False),
        sa.Column("schema_version", sa.Integer(), nullable=False),
        sa.Column("engine", sa.String(length=64), nullable=False),
        sa.Column("body", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_studio_recipes_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_studio_recipes")),
        sa.UniqueConstraint(
            "organization_id", "recipe_id", name=op.f("uq_studio_recipes_organization_id_recipe_id")
        ),
    )
    op.create_table(
        "studio_artifacts",
        sa.Column("organization_id", sa.UUID(), nullable=False),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.Column(
            "kind",
            sa.Enum(
                "subtitles",
                "render",
                name="artifact_kind",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("input_key", sa.String(length=64), nullable=False),
        sa.Column("relative_path", sa.String(length=1024), nullable=False),
        sa.Column("file_size", sa.BigInteger(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column(
            "meta",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_studio_artifacts_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_studio_artifacts_workspace_id_workspaces"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_studio_artifacts")),
        sa.UniqueConstraint(
            "workspace_id",
            "kind",
            "input_key",
            name=op.f("uq_studio_artifacts_workspace_id_kind_input_key"),
        ),
    )
    op.create_table(
        "studio_tracks",
        sa.Column("organization_id", sa.UUID(), nullable=False),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.Column(
            "kind",
            sa.Enum(
                "subtitle", name="track_kind", native_enum=False, create_constraint=True, length=32
            ),
            nullable=False,
        ),
        sa.Column("language", sa.String(length=35), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("body", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_studio_tracks_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_studio_tracks_workspace_id_workspaces"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_studio_tracks")),
        sa.UniqueConstraint(
            "workspace_id",
            "kind",
            "content_hash",
            name=op.f("uq_studio_tracks_workspace_id_kind_content_hash"),
        ),
    )
    op.create_table(
        "studio_edits",
        sa.Column("source_asset_id", sa.UUID(), nullable=False),
        sa.Column("recipe_row_id", sa.UUID(), nullable=False),
        sa.Column("subtitle_track_id", sa.UUID(), nullable=True),
        sa.Column(
            "origin",
            sa.Enum(
                "manual",
                "auto",
                name="edit_origin",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("request_key", sa.String(length=128), nullable=False),
        sa.Column("requested_by_user_id", sa.UUID(), nullable=True),
        sa.Column(
            "status",
            sa.Enum(
                "queued",
                "running",
                "succeeded",
                "failed",
                "cancelled",
                name="edit_status",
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
                "planned",
                "rendered",
                "checked",
                "registered",
                name="edit_stage",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("progress", sa.Integer(), server_default="0", nullable=False),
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
        sa.Column("final_asset_id", sa.UUID(), nullable=True),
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
        sa.CheckConstraint(
            "progress >= 0 AND progress <= 100", name=op.f("ck_studio_edits_progress_is_percent")
        ),
        sa.ForeignKeyConstraint(
            ["final_asset_id"],
            ["media_assets.id"],
            name=op.f("fk_studio_edits_final_asset_id_media_assets"),
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_studio_edits_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["recipe_row_id"],
            ["studio_recipes.id"],
            name=op.f("fk_studio_edits_recipe_row_id_studio_recipes"),
        ),
        sa.ForeignKeyConstraint(
            ["requested_by_user_id"],
            ["users.id"],
            name=op.f("fk_studio_edits_requested_by_user_id_users"),
        ),
        sa.ForeignKeyConstraint(
            ["source_asset_id"],
            ["studio_assets.id"],
            name=op.f("fk_studio_edits_source_asset_id_studio_assets"),
        ),
        sa.ForeignKeyConstraint(
            ["subtitle_track_id"],
            ["studio_tracks.id"],
            name=op.f("fk_studio_edits_subtitle_track_id_studio_tracks"),
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_studio_edits_workspace_id_workspaces"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_studio_edits")),
        sa.UniqueConstraint(
            "organization_id",
            "request_key",
            name=op.f("uq_studio_edits_organization_id_request_key"),
        ),
    )
    op.create_index(
        op.f("ix_studio_edits_final_asset_id"), "studio_edits", ["final_asset_id"], unique=False
    )
    op.create_index(
        op.f("ix_studio_edits_source_asset_id"), "studio_edits", ["source_asset_id"], unique=False
    )
    op.create_index(
        "ix_studio_edits_status_next_attempt_at",
        "studio_edits",
        ["status", "next_attempt_at"],
        unique=False,
    )
    op.create_index(
        "ix_studio_edits_workspace_created",
        "studio_edits",
        ["workspace_id", "created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_studio_edits_workspace_id"), "studio_edits", ["workspace_id"], unique=False
    )
    op.create_table(
        "studio_edit_runs",
        sa.Column("organization_id", sa.UUID(), nullable=False),
        sa.Column("edit_id", sa.UUID(), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("worker_host", sa.String(length=120), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("outcome", sa.String(length=16), nullable=False),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("run_seconds", sa.Float(), nullable=False),
        sa.Column(
            "stats",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["edit_id"],
            ["studio_edits.id"],
            name=op.f("fk_studio_edit_runs_edit_id_studio_edits"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_studio_edit_runs_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_studio_edit_runs")),
    )
    op.create_index(
        op.f("ix_studio_edit_runs_edit_id"), "studio_edit_runs", ["edit_id"], unique=False
    )
    op.create_index(
        "ix_studio_edit_runs_organization_finished",
        "studio_edit_runs",
        ["organization_id", "finished_at"],
        unique=False,
    )
    for table, name, column, values, added in CHECKS:
        op.drop_constraint(op.f(name), table, type_="check")
        op.create_check_constraint(op.f(name), table, _in_list(column, (*values, added)))


def downgrade() -> None:
    bind = op.get_bind()
    for table, _name, column, _values, added in CHECKS:
        if bind.execute(
            sa.text(f"SELECT 1 FROM {table} WHERE {column} = :v LIMIT 1"),  # noqa: S608
            {"v": added},
        ).first():
            raise RuntimeError(
                f"{table}.{column} still holds '{added}' rows (finals rendered by Studio): "
                "remove or reassign them before downgrading"
            )
    for table, name, column, values, _added in CHECKS:
        op.drop_constraint(op.f(name), table, type_="check")
        op.create_check_constraint(op.f(name), table, _in_list(column, values))
    op.drop_index("ix_studio_edit_runs_organization_finished", table_name="studio_edit_runs")
    op.drop_index(op.f("ix_studio_edit_runs_edit_id"), table_name="studio_edit_runs")
    op.drop_table("studio_edit_runs")
    op.drop_index(op.f("ix_studio_edits_workspace_id"), table_name="studio_edits")
    op.drop_index("ix_studio_edits_workspace_created", table_name="studio_edits")
    op.drop_index("ix_studio_edits_status_next_attempt_at", table_name="studio_edits")
    op.drop_index(op.f("ix_studio_edits_source_asset_id"), table_name="studio_edits")
    op.drop_index(op.f("ix_studio_edits_final_asset_id"), table_name="studio_edits")
    op.drop_table("studio_edits")
    op.drop_table("studio_tracks")
    op.drop_table("studio_artifacts")
    op.drop_table("studio_recipes")
