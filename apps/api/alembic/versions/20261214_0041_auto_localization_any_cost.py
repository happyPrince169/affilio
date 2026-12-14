"""Videos localized by themselves may be allowed to cost whatever they come to (ADR 0026)

Revision ID: 0041_auto_localization_any_cost
Revises: 0040_localization_cost_approval
Create Date: 2026-12-14 10:00:00 UTC

- `organizations.auto_localization_any_cost`: off. On, a video that gets its Vietnamese
  version by itself is not stopped to ask about its cost; the server's stop still holds.

Additive: one defaulted column. The downgrade drops it.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0041_auto_localization_any_cost"
down_revision: str | None = "0040_localization_cost_approval"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "organizations",
        sa.Column(
            "auto_localization_any_cost",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("organizations", "auto_localization_any_cost")
