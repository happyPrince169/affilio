"""Reup sources, lineage and usage confirmation (R0A-1)

Revision ID: 0031_reup_lineage
Revises: 0030_studio_workers
Create Date: 2026-12-01 10:00:00 UTC

- `media_assets.source_class`; asset kind and root kind `source` (CHECKs: a source has a class and
  a workspace, nothing else has a class).
- `media_final_sources` (lineage), `media_usage_confirmations` (append-only).
- `media_uploads.source_asset_ids` ([]), source metadata on `studio_assets` (NULL).

Additive: existing rows get NULL or [] and have no lineage, so nothing about them changes. Older
code can run on this schema until a source root or source row exists.

The downgrade removes the confirmation check. So that older code cannot publish what it would
have stopped, every final with lineage goes back to `pending_review` first. It then removes the
source rows and records; no file is touched.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0031_reup_lineage"
down_revision: str | None = "0030_studio_workers"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


ROOT_KINDS = ("original", "proxy", "final", "upload", "thumbnail", "export", "working")
ASSET_KINDS = ("footage", "final", "import")


def _in_list(column: str, values: Sequence[str]) -> str:
    quoted = ", ".join(f"'{v}'" for v in values)
    return f"{column} IN ({quoted})"


def _swap_checks(*, after: bool) -> None:
    for table, name, column, values in (
        ("media_roots", "ck_media_roots_media_root_kind", "kind", ROOT_KINDS),
        ("media_assets", "ck_media_assets_media_asset_kind", "asset_kind", ASSET_KINDS),
    ):
        op.drop_constraint(op.f(name), table, type_="check")
        allowed = (*values, "source") if after else values
        op.create_check_constraint(op.f(name), table, _in_list(column, allowed))


def upgrade() -> None:
    _swap_checks(after=True)
    op.create_table(
        "media_final_sources",
        sa.Column("organization_id", sa.UUID(), nullable=False),
        sa.Column("final_asset_id", sa.UUID(), nullable=False),
        sa.Column("source_asset_id", sa.UUID(), nullable=False),
        sa.Column(
            "method",
            sa.Enum(
                "declared",
                "content_match",
                name="lineage_method",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("recorded_by_user_id", sa.UUID(), nullable=True),
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["final_asset_id"],
            ["media_assets.id"],
            name=op.f("fk_media_final_sources_final_asset_id_media_assets"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_media_final_sources_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["recorded_by_user_id"],
            ["users.id"],
            name=op.f("fk_media_final_sources_recorded_by_user_id_users"),
        ),
        sa.ForeignKeyConstraint(
            ["source_asset_id"],
            ["media_assets.id"],
            name=op.f("fk_media_final_sources_source_asset_id_media_assets"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_media_final_sources")),
        sa.UniqueConstraint(
            "final_asset_id",
            "source_asset_id",
            name=op.f("uq_media_final_sources_final_asset_id_source_asset_id"),
        ),
    )
    op.create_index(
        op.f("ix_media_final_sources_source_asset_id"),
        "media_final_sources",
        ["source_asset_id"],
        unique=False,
    )
    op.create_table(
        "media_usage_confirmations",
        sa.Column("organization_id", sa.UUID(), nullable=False),
        sa.Column("final_asset_id", sa.UUID(), nullable=False),
        sa.Column("lineage_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("sources", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "usage_context",
            sa.Enum(
                "organic_social",
                "paid_ads",
                "client_delivery",
                "other",
                name="usage_context",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("confirmed_by_user_id", sa.UUID(), nullable=False),
        sa.Column(
            "confirmed_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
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
            ["confirmed_by_user_id"],
            ["users.id"],
            name=op.f("fk_media_usage_confirmations_confirmed_by_user_id_users"),
        ),
        sa.ForeignKeyConstraint(
            ["final_asset_id"],
            ["media_assets.id"],
            name=op.f("fk_media_usage_confirmations_final_asset_id_media_assets"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_media_usage_confirmations_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_media_usage_confirmations")),
    )
    op.create_index(
        "ix_media_usage_confirmations_final_lineage",
        "media_usage_confirmations",
        ["final_asset_id", "lineage_fingerprint"],
        unique=False,
    )
    op.add_column(
        "media_assets",
        sa.Column(
            "source_class",
            sa.Enum(
                "owned",
                "seller_provided",
                "client_provided",
                "third_party",
                "unknown",
                name="source_class",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=True,
        ),
    )
    op.add_column(
        "media_uploads",
        sa.Column(
            "source_asset_ids",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
    )
    op.add_column(
        "studio_assets", sa.Column("source_platform", sa.String(length=32), nullable=True)
    )
    op.add_column("studio_assets", sa.Column("source_url", sa.String(length=2048), nullable=True))
    op.add_column(
        "studio_assets", sa.Column("source_video_id", sa.String(length=128), nullable=True)
    )
    op.add_column("studio_assets", sa.Column("creator_id", sa.String(length=128), nullable=True))
    op.add_column("studio_assets", sa.Column("creator_name", sa.String(length=255), nullable=True))
    op.add_column("studio_assets", sa.Column("acquired_on", sa.Date(), nullable=True))
    op.add_column("studio_assets", sa.Column("import_batch", sa.String(length=128), nullable=True))
    op.add_column(
        "studio_assets", sa.Column("classified_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column("studio_assets", sa.Column("classified_by_user_id", sa.UUID(), nullable=True))
    op.add_column(
        "studio_assets",
        sa.Column(
            "classification_origin",
            sa.Enum(
                "import",
                "operator",
                name="classification_origin",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=True,
        ),
    )
    op.create_index(
        op.f("ix_studio_assets_import_batch"), "studio_assets", ["import_batch"], unique=False
    )
    op.create_index(
        "uq_studio_assets_source_content",
        "studio_assets",
        ["workspace_id", "content_hash"],
        unique=True,
        postgresql_where=sa.text("source_platform IS NOT NULL AND content_hash IS NOT NULL"),
    )
    op.create_index(
        "uq_studio_assets_source_video",
        "studio_assets",
        ["workspace_id", "source_platform", "source_video_id"],
        unique=True,
        postgresql_where=sa.text("source_platform IS NOT NULL AND source_video_id IS NOT NULL"),
    )
    op.create_foreign_key(
        op.f("fk_studio_assets_classified_by_user_id_users"),
        "studio_assets",
        "users",
        ["classified_by_user_id"],
        ["id"],
    )
    op.create_check_constraint(
        op.f("ck_media_assets_source_has_class"),
        "media_assets",
        "(asset_kind = 'source') = (source_class IS NOT NULL)",
    )
    op.create_check_constraint(
        op.f("ck_media_assets_source_has_workspace"),
        "media_assets",
        "asset_kind <> 'source' OR workspace_id IS NOT NULL",
    )


def downgrade() -> None:
    op.execute(
        "UPDATE media_assets SET handoff_status = 'pending_review', "
        "handoff_note = 'Reup lineage removed by a downgrade; review again' "
        "WHERE id IN (SELECT final_asset_id FROM media_final_sources)"
    )
    op.drop_constraint(
        op.f("fk_studio_assets_classified_by_user_id_users"), "studio_assets", type_="foreignkey"
    )
    op.drop_index(
        "uq_studio_assets_source_video",
        table_name="studio_assets",
        postgresql_where=sa.text("source_platform IS NOT NULL AND source_video_id IS NOT NULL"),
    )
    op.drop_index(
        "uq_studio_assets_source_content",
        table_name="studio_assets",
        postgresql_where=sa.text("source_platform IS NOT NULL AND content_hash IS NOT NULL"),
    )
    op.drop_index(op.f("ix_studio_assets_import_batch"), table_name="studio_assets")
    op.drop_column("studio_assets", "classification_origin")
    op.drop_column("studio_assets", "classified_by_user_id")
    op.drop_column("studio_assets", "classified_at")
    op.drop_column("studio_assets", "import_batch")
    op.drop_column("studio_assets", "acquired_on")
    op.drop_column("studio_assets", "creator_name")
    op.drop_column("studio_assets", "creator_id")
    op.drop_column("studio_assets", "source_video_id")
    op.drop_column("studio_assets", "source_url")
    op.drop_column("studio_assets", "source_platform")
    op.drop_column("media_uploads", "source_asset_ids")
    op.drop_index(
        "ix_media_usage_confirmations_final_lineage", table_name="media_usage_confirmations"
    )
    op.drop_table("media_usage_confirmations")
    op.drop_index(op.f("ix_media_final_sources_source_asset_id"), table_name="media_final_sources")
    op.drop_table("media_final_sources")
    op.execute(
        "DELETE FROM studio_assets WHERE media_asset_id IN "
        "(SELECT id FROM media_assets WHERE asset_kind = 'source')"
    )
    op.execute("DELETE FROM media_assets WHERE asset_kind = 'source'")
    op.execute("DELETE FROM media_roots WHERE kind = 'source'")
    op.drop_constraint(op.f("ck_media_assets_source_has_class"), "media_assets", type_="check")
    op.drop_constraint(op.f("ck_media_assets_source_has_workspace"), "media_assets", type_="check")
    op.drop_column("media_assets", "source_class")
    _swap_checks(after=False)
