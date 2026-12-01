"""Media query/command services. Every function is organization-scoped."""

from __future__ import annotations

import math
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import Select, and_, case, exists, func, or_, select, update
from sqlalchemy.orm import Session, aliased, selectinload

from affilio.core.enums import (
    HandoffStatus,
    IngestSource,
    MediaAssetKind,
    MediaAssetStatus,
    MediaVariantKind,
    MediaVariantStatus,
    ScanJobStatus,
    ScanTrigger,
    ThumbnailStatus,
)
from affilio.core.errors import AppError, NotFoundError
from affilio.modules.identity import workspaces
from affilio.modules.media import classification
from affilio.modules.media.errors import (
    InvalidMediaPathError,
    MediaRootNotConfiguredError,
    MediaRootUnavailableError,
    ScanAlreadyActiveError,
    ScanNotCancellableError,
)
from affilio.modules.media.models import (
    MediaAsset,
    MediaContentCategory,
    MediaFileVariant,
    MediaRoot,
    MediaScanJob,
    MediaUpload,
)
from affilio.modules.media.roots import ROOT_KEYS, SCANNABLE_KINDS, MediaRootRegistry
from affilio.modules.media.schemas import (
    AssetCategoryResponse,
    AssetExportStatus,
    ExportJobResponse,
    HandoffDecision,
    MediaAssetDetail,
    MediaAssetSummary,
    MediaRootStatus,
    MediaStats,
    MediaVariantResponse,
    Orientation,
    PaginatedAssets,
    RootScanState,
    ScanJobResponse,
    ScanStatusResponse,
    SortKey,
)
from affilio.modules.taxonomy import service as taxonomy_service

MAX_PAGE_SIZE = 100


@dataclass(slots=True)
class AssetFilters:
    q: str | None = None
    status: MediaAssetStatus | None = None
    asset_kind: MediaAssetKind | None = None
    handoff_status: HandoffStatus | None = None
    orientation: Orientation | None = None
    has_proxy: bool | None = None
    video_codec: str | None = None
    duplicates_only: bool = False
    category_id: uuid.UUID | None = None  # includes descendants
    uncategorized: bool = False  # no assignment at all, or only the Uncategorized fallback
    production_period: str | None = None  # exact "YYYY-MM"
    # Facet filters (fast track F2): each is a category under the matching facet root.
    production_owner_id: uuid.UUID | None = None
    product_category_id: uuid.UUID | None = None
    content_type_id: uuid.UUID | None = None
    ingest_source: IngestSource | None = None
    uploaded_by_user_id: uuid.UUID | None = None
    # Videos tabs: "library" hides published videos, and rejected ones unless the review filter
    # asks for them; "published" shows only videos with a published publication; None = all.
    view: str | None = None
    sort: SortKey = "newest"
    page: int = 1
    page_size: int = 24


# ---------------------------------------------------------------------------- roots


def root_statuses(
    session: Session, organization_id: uuid.UUID, registry: MediaRootRegistry
) -> list[MediaRootStatus]:
    rows = registry.ensure_db_roots(session, organization_id)
    statuses: list[MediaRootStatus] = []
    for key, (kind, access, name) in ROOT_KEYS.items():
        binding = registry.get(key)
        if key == "studio" and binding is None:
            continue  # Studio is optional: an installation without it shows no extra root
        row = rows[key]
        availability = binding.availability() if binding else None
        statuses.append(
            MediaRootStatus(
                id=row.id,
                key=key,
                kind=kind,
                access=access,
                name=row.name or name,
                configured=binding is not None,
                exists=bool(availability and availability.exists),
                readable=bool(availability and availability.readable),
                writable=bool(availability and availability.writable),
                scan_enabled=row.scan_enabled,
                last_scan_at=row.last_scan_at,
            )
        )
    return statuses


# ---------------------------------------------------------------------------- scans


