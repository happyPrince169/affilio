"""How full the volumes behind the media roots are, and how fast they fill (L1, ADR 0025).

Two measures, kept apart:

- **measured growth**: used bytes of the volume now against a daily sample from up to 30 days
  ago. It counts everything on the volume, AFFILIO's or not.
- **tracked intake**: sizes of the files AFFILIO indexed in the last 30 days and still has.

Runway (months until the volume is full at the current rate) uses the measured growth once
there is a week of samples, the tracked intake until then.

Only `statvfs` and `stat` of a root's directory are called: no file is opened or listed, and
no path leaves this module.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from sqlalchemy import Date, cast, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from affilio.core.enums import MediaVariantStatus
from affilio.modules.media.models import MediaFileVariant, MediaRoot, MediaStorageSample
from affilio.modules.media.roots import OPTIONAL_ROOT_KEYS, ROOT_KEYS, MediaRootRegistry
from affilio.modules.media.schemas import (
    StorageIntakeDay,
    StorageReport,
    StorageRootUsage,
    StorageVolume,
)

WINDOW_DAYS = 30
MIN_HISTORY_DAYS = 7  # a shorter history says more about one shoot day than about a month
INTAKE_DAYS = 90
# Synology shared folders are btrfs subvolumes: one pool, one free space, a device number
# each. Roots with the same size whose free space differs by less than this are one volume.
_SAME_VOLUME_SLACK_BYTES = 64 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class VolumeReading:
    device: int
    total_bytes: int
    free_bytes: int


Reader = Callable[[Path], VolumeReading | None]


def read_volume(path: Path) -> VolumeReading | None:
    """Size and space left for an unprivileged writer; None when the root cannot be reached."""
    try:
        stats = os.statvfs(path)
        device = os.stat(path).st_dev
    except OSError:
        return None
    return VolumeReading(
        device=device,
        total_bytes=stats.f_blocks * stats.f_frsize,
        free_bytes=stats.f_bavail * stats.f_frsize,
    )


def _same_volume(a: VolumeReading, b: VolumeReading) -> bool:
    if a.device == b.device:
        return True
    return (
        a.total_bytes == b.total_bytes
        and abs(a.free_bytes - b.free_bytes) <= _SAME_VOLUME_SLACK_BYTES
    )


def record_samples(
    session: Session,
    registry: MediaRootRegistry,
    *,
    now: datetime | None = None,
    reader: Reader = read_volume,
) -> int:
    """Write today's sample for every root this process can reach, in every organization.
    A second call on the same day replaces the sample. The caller commits."""
    today = (now or datetime.now(UTC)).date()
    readings = {
        key: reading
        for key in ROOT_KEYS
        if (binding := registry.get(key)) is not None
        and (reading := reader(binding.path)) is not None
    }
    if not readings:
        return 0
    written = 0
    for root in session.scalars(select(MediaRoot).where(MediaRoot.key.in_(readings))):
        reading = readings[root.key]
        statement = insert(MediaStorageSample).values(
            organization_id=root.organization_id,
            media_root_id=root.id,
            sampled_on=today,
            total_bytes=reading.total_bytes,
            free_bytes=reading.free_bytes,
        )
        session.execute(
            statement.on_conflict_do_update(
                constraint="uq_media_storage_samples_root_day",
                set_={
                    "total_bytes": statement.excluded.total_bytes,
                    "free_bytes": statement.excluded.free_bytes,
                },
            )
        )
        written += 1
    return written


def _tracked(
    session: Session, organization_id: uuid.UUID, since: datetime
) -> dict[str, tuple[int, int, int]]:
    """Per root key: files AFFILIO has, their bytes, and the bytes of those indexed since."""
    recent = func.sum(MediaFileVariant.file_size).filter(MediaFileVariant.created_at >= since)
    rows = session.execute(
        select(
            MediaRoot.key,
            func.count(MediaFileVariant.id),
            func.coalesce(func.sum(MediaFileVariant.file_size), 0),
            func.coalesce(recent, 0),
        )
        .join(MediaFileVariant, MediaFileVariant.media_root_id == MediaRoot.id)
        .where(
            MediaRoot.organization_id == organization_id,
            MediaFileVariant.status == MediaVariantStatus.PRESENT,
        )
        .group_by(MediaRoot.key)
    )
    return {key: (int(files), int(size), int(added)) for key, files, size, added in rows}


def _measured_growth(
    session: Session, root_id: uuid.UUID, reading: VolumeReading, today: date
) -> tuple[int | None, int]:
    """Bytes the volume grew by, scaled to 30 days, and the days of history behind it."""
    oldest = session.execute(
        select(MediaStorageSample)
        .where(
            MediaStorageSample.media_root_id == root_id,
            MediaStorageSample.sampled_on >= today - timedelta(days=WINDOW_DAYS),
            MediaStorageSample.sampled_on < today,
        )
        .order_by(MediaStorageSample.sampled_on)
        .limit(1)
    ).scalar_one_or_none()
    if oldest is None:
        return None, 0
    days = (today - oldest.sampled_on).days
    if days < MIN_HISTORY_DAYS:
        return None, days
    used_then = oldest.total_bytes - oldest.free_bytes
    used_now = reading.total_bytes - reading.free_bytes
    return round((used_now - used_then) * WINDOW_DAYS / days), days


def _intake_days(
    session: Session, organization_id: uuid.UUID, since: datetime
) -> list[StorageIntakeDay]:
    """Days on which originals were indexed. A file is counted on the day AFFILIO first saw
    it, which is the day of the scan, not necessarily of the shoot."""
    day = cast(func.timezone("UTC", MediaFileVariant.created_at), Date)
    rows = session.execute(
        select(day, func.count(MediaFileVariant.id), func.sum(MediaFileVariant.file_size))
        .join(MediaRoot, MediaFileVariant.media_root_id == MediaRoot.id)
        .where(
            MediaRoot.organization_id == organization_id,
            MediaRoot.key == "originals",
            MediaFileVariant.status == MediaVariantStatus.PRESENT,
            MediaFileVariant.created_at >= since,
        )
        .group_by(day)
        .order_by(day.desc())
    )
    return [StorageIntakeDay(day=d, files=int(n), added_bytes=int(size)) for d, n, size in rows]


def storage_report(
    session: Session,
    organization_id: uuid.UUID,
    registry: MediaRootRegistry,
    *,
    now: datetime | None = None,
    reader: Reader = read_volume,
) -> StorageReport:
    now = now or datetime.now(UTC)
    today = now.date()
    rows = registry.ensure_db_roots(session, organization_id)
    tracked = _tracked(session, organization_id, now - timedelta(days=WINDOW_DAYS))

    roots: list[StorageRootUsage] = []
    groups: list[tuple[VolumeReading, list[str]]] = []
    for key, (_kind, _access, name) in ROOT_KEYS.items():
        binding = registry.get(key)
        if key in OPTIONAL_ROOT_KEYS and binding is None:
            continue
        reading = reader(binding.path) if binding else None
        files, size, added = tracked.get(key, (0, 0, 0))
        roots.append(
            StorageRootUsage(
                key=key,
                name=rows[key].name or name,
                configured=binding is not None,
                measured=reading is not None,
                tracked_files=files,
                tracked_bytes=size,
                tracked_intake_bytes=added,
            )
        )
        if reading is None:
            continue
        for known, keys in groups:
            if _same_volume(known, reading):
                keys.append(key)
                break
        else:
            groups.append((reading, [key]))

    volumes: list[StorageVolume] = []
    for reading, keys in groups:
        growth, history_days = _measured_growth(session, rows[keys[0]].id, reading, today)
        intake = sum(tracked.get(key, (0, 0, 0))[2] for key in keys)
        rate, basis = (growth, "measured") if growth is not None else (intake, "tracked")
        volumes.append(
            StorageVolume(
                root_keys=keys,
                total_bytes=reading.total_bytes,
                free_bytes=reading.free_bytes,
                measured_growth_bytes=growth,
                history_days=history_days,
                tracked_intake_bytes=intake,
                # Not filling (nothing added, or space was freed): there is no runway to state.
                runway_months=round(reading.free_bytes / rate, 1) if rate > 0 else None,
                runway_basis=basis if rate > 0 else None,
            )
        )
    return StorageReport(
        measured_at=now,
        window_days=WINDOW_DAYS,
        volumes=volumes,
        roots=roots,
        intake_days=_intake_days(session, organization_id, now - timedelta(days=INTAKE_DAYS)),
    )
