"""Which files are due to leave the NAS (L1 step 2, ADR 0025 decision 4). Read-only.

One row per present file under the originals and sources roots, classified in SQL so the
library is never loaded into memory:

- an original whose finals are all published: due `original_published` after the last
  publication;
- an original no final on record was made from: due `original_unused` after its shoot, or
  after AFFILIO first saw it when no shoot date is known;
- a Reup source whose finals are all approved: due `source_approved` after the last approval;
- a Reup source nothing was made from: due `source_unused` after AFFILIO first saw it.

"On record" is `media_final_sources`, plus the pairs the caller passes in `Facts.made_from`
(a production job that names both its footage and its finals). A final edited outside AFFILIO
and uploaded without naming its footage, in no job, leaves no record: its footage counts as
used in nothing.

A file is held back, whatever its age, for the first of the reasons in `HELD` that applies.
What other modules know is passed in as subqueries by the caller: media imports none of them.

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
    union,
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
# Why a file is not proposed. The first that applies is the one reported.
HELD = (
    "removal_requested",
    "client_footage",
    "work_in_progress",
    "project_open",
    "job_open",
    "final_in_review",
    "final_not_published",
    "final_never_published",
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
    # An approved final still unpublished after this long is reported apart: it holds its
    # footage, and somebody should decide whether it will ever be published.
    unpublished_final_stale: timedelta


@dataclass(frozen=True, slots=True)
class Facts:
    """What the modules after media know about files, each as a subquery."""

    published: Subquery  # media_asset_id, last_published_at
    busy: Subquery  # media_asset_id: Studio work queued or running
    open_projects: Subquery  # media_asset_id: footage of a Studio project not completed
    open_jobs: Subquery  # media_asset_id: footage of a production job not finished
    made_from: Subquery  # source_asset_id, final_asset_id: lineage recorded elsewhere
    shot_at: Subquery  # media_asset_id, shot_at


def _once(facts: Subquery, name: str) -> Subquery:
    """One row per asset, so joining it never multiplies files."""
    return select(facts.c.media_asset_id).distinct().subquery(name)


def _lineage(facts: Facts, now: datetime, stale: timedelta) -> Subquery:
    """Per file that finals were made from: how many finals still count (not rejected), how
    many of those await review or publication, and when the last was approved and published."""
    pairs = union(
        select(MediaFinalSource.source_asset_id, MediaFinalSource.final_asset_id),
        select(facts.made_from.c.source_asset_id, facts.made_from.c.final_asset_id),
    ).subquery("pairs")
    final = aliased(MediaAsset)
    published = facts.published
    counts = final.handoff_status.is_distinct_from(HandoffStatus.REJECTED)
    unpublished = and_(counts, published.c.last_published_at.is_(None))
    # A review recorded without its time still happened: the row's last change stands in.
    decided_at = func.coalesce(final.handoff_reviewed_at, final.updated_at)
    return (
        select(
            pairs.c.source_asset_id.label("asset_id"),
            func.count().filter(counts).label("finals"),
            func.count()
            .filter(counts, final.handoff_status == HandoffStatus.PENDING_REVIEW)
            .label("in_review"),
            func.count().filter(unpublished).label("unpublished"),
            func.count().filter(unpublished, decided_at > now - stale).label("unpublished_recent"),
            func.max(decided_at)
            .filter(final.handoff_status == HandoffStatus.APPROVED)
            .label("last_approved_at"),
            func.max(published.c.last_published_at).filter(counts).label("last_published_at"),
        )
        .join(final, final.id == pairs.c.final_asset_id)
        .outerjoin(published, published.c.media_asset_id == final.id)
        .where(final.asset_kind == MediaAssetKind.FINAL)
        .group_by(pairs.c.source_asset_id)
        .subquery("lineage")
    )


def classified(
    organization_id: uuid.UUID, *, now: datetime, windows: Windows, facts: Facts
) -> Subquery:
    """Every present file under originals and sources with its class, the date it is due and
    its state: `candidate` or one of `HELD`."""
    lineage = _lineage(facts, now, windows.unpublished_final_stale)
    busy = _once(facts.busy, "busy")
    open_projects = _once(facts.open_projects, "open_projects")
    open_jobs = _once(facts.open_jobs, "open_jobs")
    shot = (
        select(facts.shot_at.c.media_asset_id, func.min(facts.shot_at.c.shot_at).label("shot_at"))
        .group_by(facts.shot_at.c.media_asset_id)
        .subquery("shot")
    )
    is_source = MediaAsset.asset_kind == MediaAssetKind.SOURCE
    used = func.coalesce(lineage.c.finals, 0) > 0
    unpublished = func.coalesce(lineage.c.unpublished, 0) > 0

    kind = case(
        (and_(is_source, used), "source_used"),
        (is_source, "source_unused"),
        (used, "original_published"),
        else_="original_unused",
    )
    # What the window counts from. NULL for a used file whose finals are not all through.
    # A shoot date later than the day the file was indexed is a typing mistake: the earlier
    # of the two would be wrong the other way, so the indexing day is kept.
    shot_or_seen = case(
        (shot.c.shot_at <= MediaAsset.first_seen_at, shot.c.shot_at),
        else_=MediaAsset.first_seen_at,
    )
    reference = case(
        (and_(is_source, used), lineage.c.last_approved_at),
        (used, lineage.c.last_published_at),
        (is_source, MediaAsset.first_seen_at),
        else_=shot_or_seen,
    )
    window = case(
        (and_(is_source, used), literal(windows.source_approved)),
        (is_source, literal(windows.source_unused)),
        (used, literal(windows.original_published)),
        else_=literal(windows.original_unused),
    )
    due = (reference + window).cast(DateTime(timezone=True))
    state = case(
        (MediaAsset.deletion_requested_at.is_not(None), "removal_requested"),
        (MediaAsset.workspace_id.in_(client_workspace_ids()), "client_footage"),
        (busy.c.media_asset_id.is_not(None), "work_in_progress"),
        (and_(~is_source, open_projects.c.media_asset_id.is_not(None)), "project_open"),
        (and_(~is_source, open_jobs.c.media_asset_id.is_not(None)), "job_open"),
        (and_(used, func.coalesce(lineage.c.in_review, 0) > 0), "final_in_review"),
        (
            and_(used, ~is_source, unpublished, lineage.c.unpublished_recent == 0),
            "final_never_published",
        ),
        (and_(used, ~is_source, unpublished), "final_not_published"),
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
        .outerjoin(open_projects, open_projects.c.media_asset_id == MediaAsset.id)
        .outerjoin(open_jobs, open_jobs.c.media_asset_id == MediaAsset.id)
        .outerjoin(shot, shot.c.media_asset_id == MediaAsset.id)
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
