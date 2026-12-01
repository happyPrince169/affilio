"""The Studio ingest queue and pipeline (F0).

Stages, each committed before the next: fingerprint → analysis (frame map) → CFR working copy →
slates and shots → done. A job that stops anywhere (crash, restart, lost worker) continues after
its last committed stage; the working copy appears under its final name only when complete. The
original is opened for reading only, and is checked again at the end: if it changed meanwhile,
nothing is marked ready and the job starts over.
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import subprocess
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from itertools import pairwise
from pathlib import Path, PurePosixPath
from typing import Any

import structlog
from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session, aliased, selectinload

from affilio.core.config import Settings
from affilio.core.enums import (
    MediaAssetKind,
    MediaVariantKind,
    MediaVariantStatus,
    StudioIdentification,
    StudioIngestJobStatus,
    StudioIngestStage,
    StudioMediaType,
    StudioProcessingStatus,
    StudioProxyState,
    StudioShotOrigin,
)
from affilio.core.redaction import Redactor
from affilio.modules.media import ingest as media_ingest
from affilio.modules.media.errors import InvalidMediaPathError, MediaRootNotConfiguredError
from affilio.modules.media.fingerprint import quick_fingerprint
from affilio.modules.media.models import MediaAsset, MediaFileVariant, MediaRoot
from affilio.modules.media.probe import FFprobe, ProbeError
from affilio.modules.media.roots import MediaRootRegistry
from affilio.modules.media.service import scan_retry_backoff
from affilio.modules.studio import resources, slate, storage, takes, video
from affilio.modules.studio.models import (
    StudioAsset,
    StudioIngestJob,
    StudioIngestRun,
    StudioTake,
)
from affilio.modules.studio.storage import sha256 as full_hash
from affilio.modules.studio.timing import (
    SourceAnalysis,
    TimingError,
    analyze_source,
    packet_timestamps,
)
from affilio.modules.studio.workers import db_now

log = structlog.get_logger("affilio.studio.ingest")

STAGES = list(StudioIngestStage)
SLATE_GAP_SECONDS = 3
MTIME_TOLERANCE_SECONDS = 2


class IngestError(Exception):
    def __init__(self, code: str, message: str, *, retry: bool, free: bool = False) -> None:
        super().__init__(message)
        self.free = free  # nobody's fault (storage away, file still copying): no attempt used
        self.code = code
        self.message = message
        self.retry = retry


class IngestAborted(Exception):  # noqa: N818 - control flow, not an error
    """The job was recovered or claimed by another worker."""


# ------------------------------------------------------------------------------- queue


def enqueue(
    session: Session, asset: StudioAsset, *, max_attempts: int, restart: bool = False
) -> tuple[StudioIngestJob, bool]:
    """Make sure the asset has a job. Returns (job, queued): a running, queued or finished job
    is returned as it is, so repeating the request changes nothing. `restart` (operator) starts
    a finished job again from the beginning."""
    job = session.scalar(
        select(StudioIngestJob).where(StudioIngestJob.studio_asset_id == asset.id).with_for_update()
    )
    active = (StudioIngestJobStatus.QUEUED, StudioIngestJobStatus.RUNNING)
    if job is not None and (
        job.status in active or (job.status == StudioIngestJobStatus.SUCCEEDED and not restart)
    ):
        return job, False
    if job is None:
        job = StudioIngestJob(organization_id=asset.organization_id, studio_asset_id=asset.id)
        session.add(job)
    elif restart:
        job.stage = StudioIngestStage.QUEUED
        job.source = None
    job.status = StudioIngestJobStatus.QUEUED
    job.attempt = 0
    job.max_attempts = max_attempts
    job.next_attempt_at = job.queued_at = db_now(session)
    job.lane_id = asset.project_id or asset.workspace_id
    job.finished_at = None
    job.error = job.error_code = None
    asset.processing_status = StudioProcessingStatus.QUEUED
    asset.processing_error = None
    session.flush()
    return job, True


_CLAIM_LOCK = 0x5D10  # any constant: serializes claims so the limits below are exact


def claim_next(
    session: Session,
    worker_id: str,
    *,
    host: str = "",
    max_running: int = 1,
    max_running_per_host: int = 1,
) -> StudioIngestJob | None:
    """Claim the next job of the lane served longest ago, within the concurrency limits."""
    session.execute(select(func.pg_advisory_xact_lock(_CLAIM_LOCK)))
    running = session.execute(
        select(func.count(), func.count().filter(StudioIngestJob.worker_host == host)).where(
            StudioIngestJob.status == StudioIngestJobStatus.RUNNING
        )
    ).one()
    if running[0] >= max_running or running[1] >= max_running_per_host:
        return None
    now = db_now(session)
    due = (
        StudioIngestJob.status == StudioIngestJobStatus.QUEUED,
        or_(StudioIngestJob.next_attempt_at.is_(None), StudioIngestJob.next_attempt_at <= now),
    )
    lanes = select(StudioIngestJob.lane_id).where(*due).distinct().subquery()
    served = aliased(StudioIngestJob)
    last_served = (
        select(served.started_at)
        .where(served.lane_id == lanes.c.lane_id, served.started_at.is_not(None))
        .order_by(served.started_at.desc())
        .limit(1)
        .scalar_subquery()
    )
    lane = session.scalar(
        select(lanes.c.lane_id).order_by(last_served.asc().nulls_first(), lanes.c.lane_id).limit(1)
    )
    if lane is None:
        return None
    job = session.scalar(
        select(StudioIngestJob)
        .where(*due, StudioIngestJob.lane_id == lane)
        .order_by(StudioIngestJob.queued_at, StudioIngestJob.id)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    if job is None:
        return None
    job.status = StudioIngestJobStatus.RUNNING
    job.attempt += 1
    job.started_at = job.heartbeat_at = now
    job.worker_id, job.worker_host = worker_id, host
    job.error = job.error_code = None
    job.asset.processing_status = StudioProcessingStatus.PROCESSING
    session.flush()
    return job


def record_run(
    session: Session, job: StudioIngestJob, outcome: str, error_code: str | None
) -> None:
    """Append this attempt to the measurements; call before the job's next due time is set.
    `wait` is the time it was due but not started."""
    now = db_now(session)
    started = job.started_at or now
    due = max(job.queued_at, min(job.next_attempt_at or job.queued_at, started))
    stats = job.stats or {}
    session.add(
        StudioIngestRun(
            organization_id=job.organization_id,
            workspace_id=job.asset.workspace_id,
            studio_asset_id=job.studio_asset_id,
            attempt=job.attempt,
            worker_host=job.worker_host,
            queued_at=job.queued_at,
            started_at=started,
            finished_at=now,
            outcome=outcome,
            error_code=error_code,
            wait_seconds=max(0.0, (started - due).total_seconds()),
            run_seconds=max(0.0, (now - started).total_seconds()),
            media_seconds=stats.get("duration_seconds"),
            source_bytes=(job.source or {}).get("size"),
            working_bytes=stats.get("working_bytes"),
            stats=dict(stats),
        )
    )


def recover_stale(session: Session, *, stale_after: timedelta) -> list[StudioIngestJob]:
    """Re-queue jobs whose lease ran out; they resume after their last finished stage."""
    return _requeue(
        session,
        func.coalesce(StudioIngestJob.heartbeat_at, StudioIngestJob.created_at)
        < db_now(session) - stale_after,
    )


def release(session: Session, worker_prefix: str) -> list[StudioIngestJob]:
    """Re-queue at once what processes with this id prefix left behind. Only for a caller that
    knows they are gone (it holds their slot lock) or that it is itself not running anything."""
    return _requeue(session, StudioIngestJob.worker_id.startswith(worker_prefix, autoescape=True))


def _requeue(session: Session, condition) -> list[StudioIngestJob]:
    now = db_now(session)
    jobs = list(
        session.scalars(
            select(StudioIngestJob)
            .where(StudioIngestJob.status == StudioIngestJobStatus.RUNNING, condition)
            .with_for_update(skip_locked=True)
        )
    )
    for job in jobs:
        lost = job.attempt >= job.max_attempts
        record_run(session, job, "failed" if lost else "retried", "worker_lost")
        if lost:
            job.status = StudioIngestJobStatus.FAILED
            job.finished_at = now
            job.asset.processing_status = StudioProcessingStatus.FAILED
            job.asset.processing_error = "The Studio worker stopped while processing this file"
        else:
            job.status = StudioIngestJobStatus.QUEUED
            job.next_attempt_at = now
            job.asset.processing_status = StudioProcessingStatus.QUEUED
        job.error_code = "worker_lost"
        job.error = f"No heartbeat from the worker (attempt {job.attempt}/{job.max_attempts})"
    session.flush()
    return jobs


# ---------------------------------------------------------------------------- pipeline


@dataclass(frozen=True, slots=True)
class _Fence:
    job_id: uuid.UUID
    worker_id: str
    attempt: int

    def clauses(self):
        return (
            StudioIngestJob.id == self.job_id,
            StudioIngestJob.status == StudioIngestJobStatus.RUNNING,
            StudioIngestJob.worker_id == self.worker_id,
            StudioIngestJob.attempt == self.attempt,
        )


def working_relative_path(asset_id: uuid.UUID, digest: str) -> str:
    """Named after its content: two workers can never replace each other's file."""
    name = f"{video.WORKING_RECIPE}-{digest[:16]}.mp4"
    return f"working/{asset_id.hex[:2]}/{asset_id}/{name}"


