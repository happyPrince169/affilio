"""Studio localization: how it is made, and making it again (ADR 0023)

Revision ID: 0037_localization_options
Revises: 0036_studio_localization
Create Date: 2026-12-10 15:00:00 UTC

- `studio_localizations.options`: the mode (voice-over, dub, subtitles) and the output speed.
- `studio_localizations.revision`: how often the localization was made again.

Additive: two defaulted columns. The downgrade drops them; the edits and finals made stay.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0037_localization_options"
down_revision: str | None = "0036_studio_localization"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "studio_localizations",
        sa.Column(
            "options",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
    )
    op.add_column(
        "studio_localizations",
        sa.Column("revision", sa.Integer(), server_default=sa.text("0"), nullable=False),
    )


def downgrade() -> None:
    op.drop_column("studio_localizations", "revision")
    op.drop_column("studio_localizations", "options")
