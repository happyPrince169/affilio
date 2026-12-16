"""A Page says how many products its posts carry, and of which categories (owner 2026-12-16)

Revision ID: 0047_page_products
Revises: 0046_cut_again
Create Date: 2026-12-16 14:00:00 UTC

- `products` gains its place in the organization's product categories (`category_id`), who
  chose it (`category_origin`) and whether AI was asked (`category_ai_state`).
- `social_accounts.products_per_post` (0 to 5; 0 keeps what was: only the products a person
  linked to the video).
- `channel_product_categories`: the product categories Autopilot may take a Page's products
  from.
- `publication_jobs.products_chosen_by`: `autopilot` when Autopilot filled the post's
  products, `human` once a person chose them.

Additive. The downgrade drops them: the categories chosen for products and Pages are lost;
posts keep their links.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0047_page_products"
down_revision: str | None = "0046_cut_again"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "channel_product_categories"


def upgrade() -> None:
    op.add_column(
        "products", sa.Column("category_id", postgresql.UUID(as_uuid=True), nullable=True)
    )
    op.add_column("products", sa.Column("category_origin", sa.String(length=32), nullable=True))
    op.add_column("products", sa.Column("category_ai_state", sa.String(length=32), nullable=True))
    op.create_foreign_key(
        op.f("fk_products_category_id_content_categories"),
        "products",
        "content_categories",
        ["category_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_index(op.f("ix_products_category_id"), "products", ["category_id"])
    op.create_check_constraint(
        op.f("ck_products_category_origin"),
        "products",
        "category_origin IN ('import', 'ai', 'operator')",
    )
    op.create_check_constraint(
        op.f("ck_products_category_ai_state"),
        "products",
        "category_ai_state IN ('pending', 'failed')",
    )

    op.add_column(
        "social_accounts",
        sa.Column("products_per_post", sa.Integer(), server_default=sa.text("0"), nullable=False),
    )
    op.create_check_constraint(
        op.f("ck_social_accounts_products_per_post_range"),
        "social_accounts",
        "products_per_post BETWEEN 0 AND 5",
    )

    op.create_table(
        TABLE,
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("social_account_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("category_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["category_id"],
            ["content_categories.id"],
            name=op.f("fk_channel_product_categories_category_id_content_categories"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_channel_product_categories_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["social_account_id"],
            ["social_accounts.id"],
            name=op.f("fk_channel_product_categories_social_account_id_social_accounts"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_channel_product_categories")),
        sa.UniqueConstraint(
            "social_account_id",
            "category_id",
            name="uq_channel_product_categories_account_category",
        ),
    )
    op.create_index("ix_channel_product_categories_organization_id", TABLE, ["organization_id"])
    op.create_index("ix_channel_product_categories_category_id", TABLE, ["category_id"])

    op.add_column(
        "publication_jobs", sa.Column("products_chosen_by", sa.String(length=32), nullable=True)
    )
    op.create_check_constraint(
        op.f("ck_publication_jobs_products_chosen_by"),
        "publication_jobs",
        "products_chosen_by IN ('autopilot', 'human')",
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("ck_publication_jobs_products_chosen_by"), "publication_jobs", type_="check"
    )
    op.drop_column("publication_jobs", "products_chosen_by")
    op.drop_index("ix_channel_product_categories_category_id", table_name=TABLE)
    op.drop_index("ix_channel_product_categories_organization_id", table_name=TABLE)
    op.drop_table(TABLE)
    op.drop_constraint(
        op.f("ck_social_accounts_products_per_post_range"), "social_accounts", type_="check"
    )
    op.drop_column("social_accounts", "products_per_post")
    op.drop_constraint(op.f("ck_products_category_ai_state"), "products", type_="check")
    op.drop_constraint(op.f("ck_products_category_origin"), "products", type_="check")
    op.drop_index(op.f("ix_products_category_id"), table_name="products")
    op.drop_constraint(
        op.f("fk_products_category_id_content_categories"), "products", type_="foreignkey"
    )
    op.drop_column("products", "category_ai_state")
    op.drop_column("products", "category_origin")
    op.drop_column("products", "category_id")
