"""A version can be cut again (C1, owner 2026-12-16)

Revision ID: 0046_cut_again
Revises: 0045_video_target
Create Date: 2026-12-16 10:00:00 UTC

- `studio_cut_plans` loses the rule "one plan per version and revision": a cut that is done
  can be asked for again and gets a plan of its own, so its parts are new videos and the
  earlier parts stay what they were. An index takes the place of the unique constraint.

The downgrade puts the rule back. It keeps the newest plan of each version and revision and
deletes the older ones (their parts stay as the videos they are; only the record of which
plan made them goes).
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0046_cut_again"
down_revision: str | None = "0045_video_target"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "studio_cut_plans"
UNIQUE = "uq_studio_cut_plans_localization_revision"
INDEX = "ix_studio_cut_plans_localization_id_revision"


def upgrade() -> None:
    op.drop_constraint(UNIQUE, TABLE, type_="unique")
    op.create_index(INDEX, TABLE, ["localization_id", "revision"], unique=False)


def downgrade() -> None:
    op.execute(
        """
        DELETE FROM studio_cut_plans older
        USING studio_cut_plans newer
        WHERE older.localization_id = newer.localization_id
          AND older.revision = newer.revision
          AND (older.created_at, older.id) < (newer.created_at, newer.id)
        """
    )
    op.drop_index(INDEX, table_name=TABLE)
    op.create_unique_constraint(UNIQUE, TABLE, ["localization_id", "revision"])
