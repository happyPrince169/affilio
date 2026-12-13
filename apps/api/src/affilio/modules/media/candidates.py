"""Which files are due to leave the NAS (L1 step 2, ADR 0025 decision 4). Read-only.

One row per present file under the originals and sources roots, classified in SQL so the
library is never loaded into memory:

- an original whose finals are all published: due `published_days` after the last publication;
- an original no final on record was made from: due `unused_days` after AFFILIO first saw it;
- a Reup source whose finals are all approved: due `approved_days` after the last approval;
- a Reup source nothing was made from: due `source_unused_days` after AFFILIO first saw it.

"On record" is `media_final_sources`. A final edited outside AFFILIO and uploaded without
naming its footage leaves no record, so its footage counts as used in nothing.

A file is held back, whatever its age, while work on it is open, while a final made from it
awaits review or publication, when it belongs to a client workspace (ADR 0025 decision 6), or
when its removal was already asked for. What other modules know (publications, open Studio
work) is passed in as subqueries by the caller: media imports neither.

No file is opened: everything comes from rows.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import (
    DateTime,
    Select,
    Subquery,
    and_,
    case,
    func,
    literal,
    null,
    or_,
    select,
)
from sqlalchemy.orm import Session, aliased

from affilio.core.enums import (
    HandoffStatus,
    MediaAssetKind,
    MediaAssetStatus,
    MediaVariantStatus,
)
from affilio.modules.identity.workspaces import client_workspace_ids
from affilio.modules.media.models import (
    MediaAsset,
    MediaFileVariant,
    MediaFinalSource,
    MediaRoot,
)

CLASSES = ("original_published", "original_unused", "source_used", "source_unused")
# Why a file is not proposed, most telling first.
HELD = (
    "removal_requested",
    "client_footage",
    "work_in_progress",
    "final_in_review",
    "final_not_published",
    "not_due",
)
CANDIDATE = "candidate"
_ROOT_KEYS = ("originals", "sources")


@dataclass(frozen=True, slots=True)
class Windows:
    original_published: timedelta
    original_unused: timedelta
    source_approved: timedelta
    source_unused: timedelta


def _lineage(published: Subquery) -> Subquery:
    """Per file that finals were made from: how many finals still count (not rejected), how
    many of those await review or publication, and when the last was approved and published.
    `published` has `media_asset_id` and `last_published_at`."""
    final = aliased(MediaAsset)
    counts = final.handoff_status.is_distinct_from(HandoffStatus.REJECTED)
    return (
        select(
            MediaFinalSource.source_asset_id.label("asset_id"),
            func.count().filter(counts).label("finals"),
            func.count()
            .filter(counts, final.handoff_status == HandoffStatus.PENDING_REVIEW)
            .label("in_review"),
            func.count()
            .filter(counts, published.c.last_published_at.is_(None))
            .label("unpublished"),
            func.max(final.handoff_reviewed_at)
            .filter(final.handoff_status == HandoffStatus.APPROVED)
            .label("last_approved_at"),
            func.max(published.c.last_published_at).filter(counts).label("last_published_at"),
        )
        .join(final, final.id == MediaFinalSource.final_asset_id)
        .outerjoin(published, published.c.media_asset_id == final.id)
        .group_by(MediaFinalSource.source_asset_id)
        .subquery("lineage")
    )


def classified(
    organization_id: uuid.UUID,
    *,
    now: datetime,
    windows: Windows,
    published: Subquery,
    busy: Subquery,
) -> Subquery:
    """Every present file under originals and sources with its class, the date it is due and
    its state: `candidate` or one of `HELD`. `busy` has `media_asset_id`."""
    lineage = _lineage(published)
    is_source = MediaAsset.asset_kind == MediaAssetKind.SOURCE
    used = func.coalesce(lineage.c.finals, 0) > 0

    kind = case(
        (and_(is_source, used), "source_used"),
        (is_source, "source_unused"),
        (used, "original_published"),
        else_="original_unused",
    )
    # What the window counts from. NULL for a used file whose finals are not all through.
    reference = case(
        (and_(is_source, used), lineage.c.last_approved_at),
        (used, lineage.c.last_published_at),
        else_=MediaAsset.first_seen_at,
    )
    window = case(
        (and_(is_source, used), literal(windows.source_approved)),
        (is_source, literal(windows.source_unused)),
        (used, literal(windows.original_published)),
        else_=literal(windows.original_unused),
    )
    due = (reference + window).cast(DateTime(timezone=True))
    in_review = func.coalesce(lineage.c.in_review, 0) > 0
    busy_assets = select(busy.c.media_asset_id).distinct().subquery("busy_assets")
    busy = busy_assets  # one row per asset, so the join never multiplies files
    state = case(
        (MediaAsset.deletion_requested_at.is_not(None), "removal_requested"),
        (MediaAsset.workspace_id.in_(client_workspace_ids()), "client_footage"),
        (busy.c.media_asset_id.is_not(None), "work_in_progress"),
        (and_(used, in_review), "final_in_review"),
        (
            and_(used, ~is_source, func.coalesce(lineage.c.unpublished, 0) > 0),
            "final_not_published",
        ),
        # A used file without a date (a final approved with no review time on record): keep
        # it rather than guess.
        (or_(reference.is_(None), due > now), "not_due"),
        else_=CANDIDATE,
    )
    return (
        select(
            MediaFileVariant.id.label("variant_id"),
            MediaAsset.id.label("asset_id"),
            MediaAsset.title.label("title"),
            MediaRoot.key.label("root_key"),
            MediaFileVariant.relative_path.label("relative_path"),
            MediaFileVariant.file_size.label("size_bytes"),
            kind.label("kind"),
            state.label("state"),
            reference.label("reference_at"),
            case((reference.is_(None), null()), else_=due).label("due_at"),
        )
        .join(MediaAsset, MediaAsset.id == MediaFileVariant.asset_id)
        .join(MediaRoot, MediaRoot.id == MediaFileVariant.media_root_id)
        .outerjoin(lineage, lineage.c.asset_id == MediaAsset.id)
        .outerjoin(busy, busy.c.media_asset_id == MediaAsset.id)
        .where(
            MediaAsset.organization_id == organization_id,
            MediaAsset.asset_kind.in_((MediaAssetKind.FOOTAGE, MediaAssetKind.SOURCE)),
            MediaAsset.status != MediaAssetStatus.MISSING,
            MediaRoot.key.in_(_ROOT_KEYS),
            MediaFileVariant.status == MediaVariantStatus.PRESENT,
        )
        .subquery("classified")
    )


def candidates_query(rows: Subquery, *, kind: str | None = None) -> Select[Any]:
    """The files that are due, longest overdue first; ties in a stable order."""
    query = select(rows).where(rows.c.state == CANDIDATE)
    if kind is not None:
        query = query.where(rows.c.kind == kind)
    return query.order_by(rows.c.due_at, rows.c.root_key, rows.c.relative_path)


def totals(session: Session, rows: Subquery) -> list[tuple[str, str, int, int]]:
    """(class, state, files, bytes) for every combination that occurs."""
    result = session.execute(
        select(
            rows.c.kind,
            rows.c.state,
            func.count(),
            func.coalesce(func.sum(rows.c.size_bytes), 0),
        ).group_by(rows.c.kind, rows.c.state)
    )
    return [(kind, state, int(files), int(size)) for kind, state, files, size in result]