def enqueue_scan(
    session: Session,
    organization_id: uuid.UUID,
    registry: MediaRootRegistry,
    *,
    root_key: str = "originals",
    trigger: ScanTrigger = ScanTrigger.MANUAL,
    requested_by: str | None = None,
    full_rescan: bool = False,
    max_attempts: int = 3,
) -> MediaScanJob:
    rows = registry.ensure_db_roots(session, organization_id)
    root = rows.get(root_key)
    if root is None or root.kind not in SCANNABLE_KINDS:
        raise NotFoundError(f"Scannable media root '{root_key}' not found")
    binding = registry.get(root_key)
    if binding is None:
        raise MediaRootNotConfiguredError(
            f"Media root '{root_key}' has no path configured (MEDIA_ORIGINALS_PATH)"
        )
    availability = binding.availability()
    if not availability.readable:
        raise MediaRootUnavailableError(
            f"Media root '{root_key}' is not readable right now; check the mount"
        )
    active = session.scalar(
        select(MediaScanJob).where(
            MediaScanJob.media_root_id == root.id,
            MediaScanJob.status.in_([ScanJobStatus.QUEUED, ScanJobStatus.RUNNING]),
        )
    )
    if active is not None:
        raise ScanAlreadyActiveError(
            "A scan is already queued or running for this root",
            details={"job_id": str(active.id), "status": active.status},
        )
    job = MediaScanJob(
        organization_id=organization_id,
        media_root_id=root.id,
        status=ScanJobStatus.QUEUED,
        trigger=trigger,
        requested_by=requested_by,
        full_rescan=full_rescan,
        max_attempts=max_attempts,
        next_attempt_at=datetime.now(UTC),
    )
    session.add(job)
    session.flush()
    return job


def list_scan_jobs(
    session: Session, organization_id: uuid.UUID, limit: int = 20
) -> list[MediaScanJob]:
    stmt = (
        select(MediaScanJob)
        .options(selectinload(MediaScanJob.root))
        .where(MediaScanJob.organization_id == organization_id)
        .order_by(MediaScanJob.created_at.desc())
        .limit(min(max(limit, 1), 100))
    )
    return list(session.scalars(stmt))


def get_scan_job(session: Session, organization_id: uuid.UUID, job_id: uuid.UUID) -> MediaScanJob:
    job = session.scalar(
        select(MediaScanJob)
        .options(selectinload(MediaScanJob.root))
        .where(MediaScanJob.organization_id == organization_id, MediaScanJob.id == job_id)
    )
    if job is None:
        raise NotFoundError("Scan job not found")
    return job


def scan_retry_backoff(attempt: int) -> timedelta:
    """30 s · 2^(attempt-1), capped at 15 minutes. Shared by the worker and the watchdog."""
    return timedelta(seconds=min(30 * (2 ** max(attempt - 1, 0)), 900))


def cancel_scan(
    session: Session, organization_id: uuid.UUID, job_id: uuid.UUID, *, actor: str | None = None
) -> MediaScanJob:
    """Cancel a queued or running scan (M3C.1 step 1). Does not flush/commit.

    The row is locked so a concurrent claim or watchdog pass sees the final state. A running
    job is marked cancelled immediately; its worker notices at the next fenced checkpoint
    (≤ MEDIA_SCAN_HEARTBEAT_SECONDS or one long file operation later), rolls back everything
    it has not committed yet and stops. Already-committed incremental progress is kept: it is
    idempotent and the next scan continues from it.
    """
    job = session.scalar(
        select(MediaScanJob)
        .where(MediaScanJob.organization_id == organization_id, MediaScanJob.id == job_id)
        .with_for_update(of=MediaScanJob)
    )
    if job is None:
        raise NotFoundError("Scan job not found")
    if job.status not in {ScanJobStatus.QUEUED, ScanJobStatus.RUNNING}:
        raise ScanNotCancellableError(
            f"Scan job is already {job.status.value}", details={"status": job.status.value}
        )
    was_running = job.status == ScanJobStatus.RUNNING
    now = datetime.now(UTC)
    job.status = ScanJobStatus.CANCELLED
    job.finished_at = now
    job.next_attempt_at = None
    note = f"Cancelled by {actor or 'operator'}"
    if was_running:
        note += "; the worker stops at its next checkpoint and discards uncommitted work"
    job.error = note
    session.flush()
    session.refresh(job, attribute_names=["root"])
    return job


