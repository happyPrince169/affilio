"""Candidates to leave the NAS (L1 step 2, ADR 0025). Reads only; removes nothing."""

from __future__ import annotations

import math
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

from sqlalchemy import Subquery, func, select
from sqlalchemy.orm import Session

from affilio.core.config import Settings
from affilio.db.session import get_session_factory
from affilio.modules.media import candidates
from affilio.modules.production import service as production_service
from affilio.modules.publishing import service as publishing_service
from affilio.modules.retention.schemas import (
    Candidate,
    CandidatesPage,
    CandidateSummary,
    ClassTotal,
    HeldTotal,
)
from affilio.modules.studio import metrics as studio_metrics

MAX_PAGE_SIZE = 100
_EXPORT_BATCH = 500


def window_days(settings: Settings) -> dict[str, int]:
    return {
        "original_published": settings.retention_original_published_days,
        "original_unused": settings.retention_original_unused_days,
        "source_used": settings.retention_source_approved_days,
        "source_unused": settings.retention_source_unused_days,
    }


def _rows(organization_id: uuid.UUID, settings: Settings, now: datetime) -> Subquery:
    days = window_days(settings)
    return candidates.classified(
        organization_id,
        now=now,
        windows=candidates.Windows(
            original_published=timedelta(days=days["original_published"]),
            original_unused=timedelta(days=days["original_unused"]),
            source_approved=timedelta(days=days["source_used"]),
            source_unused=timedelta(days=days["source_unused"]),
            unpublished_final_stale=timedelta(days=settings.retention_unpublished_final_stale_days),
        ),
        facts=candidates.Facts(
            published=publishing_service.publication_facts(),
            busy=studio_metrics.open_work(),
            open_projects=studio_metrics.footage_of_open_projects(),
            open_jobs=production_service.footage_of_open_jobs(),
            made_from=production_service.footage_made_into_finals(),
            shot_at=studio_metrics.shoot_dates(),
        ),
    )


def _summary(session: Session, rows: Subquery, settings: Settings) -> CandidateSummary:
    days = window_days(settings)
    due = {kind: [0, 0] for kind in candidates.CLASSES}
    held = {reason: [0, 0] for reason in candidates.HELD}
    for kind, state, files, size in candidates.totals(session, rows):
        bucket = due[kind] if state == candidates.CANDIDATE else held[state]
        bucket[0] += files
        bucket[1] += size
    return CandidateSummary(
        files=sum(files for files, _ in due.values()),
        size_bytes=sum(size for _, size in due.values()),
        by_class=[
            ClassTotal(kind=kind, window_days=days[kind], files=files, size_bytes=size)
            for kind, (files, size) in due.items()
        ],
        held=[
            HeldTotal(reason=reason, files=files, size_bytes=size)
            for reason, (files, size) in held.items()
            if files
        ],
    )


def list_candidates(
    session: Session,
    organization_id: uuid.UUID,
    settings: Settings,
    *,
    kind: str | None = None,
    page: int = 1,
    page_size: int = 50,
    now: datetime | None = None,
) -> CandidatesPage:
    now = now or datetime.now(UTC)
    page_size = max(1, min(page_size, MAX_PAGE_SIZE))
    rows = _rows(organization_id, settings, now)
    query = candidates.candidates_query(rows, kind=kind)
    total = session.scalar(select(func.count()).select_from(query.subquery())) or 0
    items = session.execute(query.limit(page_size).offset((max(page, 1) - 1) * page_size))
    return CandidatesPage(
        generated_at=now,
        summary=_summary(session, rows, settings),
        items=[
            Candidate(
                variant_id=row.variant_id,
                asset_id=row.asset_id,
                title=row.title,
                root_key=row.root_key,
                relative_path=row.relative_path,
                size_bytes=row.size_bytes,
                kind=row.kind,
                reference_at=row.reference_at,
                due_at=row.due_at,
            )
            for row in items
        ],
        page=max(page, 1),
        page_size=page_size,
        total=total,
        total_pages=math.ceil(total / page_size),
    )


def export_lines(
    organization_id: uuid.UUID,
    settings: Settings,
    *,
    kind: str | None = None,
    now: datetime | None = None,
) -> Iterator[str]:
    """Every candidate as `root_key<TAB>relative_path`, one per line, in the report's order.
    Read in batches with a session of its own: the list may be long, is never held whole, and
    is still being read after the request's session is closed."""
    rows = _rows(organization_id, settings, now or datetime.now(UTC))
    listed = candidates.candidates_query(rows, kind=kind).subquery()
    query = select(listed.c.root_key, listed.c.relative_path).order_by(
        listed.c.due_at, listed.c.root_key, listed.c.relative_path
    )
    with get_session_factory()() as session:
        result = session.execute(query.execution_options(yield_per=_EXPORT_BATCH))
        for root_key, relative_path in result:
            yield f"{root_key}\t{relative_path}\n"
