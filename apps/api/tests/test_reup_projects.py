"""Reup R0C: projects, finals uploaded from them, lineage correction and the dashboard."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

import tests.test_media_uploads as uploads
from affilio.core.enums import MembershipRole, SourceClass
from affilio.modules.media import usage
from affilio.modules.media.models import MediaAsset, MediaUpload, MediaUsageConfirmation
from affilio.modules.studio import projects
from affilio.modules.studio.models import StudioAsset, StudioProject, StudioProjectSource
from tests.auth_helpers import create_member, login
from tests.publishing_helpers import act, create_campaign, create_publication, register_page
from tests.test_reup_lineage import (  # noqa: F401 - fixtures
    Reup,
    audits,
    reup_world,
    upload_api,
    upload_world,
)

pytestmark = pytest.mark.database
API = "/api/v1/studio/reup"


class Desk:
    def __init__(self, client: TestClient, w: dict, world: Reup, session: Session, dirs) -> None:
        self.client, self.w, self.world, self.session, self.dirs = client, w, world, session, dirs
        self.seed = 500

    def call(self, method: str, path: str, body=None, expect: int = 200, **params):
        response = self.client.request(method, f"{API}{path}", json=body, params=params)
        assert response.status_code == expect, response.text
        return response.json()

    def project(self, *sources: StudioAsset, expect: int = 201, workspace=None, **body) -> dict:
        body = {
            "workspace_id": str((workspace or self.world.shop).id),
            "source_ids": [str(x.id) for x in sources],
            **body,
        }
        return self.call("POST", "/projects", body, expect)

    def start(self, project: dict, data: bytes, expect: int = 201, **over) -> dict:
        body = {
            "filename": f"edit{self.seed}.mp4",
            "size": len(data),
            "production_owner_category_id": self.w["hang"]["id"],
            "product_category_id": self.w["mens"]["id"],
            "content_type_id": self.w["review"]["id"],
            **over,
        }
        return self.call("POST", f"/projects/{project['id']}/finals", body, expect)

    def deliver(self, project: dict, *, data: bytes | None = None, before_finish=None, **over):
        """Upload a final from the project with the ordinary routes and finalize it."""
        self.seed += 1
        data = data or uploads.payload(uploads.CHUNK * 2, seed=self.seed)
        made = self.start(project, data, **over)
        if before_finish:
            before_finish()
        uploads.upload_all(self.client, made, data)
        uploads.finalizer(self.session, self.dirs).run_next()
        self.session.expire_all()
        row = self.session.get(MediaUpload, uuid.UUID(made["id"]))
        assert row is not None
        return row

    def detail(self, project: dict) -> dict:
        return self.call("GET", f"/projects/{project['id']}")

    def dashboard(self, workspace=None, expect: int = 200) -> dict:
        return self.call(
            "GET", "/dashboard", expect=expect, workspace_id=str((workspace or self.world.shop).id)
        )


@pytest.fixture
def desk(upload_api, upload_world, reup_world: Reup, db_session, media_dirs) -> Desk:  # noqa: F811
    return Desk(upload_api, upload_world, reup_world, db_session, media_dirs)


def lineage_of(session: Session, row: MediaUpload) -> set[uuid.UUID]:
    return {ref.asset_id for ref in usage.lineage(session, row.media_asset_id)}


# ---------------------------------------------------------------------------- projects


def test_project_from_selected_sources_in_one_action(desk: Desk, db_session) -> None:
    a, b = desk.world.source(), desk.world.source("owned")
    first = desk.project(a, b)
    today = f"Project {datetime.now(UTC):%Y-%m-%d}"
    assert first["name"] == today and first["status"] == "active"
    assert {x["id"] for x in first["source_items"]} == {str(a.id), str(b.id)}
    assert first["sources"] == 2 and first["finals"] == 0
    assert desk.project(a)["name"] == f"{today} (2)"  # never "name already taken"
    desk.project(a, name=today, expect=409)  # a name the operator chose stays theirs
    named = desk.project(name="Summer dresses")
    assert named["name"] == "Summer dresses" and named["sources"] == 0
    listed = desk.call("GET", "/projects", workspace_id=str(desk.world.shop.id))
    assert {p["name"] for p in listed} == {today, f"{today} (2)", "Summer dresses"}
    # Studio's own project list (shoots) is not cluttered with them.
    studio = desk.client.get(
        "/api/v1/studio/projects", params={"workspace_id": str(desk.world.shop.id)}
    ).json()
    assert studio == []
    [event, *_] = audits(db_session, desk.world.organization, "reup.project_created")
    assert event.data["sources"] == 2


def test_sources_added_and_removed_in_bulk(desk: Desk, db_session) -> None:
    a, b, c = (desk.world.source() for _ in range(3))
    project = desk.project(a)
    path = f"/projects/{project['id']}/sources"
    changed = desk.call("POST", path, {"add": [str(b.id), str(c.id), str(a.id)]})
    assert changed["sources"] == 3
    again = desk.call("POST", path, {"add": [str(b.id)]})  # nothing twice
    assert again["sources"] == 3
    assert desk.call("POST", path, {"remove": [str(a.id), str(b.id)]})["sources"] == 1
    desk.call("POST", path, {}, 422)
    desk.call("POST", path, {"add": [str(uuid.uuid4())]}, 404)
    assert desk.detail(project)["sources"] == 1  # one unknown id changes nothing
    # Two people adding the same source at once: one row.
    world = desk.world
    locked = db_session.get(StudioProject, uuid.UUID(project["id"]))
    for _ in range(2):
        projects._add(db_session, world.actor, locked, [a])
    db_session.commit()
    assert (
        db_session.scalar(
            select(func.count()).where(
                StudioProjectSource.project_id == locked.id,
                StudioProjectSource.media_asset_id == a.media_asset_id,
            )
        )
        == 1
    )


def test_status_rename_and_archive(desk: Desk, db_session) -> None:
    a = desk.world.source()
    project = desk.project(a)
    path = f"/projects/{project['id']}"
    done = desk.call("PATCH", path, {"status": "completed", "name": "Batch 1"})
    assert (done["status"], done["name"]) == ("completed", "Batch 1")
    desk.call("PATCH", path, {"status": "archived"})
    assert desk.call("GET", "/projects", workspace_id=str(desk.world.shop.id)) == []
    assert len(desk.call("GET", "/projects", workspace_id=str(desk.world.shop.id), archived=True))
    refused = desk.call("POST", f"{path}/sources", {"add": [str(a.id)]}, 409)
    assert refused["error"]["code"] == "project_archived"
    desk.start(project, b"x" * 10, expect=409)
    desk.call("PATCH", path, {"status": "active"})
    desk.call("POST", f"{path}/sources", {"remove": [str(a.id)]})
    assert audits(db_session, desk.world.organization, "reup.project_updated")


def test_projects_of_other_workspaces_do_not_exist(desk: Desk, db_session, organization) -> None:
    world = desk.world
    mine = world.source()
    theirs = world.source(workspace=world.client)
    secret = desk.project(theirs, workspace=world.client)  # admin can see every workspace
    shop = desk.project(mine)
    # A client's source never enters a shop project, nor the other way round.
    desk.call("POST", f"/projects/{shop['id']}/sources", {"add": [str(theirs.id)]}, 404)
    desk.project(theirs, expect=404)
    desk.start(shop, b"x" * 10, source_ids=[str(theirs.id)], expect=404)
    # A Studio shoot project is not a Reup project.
    studio = desk.client.post(
        "/api/v1/studio/projects",
        json={"workspace_id": str(world.shop.id), "name": "Shoot", "production_mode": "montage"},
    ).json()
    desk.call("GET", f"/projects/{studio['id']}", expect=404)
    desk.call("POST", f"/projects/{studio['id']}/sources", {"add": [str(mine.id)]}, 404)
    # An editor without the client workspace: nothing of it exists.
    login(desk.client, create_member(db_session, organization, role=MembershipRole.EDITOR))
    desk.call("GET", f"/projects/{secret['id']}", expect=404)
    desk.call("PATCH", f"/projects/{secret['id']}", {"status": "archived"}, 404)
    desk.call("POST", f"/projects/{secret['id']}/sources", {"remove": [str(theirs.id)]}, 404)
    desk.start(secret, b"x" * 10, expect=404)
    desk.dashboard(world.client, expect=404)
    desk.call("GET", "/projects", expect=404, workspace_id=str(world.client.id))
    assert desk.detail(shop)["sources"] == 1
    # Viewers read, never change.
    login(desk.client, create_member(db_session, organization, role=MembershipRole.VIEWER))
    assert desk.detail(shop)["sources"] == 1 and desk.dashboard()["sources_ready"] == 0
    desk.project(mine, expect=403)
    desk.call("POST", f"/projects/{shop['id']}/sources", {"remove": [str(mine.id)]}, 403)
    desk.call("PATCH", f"/projects/{shop['id']}", {"status": "archived"}, 403)
    desk.start(shop, b"x" * 10, expect=403)


# ----------------------------------------------------------------------- final uploads


def test_final_from_a_project_carries_its_sources(desk: Desk, db_session) -> None:
    a, b = desk.world.source(), desk.world.source("owned")
    desk.world.source()  # in the workspace, not in the project
    project = desk.project(a, b)
    row = desk.deliver(project)
    assert row.status.value == "completed"
    assert lineage_of(db_session, row) == {a.media_asset_id, b.media_asset_id}
    final = desk.detail(project)["final_items"]
    # No longer held (owner, 2026-12-16; ADR 0018 amended)
    assert [(f["state"], f["final_id"]) for f in final] == [("in_review", str(row.media_asset_id))]
    # It is an ordinary final: in the uploader's list and the review queue like any other.
    mine = desk.client.get("/api/v1/media/uploads").json()
    assert str(row.id) in {u["id"] for u in mine}
    asset = db_session.get(MediaAsset, row.media_asset_id)
    assert asset.workspace_id is None and asset.handoff_status.value == "pending_review"
    [event] = [
        e
        for e in audits(db_session, desk.world.organization, "upload.created")
        if e.entity_id == row.id
    ]
    assert event.data["project_id"] == project["id"]


def test_editor_corrects_the_sources_before_the_upload(desk: Desk, db_session) -> None:
    a, b = desk.world.source(), desk.world.source("owned")
    project = desk.project(a, b)
    row = desk.deliver(project, source_ids=[str(b.id)])
    assert lineage_of(db_session, row) == {b.media_asset_id}
    assert desk.detail(project)["final_items"][0]["state"] == "in_review"  # owned only
    other = desk.world.source()  # not in the project, same workspace: allowed
    assert lineage_of(db_session, desk.deliver(project, source_ids=[str(other.id)])) == {
        other.media_asset_id
    }
    desk.start(project, b"x" * 10, source_ids=[], expect=422)
    empty = desk.project()
    refused = desk.start(empty, b"x" * 10, expect=422)
    assert refused["error"]["code"] == "project_sources_required"
    # The browser cannot slip in media ids the upload route would take as they are.
    desk.start(project, b"x" * 10, source_asset_ids=[str(a.media_asset_id)], expect=422)


def test_project_changes_during_an_upload_do_not_reach_it(desk: Desk, db_session) -> None:
    a, b, c = desk.world.source(), desk.world.source(), desk.world.source()
    project = desk.project(a, b)
    path = f"/projects/{project['id']}/sources"

    def meanwhile() -> None:
        desk.call("POST", path, {"add": [str(c.id)], "remove": [str(a.id)]})

    row = desk.deliver(project, before_finish=meanwhile)
    assert lineage_of(db_session, row) == {a.media_asset_id, b.media_asset_id}
    assert desk.detail(project)["sources"] == 2  # b and c, for the next one


def test_same_bytes_uploaded_from_a_project_keep_one_final(desk: Desk, db_session) -> None:
    a, b = desk.world.source(), desk.world.source()
    project = desk.project(a)
    data = uploads.payload(uploads.CHUNK * 2, seed=77)
    first = desk.deliver(project, data=data)
    desk.call("POST", f"/projects/{project['id']}/sources", {"add": [str(b.id)]})
    again = desk.deliver(project, data=data)
    assert again.status.value == "duplicate" and again.duplicate_of_asset_id == first.media_asset_id
    # The second upload's sources reach the existing final: nothing is lost.
    assert lineage_of(db_session, first) == {a.media_asset_id, b.media_asset_id}
    states = [f["state"] for f in desk.detail(project)["final_items"]]
    # No longer held (owner, 2026-12-16; ADR 0018 amended)
    assert sorted(states) == ["duplicate", "in_review"]


def test_failed_lineage_is_reported_on_the_project(desk: Desk, db_session) -> None:
    a, b = desk.world.source(), desk.world.source()
    project = desk.project(a, b)

    def move() -> None:  # an impossible state, made by hand: the upload must not hide it
        db_session.get(MediaAsset, b.media_asset_id).workspace_id = desk.world.client.id
        db_session.commit()

    row = desk.deliver(project, before_finish=move)
    assert row.status.value == "failed" and row.failure_code == "lineage_invalid"
    [final] = desk.detail(project)["final_items"]
    assert final["state"] == "failed" and "sources" in final["message"]
    assert desk.dashboard()["failed_uploads"] == 1


# ----------------------------------------------------- correction and confirmation


def lineage_state(desk: Desk, final_id) -> dict:
    return desk.call("GET", f"/finals/{final_id}")


def correct(desk: Desk, final_id, *sources, expect: int = 200, reason=None) -> dict:
    body = {
        "source_asset_ids": [str(x.media_asset_id) for x in sources],
        "expected_fingerprint": lineage_state(desk, final_id)["lineage_fingerprint"],
        "reason": reason,
    }
    return desk.call("PUT", f"/finals/{final_id}/sources", body, expect)


def confirm(desk: Desk, final_id, expect: int = 200) -> dict:
    body = {
        "expected_fingerprint": lineage_state(desk, final_id)["lineage_fingerprint"],
        "usage_context": "organic_social",
        "accept_statement": True,
    }
    return desk.call("POST", f"/finals/{final_id}/confirmation", body, expect)


def test_confirmation_is_recorded_once_per_lineage_and_holds_nothing(
    desk: Desk, db_session
) -> None:
    a, b = desk.world.source("third_party"), desk.world.source("owned")
    project = desk.project(a, b)
    final_id = desk.deliver(project).media_asset_id
    db_session.execute(
        MediaAsset.__table__.update()
        .where(MediaAsset.id == final_id)
        .values(handoff_status="approved")
    )
    db_session.commit()
    page = register_page(desk.client)
    campaign = create_campaign(desk.client, "C")
    first = act(
        desk.client,
        create_publication(desk.client, campaign["id"], str(final_id), page["id"]),
        "submit",
    )
    # No longer held (owner, 2026-12-16; ADR 0018 amended)
    before = lineage_state(desk, final_id)
    assert (before["blocked_code"], before["confirmation"]) == (None, None)
    assert not before["confirmation_required"]
    assert desk.dashboard()["attention"] == []
    act(desk.client, first, "approve")  # nobody confirmed anything
    exported = desk.client.post(f"/api/v1/media/assets/{final_id}/export")
    assert exported.status_code == 202, exported.text

    # A confirmation can still be recorded; it is kept and changes nothing.
    assert confirm(desk, final_id)["confirmation"]["confirmed_by_user_id"]
    # R1E, ADR 0030: a video is posted once on a platform, so the same video on another
    # Facebook Page is refused; its next destination is a channel on another platform.
    next_campaign = create_campaign(desk.client, "D")
    other_page = register_page(desk.client, "Second Page")
    taken = desk.client.post(
        "/api/v1/publishing/publications",
        json={
            "campaign_id": next_campaign["id"],
            "media_asset_id": str(final_id),
            "social_account_id": other_page["id"],
        },
    )
    assert taken.status_code == 409, taken.text
    assert taken.json()["error"]["details"]["code"] == "posted_once"
    channel = register_page(desk.client, "Clips channel", platform="tiktok", account_type="channel")
    second = act(
        desk.client,
        create_publication(desk.client, next_campaign["id"], str(final_id), channel["id"]),
        "submit",
    )
    act(desk.client, second, "approve")  # another destination: no question
    confirm(desk, final_id)  # repeating it records nothing new
    count = select(func.count()).where(MediaUsageConfirmation.final_asset_id == final_id)
    assert db_session.scalar(count) == 1
    assert desk.dashboard()["attention"] == []

    # A source becomes "unknown": the old confirmation no longer covers the video, and the
    # video goes on all the same.
    desk.call("PATCH", f"/sources/{b.id}", {"source_class": "unknown"})
    changed = lineage_state(desk, final_id)
    # No longer held (owner, 2026-12-16; ADR 0018 amended)
    assert (changed["blocked_code"], changed["confirmation"]) == (None, None)
    assert desk.detail(project)["final_items"][0]["state"] == "ready"
    # Correcting: adding is free, taking away needs a reason, both are kept in the audit.
    extra = desk.world.source("owned")
    correct(desk, final_id, a, b, extra)
    refused = correct(desk, final_id, a, extra, expect=422)
    assert refused["error"]["code"] == "lineage_invalid"
    corrected = correct(desk, final_id, a, extra, reason="Not used in the final cut")
    assert (corrected["blocked_code"], corrected["confirmation"]) == (None, None)
    confirm(desk, final_id)  # still third party: a new lineage takes a new record
    assert db_session.scalar(count) == 2  # history is kept, never rewritten
    events = audits(db_session, desk.world.organization, "reup.lineage_changed")
    assert events[-1].data["reason"] == "Not used in the final cut"
    assert events[-2].data["reason"] is None


def test_dashboard_shows_only_what_needs_someone(desk: Desk, db_session) -> None:
    empty = desk.dashboard()
    assert empty == {
        "sources_ready": 0,
        "sources_unclassified": 0,
        "projects": [],
        "attention": [],
        "attention_total": 0,
        "failed_imports": 0,
        "retryable_imports": 0,
        "failed_sources": 0,
        "failed_uploads": 0,
    }
    a = desk.world.source()
    open_one = desk.world.source()
    db_session.execute(
        StudioAsset.__table__.update()
        .where(StudioAsset.id == open_one.id)
        .values(classified_at=None, classification_origin=None)
    )
    db_session.execute(
        StudioAsset.__table__.update()
        .where(StudioAsset.id == a.id)
        .values(processing_status="ready", classified_at=func.now())
    )
    db_session.commit()
    project = desk.project(a)
    final = db_session.get(MediaAsset, desk.deliver(project).media_asset_id)
    board = desk.dashboard()
    assert board["sources_ready"] == 1 and board["sources_unclassified"] == 1
    [listed] = board["projects"]
    # No longer held (owner, 2026-12-16; ADR 0018 amended)
    assert (listed["id"], listed["finals"], listed["attention"]) == (project["id"], 1, 0)
    assert board["attention"] == [] and board["attention_total"] == 0
    # Source records that make no sense do need someone.
    desk.world.corrupt(final)
    board = desk.dashboard()
    [listed] = board["projects"]
    assert (listed["id"], listed["finals"], listed["attention"]) == (project["id"], 1, 1)
    [item] = board["attention"]
    assert item["state"] == "needs_correction" and item["title"]
    assert item["final_id"] == str(final.id) and board["attention_total"] == 1
    desk.call("PATCH", f"/projects/{project['id']}", {"status": "completed"})
    assert desk.dashboard()["projects"] == []  # only work in progress
    # A client's finals are not publishable in R0 and need nobody: not listed.
    theirs = desk.world.source(workspace=desk.world.client)
    desk.deliver(desk.project(theirs, workspace=desk.world.client))
    assert desk.dashboard(desk.world.client)["attention"] == []


def test_lineage_reason_holds_for_every_caller(desk: Desk, db_session) -> None:
    """The rule is in the media module, not in one route."""
    a, b = desk.world.source(), desk.world.source()
    final_id = desk.deliver(desk.project(a, b)).media_asset_id
    final = usage.lock_final(db_session, final_id)
    with pytest.raises(usage.LineageInvalidError):
        usage.set_sources(db_session, final, [a.media_asset_id], user_id=None)
    db_session.rollback()
    final = usage.lock_final(db_session, final_id)
    assert usage.set_sources(db_session, final, [a.media_asset_id], user_id=None, reason="b unused")
    db_session.commit()
    # No longer held (owner, 2026-12-16; ADR 0018 amended)
    assert usage.problem(db_session, final_id) is None
    assert SourceClass.THIRD_PARTY in {r.source_class for r in usage.lineage(db_session, final_id)}
