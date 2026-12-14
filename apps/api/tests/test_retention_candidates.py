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
    EditingStatus,
    HandoffStatus,
    LineageMethod,
    MediaAssetKind,
    MembershipRole,
    ProductionMediaRole,
    ProductionStatus,
    PublicationStatus,
    SourceClass,
    StudioIngestJobStatus,
    StudioMediaType,
    StudioProductionMode,
    StudioProjectStatus,
    StudioSourceType,
    WorkspaceType,
)
from affilio.db.session import dispose_engine
from affilio.modules.identity.models import Workspace
from affilio.modules.media import candidates
from affilio.modules.media.models import MediaAsset, MediaFileVariant, MediaFinalSource
from affilio.modules.production.models import ProductionJob, ProductionJobMedia
from affilio.modules.publishing.models import PublicationJob
from affilio.modules.retention import service
from affilio.modules.studio.models import (
    StudioAsset,
    StudioIngestJob,
    StudioProject,
    StudioShoot,
)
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
    unpublished_final_stale=timedelta(days=180),
)


def days_ago(days: int) -> datetime:
    return NOW - timedelta(days=days)


def _table(name: str, columns: tuple, rows: list[tuple]):
    """What another module would report. A row of ids that exist nowhere matches nothing and
    keeps VALUES non-empty."""
    filler = tuple(NOW if isinstance(c.type, DateTime) else uuid.uuid4() for c in columns)
    return values(*columns, name=name).data(rows or [filler]).alias(name)


def _assets(name: str, ids: list[uuid.UUID]):
    return _table(name, (column("media_asset_id", Uuid),), [(i,) for i in ids])


def classify(
    session: Session,
    organization,
    *,
    published: dict[uuid.UUID, datetime] | None = None,
    busy: list[uuid.UUID] | None = None,
    open_projects: list[uuid.UUID] | None = None,
    open_jobs: list[uuid.UUID] | None = None,
    made_from: list[tuple[uuid.UUID, uuid.UUID]] | None = None,
    shot_at: dict[uuid.UUID, datetime] | None = None,
) -> dict[uuid.UUID, tuple[str, str]]:
    when = DateTime(timezone=True)
    facts = candidates.Facts(
        published=_table(
            "published",
            (column("media_asset_id", Uuid), column("last_published_at", when)),
            list((published or {}).items()),
        ),
        busy=_assets("busy", busy or []),
        open_projects=_assets("open_projects", open_projects or []),
        open_jobs=_assets("open_jobs", open_jobs or []),
        made_from=_table(
            "made_from",
            (column("source_asset_id", Uuid), column("final_asset_id", Uuid)),
            made_from or [],
        ),
        shot_at=_table(
            "shot_at",
            (column("media_asset_id", Uuid), column("shot_at", when)),
            list((shot_at or {}).items()),
        ),
    )
    rows = candidates.classified(organization.id, now=NOW, windows=WINDOWS, facts=facts)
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


def test_a_job_that_names_footage_and_final_is_lineage(
    db_session, organization, media_dirs
) -> None:
    footage = make_footage(db_session, organization, media_dirs)
    seen(db_session, footage, 400)
    final = make_final(db_session, organization, media_dirs)
    pair = [(footage.id, final.id)]

    assert classify(db_session, organization)[footage.id] == ("original_unused", "candidate")
    held = classify(db_session, organization, made_from=pair)
    assert held[footage.id] == ("original_published", "final_not_published")
    due = classify(
        db_session, organization, made_from=pair + pair, published={final.id: days_ago(91)}
    )
    assert due[footage.id] == ("original_published", "candidate")


def test_an_open_project_or_job_holds_footage_but_not_a_source(
    db_session, organization, media_dirs
) -> None:
    in_project = make_footage(db_session, organization, media_dirs, "project.mp4")
    in_job = make_footage(db_session, organization, media_dirs, "job.mp4")
    source = make_footage(db_session, organization, media_dirs, "source.mp4")
    as_source(db_session, organization, source)
    for asset in (in_project, in_job, source):
        seen(db_session, asset, 500)

    result = classify(
        db_session,
        organization,
        open_projects=[in_project.id, source.id],
        open_jobs=[in_job.id, in_job.id, source.id],
    )

    assert result[in_project.id][1] == "project_open"
    assert result[in_job.id][1] == "job_open"
    assert result[source.id] == ("source_unused", "candidate")
    assert len(result) == 3


