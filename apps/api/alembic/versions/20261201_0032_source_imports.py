"""Reup source imports use the upload engine (R0B)

Revision ID: 0032_source_imports
Revises: 0031_reup_lineage
Create Date: 2026-12-01 15:00:00 UTC

`media_uploads`: `purpose` (final), `workspace_id`, `source_item`, `dedupe_scope` (NULL). The taxonomy
columns become nullable but stay required for finals (CHECK). Identical finals are compared inside
one scope, identical sources inside one workspace.

No existing row changes except `dedupe_scope` of finals that belong to a client workspace. The
downgrade removes the records of source imports (files and registered sources stay) and marks a
final stored in two scopes as a duplicate in all but the first.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0032_source_imports"
down_revision: str | None = "0031_reup_lineage"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "media_uploads",
        sa.Column(
            "purpose",
            sa.Enum(
                "final",
                "source",
                name="upload_purpose",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            server_default=sa.text("'final'"),
            nullable=False,
        ),
    )
    op.add_column("media_uploads", sa.Column("workspace_id", sa.UUID(), nullable=True))
    op.add_column(
        "media_uploads",
        sa.Column("source_item", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column("media_uploads", sa.Column("dedupe_scope", sa.UUID(), nullable=True))
    op.alter_column(
        "media_uploads", "production_owner_category_id", existing_type=sa.UUID(), nullable=True
    )
    op.alter_column(
        "media_uploads",
        "production_owner_name",
        existing_type=sa.VARCHAR(length=120),
        nullable=True,
    )
    op.alter_column("media_uploads", "product_category_id", existing_type=sa.UUID(), nullable=True)
    op.alter_column("media_uploads", "content_type_id", existing_type=sa.UUID(), nullable=True)
    op.create_check_constraint(
        op.f("ck_media_uploads_purpose_fields"),
        "media_uploads",
        "(purpose = 'final' AND production_owner_category_id IS NOT NULL "
        "AND production_owner_name IS NOT NULL AND product_category_id IS NOT NULL "
        "AND content_type_id IS NOT NULL) "
        "OR (purpose = 'source' AND workspace_id IS NOT NULL AND source_item IS NOT NULL)",
    )
    op.execute(
        "UPDATE media_uploads u SET dedupe_scope = a.workspace_id FROM media_assets a "
        "JOIN workspaces w ON w.id = a.workspace_id "
        "WHERE u.media_asset_id = a.id AND w.type = 'client'"
    )
    op.drop_index(
        op.f("uq_media_uploads_org_verified_sha256_finalized"),
        table_name="media_uploads",
        postgresql_where=sa.text("status IN ('finalizing', 'completed')"),
    )
    op.create_index(
        "uq_media_uploads_org_verified_sha256_finalized",
        "media_uploads",
        ["organization_id", "dedupe_scope", "verified_sha256"],
        unique=True,
        postgresql_where=sa.text("status IN ('finalizing', 'completed') AND purpose = 'final'"),
        postgresql_nulls_not_distinct=True,
    )
    op.create_index(
        "ix_media_uploads_workspace_created",
        "media_uploads",
        ["workspace_id", "created_at"],
        unique=False,
    )
    op.create_index(
        "uq_media_uploads_source_sha256_finalized",
        "media_uploads",
        ["workspace_id", "verified_sha256"],
        unique=True,
        postgresql_where=sa.text("status IN ('finalizing', 'completed') AND purpose = 'source'"),
    )
    op.create_foreign_key(
        op.f("fk_media_uploads_workspace_id_workspaces"),
        "media_uploads",
        "workspaces",
        ["workspace_id"],
        ["id"],
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_media_uploads_purpose_fields"), "media_uploads", type_="check")
    op.execute("DELETE FROM media_uploads WHERE purpose = 'source'")
    op.drop_constraint(
        op.f("fk_media_uploads_workspace_id_workspaces"), "media_uploads", type_="foreignkey"
    )
    op.drop_index(
        "uq_media_uploads_source_sha256_finalized",
        table_name="media_uploads",
        postgresql_where=sa.text("status IN ('finalizing', 'completed') AND purpose = 'source'"),
    )
    op.drop_index("ix_media_uploads_workspace_created", table_name="media_uploads")
    op.drop_index(
        "uq_media_uploads_org_verified_sha256_finalized",
        table_name="media_uploads",
        postgresql_where=sa.text("status IN ('finalizing', 'completed') AND purpose = 'final'"),
        postgresql_nulls_not_distinct=True,
    )
    op.execute(
        "UPDATE media_uploads u SET status = 'duplicate' WHERE status IN ('finalizing', 'completed') "
        "AND EXISTS (SELECT 1 FROM media_uploads o WHERE o.organization_id = u.organization_id "
        "AND o.verified_sha256 = u.verified_sha256 AND o.status IN ('finalizing', 'completed') "
        "AND (o.created_at, o.id) < (u.created_at, u.id))"
    )
    op.create_index(
        op.f("uq_media_uploads_org_verified_sha256_finalized"),
        "media_uploads",
        ["organization_id", "verified_sha256"],
        unique=True,
        postgresql_where=sa.text("status IN ('finalizing', 'completed')"),
    )
    op.alter_column("media_uploads", "content_type_id", existing_type=sa.UUID(), nullable=False)
    op.alter_column("media_uploads", "product_category_id", existing_type=sa.UUID(), nullable=False)
    op.alter_column(
        "media_uploads",
        "production_owner_name",
        existing_type=sa.VARCHAR(length=120),
        nullable=False,
    )
    op.alter_column(
        "media_uploads", "production_owner_category_id", existing_type=sa.UUID(), nullable=False
    )
    op.drop_column("media_uploads", "dedupe_scope")
    op.drop_column("media_uploads", "source_item")
    op.drop_column("media_uploads", "workspace_id")
    op.drop_column("media_uploads", "purpose")
