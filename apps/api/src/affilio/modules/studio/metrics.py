"""Measured processing figures, for capacity planning. Aggregated by the database."""

from __future__ import annotations

import shutil
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import DateTime, Float, Subquery, cast, func, select, union
from sqlalchemy.orm import Session

from affilio.core.config import Settings
from affilio.core.enums import (
    MediaVariantKind,
    MediaVariantStatus,
    StudioEditStatus,
    StudioIngestJobStatus,
    StudioLocalizationState,
    StudioProjectKind,
    StudioProjectStatus,
)
from affilio.modules.identity import workspaces
from affilio.modules.identity.workspaces import Actor
from affilio.modules.media.models import MediaFileVariant
from affilio.modules.media.roots import MediaRootRegistry
from affilio.modules.studio import schemas as s
from affilio.modules.studio.models import (
    StudioAsset,
    StudioEdit,
    StudioIngestJob,
    StudioIngestRun,
    StudioLocalization,
    StudioProject,
    StudioShoot,
)

MEASURED = (
    "transfer_in_seconds",
    "publish_seconds",
    "cpu_seconds",
    "peak_rss_mb",
    "disk_read_mb",
    "disk_write_mb",
)


def _spread(column):
    return (
        func.avg(column),
        func.percentile_cont(0.5).within_group(column),
        func.percentile_cont(0.95).within_group(column),
        func.max(column),
    )


def _as_spread(values) -> s.Spread:
    average, median, p95, maximum = (None if v is None else round(float(v), 3) for v in values)
    return s.Spread(average=average, median=median, p95=p95, maximum=maximum)


def measure(
    session: Session,
    actor: Actor,
    settings: Settings,
    registry: MediaRootRegistry,
    *,
    workspace_id: uuid.UUID | None,
    days: int,
) -> s.MetricsResponse:
    since = datetime.now(UTC) - timedelta(days=days)
    allowed = workspaces.accessible_ids(actor)
    if workspace_id is not None:
        workspaces.get_workspace(session, actor, workspace_id)
        allowed = [workspace_id]
    run = StudioIngestRun
    in_scope = (run.workspace_id.in_(allowed), run.finished_at >= since)
    ok = run.outcome == "succeeded"

    def outcome(name: str):
        return func.count().filter(run.outcome == name)

    totals = session.execute(
        select(
            outcome("succeeded"),
            outcome("failed"),
            outcome("retried"),
            func.coalesce(func.sum(run.media_seconds).filter(ok), 0),
            func.coalesce(func.sum(run.source_bytes).filter(ok), 0),
            func.coalesce(func.sum(run.working_bytes).filter(ok), 0),
            *_spread(run.wait_seconds),
        ).where(*in_scope)
    ).one()
    speed = session.execute(
        select(
            *_spread(run.run_seconds),
            *_spread(run.run_seconds / func.nullif(run.media_seconds, 0)),
            # First attempts only: a resumed one did part of its work earlier.
        ).where(*in_scope, ok, run.attempt == 1, run.media_seconds.is_not(None))
    ).one()
    measured = {
        name: session.execute(
            select(*_spread(cast(run.stats[name].astext, Float))).where(
                *in_scope, ok, run.stats.has_key(name)
            )
        ).one()
        for name in MEASURED
    }
    failures = session.execute(
        select(run.error_code, func.count())
        .where(*in_scope, run.outcome != "succeeded")
        .group_by(run.error_code)
        .order_by(func.count().desc())
        .limit(20)
    ).all()
    hosts = session.execute(
        select(
            run.worker_host,
            func.count(),
            func.coalesce(func.sum(run.media_seconds), 0),
            func.sum(run.run_seconds),
        )
        .where(*in_scope, ok)
        .group_by(run.worker_host)
        .limit(100)
    ).all()
    job = StudioIngestJob
    queue = session.execute(
        select(
            func.count().filter(job.status == StudioIngestJobStatus.QUEUED),
            func.count().filter(job.status == StudioIngestJobStatus.RUNNING),
            func.min(job.queued_at).filter(job.status == StudioIngestJobStatus.QUEUED),
        )
        .join(StudioAsset, StudioAsset.id == job.studio_asset_id)
        .where(
            StudioAsset.workspace_id.in_(allowed),
            job.status.in_([StudioIngestJobStatus.QUEUED, StudioIngestJobStatus.RUNNING]),
        )
    ).one()
    file = MediaFileVariant
    storage = session.execute(
        select(
            func.coalesce(
                func.sum(file.file_size).filter(file.kind == MediaVariantKind.ORIGINAL), 0
            ),
            func.coalesce(
                func.sum(file.file_size).filter(file.kind == MediaVariantKind.WORKING), 0
            ),
            func.count().filter(file.kind == MediaVariantKind.ORIGINAL),
        )
        .join(StudioAsset, StudioAsset.media_asset_id == file.asset_id)
        .where(
            StudioAsset.workspace_id.in_(allowed),
            file.status == MediaVariantStatus.PRESENT,
            file.kind.in_([MediaVariantKind.ORIGINAL, MediaVariantKind.WORKING]),
        )
    ).one()
    root, free = registry.studio, None
    if root is not None and root.availability().exists:
        free = shutil.disk_usage(root.path).free
    return s.MetricsResponse(
        since=since,
        queued=queue[0],
        running=queue[1],
        oldest_queued_seconds=(
            round((datetime.now(UTC) - queue[2]).total_seconds(), 1) if queue[2] else None
        ),
        max_running=settings.studio_max_running,
        succeeded=totals[0],
        failed=totals[1],
        retried=totals[2],
        media_seconds=round(float(totals[3]), 2),
        source_bytes=int(totals[4]),
        working_bytes=int(totals[5]),
        wait_seconds=_as_spread(totals[6:10]),
        run_seconds=_as_spread(speed[0:4]),
        work_per_media_second=_as_spread(speed[4:8]),
        **{name: _as_spread(values) for name, values in measured.items()},
        failures=[s.FailureCount(code=code or "unknown", count=count) for code, count in failures],
        hosts=[
            s.HostThroughput(host=h or "", runs=n, media_seconds=float(m), run_seconds=float(r))
            for h, n, m, r in hosts
        ],
        storage=s.StorageUsage(
            original_bytes=int(storage[0]),
            working_bytes=int(storage[1]),
            files=storage[2],
            free_bytes=free,
        ),
    )


