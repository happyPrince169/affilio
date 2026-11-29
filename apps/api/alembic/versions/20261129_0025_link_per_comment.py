"""One link delivery per affiliate link: one comment each (R1.9)

Revision ID: 0025_link_per_comment
Revises: 0024_videos_without_link
Create Date: 2026-11-29 18:00:00 UTC

`publication_link_deliveries`: `position` (0 = the first link; existing rows 0); the unique
constraint moves from (job_id) to (job_id, position).

Downgrade keeps only each publication's first delivery (position 0): the rows for further links
are deleted, because the old schema allows one per publication.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0025_link_per_comment"
down_revision: str | None = "0024_videos_without_link"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

T = "publication_link_deliveries"


def upgrade() -> None:
    op.add_column(
        T, sa.Column("position", sa.Integer(), server_default=sa.text("0"), nullable=False)
    )
    op.drop_constraint("uq_publication_link_deliveries_job_id", T, type_="unique")
    op.create_unique_constraint(
        "uq_publication_link_deliveries_job_id_position", T, ["job_id", "position"]
    )


def downgrade() -> None:
    op.execute("DELETE FROM publication_link_deliveries WHERE position > 0")
    op.drop_constraint("uq_publication_link_deliveries_job_id_position", T, type_="unique")
    op.create_unique_constraint("uq_publication_link_deliveries_job_id", T, ["job_id"])
    op.drop_column(T, "position")