def recover_stale_scan_jobs(
    session: Session, *, stale_after: timedelta, now: datetime | None = None
) -> list[MediaScanJob]:
    """Watchdog (M3C.1 step 1): re-queue running jobs whose worker stopped heartbeating.

    A job counts as stale when its last heartbeat (falling back to `started_at`, then
    `created_at`) is older than `stale_after`. Rows are taken with SKIP LOCKED and the status
    predicate, so concurrent watchdogs never recover the same job twice and a second pass is a
    no-op. Retries honour `max_attempts`: the job goes back to the queue with the usual backoff
    while attempts remain and becomes `failed` otherwise. The zombie worker, if it still
    exists, is fenced out by the status change (see `scanner.JobFence`). Does not commit.
    """
    now = now or datetime.now(UTC)
    threshold = now - stale_after
    last_sign_of_life = func.coalesce(
        MediaScanJob.heartbeat_at, MediaScanJob.started_at, MediaScanJob.created_at
    )
    stmt = (
        select(MediaScanJob)
        .where(MediaScanJob.status == ScanJobStatus.RUNNING, last_sign_of_life < threshold)
        .order_by(MediaScanJob.created_at)
        .with_for_update(skip_locked=True, of=MediaScanJob)
    )
    recovered: list[MediaScanJob] = []
    for job in session.scalars(stmt):
        last = job.heartbeat_at or job.started_at or job.created_at
        age = int((now - last).total_seconds())
        note = (
            f"Recovered by watchdog: no heartbeat for {age}s from worker "
            f"{job.worker_id or 'unknown'} (attempt {job.attempt}/{job.max_attempts})"
        )
        if job.attempt >= job.max_attempts:
            job.status = ScanJobStatus.FAILED
            job.finished_at = now
            job.next_attempt_at = None
            note += "; no attempts left"
        else:
            job.status = ScanJobStatus.QUEUED
            job.finished_at = None
            job.next_attempt_at = now + scan_retry_backoff(job.attempt)
        job.error = note
        recovered.append(job)
    session.flush()
    return recovered


def scan_status(
    session: Session, organization_id: uuid.UUID, registry: MediaRootRegistry
) -> ScanStatusResponse:
    roots = root_statuses(session, organization_id, registry)
    active_jobs = list(
        session.scalars(
            select(MediaScanJob)
            .options(selectinload(MediaScanJob.root))
            .where(
                MediaScanJob.organization_id == organization_id,
                MediaScanJob.status.in_([ScanJobStatus.QUEUED, ScanJobStatus.RUNNING]),
            )
            .order_by(MediaScanJob.created_at.desc())
        )
    )
    finished = (
        select(MediaScanJob)
        .options(selectinload(MediaScanJob.root))
        .where(
            MediaScanJob.organization_id == organization_id,
            MediaScanJob.status.in_(
                [ScanJobStatus.SUCCEEDED, ScanJobStatus.FAILED, ScanJobStatus.CANCELLED]
            ),
        )
    )
    newest_first = (MediaScanJob.finished_at.desc().nulls_last(), MediaScanJob.created_at.desc())
    last_completed = session.scalar(finished.order_by(*newest_first))

    by_root: list[RootScanState] = []
    for root in roots:
        if root.kind not in SCANNABLE_KINDS:
            continue
        current = next((job for job in active_jobs if job.root.key == root.key), None)
        last = session.scalar(
            finished.join(MediaScanJob.root)
            .where(MediaRoot.key == root.key)
            .order_by(*newest_first)
        )
        by_root.append(
            RootScanState(
                root_key=root.key,
                current=scan_job_response(current) if current else None,
                last_completed=scan_job_response(last) if last else None,
            )
        )
    current = active_jobs[0] if active_jobs else None
    return ScanStatusResponse(
        current=scan_job_response(current) if current else None,
        last_completed=scan_job_response(last_completed) if last_completed else None,
        by_root=by_root,
        roots=roots,
        worker_hint="Scans and thumbnails run in the background worker (pnpm dev:worker).",
    )


def scan_job_response(job: MediaScanJob) -> ScanJobResponse:
    return ScanJobResponse(
        id=job.id,
        root_key=job.root.key,
        status=job.status,
        trigger=job.trigger,
        attempt=job.attempt,
        max_attempts=job.max_attempts,
        full_rescan=job.full_rescan,
        requested_by=job.requested_by,
        next_attempt_at=job.next_attempt_at,
        started_at=job.started_at,
        finished_at=job.finished_at,
        heartbeat_at=job.heartbeat_at,
        created_at=job.created_at,
        stats=job.stats or {},
        errors=[e for e in (job.errors or []) if isinstance(e, dict)],  # type: ignore[misc]
        error=job.error,
    )


# ---------------------------------------------------------------------------- assets


def _original_subquery():
    return (
        select(
            MediaFileVariant.asset_id.label("asset_id"),
            MediaFileVariant.file_size.label("file_size"),
            MediaFileVariant.relative_path.label("relative_path"),
            MediaFileVariant.file_name.label("file_name"),
        )
        .where(MediaFileVariant.kind.in_([MediaVariantKind.ORIGINAL, MediaVariantKind.FINAL]))
        .subquery()
    )


def _has_proxy_exists():
    proxy = aliased(MediaFileVariant)
    return exists().where(
        and_(
            proxy.asset_id == MediaAsset.id,
            proxy.kind == MediaVariantKind.PROXY,
            proxy.status == MediaVariantStatus.PRESENT,
        )
    )


