"""L1 step 1 (ADR 0025): free space, intake and runway of the media volumes."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from affilio.app import create_app
from affilio.core.config import get_settings
from affilio.core.enums import MediaVariantStatus, ScanTrigger
from affilio.db.session import dispose_engine
from affilio.modules.media import storage
from affilio.modules.media.models import MediaFileVariant, MediaRoot, MediaStorageSample
from affilio.modules.media.scanner import MediaScanner
from affilio.modules.media.service import enqueue_scan
from affilio.modules.media.storage import VolumeReading
from tests.auth_helpers import sign_in
from tests.media_helpers import FakeProber, build_settings, write_bytes

pytestmark = pytest.mark.database

GB = 1024**3
NOW = datetime(2026, 12, 12, 10, 0, tzinfo=UTC)


def one_volume(total: int, free: int):
    return lambda _path: VolumeReading(device=1, total_bytes=total, free_bytes=free)


def _index(session: Session, organization, media_dirs, sizes: list[int]) -> None:
    for index, size in enumerate(sizes):
        write_bytes(media_dirs.originals / f"clip_{index}.mp4", size, seed=index)
    job = enqueue_scan(session, organization.id, media_dirs.registry, trigger=ScanTrigger.CLI)
    MediaScanner(session, media_dirs.registry, build_settings(media_dirs), prober=FakeProber()).run(
        job
    )
    session.commit()


def _sample(session: Session, organization, key: str, day, total: int, free: int) -> None:
    root = session.scalars(
        select(MediaRoot).where(MediaRoot.organization_id == organization.id, MediaRoot.key == key)
    ).one()
    session.add(
        MediaStorageSample(
            organization_id=organization.id,
            media_root_id=root.id,
            sampled_on=day,
            total_bytes=total,
            free_bytes=free,
        )
    )
    session.commit()


def test_no_intake_and_no_history_gives_no_runway(db_session, organization, media_dirs) -> None:
    report = storage.storage_report(
        db_session, organization.id, media_dirs.registry, now=NOW, reader=one_volume(100, 40)
    )

    (volume,) = report.volumes
    assert volume.total_bytes == 100 and volume.free_bytes == 40
    assert volume.runway_months is None and volume.runway_basis is None
    assert volume.measured_growth_bytes is None and volume.history_days == 0
    assert report.intake_days == []


def test_tracked_intake_gives_the_runway_until_there_is_history(
    db_session, organization, media_dirs
) -> None:
    _index(db_session, organization, media_dirs, [3_000, 5_000])
    now = datetime.now(UTC)

    report = storage.storage_report(
        db_session,
        organization.id,
        media_dirs.registry,
        now=now,
        reader=one_volume(100_000, 40_000),
    )

    (volume,) = report.volumes
    assert volume.tracked_intake_bytes == 8_000
    assert volume.runway_basis == "tracked" and volume.runway_months == 5.0
    originals = next(r for r in report.roots if r.key == "originals")
    assert (originals.tracked_files, originals.tracked_bytes) == (2, 8_000)
    assert [(d.files, d.added_bytes) for d in report.intake_days] == [(2, 8_000)]


def test_old_and_missing_files_are_not_intake(db_session, organization, media_dirs) -> None:
    _index(db_session, organization, media_dirs, [3_000, 5_000, 7_000])
    now = datetime.now(UTC)
    by_size = {
        v.file_size: v
        for v in db_session.scalars(
            select(MediaFileVariant)
            .join(MediaRoot)
            .where(MediaRoot.organization_id == organization.id)
        )
    }
    db_session.execute(
        update(MediaFileVariant)
        .where(MediaFileVariant.id == by_size[3_000].id)
        .values(created_at=now - timedelta(days=45))
    )
    by_size[5_000].status = MediaVariantStatus.MISSING
    db_session.commit()

    report = storage.storage_report(
        db_session, organization.id, media_dirs.registry, now=now, reader=one_volume(10**6, 10**5)
    )

    originals = next(r for r in report.roots if r.key == "originals")
    assert originals.tracked_bytes == 10_000  # the missing file takes no space
    assert originals.tracked_intake_bytes == 7_000
    assert [d.added_bytes for d in report.intake_days] == [7_000, 3_000]  # newest first


def test_measured_growth_replaces_tracked_intake_after_a_week(
    db_session, organization, media_dirs
) -> None:
    media_dirs.registry.ensure_db_roots(db_session, organization.id)
    db_session.commit()
    # 10 days ago 20 GB were used; now 30 GB: 10 GB in 10 days is 30 GB a month.
    _sample(
        db_session, organization, "originals", NOW.date() - timedelta(days=10), 100 * GB, 80 * GB
    )

    report = storage.storage_report(
        db_session,
        organization.id,
        media_dirs.registry,
        now=NOW,
        reader=one_volume(100 * GB, 70 * GB),
    )

    (volume,) = report.volumes
    assert volume.history_days == 10
    assert volume.measured_growth_bytes == 30 * GB
    assert volume.runway_basis == "measured" and volume.runway_months == 2.3


def test_a_short_history_and_freed_space_state_no_measured_runway(
    db_session, organization, media_dirs
) -> None:
    media_dirs.registry.ensure_db_roots(db_session, organization.id)
    db_session.commit()
    _sample(
        db_session, organization, "originals", NOW.date() - timedelta(days=3), 100 * GB, 80 * GB
    )

    short = storage.storage_report(
        db_session,
        organization.id,
        media_dirs.registry,
        now=NOW,
        reader=one_volume(100 * GB, 70 * GB),
    ).volumes[0]
    assert short.measured_growth_bytes is None and short.history_days == 3
    assert short.runway_months is None  # nothing tracked either

    _sample(
        db_session, organization, "originals", NOW.date() - timedelta(days=20), 100 * GB, 50 * GB
    )
    freed = storage.storage_report(
        db_session,
        organization.id,
        media_dirs.registry,
        now=NOW,
        reader=one_volume(100 * GB, 70 * GB),
    ).volumes[0]
    assert freed.measured_growth_bytes == -30 * GB
    assert freed.runway_months is None and freed.runway_basis is None


def test_roots_are_grouped_by_volume(db_session, organization, media_dirs) -> None:
    def reader(path: Path) -> VolumeReading | None:
        if path == media_dirs.proxies:
            return None  # not mounted in this process
        if path == media_dirs.thumbnails:
            return VolumeReading(device=9, total_bytes=50 * GB, free_bytes=10 * GB)
        # Shared folders of one btrfs pool: a device each, one size, one free space.
        return VolumeReading(
            device=hash(path) % 1000 + 100, total_bytes=100 * GB, free_bytes=70 * GB
        )

    report = storage.storage_report(
        db_session, organization.id, media_dirs.registry, now=NOW, reader=reader
    )

    assert [v.root_keys for v in report.volumes] == [
        ["originals", "finals", "uploads", "exports"],
        ["thumbnails"],
    ]
    proxies = next(r for r in report.roots if r.key == "proxies")
    assert proxies.configured and not proxies.measured


def test_samples_are_one_per_root_and_day(db_session, organization, media_dirs) -> None:
    media_dirs.registry.ensure_db_roots(db_session, organization.id)
    db_session.commit()
    registry = media_dirs.registry

    first = storage.record_samples(db_session, registry, now=NOW, reader=one_volume(100, 40))
    storage.record_samples(db_session, registry, now=NOW, reader=one_volume(100, 30))
    storage.record_samples(
        db_session, registry, now=NOW + timedelta(days=1), reader=one_volume(100, 20)
    )
    db_session.commit()

    assert first >= 6
    rows = db_session.execute(
        select(MediaStorageSample.sampled_on, MediaStorageSample.free_bytes)
        .join(MediaRoot)
        .where(MediaRoot.organization_id == organization.id, MediaRoot.key == "originals")
        .order_by(MediaStorageSample.sampled_on)
    ).all()
    assert [(d.isoformat(), free) for d, free in rows] == [("2026-12-12", 30), ("2026-12-13", 20)]


def test_an_unreachable_root_is_not_sampled(db_session, organization, media_dirs) -> None:
    media_dirs.registry.ensure_db_roots(db_session, organization.id)
    db_session.commit()

    assert storage.record_samples(db_session, media_dirs.registry, reader=lambda _p: None) == 0
    assert storage.read_volume(media_dirs.originals / "nope") is None
    assert storage.read_volume(media_dirs.originals) is not None


@pytest.fixture
def media_client(
    monkeypatch: pytest.MonkeyPatch, media_dirs, organization, schema, db_session
) -> Iterator[TestClient]:
    for key, value in media_dirs.env().items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("DEFAULT_ORGANIZATION_SLUG", organization.slug)
    monkeypatch.delenv("MEDIA_ADMIN_TOKEN", raising=False)
    get_settings.cache_clear()
    with TestClient(create_app(), raise_server_exceptions=False) as client:
        sign_in(client, db_session, organization)
        yield client
    dispose_engine()
    get_settings.cache_clear()


def test_the_endpoint_reports_sizes_and_no_path(media_client: TestClient, media_dirs) -> None:
    response = media_client.get("/api/v1/media/storage")

    assert response.status_code == 200
    body = response.json()
    assert body["window_days"] == 30
    assert body["volumes"] and body["volumes"][0]["total_bytes"] > 0
    assert {r["key"] for r in body["roots"]} >= {"originals", "finals", "thumbnails"}
    assert str(media_dirs.originals.parent) not in response.text


def test_the_endpoint_needs_a_session(media_client: TestClient) -> None:
    media_client.cookies.clear()
    assert media_client.get("/api/v1/media/storage").status_code == 401
