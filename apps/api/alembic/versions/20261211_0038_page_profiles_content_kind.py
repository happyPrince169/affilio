"""Page profiles: type, goal, concept; Studio finals take their source's category (P1, ADR 0024)

Revision ID: 0038_page_profiles
Revises: 0037_localization_options
Create Date: 2026-12-11 09:00:00 UTC

- `channel_profiles.page_type_id` (a value of the content-type facet), `.goal`, `.concept`.
- `media_content_categories.assignment_source` accepts `lineage`: a category a Studio final
  takes from the source it was made from. Finals already made get theirs here.
- Every organization gets the content-type facet if it has none, and the content types below
  that it lacks. What an organization already has is left as it is.

Additive: three nullable columns, one wider CHECK, rows. The downgrade drops the columns and
the `lineage` rows; categories added here stay (they may be in use by then).
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0038_page_profiles"
down_revision: str | None = "0037_localization_options"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

GOALS = ("affiliate_sales", "grow_audience", "engagement", "brand")
SOURCE = "ck_media_content_categories_category_assignment_source"
SOURCES_BEFORE = ("folder", "manual", "import", "ai_future", "path", "upload", "override")
FK = "fk_channel_profiles_page_type_id_content_categories"
# (name, slug). Matched against what exists by slug or by name, case ignored.
CONTENT_TYPES = (
    ("Product showcase", "product-showcase"),
    ("Review", "review"),
    ("Tutorial", "tutorial"),
    ("Entertainment", "entertainment"),
    ("Lifestyle", "lifestyle"),
    ("News", "news"),
)


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def _content_types(bind) -> None:
    new = sa.text(
        "INSERT INTO content_categories "
        "(id, organization_id, parent_id, slug, name, status, sort_order, facet) "
        "VALUES (:id, :org, :parent, :slug, :name, 'active', :sort, 'content_type')"
    )
    for (org,) in bind.execute(sa.text("SELECT id FROM organizations")).all():
        root = bind.execute(
            sa.text(
                "SELECT id FROM content_categories WHERE organization_id = :org "
                "AND parent_id IS NULL AND facet = 'content_type'"
            ),
            {"org": org},
        ).scalar()
        if root is None:
            taken = bind.execute(
                sa.text(
                    "SELECT 1 FROM content_categories WHERE organization_id = :org "
                    "AND parent_id IS NULL AND slug = 'content-type'"
                ),
                {"org": org},
            ).scalar()
            root = uuid.uuid4()
            slug = "content-types" if taken else "content-type"
            values = {"id": root, "org": org, "parent": None, "slug": slug}
            bind.execute(new, {**values, "name": "Content type", "sort": 0})
        have = bind.execute(
            sa.text(
                "SELECT lower(name), slug FROM content_categories "
                "WHERE organization_id = :org AND parent_id = :root"
            ),
            {"org": org, "root": root},
        ).all()
        names, slugs = {n for n, _ in have}, {s for _, s in have}
        for sort, (name, slug) in enumerate(CONTENT_TYPES):
            if name.lower() in names or slug in slugs:
                continue
            values = {"id": uuid.uuid4(), "org": org, "parent": root, "slug": slug}
            bind.execute(new, {**values, "name": name, "sort": sort})


def upgrade() -> None:
    op.add_column("channel_profiles", sa.Column("page_type_id", sa.UUID(), nullable=True))
    op.create_foreign_key(
        op.f(FK),
        "channel_profiles",
        "content_categories",
        ["page_type_id"],
        ["id"],
        ondelete="SET NULL",
    )
    goal = sa.Enum(*GOALS, name="page_goal", native_enum=False, create_constraint=True, length=32)
    op.add_column("channel_profiles", sa.Column("goal", goal, nullable=True))
    op.add_column("channel_profiles", sa.Column("concept", sa.Text(), nullable=True))
    op.drop_constraint(op.f(SOURCE), "media_content_categories", type_="check")
    op.create_check_constraint(
        op.f(SOURCE),
        "media_content_categories",
        _in("assignment_source", (*SOURCES_BEFORE, "lineage")),
    )
    # Studio finals made before this: the category of their source, when they have none.
    op.execute(
        """
        INSERT INTO media_content_categories
            (id, organization_id, media_asset_id, category_id, is_primary, assignment_source)
        SELECT gen_random_uuid(), e.organization_id, e.final_asset_id, s.category_id, true,
               'lineage'
        FROM studio_edits e
        JOIN studio_assets s ON s.id = e.source_asset_id
        WHERE e.final_asset_id IS NOT NULL
          AND s.category_id IS NOT NULL
          AND NOT EXISTS (
              SELECT 1 FROM media_content_categories m WHERE m.media_asset_id = e.final_asset_id
          )
        """
    )
    _content_types(op.get_bind())


def downgrade() -> None:
    op.execute("DELETE FROM media_content_categories WHERE assignment_source = 'lineage'")
    op.drop_constraint(op.f(SOURCE), "media_content_categories", type_="check")
    op.create_check_constraint(
        op.f(SOURCE), "media_content_categories", _in("assignment_source", SOURCES_BEFORE)
    )
    op.drop_column("channel_profiles", "concept")
    op.drop_column("channel_profiles", "goal")
    op.drop_constraint(op.f(FK), "channel_profiles", type_="foreignkey")
    op.drop_column("channel_profiles", "page_type_id")