def test_unused_footage_counts_from_its_shoot_when_that_is_known(
    db_session, organization, media_dirs
) -> None:
    indexed_late = make_footage(db_session, organization, media_dirs, "late.mp4")
    seen(db_session, indexed_late, 10)  # shot long ago, copied to the NAS last week
    mistyped = make_footage(db_session, organization, media_dirs, "typo.mp4")
    seen(db_session, mistyped, 200)

    result = classify(
        db_session,
        organization,
        shot_at={indexed_late.id: days_ago(181), mistyped.id: NOW + timedelta(days=300)},
    )

    assert result[indexed_late.id] == ("original_unused", "candidate")
    assert result[mistyped.id] == ("original_unused", "candidate")  # a later date is ignored
    assert classify(db_session, organization)[indexed_late.id][1] == "not_due"


def test_a_final_approved_long_ago_and_never_published_is_reported_apart(
    db_session, organization, media_dirs
) -> None:
    footage = make_footage(db_session, organization, media_dirs)
    final = make_final(db_session, organization, media_dirs)
    link(db_session, organization, final, footage)

    final.handoff_reviewed_at = days_ago(179)
    db_session.commit()
    assert classify(db_session, organization)[footage.id][1] == "final_not_published"

    final.handoff_reviewed_at = days_ago(181)
    db_session.commit()
    assert classify(db_session, organization)[footage.id][1] == "final_never_published"


def test_an_approval_without_its_time_still_starts_a_sources_window(
    db_session, organization, media_dirs
) -> None:
    source = make_footage(db_session, organization, media_dirs)
    as_source(db_session, organization, source)
    final = make_final(db_session, organization, media_dirs)
    link(db_session, organization, final, source)
    db_session.execute(
        update(MediaAsset)
        .where(MediaAsset.id == final.id)
        .values(handoff_reviewed_at=None, updated_at=days_ago(31))
    )
    db_session.commit()

    assert classify(db_session, organization)[source.id] == ("source_used", "candidate")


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


def test_real_jobs_projects_and_shoots_are_read(db_session, organization, media_dirs) -> None:
    in_job = make_footage(db_session, organization, media_dirs, "job.mp4")
    in_project = make_footage(db_session, organization, media_dirs, "project.mp4")
    for asset in (in_job, in_project):
        seen(db_session, asset, 10)
    final = make_final(db_session, organization, media_dirs)
    job = ProductionJob(organization_id=organization.id, job_number="PJ-T-1", title="t")
    db_session.add(job)
    db_session.flush()
    db_session.add_all(
        [
            ProductionJobMedia(
                job_id=job.id, media_asset_id=in_job.id, role=ProductionMediaRole.FOOTAGE
            ),
            ProductionJobMedia(
                job_id=job.id, media_asset_id=final.id, role=ProductionMediaRole.FINAL
            ),
        ]
    )
    workspace = Workspace(
        organization_id=organization.id, name="studio", type=WorkspaceType.INTERNAL
    )
    db_session.add(workspace)
    db_session.flush()
    scope = {"organization_id": organization.id, "workspace_id": workspace.id}
    project = StudioProject(**scope, name="spring", production_mode=StudioProductionMode.MONTAGE)
    db_session.add(project)
    db_session.flush()
    shoot = StudioShoot(
        **scope, project_id=project.id, name="day 1", shoot_date=days_ago(300).date()
    )
    db_session.add(shoot)
    db_session.flush()
    db_session.add(
        StudioAsset(
            **scope,
            media_asset_id=in_project.id,
            project_id=project.id,
            shoot_id=shoot.id,
            source_type=StudioSourceType.REAL,
            media_type=StudioMediaType.VIDEO,
        )
    )
    db_session.commit()
    settings = build_settings(media_dirs)

    def held() -> dict[str, int]:
        page = service.list_candidates(db_session, organization.id, settings, now=NOW)
        return {h.reason: h.files for h in page.summary.held}

    assert held() == {"project_open": 1, "job_open": 1}

    job.editing_status = EditingStatus.DONE
    project.status = StudioProjectStatus.COMPLETED
    db_session.commit()
    # The job's final is not published; the project's footage counts from its shoot date.
    assert held() == {"final_not_published": 1}
    due = service.list_candidates(db_session, organization.id, settings, now=NOW)
    assert [(c.title, c.kind, c.reference_at.date()) for c in due.items] == [
        ("project", "original_unused", days_ago(300).date())
    ]

    job.status = ProductionStatus.CANCELLED
    db_session.commit()
    assert held() == {"not_due": 1}  # a cancelled job says nothing about its footage