def open_work() -> Subquery:
    """Media assets Studio is still working on: an ingest, an edit or a localization that is
    queued or running. For callers that must leave such a file alone (storage lifecycle)."""
    active_ingest = (StudioIngestJobStatus.QUEUED, StudioIngestJobStatus.RUNNING)
    active_edit = (StudioEditStatus.QUEUED, StudioEditStatus.RUNNING)
    active_localization = (StudioLocalizationState.WAITING, StudioLocalizationState.PROCESSING)
    return union(
        select(StudioAsset.media_asset_id)
        .join(StudioIngestJob, StudioIngestJob.studio_asset_id == StudioAsset.id)
        .where(StudioIngestJob.status.in_(active_ingest)),
        select(StudioAsset.media_asset_id)
        .join(StudioEdit, StudioEdit.source_asset_id == StudioAsset.id)
        .where(StudioEdit.status.in_(active_edit)),
        select(StudioAsset.media_asset_id)
        .join(StudioLocalization, StudioLocalization.source_asset_id == StudioAsset.id)
        .where(StudioLocalization.state.in_(active_localization)),
    ).subquery("studio_open_work")


def footage_of_open_projects() -> Subquery:
    """Footage (media_asset_id) of Studio projects that are planned or active. A Reup
    project's sources are a working list and are not held by it."""
    open_status = (StudioProjectStatus.PLANNED, StudioProjectStatus.ACTIVE)
    return (
        select(StudioAsset.media_asset_id.label("media_asset_id"))
        .join(StudioProject, StudioProject.id == StudioAsset.project_id)
        .where(
            StudioProject.status.in_(open_status),
            StudioProject.kind == StudioProjectKind.STUDIO,
        )
        .subquery("open_project_footage")
    )


def shoot_dates() -> Subquery:
    """(media_asset_id, shot_at) for footage whose shoot has a date, as the start of that
    day in UTC."""
    return (
        select(
            StudioAsset.media_asset_id.label("media_asset_id"),
            func.timezone("UTC", cast(StudioShoot.shoot_date, DateTime)).label("shot_at"),
        )
        .join(StudioShoot, StudioShoot.id == StudioAsset.shoot_id)
        .where(StudioShoot.shoot_date.is_not(None))
        .subquery("shoot_dates")
    )
