"""L1 step 2 (ADR 0025 decision 4): which files are due to leave the NAS. Read-only."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import DateTime, Uuid, column, select, update, values
from sqlalchemy.orm import Session

from affilio.app import create_app
from affilio.core.config import get_settings
from affilio.core.enums import (
    HandoffStatus,
    LineageMethod,
    MediaAssetKind,
    MembershipRole,
    PublicationStatus,
    SourceClass,
    StudioIngestJobStatus,
    StudioMediaType,
    StudioSourceType,
    WorkspaceType,
)
from affilio.db.session import dispose_engine
from affilio.modules.identity.models import Workspace
from affilio.modules.media import candidates
from affilio.modules.media.models import MediaAsset, MediaFileVariant, MediaFinalSource
from affilio.modules.publishing.models import PublicationJob
from affilio.modules.retention import service
from affilio.modules.studio.models import StudioAsset, StudioIngestJob
from tests.auth_helpers import sign_in
from tests.media_helpers import build_settings
from tests.publishing_helpers import (
    create_campaign,
    create_publication,
    make_final,
    make_footage,
    register_page,
)

pytestmark = pytest.mark.database

NOW = datetime(2026, 12, 13, 9, 0, tzinfo=UTC)
WINDOWS = candidates.Windows(
    original_published=timedelta(days=90),
    original_unused=timedelta(days=180),
    source_approved=timedelta(days=30),
    source_unused=timedelta(days=90),
)


def days_ago(days: int) -> datetime:
    return NOW - timedelta(days=days)


def _published(facts: dict[uuid.UUID, datetime]):
    """What publishing would report. A row for an asset that does not exist matches nothing
    and keeps VALUES non-empty."""
    columns = (column("media_asset_id", Uuid), column("last_published_at", DateTime(True)))
    rows = list(facts.items()) or [(uuid.uuid4(), NOW)]
    return values(*columns, name="published").data(rows).alias("published")


def _busy(ids: list[uuid.UUID]):
    rows = [(i,) for i in ids] or [(uuid.uuid4(),)]
    return values(column("media_asset_id", Uuid), name="busy").data(rows).alias("busy")


def classify(
    session: Session,
    organization,
    *,
    published: dict[uuid.UUID, datetime] | None = None,
    busy: list[uuid.UUID] | None = None,
) -> dict[uuid.UUID, tuple[str, str]]:
    rows = candidates.classified(
        organization.id,
        now=NOW,
        windows=WINDOWS,
        published=_published(published or {}),
        busy=_busy(busy or []),
    )
    return {r.asset_id: (r.kind, r.state) for r in session.execute(select(rows))}


def seen(session: Session, asset: MediaAsset, days: int) -> None:
    session.execute(
        update(MediaAsset).where(MediaAsset.id == asset.id).values(first_seen_at=days_ago(days))
    )
    session.commit()


def link(session: Session, organization, final: MediaAsset, source: MediaAsset) -> None:
    session.add(
        MediaFinalSource(
            organization_id=organization.id,
            final_asset_id=final.id,
            source_asset_id=source.id,
            method=LineageMethod.DECLARED,
        )
    )
    session.commit()


def as_source(session: Session, organization, asset: MediaAsset, *, client: bool = False) -> None:
    workspace = Workspace(
        organization_id=organization.id,
        name=f"ws-{uuid.uuid4().hex[:6]}",
        type=WorkspaceType.CLIENT if client else WorkspaceType.INTERNAL,
    )
    session.add(workspace)
    session.flush()
    asset.asset_kind = MediaAssetKind.SOURCE
    asset.source_class = SourceClass.OWNED
    asset.workspace_id = workspace.id
    session.commit()


def test_unused_footage_is_due_after_its_window(db_session, organization, media_dirs) -> None:
    old = make_footage(db_session, organization, media_dirs, "old.mp4")
    seen(db_session, old, 181)
    young = make_footage(db_session, organization, media_dirs, "young.mp4")
    seen(db_session, young, 179)

    result = classify(db_session, organization)

    assert result[old.id] == ("original_unused", "candidate")
    assert result[young.id] == ("original_unused", "not_due")


def test_used_footage_waits_for_publication_then_for_its_window(
    db_session, organization, media_dirs
) -> None:
    footage = make_footage(db_session, organization, media_dirs)
    seen(db_session, footage, 400)
    final = make_final(db_session, organization, media_dirs)
    link(db_session, organization, final, footage)

    assert classify(db_session, organization)[footage.id] == (
        "original_published",
        "final_not_published",
    )
    recent = classify(db_session, organization, published={final.id: days_ago(89)})
    assert recent[footage.id] == ("original_published", "not_due")
    due = classify(db_session, organization, published={final.id: days_ago(91)})
    assert due[footage.id] == ("original_published", "candidate")
    assert final.id not in due  # a final is never a candidate


def test_one_unpublished_final_holds_the_footage(db_session, organization, media_dirs) -> None:
    footage = make_footage(db_session, organization, media_dirs)
    first = make_final(db_session, organization, media_dirs, "a.mp4")
    second = make_final(db_session, organization, media_dirs, "b.mp4")
    link(db_session, organization, first, footage)
    link(db_session, organization, second, footage)

    result = classify(db_session, organization, published={first.id: days_ago(200)})
    assert result[footage.id][1] == "final_not_published"

    # The window counts from the last publication, not the first.
    both = classify(
        db_session, organization, published={first.id: days_ago(200), second.id: days_ago(10)}
    )
    assert both[footage.id][1] == "not_due"


def test_a_rejected_final_does_not_count_and_one_in_review_holds(
    db_session, organization, media_dirs
) -> None:
    footage = make_footage(db_session, organization, media_dirs)
    seen(db_session, footage, 200)
    final = make_final(db_session, organization, media_dirs, approve=False)
    link(db_session, organization, final, footage)

    assert classify(db_session, organization)[footage.id][1] == "final_in_review"

    final.handoff_status = HandoffStatus.REJECTED
    db_session.commit()
    assert classify(db_session, organization)[footage.id] == ("original_unused", "candidate")


def test_a_source_is_due_after_approval_and_an_unused_one_by_age(
    db_session, organization, media_dirs
) -> None:
    used = make_footage(db_session, organization, media_dirs, "used.mp4")
    as_source(db_session, organization, used)
    final = make_final(db_session, organization, media_dirs)
    link(db_session, organization, final, used)
    unused = make_footage(db_session, organization, media_dirs, "unused.mp4")
    as_source(db_session, organization, unused)
    seen(db_session, unused, 91)

    final.handoff_reviewed_at = days_ago(29)
    db_session.commit()
    result = classify(db_session, organization)
    assert result[used.id] == ("source_used", "not_due")
    assert result[unused.id] == ("source_unused", "candidate")

    final.handoff_reviewed_at = days_ago(31)
    db_session.commit()
    assert classify(db_session, organization)[used.id] == ("source_used", "candidate")


def test_open_work_client_footage_and_requested_removal_hold_a_file(
    db_session, organization, media_dirs
) -> None:
    busy = make_footage(db_session, organization, media_dirs, "busy.mp4")
    client = make_footage(db_session, organization, media_dirs, "client.mp4")
    as_source(db_session, organization, client, client=True)
    asked = make_footage(db_session, organization, media_dirs, "asked.mp4")
    asked.deletion_requested_at = NOW
    db_session.commit()
    for asset in (busy, client, asked):
        seen(db_session, asset, 500)

    result = classify(db_session, organization, busy=[busy.id, busy.id])

    assert result[busy.id][1] == "work_in_progress"
    assert result[client.id][1] == "client_footage"
    assert result[asked.id][1] == "removal_requested"
    assert len(result) == 3  # a file listed as busy twice is still one row


def test_the_report_totals_pages_and_filters(db_session, organization, media_dirs) -> None:
    for index in range(3):
        asset = make_footage(db_session, organization, media_dirs, f"old_{index}.mp4")
        seen(db_session, asset, 200 + index)
    young = make_footage(db_session, organization, media_dirs, "young.mp4")
    seen(db_session, young, 5)
    settings = build_settings(media_dirs)

    page = service.list_candidates(db_session, organization.id, settings, page_size=2, now=NOW)

    assert (page.total, page.total_pages, len(page.items)) == (3, 2, 2)
    assert [item.title for item in page.items] == ["old 2", "old 1"]  # longest overdue first
    assert page.items[0].root_key == "originals"
    assert page.items[0].relative_path == "old_2.mp4"
    assert (page.summary.files, page.summary.size_bytes) == (3, 12_000)
    by_class = {c.kind: c for c in page.summary.by_class}
    assert set(by_class) == set(candidates.CLASSES)
    assert (by_class["original_unused"].files, by_class["original_unused"].window_days) == (3, 180)
    assert [(h.reason, h.files, h.size_bytes) for h in page.summary.held] == [("not_due", 1, 4_000)]
    none = service.list_candidates(
        db_session, organization.id, settings, kind="source_unused", now=NOW
    )
    assert none.total == 0 and none.summary.files == 3  # the summary is of everything


def test_the_windows_come_from_settings(db_session, organization, media_dirs) -> None:
    asset = make_footage(db_session, organization, media_dirs)
    seen(db_session, asset, 40)

    default = service.list_candidates(
        db_session, organization.id, build_settings(media_dirs), now=NOW
    )
    shorter = service.list_candidates(
        db_session,
        organization.id,
        build_settings(media_dirs, retention_original_unused_days=30),
        now=NOW,
    )

    assert default.total == 0 and shorter.total == 1


def test_a_missing_file_is_not_proposed(db_session, organization, media_dirs) -> None:
    asset = make_footage(db_session, organization, media_dirs)
    seen(db_session, asset, 500)
    db_session.execute(
        update(MediaFileVariant)
        .where(MediaFileVariant.asset_id == asset.id)
        .values(status="missing")
    )
    db_session.commit()

    assert classify(db_session, organization) == {}


@pytest.fixture
def api(
    monkeypatch: pytest.MonkeyPatch, media_dirs, organization, schema, db_session
) -> Iterator[TestClient]:
    for key, value in media_dirs.env().items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("DEFAULT_ORGANIZATION_SLUG", organization.slug)
    get_settings.cache_clear()
    with TestClient(create_app(), raise_server_exceptions=False) as client:
        yield client
    dispose_engine()
    get_settings.cache_clear()


def test_the_endpoints_are_for_admins_and_give_relative_paths(
    api: TestClient, db_session, organization, media_dirs
) -> None:
    asset = make_footage(db_session, organization, media_dirs, "shoot/old.mp4")
    db_session.execute(
        update(MediaAsset)
        .where(MediaAsset.id == asset.id)
        .values(first_seen_at=datetime.now(UTC) - timedelta(days=365))
    )
    db_session.commit()

    assert api.get("/api/v1/retention/candidates").status_code == 401
    sign_in(api, db_session, organization, role=MembershipRole.EDITOR)
    assert api.get("/api/v1/retention/candidates").status_code == 403
    assert api.get("/api/v1/retention/candidates/export").status_code == 403

    sign_in(api, db_session, organization, role=MembershipRole.ADMIN)
    listed = api.get("/api/v1/retention/candidates")
    assert listed.status_code == 200
    body = listed.json()
    assert body["total"] == 1 and body["items"][0]["relative_path"] == "shoot/old.mp4"
    assert body["items"][0]["kind"] == "original_unused"
    assert str(media_dirs.originals) not in listed.text

    exported = api.get("/api/v1/retention/candidates/export")
    assert exported.status_code == 200
    assert exported.text == "originals\tshoot/old.mp4\n"
    assert api.get("/api/v1/retention/candidates?kind=nonsense").status_code == 422
    assert api.get("/api/v1/retention/candidates?kind=source_used").json()["total"] == 0


def test_nothing_is_opened_or_changed(
    api: TestClient, db_session, organization, media_dirs
) -> None:
    asset = make_footage(db_session, organization, media_dirs)
    seen(db_session, asset, 500)
    target = media_dirs.originals / "raw.mp4"
    before = (target.stat().st_mtime_ns, target.stat().st_size)
    target.chmod(0o000)  # a report that read the file would fail here
    try:
        sign_in(api, db_session, organization, role=MembershipRole.ADMIN)
        assert api.get("/api/v1/retention/candidates").json()["total"] == 1
        assert api.get("/api/v1/retention/candidates/export").text.count("\n") == 1
    finally:
        target.chmod(0o644)
    assert (target.stat().st_mtime_ns, target.stat().st_size) == before


def test_studio_work_in_progress_holds_a_file_until_it_ends(
    db_session, organization, media_dirs
) -> None:
    footage = make_footage(db_session, organization, media_dirs)
    seen(db_session, footage, 500)
    workspace = Workspace(
        organization_id=organization.id, name="studio", type=WorkspaceType.INTERNAL
    )
    db_session.add(workspace)
    db_session.flush()
    studio_asset = StudioAsset(
        organization_id=organization.id,
        workspace_id=workspace.id,
        media_asset_id=footage.id,
        source_type=StudioSourceType.REAL,
        media_type=StudioMediaType.VIDEO,
    )
    db_session.add(studio_asset)
    db_session.flush()
    job = StudioIngestJob(
        organization_id=organization.id,
        studio_asset_id=studio_asset.id,
        lane_id=workspace.id,
        status=StudioIngestJobStatus.QUEUED,
    )
    db_session.add(job)
    db_session.commit()
    settings = build_settings(media_dirs)

    held = service.list_candidates(db_session, organization.id, settings, now=NOW)
    assert held.total == 0
    assert [(h.reason, h.files) for h in held.summary.held] == [("work_in_progress", 1)]

    job.status = StudioIngestJobStatus.SUCCEEDED
    db_session.commit()
    assert service.list_candidates(db_session, organization.id, settings, now=NOW).total == 1


def test_a_real_publication_starts_the_window(
    api: TestClient, db_session, organization, media_dirs
) -> None:
    sign_in(api, db_session, organization)
    footage = make_footage(db_session, organization, media_dirs)
    final = make_final(db_session, organization, media_dirs)
    link(db_session, organization, final, footage)
    page = register_page(api)
    campaign = create_campaign(api)
    job = create_publication(api, campaign["id"], str(final.id), page["id"])
    settings = build_settings(media_dirs)

    waiting = service.list_candidates(db_session, organization.id, settings, now=NOW)
    assert [(h.reason, h.files) for h in waiting.summary.held] == [("final_not_published", 1)]

    db_session.execute(
        update(PublicationJob)
        .where(PublicationJob.id == uuid.UUID(job["id"]))
        .values(status=PublicationStatus.PUBLISHED, published_at=days_ago(100))
    )
    db_session.commit()
    due = service.list_candidates(db_session, organization.id, settings, now=NOW)
    assert [(c.kind, c.reference_at) for c in due.items] == [("original_published", days_ago(100))]
