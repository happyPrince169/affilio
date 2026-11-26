"""Affiliate link delivery for published Reels (D2.1)

Revision ID: 0021_link_delivery
Revises: 0020_ingest_field_ownership
Create Date: 2026-11-26 12:00:00 UTC

- `social_accounts.link_placement` / `pin_if_supported`: per-Page defaults
  (`first_comment`, true).
- `publication_jobs.link_placement` / `pin_if_supported`: per-publication overrides (NULL = use
  the Page's).
- `publication_snapshots.link_delivery`: the frozen delivery plan approved with the content.
- `publication_link_deliveries`: one row per published Reel whose link is tracked.

Existing rows: accounts take the defaults; jobs keep NULL overrides; snapshots keep a NULL
plan, so no delivery is ever opened for a publication approved before this revision. No
existing publication changes state.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0021_link_delivery"
down_revision: str | None = "0020_ingest_field_ownership"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

T = "publication_link_deliveries"
PLACEMENTS = ("caption", "first_comment", "both")
LINK_STATUSES = ("pending", "posting", "posted", "link_incomplete")
REQUEST_STATUSES = ("not_sent", "intent", "confirmed", "rejected", "unknown")
VERIFICATIONS = ("not_verified", "api_read_back", "operator_reported")
PIN_STATUSES = ("not_required", "pending", "pinned", "unsupported", "failed")
EXCEPTION_KINDS = (
    "link_incomplete",
    "permission_failure",
    "unsupported_target",
    "reconciliation_required",
)
TARGET_STRATEGIES = ("video_id", "post_id")
OPEN_LINK_SQL = "link_status IN ('pending', 'posting')"


def _in_list(column: str, values: tuple[str, ...]) -> str:
    quoted = ", ".join(f"'{value}'" for value in values)
    return f"{column} IN ({quoted})"


def _ts(name: str, *, nullable: bool = False, default: bool = True) -> sa.Column:
    return sa.Column(
        name,
        sa.DateTime(timezone=True),
        server_default=sa.text("now()") if default and not nullable else None,
        nullable=nullable,
    )


def _fk(column: str, target: str, *, ondelete: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        [column], [f"{target}.id"], name=op.f(f"fk_{T}_{column}_{target}"), ondelete=ondelete
    )


def upgrade() -> None:
    op.add_column(
        "social_accounts",
        sa.Column(
            "link_placement",
            sa.String(length=32),
            server_default=sa.text("'first_comment'"),
            nullable=False,
        ),
    )
    op.add_column(
        "social_accounts",
        sa.Column("pin_if_supported", sa.Boolean(), server_default=sa.true(), nullable=False),
    )
    op.create_check_constraint(
        op.f("ck_social_accounts_link_placement"),
        "social_accounts",
        _in_list("link_placement", PLACEMENTS),
    )

    op.add_column(
        "publication_jobs", sa.Column("link_placement", sa.String(length=32), nullable=True)
    )
    op.add_column("publication_jobs", sa.Column("pin_if_supported", sa.Boolean(), nullable=True))
    op.create_check_constraint(
        op.f("ck_publication_jobs_link_placement"),
        "publication_jobs",
        _in_list("link_placement", PLACEMENTS),
    )

    op.add_column(
        "publication_snapshots",
        sa.Column("link_delivery", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )

    op.create_table(
        T,
        sa.Column(
            "id",
            sa.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("organization_id", sa.UUID(as_uuid=True), nullable=False),
        sa.Column("job_id", sa.UUID(as_uuid=True), nullable=False),
        sa.Column("social_account_id", sa.UUID(as_uuid=True), nullable=False),
        sa.Column("snapshot_id", sa.UUID(as_uuid=True), nullable=True),
        sa.Column("is_mock", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("placement", sa.String(length=32), nullable=False),
        sa.Column("pin_if_supported", sa.Boolean(), nullable=False),
        sa.Column("product_id", sa.UUID(as_uuid=True), nullable=True),
        sa.Column("product", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("affiliate_link_id", sa.UUID(as_uuid=True), nullable=True),
        sa.Column("affiliate_url", sa.String(length=2048), nullable=True),
        sa.Column("expected_comment", sa.Text(), nullable=True),
        sa.Column("page_external_id", sa.String(length=255), nullable=True),
        sa.Column("page_name", sa.String(length=255), nullable=True),
        sa.Column("reel_video_id", sa.String(length=255), nullable=True),
        sa.Column("reel_post_id", sa.String(length=255), nullable=True),
        sa.Column("reel_url", sa.String(length=2048), nullable=True),
        _ts("reel_published_at", default=False),
        sa.Column("link_status", sa.String(length=32), nullable=False),
        sa.Column("request_status", sa.String(length=32), nullable=False),
        sa.Column("verification", sa.String(length=32), nullable=False),
        sa.Column("pin_status", sa.String(length=32), nullable=False),
        sa.Column("caption_verified", sa.Boolean(), nullable=True),
        sa.Column("target_strategy", sa.String(length=32), nullable=True),
        sa.Column("target_object_id", sa.String(length=255), nullable=True),
        sa.Column("comment_id", sa.String(length=255), nullable=True),
        sa.Column("comment_url", sa.String(length=2048), nullable=True),
        sa.Column("send_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("verify_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("retry_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        _ts("intent_at", nullable=True),
        _ts("posted_at", nullable=True),
        _ts("verified_at", nullable=True),
        sa.Column(
            "evidence",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("failure_code", sa.String(length=64), nullable=True),
        sa.Column("failure_reason", sa.Text(), nullable=True),
        sa.Column("exception_kind", sa.String(length=32), nullable=True),
        _ts("exception_opened_at", nullable=True),
        _ts("sla_due_at", nullable=True),
        _ts("resolved_at", nullable=True),
        sa.Column("resolved_by_label", sa.String(length=255), nullable=True),
        sa.Column("resolution_note", sa.Text(), nullable=True),
        _ts("automation_deadline_at", default=False),
        _ts("next_action_at"),
        sa.Column("lease_owner", sa.String(length=128), nullable=True),
        _ts("lease_expires_at", nullable=True),
        _ts("created_at"),
        _ts("updated_at"),
        _fk("organization_id", "organizations", ondelete="CASCADE"),
        _fk("job_id", "publication_jobs", ondelete="CASCADE"),
        _fk("social_account_id", "social_accounts", ondelete="CASCADE"),
        _fk("snapshot_id", "publication_snapshots", ondelete="SET NULL"),
        _fk("product_id", "products", ondelete="SET NULL"),
        _fk("affiliate_link_id", "affiliate_links", ondelete="SET NULL"),
        sa.CheckConstraint(_in_list("placement", PLACEMENTS), name=op.f(f"ck_{T}_link_placement")),
        sa.CheckConstraint(
            _in_list("link_status", LINK_STATUSES), name=op.f(f"ck_{T}_link_delivery_status")
        ),
        sa.CheckConstraint(
            _in_list("request_status", REQUEST_STATUSES),
            name=op.f(f"ck_{T}_comment_request_status"),
        ),
        sa.CheckConstraint(
            _in_list("verification", VERIFICATIONS), name=op.f(f"ck_{T}_comment_verification")
        ),
        sa.CheckConstraint(_in_list("pin_status", PIN_STATUSES), name=op.f(f"ck_{T}_pin_status")),
        sa.CheckConstraint(
            _in_list("exception_kind", EXCEPTION_KINDS), name=op.f(f"ck_{T}_link_exception_kind")
        ),
        sa.CheckConstraint(
            _in_list("target_strategy", TARGET_STRATEGIES),
            name=op.f(f"ck_{T}_comment_target_strategy"),
        ),
        sa.UniqueConstraint("job_id", name=f"uq_{T}_job_id"),
    )
    op.create_index(
        f"ix_{T}_next_action", T, ["next_action_at"], postgresql_where=sa.text(OPEN_LINK_SQL)
    )
    op.create_index(f"ix_{T}_organization_id_link_status", T, ["organization_id", "link_status"])
    op.create_index(f"ix_{T}_social_account_id", T, ["social_account_id"])


def downgrade() -> None:
    op.drop_index(f"ix_{T}_social_account_id", table_name=T)
    op.drop_index(f"ix_{T}_organization_id_link_status", table_name=T)
    op.drop_index(f"ix_{T}_next_action", table_name=T)
    op.drop_table(T)
    op.drop_column("publication_snapshots", "link_delivery")
    op.drop_constraint(
        op.f("ck_publication_jobs_link_placement"), "publication_jobs", type_="check"
    )
    op.drop_column("publication_jobs", "pin_if_supported")
    op.drop_column("publication_jobs", "link_placement")
    op.drop_constraint(op.f("ck_social_accounts_link_placement"), "social_accounts", type_="check")
    op.drop_column("social_accounts", "pin_if_supported")
    op.drop_column("social_accounts", "link_placement")
