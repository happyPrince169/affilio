"""AFFILIO Studio foundation (F0)

Revision ID: 0028_studio_foundation
Revises: 0027_ai_captions_horizon
Create Date: 2026-12-01 05:30:00 UTC

- `workspaces`, `workspace_members`; `media_assets.workspace_id` (NULL: ordinary footage).
- `studio_*`: projects, shoots, looks (+ products), assets, ingest jobs, takes, shots, rights,
  reuses, baselines.
- New CHECK values: media root kind and file kind `working`, asset kind `import`.

Additive: no existing row changes. Code older than this revision keeps running against the new
schema as long as no Studio row was written (it does not know the new values). The downgrade
drops Studio's tables and the rows it alone created (working-copy and import rows); no file is
touched. It also drops workspace ownership, so footage of a client workspace becomes visible in
the ordinary library again: move that footage out of the originals root first.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0028_studio_foundation"
down_revision: str | None = "0027_ai_captions_horizon"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


ROOT_KINDS = ("original", "proxy", "final", "upload", "thumbnail", "export")
VARIANT_KINDS = ("original", "proxy", "final", "thumbnail", "export")
ASSET_KINDS = ("footage", "final")


def _swap_check(table: str, name: str, column: str, values: Sequence[str]) -> None:
    quoted = ", ".join(f"'{v}'" for v in values)
    op.drop_constraint(op.f(name), table, type_="check")
    op.create_check_constraint(op.f(name), table, f"{column} IN ({quoted})")


def _swap_checks(*, after: bool) -> None:
    _swap_check(
        "media_roots",
        "ck_media_roots_media_root_kind",
        "kind",
        (*ROOT_KINDS, "working") if after else ROOT_KINDS,
    )
    _swap_check(
        "media_file_variants",
        "ck_media_file_variants_media_variant_kind",
        "kind",
        (*VARIANT_KINDS, "working") if after else VARIANT_KINDS,
    )
    _swap_check(
        "media_assets",
        "ck_media_assets_media_asset_kind",
        "asset_kind",
        (*ASSET_KINDS, "import") if after else ASSET_KINDS,
    )


def upgrade() -> None:
    _swap_checks(after=True)
    op.create_table(
        "workspaces",
        sa.Column("organization_id", sa.UUID(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column(
            "type",
            sa.Enum(
                "internal",
                "client",
                name="workspace_type",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("source_prefix", sa.String(length=512), nullable=True),
        sa.Column(
            "brand_kit",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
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
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_workspaces_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_workspaces")),
        sa.UniqueConstraint(
            "organization_id", "name", name=op.f("uq_workspaces_organization_id_name")
        ),
        sa.UniqueConstraint(
            "organization_id",
            "source_prefix",
            name=op.f("uq_workspaces_organization_id_source_prefix"),
        ),
    )
    op.create_table(
        "studio_projects",
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column(
            "production_mode",
            sa.Enum(
                "montage",
                "dialogue",
                "mixed",
                name="production_mode",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.Enum(
                "planned",
                "active",
                "completed",
                "archived",
                name="project_status",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("notes", sa.Text(), nullable=True),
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
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_studio_projects_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_studio_projects_workspace_id_workspaces"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_studio_projects")),
        sa.UniqueConstraint(
            "workspace_id", "name", name=op.f("uq_studio_projects_workspace_id_name")
        ),
    )
    op.create_index(
        op.f("ix_studio_projects_workspace_id"), "studio_projects", ["workspace_id"], unique=False
    )
    op.create_table(
        "workspace_members",
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_workspace_members_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_workspace_members_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_workspace_members")),
        sa.UniqueConstraint(
            "workspace_id", "user_id", name=op.f("uq_workspace_members_workspace_id_user_id")
        ),
    )
    op.create_table(
        "studio_asset_rights",
        sa.Column("media_asset_id", sa.UUID(), nullable=True),
        sa.Column(
            "subject_type",
            sa.Enum(
                "footage",
                "actor",
                "music",
                "font",
                "logo",
                "other",
                name="rights_subject",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("subject_label", sa.String(length=200), nullable=False),
        sa.Column(
            "usage_scope",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "permissions",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "allowed_workspace_ids",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("restrictions", sa.Text(), nullable=True),
        sa.Column("retention_date", sa.Date(), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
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
            ["media_asset_id"],
            ["media_assets.id"],
            name=op.f("fk_studio_asset_rights_media_asset_id_media_assets"),
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_studio_asset_rights_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_studio_asset_rights_workspace_id_workspaces"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_studio_asset_rights")),
    )
    op.create_index(
        op.f("ix_studio_asset_rights_media_asset_id"),
        "studio_asset_rights",
        ["media_asset_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_studio_asset_rights_workspace_id"),
        "studio_asset_rights",
        ["workspace_id"],
        unique=False,
    )
    op.create_table(
        "studio_baselines",
        sa.Column("project_id", sa.UUID(), nullable=True),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column(
            "video_type",
            sa.Enum(
                "montage",
                "dialogue",
                "mixed",
                name="video_type",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("manual_editing_minutes", sa.Integer(), nullable=False),
        sa.Column("final_duration_seconds", sa.Float(), nullable=False),
        sa.Column("source_clip_count", sa.Integer(), nullable=False),
        sa.Column("revisions", sa.Integer(), nullable=False),
        sa.Column("production_cost", sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column("currency", sa.String(length=3), nullable=True),
        sa.Column("recorded_on", sa.Date(), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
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
            "manual_editing_minutes >= 0 AND final_duration_seconds > 0 AND source_clip_count >= 0 AND revisions >= 0",
            name=op.f("ck_studio_baselines_values_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_studio_baselines_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["studio_projects.id"],
            name=op.f("fk_studio_baselines_project_id_studio_projects"),
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_studio_baselines_workspace_id_workspaces"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_studio_baselines")),
    )
    op.create_index(
        op.f("ix_studio_baselines_workspace_id"), "studio_baselines", ["workspace_id"], unique=False
    )
    op.create_table(
        "studio_shoots",
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("shoot_date", sa.Date(), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column(
            "meta",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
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
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_studio_shoots_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["studio_projects.id"],
            name=op.f("fk_studio_shoots_project_id_studio_projects"),
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_studio_shoots_workspace_id_workspaces"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_studio_shoots")),
    )
    op.create_index(
        op.f("ix_studio_shoots_project_id"), "studio_shoots", ["project_id"], unique=False
    )
    op.create_index(
        op.f("ix_studio_shoots_workspace_id"), "studio_shoots", ["workspace_id"], unique=False
    )
    op.create_table(
        "studio_asset_reuses",
        sa.Column("organization_id", sa.UUID(), nullable=False),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("media_asset_id", sa.UUID(), nullable=False),
        sa.Column("rights_id", sa.UUID(), nullable=False),
        sa.Column("usage", sa.String(length=32), nullable=False),
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["media_asset_id"],
            ["media_assets.id"],
            name=op.f("fk_studio_asset_reuses_media_asset_id_media_assets"),
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_studio_asset_reuses_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["studio_projects.id"],
            name=op.f("fk_studio_asset_reuses_project_id_studio_projects"),
        ),
        sa.ForeignKeyConstraint(
            ["rights_id"],
            ["studio_asset_rights.id"],
            name=op.f("fk_studio_asset_reuses_rights_id_studio_asset_rights"),
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_studio_asset_reuses_workspace_id_workspaces"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_studio_asset_reuses")),
        sa.UniqueConstraint(
            "project_id",
            "media_asset_id",
            name=op.f("uq_studio_asset_reuses_project_id_media_asset_id"),
        ),
    )
    op.create_index(
        op.f("ix_studio_asset_reuses_media_asset_id"),
        "studio_asset_reuses",
        ["media_asset_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_studio_asset_reuses_workspace_id"),
        "studio_asset_reuses",
        ["workspace_id"],
        unique=False,
    )
    op.create_table(
        "studio_assets",
        sa.Column("media_asset_id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=True),
        sa.Column("shoot_id", sa.UUID(), nullable=True),
        sa.Column(
            "source_type",
            sa.Enum(
                "real",
                "ai_generated",
                "imported",
                name="source_type",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column(
            "media_type",
            sa.Enum(
                "video",
                "image",
                "audio",
                name="media_type",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("provenance", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("retention_date", sa.Date(), nullable=True),
        sa.Column(
            "processing_status",
            sa.Enum(
                "queued",
                "processing",
                "needs_review",
                "ready",
                "failed",
                name="processing_status",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("processing_error", sa.Text(), nullable=True),
        sa.Column(
            "identification",
            sa.Enum(
                "unidentified",
                "qr",
                "manual",
                "not_required",
                name="identification",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column(
            "review_notes",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("recorded_at_source", sa.String(length=16), nullable=True),
        sa.Column("content_hash", sa.String(length=64), nullable=True),
        sa.Column(
            "analysis",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("frame_map", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("fps_num", sa.Integer(), nullable=True),
        sa.Column("fps_den", sa.Integer(), nullable=True),
        sa.Column("frame_count", sa.Integer(), nullable=True),
        sa.Column(
            "proxy_state",
            sa.Enum(
                "unknown",
                "missing",
                "matched",
                "mismatch",
                name="proxy_state",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("notes", sa.Text(), nullable=True),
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
            ["media_asset_id"],
            ["media_assets.id"],
            name=op.f("fk_studio_assets_media_asset_id_media_assets"),
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_studio_assets_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["studio_projects.id"],
            name=op.f("fk_studio_assets_project_id_studio_projects"),
        ),
        sa.ForeignKeyConstraint(
            ["shoot_id"], ["studio_shoots.id"], name=op.f("fk_studio_assets_shoot_id_studio_shoots")
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_studio_assets_workspace_id_workspaces"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_studio_assets")),
        sa.UniqueConstraint("media_asset_id", name=op.f("uq_studio_assets_media_asset_id")),
    )
    op.create_index(
        op.f("ix_studio_assets_project_id"), "studio_assets", ["project_id"], unique=False
    )
    op.create_index(op.f("ix_studio_assets_shoot_id"), "studio_assets", ["shoot_id"], unique=False)
    op.create_index(
        op.f("ix_studio_assets_workspace_id"), "studio_assets", ["workspace_id"], unique=False
    )
    op.create_index(
        "ix_studio_assets_workspace_status",
        "studio_assets",
        ["workspace_id", "processing_status"],
        unique=False,
    )
    op.create_table(
        "studio_looks",
        sa.Column("shoot_id", sa.UUID(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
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
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_studio_looks_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["shoot_id"], ["studio_shoots.id"], name=op.f("fk_studio_looks_shoot_id_studio_shoots")
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_studio_looks_workspace_id_workspaces"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_studio_looks")),
    )
    op.create_index(op.f("ix_studio_looks_shoot_id"), "studio_looks", ["shoot_id"], unique=False)
    op.create_index(
        op.f("ix_studio_looks_workspace_id"), "studio_looks", ["workspace_id"], unique=False
    )
    op.create_table(
        "studio_ingest_jobs",
        sa.Column("organization_id", sa.UUID(), nullable=False),
        sa.Column("studio_asset_id", sa.UUID(), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "queued",
                "running",
                "succeeded",
                "failed",
                name="ingest_job_status",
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
                "fingerprinted",
                "analyzed",
                "working_copy",
                "shots",
                "done",
                name="ingest_stage",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("max_attempts", sa.Integer(), nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("worker_id", sa.String(length=120), nullable=True),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("source", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column(
            "stats",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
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
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_studio_ingest_jobs_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["studio_asset_id"],
            ["studio_assets.id"],
            name=op.f("fk_studio_ingest_jobs_studio_asset_id_studio_assets"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_studio_ingest_jobs")),
        sa.UniqueConstraint("studio_asset_id", name=op.f("uq_studio_ingest_jobs_studio_asset_id")),
    )
    op.create_index(
        "ix_studio_ingest_jobs_status_next_attempt_at",
        "studio_ingest_jobs",
        ["status", "next_attempt_at"],
        unique=False,
    )
    op.create_table(
        "studio_look_products",
        sa.Column("look_id", sa.UUID(), nullable=False),
        sa.Column("product_id", sa.UUID(), nullable=True),
        sa.Column("sku_label", sa.String(length=120), nullable=True),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "product_id IS NOT NULL OR sku_label IS NOT NULL",
            name=op.f("ck_studio_look_products_has_reference"),
        ),
        sa.ForeignKeyConstraint(
            ["look_id"],
            ["studio_looks.id"],
            name=op.f("fk_studio_look_products_look_id_studio_looks"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["product_id"],
            ["products.id"],
            name=op.f("fk_studio_look_products_product_id_products"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_studio_look_products")),
        sa.UniqueConstraint(
            "look_id", "position", name=op.f("uq_studio_look_products_look_id_position")
        ),
    )
    op.create_index(
        op.f("ix_studio_look_products_product_id"),
        "studio_look_products",
        ["product_id"],
        unique=False,
    )
    op.create_table(
        "studio_takes",
        sa.Column("studio_asset_id", sa.UUID(), nullable=False),
        sa.Column("shoot_id", sa.UUID(), nullable=False),
        sa.Column("look_id", sa.UUID(), nullable=True),
        sa.Column("take_order", sa.Integer(), nullable=False),
        sa.Column("order_source", sa.String(length=16), nullable=False),
        sa.Column("in_frame", sa.Integer(), nullable=False),
        sa.Column("out_frame", sa.Integer(), nullable=False),
        sa.Column("source_start_seconds", sa.Float(), nullable=False),
        sa.Column("source_end_seconds", sa.Float(), nullable=False),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "identification",
            sa.Enum(
                "unidentified",
                "qr",
                "manual",
                "not_required",
                name="identification",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("slate_payload", sa.String(length=128), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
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
            "in_frame >= 0 AND out_frame > in_frame", name=op.f("ck_studio_takes_frames_ordered")
        ),
        sa.ForeignKeyConstraint(
            ["look_id"], ["studio_looks.id"], name=op.f("fk_studio_takes_look_id_studio_looks")
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_studio_takes_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["shoot_id"], ["studio_shoots.id"], name=op.f("fk_studio_takes_shoot_id_studio_shoots")
        ),
        sa.ForeignKeyConstraint(
            ["studio_asset_id"],
            ["studio_assets.id"],
            name=op.f("fk_studio_takes_studio_asset_id_studio_assets"),
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_studio_takes_workspace_id_workspaces"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_studio_takes")),
    )
    op.create_index(op.f("ix_studio_takes_look_id"), "studio_takes", ["look_id"], unique=False)
    op.create_index(op.f("ix_studio_takes_shoot_id"), "studio_takes", ["shoot_id"], unique=False)
    op.create_index(
        op.f("ix_studio_takes_studio_asset_id"), "studio_takes", ["studio_asset_id"], unique=False
    )
    op.create_index(
        op.f("ix_studio_takes_workspace_id"), "studio_takes", ["workspace_id"], unique=False
    )
    op.create_table(
        "studio_shots",
        sa.Column("studio_asset_id", sa.UUID(), nullable=False),
        sa.Column("take_id", sa.UUID(), nullable=True),
        sa.Column("look_id", sa.UUID(), nullable=True),
        sa.Column("in_frame", sa.Integer(), nullable=False),
        sa.Column("out_frame", sa.Integer(), nullable=False),
        sa.Column("source_in_frame", sa.Integer(), nullable=False),
        sa.Column("source_out_frame", sa.Integer(), nullable=False),
        sa.Column("in_seconds", sa.Float(), nullable=False),
        sa.Column("out_seconds", sa.Float(), nullable=False),
        sa.Column(
            "origin",
            sa.Enum(
                "auto",
                "manual",
                name="shot_origin",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("is_slate", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("label", sa.String(length=200), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column(
            "meta",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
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
            "in_frame >= 0 AND out_frame > in_frame", name=op.f("ck_studio_shots_frames_ordered")
        ),
        sa.ForeignKeyConstraint(
            ["look_id"], ["studio_looks.id"], name=op.f("fk_studio_shots_look_id_studio_looks")
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_studio_shots_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["studio_asset_id"],
            ["studio_assets.id"],
            name=op.f("fk_studio_shots_studio_asset_id_studio_assets"),
        ),
        sa.ForeignKeyConstraint(
            ["take_id"],
            ["studio_takes.id"],
            name=op.f("fk_studio_shots_take_id_studio_takes"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_studio_shots_workspace_id_workspaces"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_studio_shots")),
    )
    op.create_index(
        "ix_studio_shots_asset_in_frame",
        "studio_shots",
        ["studio_asset_id", "in_frame"],
        unique=False,
    )
    op.create_index(op.f("ix_studio_shots_look_id"), "studio_shots", ["look_id"], unique=False)
    op.create_index(op.f("ix_studio_shots_take_id"), "studio_shots", ["take_id"], unique=False)
    op.create_index(
        op.f("ix_studio_shots_workspace_id"), "studio_shots", ["workspace_id"], unique=False
    )
    op.add_column("media_assets", sa.Column("workspace_id", sa.UUID(), nullable=True))
    op.create_index(
        op.f("ix_media_assets_workspace_id"), "media_assets", ["workspace_id"], unique=False
    )
    op.create_foreign_key(
        op.f("fk_media_assets_workspace_id_workspaces"),
        "media_assets",
        "workspaces",
        ["workspace_id"],
        ["id"],
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_studio_shots_workspace_id"), table_name="studio_shots")
    op.drop_index(op.f("ix_studio_shots_take_id"), table_name="studio_shots")
    op.drop_index(op.f("ix_studio_shots_look_id"), table_name="studio_shots")
    op.drop_index("ix_studio_shots_asset_in_frame", table_name="studio_shots")
    op.drop_table("studio_shots")
    op.drop_index(op.f("ix_studio_takes_workspace_id"), table_name="studio_takes")
    op.drop_index(op.f("ix_studio_takes_studio_asset_id"), table_name="studio_takes")
    op.drop_index(op.f("ix_studio_takes_shoot_id"), table_name="studio_takes")
    op.drop_index(op.f("ix_studio_takes_look_id"), table_name="studio_takes")
    op.drop_table("studio_takes")
    op.drop_index(op.f("ix_studio_look_products_product_id"), table_name="studio_look_products")
    op.drop_table("studio_look_products")
    op.drop_index("ix_studio_ingest_jobs_status_next_attempt_at", table_name="studio_ingest_jobs")
    op.drop_table("studio_ingest_jobs")
    op.drop_index(op.f("ix_studio_looks_workspace_id"), table_name="studio_looks")
    op.drop_index(op.f("ix_studio_looks_shoot_id"), table_name="studio_looks")
    op.drop_table("studio_looks")
    op.drop_index("ix_studio_assets_workspace_status", table_name="studio_assets")
    op.drop_index(op.f("ix_studio_assets_workspace_id"), table_name="studio_assets")
    op.drop_index(op.f("ix_studio_assets_shoot_id"), table_name="studio_assets")
    op.drop_index(op.f("ix_studio_assets_project_id"), table_name="studio_assets")
    op.drop_table("studio_assets")
    op.drop_index(op.f("ix_studio_asset_reuses_workspace_id"), table_name="studio_asset_reuses")
    op.drop_index(op.f("ix_studio_asset_reuses_media_asset_id"), table_name="studio_asset_reuses")
    op.drop_table("studio_asset_reuses")
    op.drop_index(op.f("ix_studio_shoots_workspace_id"), table_name="studio_shoots")
    op.drop_index(op.f("ix_studio_shoots_project_id"), table_name="studio_shoots")
    op.drop_table("studio_shoots")
    op.drop_index(op.f("ix_studio_baselines_workspace_id"), table_name="studio_baselines")
    op.drop_table("studio_baselines")
    op.drop_index(op.f("ix_studio_asset_rights_workspace_id"), table_name="studio_asset_rights")
    op.drop_index(op.f("ix_studio_asset_rights_media_asset_id"), table_name="studio_asset_rights")
    op.drop_table("studio_asset_rights")
    op.drop_table("workspace_members")
    op.drop_index(op.f("ix_studio_projects_workspace_id"), table_name="studio_projects")
    op.drop_table("studio_projects")
    op.drop_constraint(
        op.f("fk_media_assets_workspace_id_workspaces"), "media_assets", type_="foreignkey"
    )
    op.drop_index(op.f("ix_media_assets_workspace_id"), table_name="media_assets")
    op.drop_column("media_assets", "workspace_id")
    op.drop_table("workspaces")
    op.execute("DELETE FROM media_assets WHERE asset_kind = 'import'")
    op.execute("DELETE FROM media_file_variants WHERE kind = 'working'")
    op.execute("DELETE FROM media_roots WHERE kind = 'working'")
    _swap_checks(after=False)
