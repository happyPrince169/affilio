"""Reup source categories and page details (R1D)

Revision ID: 0034_source_categories
Revises: 0033_reup_projects
Create Date: 2026-12-03 08:10:00 UTC

- `studio_assets.category_id`: the product category a Reup source is filed under.
- `studio_assets.category_origin`: who chose it (`import`, `ai`, `operator`).
- `studio_assets.category_ai_state`: AI categorising asked for (`pending`) or not managed (`failed`).
- `studio_assets.source_details`: what the platform's page said about the video at import.

Additive: four nullable columns, no existing row changes. The downgrade drops the four columns
(the categories chosen for sources and the collected details are lost; sources, files, lineage
and the category tree stay).
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0034_source_categories"
down_revision: str | None = "0033_reup_projects"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("studio_assets", sa.Column("category_id", sa.UUID(), nullable=True))
    op.add_column(
        "studio_assets",
        sa.Column(
            "category_origin",
            sa.Enum(
                "import",
                "ai",
                "operator",
                name="category_origin",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=True,
        ),
    )
    op.add_column(
        "studio_assets",
        sa.Column(
            "category_ai_state",
            sa.Enum(
                "pending",
                "failed",
                name="category_ai_state",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=True,
        ),
    )
    op.add_column(
        "studio_assets",
        sa.Column("source_details", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.create_index(
        op.f("ix_studio_assets_category_id"), "studio_assets", ["category_id"], unique=False
    )
    op.create_foreign_key(
        op.f("fk_studio_assets_category_id_content_categories"),
        "studio_assets",
        "content_categories",
        ["category_id"],
        ["id"],
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("fk_studio_assets_category_id_content_categories"),
        "studio_assets",
        type_="foreignkey",
    )
    op.drop_index(op.f("ix_studio_assets_category_id"), table_name="studio_assets")
    op.drop_column("studio_assets", "source_details")
    op.drop_column("studio_assets", "category_ai_state")
    op.drop_column("studio_assets", "category_origin")
    op.drop_column("studio_assets", "category_id")
