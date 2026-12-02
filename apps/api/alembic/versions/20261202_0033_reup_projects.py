"""Reup projects (R0C)

Revision ID: 0033_reup_projects
Revises: 0032_source_imports
Create Date: 2026-12-02 03:22:10 UTC

- `studio_projects.kind` (`studio` for every existing project, `reup`).
- `studio_project_sources`: the sources a Reup project works with.
- `studio_project_uploads`: finals uploaded from a Reup project (ordinary editor uploads).

Additive. The downgrade forgets which projects were Reup projects and which finals came from
them; lineage, confirmations, uploads and files stay.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0033_reup_projects"
down_revision: str | None = "0032_source_imports"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "studio_project_sources",
        sa.Column("organization_id", sa.UUID(), nullable=False),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("media_asset_id", sa.UUID(), nullable=False),
        sa.Column("added_by_user_id", sa.UUID(), nullable=True),
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["added_by_user_id"],
            ["users.id"],
            name=op.f("fk_studio_project_sources_added_by_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["media_asset_id"],
            ["media_assets.id"],
            name=op.f("fk_studio_project_sources_media_asset_id_media_assets"),
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_studio_project_sources_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["studio_projects.id"],
            name=op.f("fk_studio_project_sources_project_id_studio_projects"),
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_studio_project_sources_workspace_id_workspaces"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_studio_project_sources")),
        sa.UniqueConstraint(
            "project_id",
            "media_asset_id",
            name=op.f("uq_studio_project_sources_project_id_media_asset_id"),
        ),
    )
    op.create_index(
        op.f("ix_studio_project_sources_media_asset_id"),
        "studio_project_sources",
        ["media_asset_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_studio_project_sources_workspace_id"),
        "studio_project_sources",
        ["workspace_id"],
        unique=False,
    )
    op.create_table(
        "studio_project_uploads",
        sa.Column("organization_id", sa.UUID(), nullable=False),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("upload_id", sa.UUID(), nullable=False),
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
            name=op.f("fk_studio_project_uploads_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["studio_projects.id"],
            name=op.f("fk_studio_project_uploads_project_id_studio_projects"),
        ),
        sa.ForeignKeyConstraint(
            ["upload_id"],
            ["media_uploads.id"],
            name=op.f("fk_studio_project_uploads_upload_id_media_uploads"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_studio_project_uploads_workspace_id_workspaces"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_studio_project_uploads")),
        sa.UniqueConstraint("upload_id", name=op.f("uq_studio_project_uploads_upload_id")),
    )
    op.create_index(
        op.f("ix_studio_project_uploads_project_id"),
        "studio_project_uploads",
        ["project_id"],
        unique=False,
    )
    op.add_column(
        "studio_projects",
        sa.Column(
            "kind",
            sa.Enum(
                "studio",
                "reup",
                name="project_kind",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            server_default="studio",
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("studio_projects", "kind")
    op.drop_index(op.f("ix_studio_project_uploads_project_id"), table_name="studio_project_uploads")
    op.drop_table("studio_project_uploads")
    op.drop_index(
        op.f("ix_studio_project_sources_workspace_id"), table_name="studio_project_sources"
    )
    op.drop_index(
        op.f("ix_studio_project_sources_media_asset_id"), table_name="studio_project_sources"
    )
    op.drop_table("studio_project_sources")