def parse_recorded_at(value: str | None) -> datetime | None:
    try:
        parsed = datetime.fromisoformat((value or "").replace("Z", "+00:00"))
    except ValueError:
        return None
    parsed = parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    return parsed if parsed.year > 1971 else None  # cameras without a clock write the epoch


def same_source(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """Same file? Machines mount the same storage differently and round its times, so times
    may differ a little; size and sampled content may not."""
    return (
        a["size"] == b["size"]
        and a["fingerprint"] == b["fingerprint"]
        and abs(a["mtime_ns"] - b["mtime_ns"]) <= MTIME_TOLERANCE_SECONDS * 1e9
    )


class StudioIngestor:
    def __init__(
        self,
        settings: Settings,
        registry: MediaRootRegistry,
        session_factory: Callable[[], Session],
        *,
        worker_id: str,
        after_stage: Callable[[StudioIngestStage], None] | None = None,
    ) -> None:
        self.settings = settings
        self.registry = registry
        self.session_factory = session_factory
        self.worker_id = worker_id
        self.after_stage = after_stage  # test hook: interrupt between stages
        self.redactor = Redactor.from_settings(settings)
        self.prober = FFprobe(settings.media_ffprobe_path, settings.media_probe_timeout_seconds)
        self.on_beat: Callable[[Session], None] | None = None  # the worker's own heartbeat
        self.scratch: storage.Scratch | None = None
        self.meter: resources.Meter | None = None
        self._last_beat = self._last_try = 0.0
        self._local_working: Path | None = None

    # -------------------------------------------------------------- entry point
    def run(self, job_id: uuid.UUID) -> None:
        """Run one claimed job to its end. Commits."""
        with self.session_factory() as session:
            job = session.get(StudioIngestJob, job_id)
            if job is None:
                return
            fence = _Fence(job.id, self.worker_id, job.attempt)
            session.commit()
            self._last_beat = self._last_try = time.monotonic()
            self._local_working = None
            if self.settings.studio_scratch_path is not None:
                self.scratch = storage.Scratch(self.settings.studio_scratch_path, job_id)
            with resources.Meter() as self.meter:
                self._guarded(session, job, fence)
            if self.scratch is not None and self._is_over(session, fence):
                self.scratch.remove()
            self.scratch = None

    def _is_over(self, session: Session, fence: _Fence) -> bool:
        """Finished or someone else's now: the local copies are of no more use here."""
        try:
            job = session.get(StudioIngestJob, fence.job_id, populate_existing=True)
            session.commit()
        except DBAPIError:
            return False
        return job is None or job.status in (
            StudioIngestJobStatus.SUCCEEDED,
            StudioIngestJobStatus.FAILED,
        )

    def _guarded(self, session: Session, job: StudioIngestJob, fence: _Fence) -> None:
        try:
            try:
                self._execute(session, job, fence)
            except IngestAborted:
                session.rollback()
                log.warning("studio.ingest.aborted", job_id=str(fence.job_id))
            except IngestError as exc:
                session.rollback()
                self._fail(session, fence, self._blame(exc))
            except storage.TransferError as exc:
                session.rollback()
                error = IngestError("transfer_failed", str(exc), retry=True)
                self._fail(session, fence, self._blame(error))
            except (video.FfmpegError, OSError, ProbeError) as exc:
                session.rollback()
                code = getattr(exc, "code", None) or exc.__class__.__name__.lower()
                error = IngestError(str(code)[:64], str(exc), retry=True)
                self._fail(session, fence, self._blame(error))
            except DBAPIError:
                raise
            except Exception as exc:  # never swallowed: recorded and retried
                session.rollback()
                log.exception("studio.ingest.unexpected", job_id=str(fence.job_id))
                self._fail(
                    session,
                    fence,
                    IngestError("unexpected", f"{exc.__class__.__name__}: {exc}", retry=True),
                )

        except DBAPIError as exc:
            # The database is away: nothing can be recorded. The job stays leased; this worker
            # (or, once the lease ran out, another) takes it up again after its last stage.
            log.warning("studio.ingest.database_lost", error=exc.__class__.__name__)
            with contextlib.suppress(DBAPIError):
                session.rollback()

    def _blame(self, exc: IngestError) -> IngestError:
        """An error while the storage is away is the storage's, not the file's."""
        away = storage.problem(self.settings, self.registry) if exc.retry else None
        if away is None:
            return exc
        return IngestError(
            "storage_unavailable", f"Storage is not available ({away})", retry=True, free=True
        )

    def _execute(self, session: Session, job: StudioIngestJob, fence: _Fence) -> None:
        asset = session.scalar(
            select(StudioAsset)
            .options(
                selectinload(StudioAsset.media_asset)
                .selectinload(MediaAsset.variants)
                .selectinload(MediaFileVariant.root)
            )
            .where(StudioAsset.id == job.studio_asset_id)
        )
        if asset is None:
            raise IngestError("asset_missing", "The Studio asset is gone", retry=False)
        path, variant = self._source(session, asset)
        identity = self._identity(path)
        if job.source is not None and not same_source(job.source, identity):
            job.stage = StudioIngestStage.QUEUED  # another file now: earlier stages are void
            job.stats = {}
        timings: dict[str, Any] = dict(job.stats or {})
        is_video = asset.media_type == StudioMediaType.VIDEO

        if self._before(job, StudioIngestStage.FINGERPRINTED):
            if self.scratch is not None:
                _, asset.content_hash = self._input(path, identity, None, fence, timings)
            else:
                with _timer(timings, "fingerprint_seconds"):
                    asset.content_hash = full_hash(path, self._beat(fence))
            if not same_source(self._identity(path), identity):
                raise IngestError("source_changed", "The file is still changing", retry=True)
            variant.content_hash = asset.content_hash
            job.source = identity
            self._finish_stage(session, job, fence, StudioIngestStage.FINGERPRINTED, timings)

        if not is_video:
            self._complete(session, job, fence, asset, path, identity, timings)
            return

        def local() -> Path:
            """The file to process: the original itself, or its verified local copy."""
            if self.scratch is None:
                return path
            return self._input(path, identity, asset.content_hash, fence, timings)[0]

        if self._before(job, StudioIngestStage.ANALYZED):
            source = local()
            with _timer(timings, "analyze_seconds"):
                analysis = self._analyze(source)
            self._store_analysis(asset, analysis, variant)
            self._finish_stage(session, job, fence, StudioIngestStage.ANALYZED, timings)
        else:
            analysis = self._stored_analysis(asset)

        if self._before(job, StudioIngestStage.WORKING_COPY) or not self._working_ok(asset):
            self._working_copy(session, asset, analysis, local(), fence, timings)
            self._finish_stage(session, job, fence, StudioIngestStage.WORKING_COPY, timings)

        if self._before(job, StudioIngestStage.SHOTS):
            working = self._local_working or self._working_path(asset)
            if working is None:
                raise IngestError("working_copy", "The working copy is missing", retry=True)
            with _timer(timings, "shots_seconds"):
                cuts = video.detect_cuts(
                    self.settings,
                    working,
                    analysis.frame_map,
                    timeout=self._budget(analysis),
                    beat=self._beat(fence),
                )
            sightings: list[tuple[int, str]] = []
            if asset.media_asset.asset_kind != MediaAssetKind.SOURCE:  # no slates in those
                with _timer(timings, "slates_seconds"):
                    sightings = self._slates(working, analysis, fence)
            self._store_shots(session, asset, analysis, cuts, sightings)
            self._finish_stage(session, job, fence, StudioIngestStage.SHOTS, timings)

        with _timer(timings, "proxy_check_seconds"):
            self._check_proxy(session, asset, analysis)
        timings["duration_seconds"] = float(analysis.frame_map.duration)
        timings["source_bytes"] = identity["size"]
        self._complete(session, job, fence, asset, path, identity, timings)

    # ------------------------------------------------------------------ source
    def _input(
        self,
        path: Path,
        identity: dict[str, Any],
        expected: str | None,
        fence: _Fence,
        timings: dict[str, Any],
    ) -> tuple[Path, str]:
        if self.scratch is None:  # pragma: no cover - callers check
            raise IngestError("scratch", "No scratch folder", retry=False)
        started = time.monotonic()
        target, digest, copied = self.scratch.fetch(path, identity, expected, self._beat(fence))
        if copied:
            timings["transfer_in_seconds"] = round(time.monotonic() - started, 2)
            timings["transfer_in_bytes"] = identity["size"]
        return target, digest

    def _source(self, session: Session, asset: StudioAsset) -> tuple[Path, MediaFileVariant]:
        variant = asset.media_asset.variant(MediaVariantKind.ORIGINAL)
        if variant is None:
            raise IngestError("source_missing", "The asset has no original file", retry=False)
        try:
            path = self.registry.resolve_variant(variant)
        except (InvalidMediaPathError, MediaRootNotConfiguredError) as exc:
            raise IngestError("source_unavailable", str(exc), retry=True) from exc
        if not path.is_file():
            raise IngestError(
                "source_missing", f"The original is not there: {variant.relative_path}", retry=True
            )
        info = path.stat()
        # The database runs where the files are written: compare their clocks, not this one's.
        is_source = asset.media_asset.asset_kind == MediaAssetKind.SOURCE
        settling = db_now(session).timestamp() - info.st_mtime < self.settings.studio_settle_seconds
        if settling and not is_source:  # an imported source is placed complete, in one step
            raise IngestError(
                "source_settling", "The file may still be copying", retry=True, free=True
            )
        if (
            info.st_size != variant.file_size
            or abs(info.st_mtime - variant.modified_at.timestamp()) > MTIME_TOLERANCE_SECONDS
        ):
            if is_source:  # sources are written once; another file here is not that source
                raise IngestError("source_changed", "The source file was replaced", retry=False)
            self._refresh_source(session, asset, variant)
        return path, variant

    def _refresh_source(
        self, session: Session, asset: StudioAsset, variant: MediaFileVariant
    ) -> None:
        """The file differs from its index row: let the media module re-read it."""
        binding = self.registry.originals
        if binding is None:
            raise IngestError("source_unavailable", "Originals root not configured", retry=True)
        if asset.media_type != StudioMediaType.VIDEO:
            return
        ctx = media_ingest.IngestContext.load(
            session,
            binding=binding,
            root=variant.root,
            organization_id=asset.organization_id,
            now=datetime.now(UTC),
            prober=self.prober,
            redactor=self.redactor,
        )
        media_ingest.register_file(ctx, variant.relative_path)

    @staticmethod
    def _identity(path: Path) -> dict[str, Any]:
        info = path.stat()
        return {
            "size": info.st_size,
            "mtime_ns": info.st_mtime_ns,
            "fingerprint": quick_fingerprint(path, info.st_size),
        }

    def _analyze(self, path: Path) -> SourceAnalysis:
        try:
            return analyze_source(
                self.settings.media_ffprobe_path,
                path,
                timeout=float(self.settings.studio_timeout_min_seconds),
            )
        except TimingError as exc:
            raise IngestError("timing_unreadable", str(exc), retry=False) from exc

    def _store_analysis(
        self, asset: StudioAsset, analysis: SourceAnalysis, variant: MediaFileVariant
    ) -> None:
        fmap = analysis.frame_map
        asset.frame_map = fmap.to_json()
        asset.fps_num, asset.fps_den = fmap.rate.numerator, fmap.rate.denominator
        asset.frame_count = fmap.frame_count
        asset.analysis = {
            "width": analysis.width,
            "height": analysis.height,
            "has_audio": analysis.has_audio,
            "recorded_at": analysis.recorded_at,
            "color": analysis.color,
            "source_frames": len(fmap.pts),
            "variable_frame_rate": not fmap.is_cfr,
        }
        recorded = parse_recorded_at(analysis.recorded_at)
        asset.recorded_at = recorded or variant.modified_at
        asset.recorded_at_source = "metadata" if recorded else "file_time"

    @staticmethod
    def _stored_analysis(asset: StudioAsset) -> SourceAnalysis:
        fmap = takes.frame_map(asset)
        if fmap is None:
            raise IngestError("analysis_missing", "The frame map is missing", retry=False)
        data = asset.analysis
        return SourceAnalysis(
            frame_map=fmap,
            width=data["width"],
            height=data["height"],
            has_audio=data["has_audio"],
            recorded_at=data.get("recorded_at"),
            color=data.get("color") or {},
        )

    # ------------------------------------------------------------ working copy
    def _working_path(self, asset: StudioAsset) -> Path | None:
        variant = asset.media_asset.variant(MediaVariantKind.WORKING)
        if variant is None or variant.status != MediaVariantStatus.PRESENT:
            return None
        try:
            path = self.registry.resolve_variant(variant)
        except (InvalidMediaPathError, MediaRootNotConfiguredError):
            return None
        return path if path.is_file() and path.stat().st_size == variant.file_size else None

    def _working_ok(self, asset: StudioAsset) -> bool:
        return self._working_path(asset) is not None

    def _budget(self, analysis: SourceAnalysis) -> float:
        return max(
            float(self.settings.studio_timeout_min_seconds),
            self.settings.studio_timeout_factor * float(analysis.frame_map.duration),
        )

    def _working_copy(
        self,
        session: Session,
        asset: StudioAsset,
        analysis: SourceAnalysis,
        path: Path,
        fence: _Fence,
        timings: dict[str, Any],
    ) -> None:
        studio = self.registry.studio
        if studio is None or not studio.availability().writable:
            raise IngestError("studio_root", "The Studio folder is not writable", retry=True)
        if shutil.disk_usage(studio.path).free < self.settings.studio_min_free_bytes:
            raise IngestError("disk_full", "Too little free space for a working copy", retry=True)
        folder = studio.resolve(f"working/{asset.media_asset_id.hex[:2]}/{asset.media_asset_id}")
        folder.mkdir(parents=True, exist_ok=True)
        self._remove_stale_tmp(folder, fence)
        base = folder if self.scratch is None else self.scratch.folder
        tmp = base / f".working.{fence.job_id.hex}.{fence.attempt}.tmp"
        tmp.unlink(missing_ok=True)
        beat = self._beat(fence)
        try:
            with _timer(timings, "working_copy_seconds"):
                video.run_ffmpeg(
                    video.working_copy_args(self.settings, analysis, path, tmp),
                    settings=self.settings,
                    timeout=self._budget(analysis),
                    beat=beat,
                )
            frames = video.count_packets(self.settings, tmp)
            if frames != analysis.frame_map.frame_count:
                raise IngestError(
                    "frame_count",
                    f"The working copy has {frames} frames, "
                    f"{analysis.frame_map.frame_count} expected",
                    retry=False,
                )
            probe = self.prober.probe(tmp)
            fingerprint = quick_fingerprint(tmp)
            digest = storage.sha256(tmp, beat)
            relative = working_relative_path(asset.media_asset_id, digest)
            target = studio.resolve(relative)
            still_ours = self._beat(fence, force=True)
            if self.scratch is None:
                still_ours()
                os.replace(tmp, target)
            else:
                with _timer(timings, "publish_seconds"):
                    storage.publish(
                        tmp,
                        target,
                        digest,
                        token=f"{fence.job_id.hex}.{fence.attempt}",
                        still_ours=still_ours,
                        beat=beat,
                    )
                self._local_working = self.scratch.folder / "working.mp4"
                os.replace(tmp, self._local_working)
        finally:
            tmp.unlink(missing_ok=True)  # our own unfinished output, never a source
        info = target.stat()
        root = session.scalar(
            select(MediaRoot).where(
                MediaRoot.organization_id == asset.organization_id, MediaRoot.key == "studio"
            )
        )
        if root is None:
            raise IngestError("studio_root", "The Studio root is not registered", retry=True)
        media_ingest.record_working_copy(
            session,
            asset.media_asset,
            root,
            relative_path=relative,
            size=info.st_size,
            modified_at=datetime.fromtimestamp(info.st_mtime, tz=UTC),
            fingerprint=fingerprint,
            recipe_key=video.WORKING_RECIPE,
            probe=probe,
            now=datetime.now(UTC),
        )
        timings["working_bytes"] = info.st_size

    @staticmethod
    def _remove_stale_tmp(folder: Path, fence: _Fence) -> None:
        """Unfinished outputs of this job's earlier attempts (Studio root only)."""
        for leftover in folder.glob(f".*.{fence.job_id.hex}.*.tmp"):
            leftover.unlink(missing_ok=True)

    # --------------------------------------------------------- slates and shots
    def _slates(
        self, working: Path, analysis: SourceAnalysis, fence: _Fence
    ) -> list[tuple[int, str]]:
        return [
            (frame, payload)
            for frame, data, width, height in video.sample_gray(
                self.settings,
                working,
                analysis.frame_map,
                (analysis.width, analysis.height),
                timeout=self._budget(analysis),
                beat=self._beat(fence),
            )
            for payload in slate.read_gray(data, width, height)
        ]

    def _store_shots(
        self,
        session: Session,
        asset: StudioAsset,
        analysis: SourceAnalysis,
        cuts: list[int],
        sightings: list[tuple[int, str]],
    ) -> None:
        """Replace what detection produced before; rows an operator made or changed stay."""
        fmap = analysis.frame_map
        step = video.slate_step(self.settings, fmap)
        min_frames = max(1, round(float(fmap.rate) * self.settings.studio_min_shot_seconds))
        found = slate.runs(sightings, max_gap=max(step, round(fmap.rate * SLATE_GAP_SECONDS)))
        spans, notes = slate.take_spans(
            found, frame_count=fmap.frame_count, step=step, min_frames=min_frames
        )

        old_takes = takes.asset_takes(session, asset)
        groups = {(t.shoot_id, t.look_id) for t in old_takes}
        manual_takes = [t for t in old_takes if t.identification == StudioIdentification.MANUAL]
        for shot in takes.asset_shots(session, asset):
            if shot.origin == StudioShotOrigin.AUTO:
                session.delete(shot)
        session.flush()
        for take in old_takes:
            if take.identification == StudioIdentification.QR:
                session.delete(take)
        session.flush()

        edges: set[int] = {edge for t in manual_takes for edge in (t.in_frame, t.out_frame)}
        created: list[StudioTake] = []
        if not manual_takes:  # an operator's takes replace what the slates say
            for span in spans:
                shoot, look, problem = takes.resolve_slate(session, asset, span.payload)
                if shoot is None:
                    notes.append(problem or "A slate could not be used")
                    continue
                if asset.shoot_id is None:
                    asset.shoot_id = shoot.id
                if asset.project_id is None:
                    asset.project_id = shoot.project_id
                take = takes.build_take(
                    asset,
                    fmap,
                    shoot_id=shoot.id,
                    look_id=look.id if look else None,
                    in_frame=span.in_frame,
                    out_frame=span.out_frame,
                    identification=StudioIdentification.QR,
                    payload=span.payload,
                )
                created.append(take)
                session.add(take)
                groups.add((take.shoot_id, take.look_id))
                edges.update((span.in_frame, span.out_frame))
        session.flush()
        for shoot_id, look_id in sorted(groups, key=str):
            takes.renumber(session, shoot_id, look_id)

        # Up to one sampling step on either side may still show the slate: not footage.
        slate_spans = [
            (max(0, r.first - step + 1), min(r.last + step, fmap.frame_count)) for r in found
        ]
        edges.update(edge for pair in slate_spans for edge in pair)
        kept = takes.asset_shots(session, asset)
        bounds = video.merge_cuts(
            cuts, frame_count=fmap.frame_count, min_frames=min_frames, keep=edges
        )
        for start, end in pairwise(bounds):
            if any(s.in_frame < end and start < s.out_frame for s in kept):
                continue
            middle = (start + end - 1) // 2
            session.add(
                takes.build_shot(
                    asset,
                    fmap,
                    start,
                    end,
                    origin=StudioShotOrigin.AUTO,
                    is_slate=any(a <= middle < b for a, b in slate_spans),
                )
            )
        takes.link_shots(session, asset)

        if asset.identification in (StudioIdentification.UNIDENTIFIED, StudioIdentification.QR):
            asset.identification = (
                StudioIdentification.QR if created else StudioIdentification.UNIDENTIFIED
            )
            if not found:
                notes.append("No slate was found in this clip")
        else:
            notes = []  # an operator already decided
        asset.review_notes = list(dict.fromkeys(notes))

    def _check_proxy(self, session: Session, asset: StudioAsset, analysis: SourceAnalysis) -> None:
        """The proxy belongs to the external proxy worker: it is only looked at."""
        variant = asset.media_asset.variant(MediaVariantKind.PROXY)
        if variant is None or variant.status != MediaVariantStatus.PRESENT:
            asset.proxy_state = StudioProxyState.MISSING
            return
        try:
            path = self.registry.resolve_variant(variant)
            frames = len(
                packet_timestamps(
                    self.settings.media_ffprobe_path,
                    path,
                    float(self.settings.studio_timeout_min_seconds),
                )
            )
        except (TimingError, OSError, InvalidMediaPathError, MediaRootNotConfiguredError):
            asset.proxy_state = StudioProxyState.UNKNOWN
            return
        asset.proxy_state = (
            StudioProxyState.MATCHED
            if frames == len(analysis.frame_map.pts)
            else StudioProxyState.MISMATCH
        )

    # ----------------------------------------------------------------- progress
    @staticmethod
    def _before(job: StudioIngestJob, stage: StudioIngestStage) -> bool:
        return STAGES.index(job.stage) < STAGES.index(stage)

    def _finish_stage(
        self,
        session: Session,
        job: StudioIngestJob,
        fence: _Fence,
        stage: StudioIngestStage,
        timings: dict[str, Any],
    ) -> None:
        session.flush()
        self._fenced(
            session,
            fence,
            stage=stage,
            stats=dict(timings),
            heartbeat_at=func.clock_timestamp(),
        )
        session.commit()
        session.refresh(job)
        session.commit()  # no open transaction while ffmpeg runs
        if self.after_stage is not None:
            self.after_stage(stage)

    def _complete(
        self,
        session: Session,
        job: StudioIngestJob,
        fence: _Fence,
        asset: StudioAsset,
        path: Path,
        identity: dict[str, Any],
        timings: dict[str, Any],
    ) -> None:
        if not same_source(self._identity(path), identity):
            raise IngestError(
                "source_changed", "The original changed while it was read", retry=True
            )
        if asset.media_type != StudioMediaType.VIDEO:
            asset.processing_status = StudioProcessingStatus.READY
        else:
            asset.processing_status = (
                StudioProcessingStatus.NEEDS_REVIEW
                if asset.identification == StudioIdentification.UNIDENTIFIED or asset.review_notes
                else StudioProcessingStatus.READY
            )
        asset.processing_error = None
        if self.meter is not None:
            timings.update(self.meter.snapshot())
        session.flush()
        self._fenced(
            session,
            fence,
            stage=StudioIngestStage.DONE,
            status=StudioIngestJobStatus.SUCCEEDED,
            finished_at=func.clock_timestamp(),
            stats=dict(timings),
        )
        session.refresh(job)
        record_run(session, job, "succeeded", None)
        job.next_attempt_at = None
        session.commit()

    def _fail(self, session: Session, fence: _Fence, exc: IngestError) -> None:
        job = session.get(StudioIngestJob, fence.job_id, populate_existing=True)
        if (
            job is None
            or job.worker_id != fence.worker_id
            or job.attempt != fence.attempt
            or job.status != StudioIngestJobStatus.RUNNING
        ):
            return
        message = self.redactor.message(exc.message, limit=1000)
        again = exc.retry and job.attempt < job.max_attempts
        again = again or exc.free
        if self.meter is not None:
            job.stats = {**(job.stats or {}), **self.meter.snapshot()}
        now = db_now(session)
        if exc.code != "source_settling":
            record_run(session, job, "retried" if again else "failed", exc.code)
        if exc.code == "source_changed":
            job.stage, job.source = StudioIngestStage.QUEUED, None
        job.status = StudioIngestJobStatus.QUEUED if again else StudioIngestJobStatus.FAILED
        job.next_attempt_at = now + scan_retry_backoff(job.attempt) if again else None
        job.finished_at = None if again else now
        job.error_code, job.error = exc.code, message
        if exc.free:
            job.attempt -= 1
        job.asset.processing_status = (
            StudioProcessingStatus.QUEUED if again else StudioProcessingStatus.FAILED
        )
        job.asset.processing_error = message
        session.commit()
        log.warning(
            "studio.ingest.failed", job_id=str(job.id), code=exc.code, retry=again, error=message
        )

    def _fenced(self, session: Session, fence: _Fence, **values: Any) -> None:
        done = session.execute(
            update(StudioIngestJob)
            .where(*fence.clauses())
            .values(**values)
            .execution_options(synchronize_session=False)
        )
        if done.rowcount != 1:
            raise IngestAborted

    def _beat(self, fence: _Fence, *, force: bool = False) -> Callable[[], None]:
        def beat() -> None:
            now = time.monotonic()
            if not force and now - self._last_try < self.settings.studio_heartbeat_seconds:
                return
            self._last_try = now
            try:
                # A session of its own: the pipeline's pending changes stay uncommitted.
                with self.session_factory() as session:
                    self._fenced(session, fence, heartbeat_at=func.clock_timestamp())
                    if self.on_beat is not None:
                        self.on_beat(session)
                    session.commit()
            except DBAPIError:
                # A short interruption costs nothing while the lease is certainly still ours.
                # Before publishing (`force`) only a confirmed lease counts.
                if force or now - self._last_beat > self.settings.studio_stale_after_seconds / 2:
                    raise IngestAborted from None
                log.warning("studio.ingest.heartbeat_missed", job_id=str(fence.job_id))
                return
            self._last_beat = now

        return beat


class _timer:  # noqa: N801 - context manager used like a function
    def __init__(self, stats: dict[str, Any], key: str) -> None:
        self.stats, self.key = stats, key

    def __enter__(self) -> None:
        self.started = time.monotonic()

    def __exit__(self, *_exc: object) -> None:
        self.stats[self.key] = round(time.monotonic() - self.started, 2)


# -------------------------------------------------------------- measuring imported media


def probe_import(settings: Settings, path: Path) -> dict[str, Any]:
    """Asset columns of an image or audio file. Raises IngestError when it is neither."""
    done = subprocess.run(  # noqa: S603
        [
            settings.media_ffprobe_path,
            "-v",
            "error",
            "-show_format",
            "-show_streams",
            "-print_format",
            "json",
            str(path),
        ],
        capture_output=True,
        timeout=settings.media_probe_timeout_seconds,
        check=False,
        stdin=subprocess.DEVNULL,
    )
    data = json.loads(done.stdout or b"{}") if done.returncode == 0 else {}
    streams = data.get("streams") or []
    if not streams:
        raise IngestError("unsupported", "The file is not readable media", retry=False)
    fmt = data.get("format") or {}
    picture = next((s for s in streams if s.get("codec_type") == "video"), {})
    audio = next((s for s in streams if s.get("codec_type") == "audio"), {})
    duration = fmt.get("duration")
    return {
        "width": picture.get("width"),
        "height": picture.get("height"),
        "video_codec": picture.get("codec_name"),
        "audio_codec": audio.get("codec_name"),
        "duration_seconds": round(float(duration), 3) if duration and audio else None,
        "container_format": fmt.get("format_name"),
    }


def media_type_for(path: str) -> StudioMediaType | None:
    suffix = PurePosixPath(path).suffix.lower()
    if suffix in {".jpg", ".jpeg", ".png", ".webp"}:
        return StudioMediaType.IMAGE
    if suffix in {".mp3", ".wav", ".m4a", ".aac", ".flac"}:
        return StudioMediaType.AUDIO
    return None