def _apply_filters(
    stmt: Select, filters: AssetFilters, original, *, organization_id: uuid.UUID, session: Session
) -> Select:
    if filters.category_id:
        tree = classification.tree_for(session, organization_id)
        ids = {filters.category_id, *tree.descendants(filters.category_id)}
        stmt = stmt.where(
            MediaAsset.id.in_(classification.asset_ids_in_categories(session, organization_id, ids))
        )
    for facet_id in (
        filters.production_owner_id,
        filters.product_category_id,
        filters.content_type_id,
    ):
        if facet_id:
            stmt = stmt.where(
                MediaAsset.id.in_(
                    classification.asset_ids_in_categories(session, organization_id, {facet_id})
                )
            )
    if filters.ingest_source:
        stmt = stmt.where(MediaAsset.ingest_source == filters.ingest_source)
    if filters.uploaded_by_user_id:
        stmt = stmt.where(MediaAsset.uploaded_by_user_id == filters.uploaded_by_user_id)
    if filters.production_period:
        stmt = stmt.where(MediaAsset.production_period == filters.production_period)
    if filters.uncategorized:
        fallback = taxonomy_service.ensure_uncategorized(session, organization_id)
        real = (
            select(MediaContentCategory.media_asset_id)
            .where(
                MediaContentCategory.organization_id == organization_id,
                MediaContentCategory.category_id != fallback.id,
            )
            .scalar_subquery()
        )
        stmt = stmt.where(MediaAsset.id.not_in(real))
    if filters.q:
        pattern = f"%{filters.q.strip()}%"
        stmt = stmt.where(
            or_(MediaAsset.title.ilike(pattern), original.c.relative_path.ilike(pattern))
        )
    if filters.status:
        stmt = stmt.where(MediaAsset.status == filters.status)
    if filters.asset_kind:
        stmt = stmt.where(MediaAsset.asset_kind == filters.asset_kind)
    if filters.handoff_status:
        stmt = stmt.where(MediaAsset.handoff_status == filters.handoff_status)
    # A video being deleted is gone for everyone.
    stmt = stmt.where(MediaAsset.deletion_requested_at.is_(None))
    if filters.view == "library":
        stmt = stmt.where(MediaAsset.published_count == 0)
        if not filters.handoff_status:
            stmt = stmt.where(
                or_(
                    MediaAsset.handoff_status.is_(None),
                    MediaAsset.handoff_status != HandoffStatus.REJECTED,
                )
            )
    elif filters.view == "published":
        stmt = stmt.where(MediaAsset.published_count > 0)
    if filters.orientation == "vertical":
        stmt = stmt.where(MediaAsset.height > MediaAsset.width)
    elif filters.orientation == "horizontal":
        stmt = stmt.where(MediaAsset.width > MediaAsset.height)
    elif filters.orientation == "square":
        stmt = stmt.where(MediaAsset.width == MediaAsset.height)
    if filters.has_proxy is True:
        stmt = stmt.where(_has_proxy_exists())
    elif filters.has_proxy is False:
        stmt = stmt.where(~_has_proxy_exists())
    if filters.video_codec:
        stmt = stmt.where(MediaAsset.video_codec == filters.video_codec.lower())
    if filters.duplicates_only:
        stmt = stmt.where(MediaAsset.duplicate_of_id.is_not(None))
    return stmt


