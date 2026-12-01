"""Studio at scale: fair lanes, machine identity and measured runs (F0)

Revision ID: 0029_studio_scale
Revises: 0028_studio_foundation
Create Date: 2026-12-01 06:30:00 UTC

- `studio_ingest_jobs`: `lane_id` (project or workspace, backfilled), `queued_at`, `worker_host`.
- `studio_ingest_runs`: one row per attempt, the source of capacity figures.
- Index for workspace-scoped asset pages.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0029_studio_scale"
down_revision: str | None = "0028_studio_foundation"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "studio_ingest_runs",
        sa.Column("organization_id", sa.UUID(), nullable=False),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.Column("studio_asset_id", sa.UUID(), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("worker_host", sa.String(length=120), nullable=True),
        sa.Column("queued_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("outcome", sa.String(length=16), nullable=False),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("wait_seconds", sa.Float(), nullable=False),
        sa.Column("run_seconds", sa.Float(), nullable=False),
        sa.Column("media_seconds", sa.Float(), nullable=True),
        sa.Column("source_bytes", sa.BigInteger(), nullable=True),
        sa.Column("working_bytes", sa.BigInteger(), nullable=True),
        sa.Column(
            "stats",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_studio_ingest_runs_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["studio_asset_id"],
            ["studio_assets.id"],
            name=op.f("fk_studio_ingest_runs_studio_asset_id_studio_assets"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_studio_ingest_runs_workspace_id_workspaces"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_studio_ingest_runs")),
    )
    op.create_index(
        "ix_studio_ingest_runs_organization_finished",
        "studio_ingest_runs",
        ["organization_id", "finished_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_studio_ingest_runs_studio_asset_id"),
        "studio_ingest_runs",
        ["studio_asset_id"],
        unique=False,
    )
    op.create_index(
        "ix_studio_ingest_runs_workspace_finished",
        "studio_ingest_runs",
        ["workspace_id", "finished_at"],
        unique=False,
    )
    op.create_index(
        "ix_studio_assets_workspace_created",
        "studio_assets",
        ["workspace_id", "created_at"],
        unique=False,
    )
    op.add_column("studio_ingest_jobs", sa.Column("lane_id", sa.UUID(), nullable=True))
    op.execute(
        "UPDATE studio_ingest_jobs j SET lane_id = COALESCE(a.project_id, a.workspace_id) "
        "FROM studio_assets a WHERE a.id = j.studio_asset_id"
    )
    op.alter_column("studio_ingest_jobs", "lane_id", nullable=False)
    op.add_column(
        "studio_ingest_jobs",
        sa.Column(
            "queued_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
    )
    op.add_column(
        "studio_ingest_jobs", sa.Column("worker_host", sa.String(length=120), nullable=True)
    )
    op.create_index(
        "ix_studio_ingest_jobs_lane_started",
        "studio_ingest_jobs",
        ["lane_id", "started_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_studio_ingest_jobs_lane_started", table_name="studio_ingest_jobs")
    op.drop_column("studio_ingest_jobs", "worker_host")
    op.drop_column("studio_ingest_jobs", "queued_at")
    op.drop_column("studio_ingest_jobs", "lane_id")
    op.drop_index("ix_studio_assets_workspace_created", table_name="studio_assets")
    op.drop_index("ix_studio_ingest_runs_workspace_finished", table_name="studio_ingest_runs")
    op.drop_index(op.f("ix_studio_ingest_runs_studio_asset_id"), table_name="studio_ingest_runs")
    op.drop_index("ix_studio_ingest_runs_organization_finished", table_name="studio_ingest_runs")
    op.drop_table("studio_ingest_runs")