def list_assets(
    session: Session,
    organization_id: uuid.UUID,
    filters: AssetFilters,
    *,
    thumbnail_url_prefix: str,
) -> PaginatedAssets:
    page = max(1, filters.page)
    page_size = min(max(1, filters.page_size), MAX_PAGE_SIZE)
    original = _original_subquery()

    base = (
        select(MediaAsset)
        .outerjoin(original, original.c.asset_id == MediaAsset.id)
        .where(MediaAsset.organization_id == organization_id, library_visible())
    )
    base = _apply_filters(base, filters, original, organization_id=organization_id, session=session)

    count_stmt = select(func.count()).select_from(base.order_by(None).subquery())
    total = int(session.scalar(count_stmt) or 0)

    order = {
        "newest": [MediaAsset.created_at.desc(), MediaAsset.id.desc()],
        "oldest": [MediaAsset.created_at.asc(), MediaAsset.id.asc()],
        "title": [MediaAsset.title.asc(), MediaAsset.id.asc()],
        "duration": [MediaAsset.duration_seconds.desc().nulls_last(), MediaAsset.id.desc()],
        "size": [original.c.file_size.desc().nulls_last(), MediaAsset.id.desc()],
        "last_seen": [MediaAsset.last_seen_at.desc(), MediaAsset.id.desc()],
    }[filters.sort]
    stmt = (
        base.options(
            selectinload(MediaAsset.variants).selectinload(MediaFileVariant.root),
            selectinload(MediaAsset.category_assignments).selectinload(
                MediaContentCategory.category
            ),
        )
        .order_by(*order)
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    assets = list(session.scalars(stmt))
    items = [asset_summary(asset, thumbnail_url_prefix=thumbnail_url_prefix) for asset in assets]
    return PaginatedAssets(
        items=items,
        page=page,
        page_size=page_size,
        total=total,
        total_pages=max(1, math.ceil(total / page_size)) if total else 0,
    )


def library_visible():
    """Condition for the ordinary (organization-wide) library: no client workspace footage and
    no Studio imports. Studio scopes its own assets by workspace instead."""
    return and_(
        MediaAsset.asset_kind != MediaAssetKind.IMPORT,
        or_(
            MediaAsset.workspace_id.is_(None),
            MediaAsset.workspace_id.not_in(workspaces.client_workspace_ids()),
        ),
    )


def owned_by_prefix(
    session: Session, organization_id: uuid.UUID, prefix: str
) -> list[tuple[uuid.UUID, uuid.UUID | None]]:
    """(asset, workspace) of every original under a folder of the originals root."""
    rows = session.execute(
        select(MediaAsset.id, MediaAsset.workspace_id)
        .join(MediaFileVariant, MediaFileVariant.asset_id == MediaAsset.id)
        .where(
            MediaAsset.organization_id == organization_id,
            MediaFileVariant.kind == MediaVariantKind.ORIGINAL,
            MediaFileVariant.relative_path.startswith(f"{prefix}/", autoescape=True),
        )
    )
    return [(row[0], row[1]) for row in rows]


def set_workspace(
    session: Session,
    organization_id: uuid.UUID,
    asset_ids: list[uuid.UUID],
    workspace_id: uuid.UUID,
) -> int:
    """Give unowned assets to a workspace. Owned assets are never moved."""
    done = session.execute(
        update(MediaAsset)
        .where(
            MediaAsset.organization_id == organization_id,
            MediaAsset.id.in_(asset_ids),
            MediaAsset.workspace_id.is_(None),
        )
        .values(workspace_id=workspace_id)
        .execution_options(synchronize_session="fetch")
    )
    return done.rowcount


def get_asset(session: Session, organization_id: uuid.UUID, asset_id: uuid.UUID) -> MediaAsset:
    asset = session.scalar(
        select(MediaAsset)
        .options(
            selectinload(MediaAsset.variants).selectinload(MediaFileVariant.root),
            selectinload(MediaAsset.category_assignments).selectinload(
                MediaContentCategory.category
            ),
        )
        .where(
            MediaAsset.organization_id == organization_id,
            MediaAsset.id == asset_id,
            library_visible(),
        )
    )
    if asset is None:
        raise NotFoundError("Media asset not found")
    return asset


def _asset_categories(asset: MediaAsset) -> list[AssetCategoryResponse]:
    out: list[AssetCategoryResponse] = []
    for a in sorted(
        asset.category_assignments,
        key=lambda x: (not x.is_primary, x.created_at or datetime.min.replace(tzinfo=UTC)),
    ):
        chain: list[str] = []
        node = a.category
        guard = 0
        while node is not None and guard < 10:
            chain.append(node.name)
            node = node.parent
            guard += 1
        out.append(
            AssetCategoryResponse(
                category_id=a.category_id,
                slug=a.category.slug,
                name=a.category.name,
                path=" / ".join(reversed(chain)),
                is_primary=a.is_primary,
                assignment_source=a.assignment_source,
                facet=a.category.facet,
            )
        )
    return out


def preview_variant(asset: MediaAsset) -> MediaFileVariant | None:
    """The file a browser preview streams: a present publish-ready export of a final when
    one exists (H.264, smaller), else the asset's main file. None when nothing is present."""
    if asset.asset_kind == MediaAssetKind.FINAL:
        export = asset.variant(MediaVariantKind.EXPORT)
        if export is not None and export.status == MediaVariantStatus.PRESENT:
            return export
    main = asset.main_variant()
    if main is not None and main.status == MediaVariantStatus.PRESENT:
        return main
    return None


def _summary_fields(asset: MediaAsset, *, thumbnail_url_prefix: str) -> dict:
    original = asset.main_variant()
    proxy = asset.variant(MediaVariantKind.PROXY)
    previewable = asset.status == MediaAssetStatus.ACTIVE and preview_variant(asset) is not None
    return {
        "id": asset.id,
        "title": asset.title,
        "ingest_source": asset.ingest_source,
        "uploaded_by_user_id": asset.uploaded_by_user_id,
        "revision_of_asset_id": asset.revision_of_asset_id,
        "published_count": asset.published_count or 0,
        "root_key": original.root.key if original is not None else None,
        "preview_url": f"{thumbnail_url_prefix}/{asset.id}/stream" if previewable else None,
        "folder_path": (
            classification.folder_of(original.relative_path) if original is not None else None
        ),
        "categories": _asset_categories(asset),
        "classification_changed_at": asset.classification_changed_at,
        "production_period": asset.production_period,
        "status": asset.status,
        "asset_kind": asset.asset_kind,
        "handoff_status": asset.handoff_status,
        "orientation": asset.orientation,
        "duration_seconds": asset.duration_seconds,
        "width": asset.width,
        "height": asset.height,
        "frame_rate": asset.frame_rate,
        "video_codec": asset.video_codec,
        "audio_codec": asset.audio_codec,
        "pixel_format": asset.pixel_format,
        "bit_depth": asset.bit_depth,
        "bit_rate": asset.bit_rate,
        "container_format": asset.container_format,
        "file_size": original.file_size if original else None,
        "relative_path": original.relative_path if original else None,
        "file_name": original.file_name if original else None,
        "has_proxy": bool(proxy and proxy.status == MediaVariantStatus.PRESENT),
        "thumbnail_status": asset.thumbnail_status,
        "thumbnail_url": (
            f"{thumbnail_url_prefix}/{asset.id}/thumbnail"
            if asset.thumbnail_status == ThumbnailStatus.READY
            else None
        ),
        "duplicate_of_id": asset.duplicate_of_id,
        "first_seen_at": asset.first_seen_at,
        "last_seen_at": asset.last_seen_at,
        "missing_since": asset.missing_since,
        "created_at": asset.created_at,
        "updated_at": asset.updated_at,
    }


def asset_summary(asset: MediaAsset, *, thumbnail_url_prefix: str) -> MediaAssetSummary:
    return MediaAssetSummary(**_summary_fields(asset, thumbnail_url_prefix=thumbnail_url_prefix))


def variant_response(v: MediaFileVariant) -> MediaVariantResponse:
    return MediaVariantResponse(
        id=v.id,
        kind=v.kind,
        status=v.status,
        root_key=v.root.key if v.root else "",
        relative_path=v.relative_path,
        file_name=v.file_name,
        extension=v.extension,
        file_size=v.file_size,
        modified_at=v.modified_at,
        content_hash=v.content_hash,
        duration_seconds=v.duration_seconds,
        width=v.width,
        height=v.height,
        frame_rate=v.frame_rate,
        video_codec=v.video_codec,
        audio_codec=v.audio_codec,
        pixel_format=v.pixel_format,
        bit_depth=v.bit_depth,
        bit_rate=v.bit_rate,
        container_format=v.container_format,
        rotation=v.rotation,
        probed_at=v.probed_at,
        probe_error=v.probe_error,
        last_seen_at=v.last_seen_at,
        missing_since=v.missing_since,
        derived_from_variant_id=v.derived_from_variant_id,
        recipe_key=v.recipe_key,
    )


def export_job_response(job) -> ExportJobResponse:
    return ExportJobResponse(
        id=job.id,
        media_asset_id=job.media_asset_id,
        status=job.status,
        trigger=job.trigger,
        recipe_key=job.recipe_key,
        attempt=job.attempt,
        max_attempts=job.max_attempts,
        requested_by=job.requested_by,
        error_code=job.error_code,
        error=job.error,
        stats=job.stats or {},
        created_at=job.created_at,
        started_at=job.started_at,
        finished_at=job.finished_at,
        heartbeat_at=job.heartbeat_at,
    )


def asset_export_status(
    session: Session, asset: MediaAsset, registry: MediaRootRegistry, settings
) -> AssetExportStatus | None:
    from affilio.modules.media import exports as exports_module

    state = exports_module.asset_export_state(session, asset, registry, settings)
    if state is None:
        return None
    return AssetExportStatus(
        state=state.state,
        detail=state.detail,
        job=export_job_response(state.job) if state.job else None,
        export=variant_response(state.export) if state.export else None,
        can_export=state.can_export,
    )


def asset_detail(
    session: Session,
    asset: MediaAsset,
    *,
    thumbnail_url_prefix: str,
    registry: MediaRootRegistry | None = None,
    settings=None,
) -> MediaAssetDetail:
    duplicates = list(
        session.scalars(
            select(MediaAsset.id)
            .where(MediaAsset.duplicate_of_id == asset.id)
            .order_by(MediaAsset.created_at)
        )
    )
    variants = [variant_response(v) for v in asset.variants]
    return MediaAssetDetail(
        **_summary_fields(asset, thumbnail_url_prefix=thumbnail_url_prefix),
        handoff_note=asset.handoff_note,
        handoff_reviewed_at=asset.handoff_reviewed_at,
        handoff_reviewed_by=asset.handoff_reviewed_by,
        probe_error=asset.probe_error,
        thumbnail_error=asset.thumbnail_error,
        thumbnail_attempts=asset.thumbnail_attempts,
        rotation=asset.rotation,
        variants=variants,
        duplicates=duplicates,
        export=(
            asset_export_status(session, asset, registry, settings)
            if registry is not None and settings is not None
            else None
        ),
    )


def media_stats(session: Session, organization_id: uuid.UUID) -> MediaStats:
    original = _original_subquery()
    row = session.execute(
        select(
            func.count(MediaAsset.id),
            func.count(case((MediaAsset.asset_kind == MediaAssetKind.FOOTAGE, 1))),
            func.count(case((MediaAsset.asset_kind == MediaAssetKind.FINAL, 1))),
            func.count(case((MediaAsset.handoff_status == HandoffStatus.PENDING_REVIEW, 1))),
            func.count(case((MediaAsset.handoff_status == HandoffStatus.APPROVED, 1))),
            func.count(case((MediaAsset.handoff_status == HandoffStatus.REJECTED, 1))),
            func.count(case((MediaAsset.status == MediaAssetStatus.ACTIVE, 1))),
            func.count(case((MediaAsset.status == MediaAssetStatus.MISSING, 1))),
            func.count(case((MediaAsset.status == MediaAssetStatus.UNSUPPORTED, 1))),
            func.count(case((MediaAsset.duplicate_of_id.is_not(None), 1))),
            func.count(case((_has_proxy_exists(), 1))),
            func.count(case((MediaAsset.thumbnail_status == ThumbnailStatus.PENDING, 1))),
            func.count(case((MediaAsset.thumbnail_status == ThumbnailStatus.READY, 1))),
            func.count(case((MediaAsset.thumbnail_status == ThumbnailStatus.FAILED, 1))),
            func.coalesce(func.sum(original.c.file_size), 0),
            func.coalesce(func.sum(MediaAsset.duration_seconds), 0.0),
        )
        .select_from(MediaAsset)
        .outerjoin(original, original.c.asset_id == MediaAsset.id)
        .where(MediaAsset.organization_id == organization_id, library_visible())
    ).one()
    return MediaStats(
        total=row[0],
        footage=row[1],
        finals=row[2],
        finals_pending_review=row[3],
        finals_approved=row[4],
        finals_rejected=row[5],
        active=row[6],
        missing=row[7],
        unsupported=row[8],
        duplicates=row[9],
        with_proxy=row[10],
        thumbnails_pending=row[11],
        thumbnails_ready=row[12],
        thumbnails_failed=row[13],
        total_bytes=int(row[14]),
        total_duration_seconds=float(row[15]),
    )


class HandoffNotApplicableError(AppError):
    status_code = 409
    code = "handoff_not_applicable"


class HandoffNoteRequiredError(AppError):
    status_code = 422
    code = "handoff_note_required"


def review_handoff(
    session: Session,
    organization_id: uuid.UUID,
    asset_id: uuid.UUID,
    decision: HandoffDecision,
    *,
    actor: str = "api",
) -> MediaAsset:
    """Record a human handoff decision for a FINAL asset. Footage cannot be approved."""
    asset = get_asset(session, organization_id, asset_id)
    if asset.asset_kind != MediaAssetKind.FINAL:
        raise HandoffNotApplicableError("Only final videos go through the handoff review")
    if asset.status != MediaAssetStatus.ACTIVE and decision.status == HandoffStatus.APPROVED:
        raise HandoffNotApplicableError("A missing or unsupported final cannot be approved")
    note = (decision.note or "").strip() or None
    if decision.status in {HandoffStatus.APPROVED, HandoffStatus.REJECTED} and not note:
        raise HandoffNoteRequiredError("Approving or rejecting a final requires a note")
    asset.handoff_status = decision.status
    asset.handoff_note = note
    asset.handoff_reviewed_at = datetime.now(UTC)
    asset.handoff_reviewed_by = actor
    session.flush()
    return asset


PREVIEW_MEDIA_TYPES = {
    ".mp4": "video/mp4",
    ".m4v": "video/x-m4v",
    ".mov": "video/quicktime",
    ".webm": "video/webm",
    ".mkv": "video/x-matroska",
}


def preview_path(
    session: Session, organization_id: uuid.UUID, asset_id: uuid.UUID, registry: MediaRootRegistry
) -> tuple[Path, str]:
    """On-disk file and media type for the browser preview of an asset. The variant is chosen
    server-side (`preview_variant`) and resolved through its own root (legacy finals, AFFILIO
    uploads, originals or exports), so no client input ever names a path."""
    asset = get_asset(session, organization_id, asset_id)
    variant = preview_variant(asset)
    if variant is None or asset.status != MediaAssetStatus.ACTIVE:
        raise NotFoundError("No previewable file for this asset")
    try:
        path = registry.resolve_variant(variant)
    except (MediaRootNotConfiguredError, InvalidMediaPathError) as exc:
        raise NotFoundError("Preview file is not reachable from this server") from exc
    if path.is_symlink() or not path.is_file():
        raise NotFoundError("Preview file missing")
    extension = (variant.extension or "").lower()
    media_type = PREVIEW_MEDIA_TYPES.get(extension, "application/octet-stream")
    return path, media_type


def thumbnail_path(
    session: Session, organization_id: uuid.UUID, asset_id: uuid.UUID, registry: MediaRootRegistry
) -> Path:
    """Resolve the on-disk thumbnail for an asset; the client never supplies a path."""
    asset = get_asset(session, organization_id, asset_id)
    variant = asset.variant(MediaVariantKind.THUMBNAIL)
    thumbs = registry.thumbnails
    if (
        asset.thumbnail_status != ThumbnailStatus.READY
        or variant is None
        or variant.status != MediaVariantStatus.PRESENT
        or thumbs is None
    ):
        raise NotFoundError("Thumbnail not available")
    path = thumbs.resolve(variant.relative_path)
    if not path.is_file():
        raise NotFoundError("Thumbnail file missing")
    return path


def list_approved_finals(session: Session, organization_id: uuid.UUID) -> list[MediaAsset]:
    """Final videos approved for distribution and present on disk (R1 autopilot candidates),
    newest first, with category assignments loaded for channel routing."""
    return list(
        session.scalars(
            select(MediaAsset)
            .options(
                selectinload(MediaAsset.category_assignments).selectinload(
                    MediaContentCategory.category
                )
            )
            .where(
                MediaAsset.organization_id == organization_id,
                MediaAsset.asset_kind == MediaAssetKind.FINAL,
                MediaAsset.handoff_status == HandoffStatus.APPROVED,
                MediaAsset.status == MediaAssetStatus.ACTIVE,
            )
            .order_by(MediaAsset.created_at.desc())
        )
    )


# ---------------------------------------------------------------------------- published, delete


def set_published_stats(
    session: Session, asset_id: uuid.UUID, *, count: int, first_at: datetime | None
) -> None:
    """Called by the publishing module, which owns publications (Videos > Published tab)."""
    asset = session.get(MediaAsset, asset_id)
    if asset is not None:
        asset.published_count = count
        asset.first_published_at = first_at


class VideoNotDeletableError(AppError):
    status_code = 409
    code = "video_not_deletable"


def deletion_blocker(session: Session, asset: MediaAsset) -> str | None:
    """Why this video cannot be deleted by AFFILIO, or None. Publications are checked by the
    caller (publishing owns them)."""
    if asset.deletion_requested_at is not None:
        return "This video is already being deleted"
    if asset.asset_kind != MediaAssetKind.FINAL or asset.ingest_source != IngestSource.UPLOAD:
        return (
            "Only videos uploaded through AFFILIO can be deleted here; footage and videos in the "
            "shared FINAL folder are never deleted by AFFILIO"
        )
    replaced = session.scalar(
        select(func.count(MediaUpload.id)).where(MediaUpload.replaces_asset_id == asset.id)
    )
    if replaced:
        return "A newer upload is a revision of this video"
    return None


def request_deletion(session: Session, asset: MediaAsset, *, actor: str) -> MediaAsset:
    reason = deletion_blocker(session, asset)
    if reason:
        raise VideoNotDeletableError(reason)
    asset.deletion_requested_at = datetime.now(UTC)
    asset.deletion_requested_by = actor[:255]
    session.flush()
    return asset
