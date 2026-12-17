"""Reup R0A-1: sources, lineage, usage confirmation, and every way around them.

A third-party or unknown source no longer holds a video (owner, 2026-12-16; ADR 0018
amended). Client material and source records that make no sense still do, at every step.
"""

from __future__ import annotations

import hashlib
import shutil
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import Engine, func, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

import tests.test_media_uploads as uploads
from affilio.app import create_app
from affilio.core.config import Settings, get_settings
from affilio.core.enums import (
    ExportJobStatus,
    HandoffStatus,
    LineageMethod,
    MediaAssetKind,
    MembershipRole,
    ScanTrigger,
    SourceClass,
    UploadPhase,
)
from affilio.core.errors import AppError, NotFoundError
from affilio.db.session import dispose_engine
from affilio.modules.accounts.providers.mock import MockMetaProvider
from affilio.modules.identity.models import AuditEvent
from affilio.modules.identity.workspaces import Actor
from affilio.modules.media import exports, reporting, usage
from affilio.modules.media.models import (
    MediaAsset,
    MediaFileVariant,
    MediaFinalSource,
    MediaUpload,
    MediaUsageConfirmation,
)
from affilio.modules.media.roots import MediaRootRegistry
from affilio.modules.media.service import enqueue_scan, list_approved_finals
from affilio.modules.publishing import engine
from affilio.modules.studio import reup, service
from affilio.modules.studio import schemas as s
from affilio.modules.studio.models import StudioAsset
from tests.auth_helpers import create_member, login, sign_in
from tests.autopilot_helpers import autopilot_client, make_product, pages_with_autopilot
from tests.autopilot_helpers import plan as make_plan
from tests.engine_helpers import (
    ALPHA,
    GAMMA,
    connect_pages,
    drive,
    engine_env,
    make_job,
    refresh,
    start_job,
    upload_rows,
)
from tests.media_helpers import FakeProber, MediaDirs, build_settings, write_bytes
from tests.publishing_helpers import (
    act,
    approve_flow,
    create_campaign,
    create_publication,
    make_final,
    make_footage,
    register_page,
    scan_root,
)

pytestmark = pytest.mark.database
API = "/api/v1/studio/reup"
API_DIR = Path(__file__).resolve().parents[1]


class Reup:
    """One organization with a shop and a client, and a way to bring in sources."""

    def __init__(self, session: Session, organization, dirs: MediaDirs, root: Path) -> None:
        self.session, self.organization, self.dirs, self.root = session, organization, dirs, root
        self.settings: Settings = build_settings(dirs, media_sources_path=root)
        self.registry = MediaRootRegistry.from_settings(self.settings)
        self.actor = Actor(organization.id, None, MembershipRole.OWNER)
        self.shop = service.create_workspace(
            session, self.actor, s.WorkspaceCreate(name="Shop", type="internal")
        )
        self.client = service.create_workspace(
            session,
            self.actor,
            s.WorkspaceCreate(name="Client", type="client", source_prefix="clients/acme"),
        )
        session.commit()
        self.count = 0

    def source(
        self,
        source_class: str = "third_party",
        *,
        workspace=None,
        content: bytes | None = None,
        **kw,
    ) -> StudioAsset:
        workspace = workspace or self.shop
        self.count += 1
        path = self.root / str(workspace.id) / f"s{self.count}.mp4"
        write_bytes(path, 5_000 + self.count, seed=1000 + self.count)
        if content is not None:
            path.write_bytes(content)
        row, created = self.register(
            s.SourceRegistration(
                relative_path=f"{workspace.id}/{path.name}",
                source_platform="douyin",
                source_class=source_class,
                **kw,
            ),
            workspace,
        )
        assert created
        return row

    def register(self, body: s.SourceRegistration, workspace=None):
        result = reup.register_source(
            self.session,
            self.actor,
            (workspace or self.shop).id,
            body,
            settings=self.settings,
            registry=self.registry,
        )
        self.session.commit()
        return result

    def link(self, final: MediaAsset, *sources: StudioAsset) -> None:
        locked = usage.lock_final(self.session, final.id)
        usage.set_sources(self.session, locked, [x.media_asset_id for x in sources], user_id=None)
        self.session.commit()

    def corrupt(self, final: MediaAsset) -> MediaFinalSource:
        """Give the final a "source" that is not a source: records that make no sense."""
        self.count += 1
        footage = make_footage(self.session, self.organization, self.dirs, f"raw{self.count}.mp4")
        row = MediaFinalSource(
            organization_id=self.organization.id,
            final_asset_id=final.id,
            source_asset_id=footage.id,
            method=LineageMethod.DECLARED,
        )
        self.session.add(row)
        self.session.commit()
        assert usage.problem(self.session, final.id) is usage.INCONSISTENT
        return row

    def repair(self, row: MediaFinalSource) -> None:
        final_id = row.final_asset_id
        self.session.delete(row)
        self.session.commit()
        assert usage.problem(self.session, final_id) is None

    def hand_to_client(self, source: StudioAsset) -> None:
        """Move a source into the client's workspace by hand: an impossible state."""
        self.session.execute(
            update(MediaAsset)
            .where(MediaAsset.id == source.media_asset_id)
            .values(workspace_id=self.client.id)
        )
        self.session.commit()


@pytest.fixture
def reup_world(monkeypatch, db_session, organization, media_dirs, tmp_path) -> Reup:
    monkeypatch.setattr(reup, "FFprobe", lambda *_: FakeProber())
    root = tmp_path / "sources"
    root.mkdir()
    monkeypatch.setenv("MEDIA_SOURCES_PATH", str(root))
    return Reup(db_session, organization, media_dirs, root)


@pytest.fixture
def api(
    monkeypatch, media_dirs, organization, schema, db_session, reup_world
) -> Iterator[TestClient]:
    engine_env(monkeypatch, media_dirs, organization)
    MockMetaProvider.reset()
    get_settings.cache_clear()
    with TestClient(create_app(), raise_server_exceptions=False) as client:
        sign_in(client, db_session, organization, role=MembershipRole.ADMIN)
        yield client
    dispose_engine()
    MockMetaProvider.reset()
    get_settings.cache_clear()


def state(api: TestClient, final: MediaAsset, expect: int = 200) -> dict:
    response = api.get(f"{API}/finals/{final.id}")
    assert response.status_code == expect, response.text
    return response.json()


def confirm(api: TestClient, final: MediaAsset, expect: int = 200, **over) -> dict:
    body = {
        "expected_fingerprint": over.pop("fingerprint", None)
        or state(api, final)["lineage_fingerprint"],
        "usage_context": "organic_social",
        "accept_statement": True,
        **over,
    }
    response = api.post(f"{API}/finals/{final.id}/confirmation", json=body)
    assert response.status_code == expect, response.text
    return response.json()


def put_sources(
    api,
    final,
    *sources,
    expect: int = 200,
    fingerprint: str | None = None,
    reason: str | None = None,
) -> dict:
    response = api.put(
        f"{API}/finals/{final.id}/sources",
        json={
            "source_asset_ids": [str(x.media_asset_id) for x in sources],
            "expected_fingerprint": fingerprint or state(api, final)["lineage_fingerprint"],
            "reason": reason,
        },
    )
    assert response.status_code == expect, response.text
    return response.json()


def audits(session: Session, organization, action: str) -> list[AuditEvent]:
    return list(
        session.scalars(
            select(AuditEvent)
            .where(AuditEvent.organization_id == organization.id, AuditEvent.action == action)
            .order_by(AuditEvent.created_at)
        )
    )


# ----------------------------------------------------------------------------- sources


def test_source_keeps_its_origin_and_is_only_read(reup_world: Reup, db_session) -> None:
    path = reup_world.root / str(reup_world.shop.id) / "clip.mp4"
    write_bytes(path, 4_000, seed=1)
    path.chmod(0o444)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    before = path.stat().st_mtime_ns
    body = s.SourceRegistration(
        relative_path=f"{reup_world.shop.id}/clip.mp4",
        source_platform="Douyin",
        source_url="https://example.com/v/7301",
        source_video_id="7301",
        creator_id="c1",
        creator_name="Creator",
        acquired_on="2026-12-01",
        import_batch="b1",
        sha256=digest,
    )
    row, created = reup_world.register(body)
    again, repeated = reup_world.register(body)
    assert created and not repeated and again.id == row.id
    assert row.media_asset.source_class == SourceClass.UNKNOWN  # nothing was stated
    assert row.classified_at is None and row.classification_origin is None
    assert (row.source_platform, row.source_video_id, row.creator_name) == (
        "douyin", "7301", "Creator",
    )  # fmt: skip
    assert row.content_hash == digest and row.import_batch == "b1"
    assert path.stat().st_mtime_ns == before
    assert (
        db_session.scalar(
            select(func.count())
            .select_from(MediaAsset)
            .where(MediaAsset.organization_id == reup_world.organization.id)
        )
        == 1
    )


def test_class_from_a_trusted_import_is_recorded_as_such(reup_world: Reup) -> None:
    row = reup_world.source("seller_provided")
    assert row.media_asset.source_class == SourceClass.SELLER_PROVIDED
    assert row.classification_origin.value == "import" and row.classified_at is not None


def test_duplicates_are_decided_inside_one_workspace(reup_world: Reup, db_session) -> None:
    content = b"same video" * 500
    first = reup_world.source(content=content, source_video_id="1")
    with pytest.raises(reup.DuplicateSourceError):
        reup_world.source(content=content, source_video_id="2")
    db_session.rollback()
    with pytest.raises(reup.DuplicateSourceError):
        reup_world.source(source_video_id="1")
    db_session.rollback()
    # Another workspace has its own copy, and learns nothing about this one.
    other = reup_world.source(content=content, source_video_id="1", workspace=reup_world.client)
    assert other.id != first.id
    with pytest.raises(AppError, match="SHA-256"):
        reup_world.source(sha256="0" * 64)
    db_session.rollback()
    kinds = db_session.scalars(
        select(MediaAsset.asset_kind).where(
            MediaAsset.organization_id == reup_world.organization.id
        )
    ).all()
    assert kinds == [MediaAssetKind.SOURCE] * 2  # refused registrations leave nothing behind


def test_database_refuses_impossible_rows(reup_world: Reup, db_session) -> None:
    row = reup_world.source()
    for values in (
        {"source_class": None},
        {"workspace_id": None},
        {"asset_kind": MediaAssetKind.FOOTAGE},
    ):
        with pytest.raises(IntegrityError):
            db_session.execute(
                update(MediaAsset).where(MediaAsset.id == row.media_asset_id).values(**values)
            )
        db_session.rollback()


def test_paths_of_other_workspaces_do_not_exist(reup_world: Reup) -> None:
    write_bytes(reup_world.root / str(reup_world.client.id) / "x.mp4", 4_000, seed=3)
    for path in (f"{reup_world.client.id}/x.mp4", "x.mp4", f"{reup_world.shop.id}/missing.mp4"):
        with pytest.raises(AppError):
            reup_world.register(s.SourceRegistration(relative_path=path, source_platform="douyin"))
    for path in (
        "../x.mp4",
        "/etc/passwd",
        f"{reup_world.shop.id}/../{reup_world.client.id}/x.mp4",
    ):
        with pytest.raises(AppError):
            reup_world.register(s.SourceRegistration(relative_path=path, source_platform="douyin"))


def test_sources_are_invisible_outside_reup(
    api, reup_world: Reup, db_session, organization
) -> None:
    row = reup_world.source()
    media_id = str(row.media_asset_id)
    assert api.get("/api/v1/media/assets").json()["total"] == 0
    assert api.get("/api/v1/media/stats").json()["total"] == 0
    for suffix in ("", "/stream", "/thumbnail"):
        assert api.get(f"/api/v1/media/assets/{media_id}{suffix}").status_code == 404
    product = api.post("/api/v1/products", json={"name": "Dress"}).json()
    job = api.post("/api/v1/production/jobs", json={"title": "Day"}).json()
    campaign = create_campaign(api, "C")
    page = register_page(api)
    refused = {
        f"/api/v1/products/{product['id']}/media": {"media_asset_id": media_id},
        f"/api/v1/production/jobs/{job['id']}/media": {"media_asset_id": media_id},
        f"/api/v1/media/assets/{media_id}/handoff": {"status": "approved", "note": "x"},
        f"/api/v1/media/assets/{media_id}/export": {},
        f"/api/v1/publishing/campaigns/{campaign['id']}/media": {"media_asset_ids": [media_id]},
        "/api/v1/publishing/publications": {
            "campaign_id": campaign["id"],
            "media_asset_id": media_id,
            "social_account_id": page["id"],
        },
    }
    for path, body in refused.items():
        response = api.post(path, json=body)
        assert response.status_code in (404, 405, 409, 422), f"{path}: {response.text}"
        if response.status_code == 405:
            response = api.put(path, json=body)
            assert response.status_code in (404, 409, 422), f"{path}: {response.text}"
    with pytest.raises(AppError):
        exports.enqueue_export(db_session, organization.id, row.media_asset_id)
    db_session.rollback()
    # Nor in real production: no enrolment, shots, takes, lending, rights or type change.
    studio = "/api/v1/studio"
    shop = str(reup_world.shop.id)
    assert api.get(f"{studio}/assets", params={"workspace_id": shop}).json()["total"] == 0
    assert api.get(f"{studio}/footage", params={"workspace_id": shop}).json() == []
    enrolled = api.post(
        f"{studio}/assets/enrol", json={"workspace_id": shop, "asset_ids": [media_id]}
    )
    assert enrolled.status_code == 422 or not enrolled.json()[0]["ok"]
    project = api.post(
        f"{studio}/projects",
        json={"workspace_id": shop, "name": "Film", "production_mode": "montage"},
    ).json()
    shoot = api.post(f"{studio}/shoots", json={"project_id": project["id"], "name": "D"}).json()
    for method, path, body in (
        ("PATCH", f"{studio}/assets/{row.id}", {"source_type": "real"}),
        ("PATCH", f"{studio}/assets/{row.id}", {"project_id": project["id"]}),
        ("POST", f"{studio}/assets/{row.id}/retry", None),
        ("POST", f"{studio}/assets/{row.id}/identify", {"mode": "not_required"}),
        ("POST", f"{studio}/takes", {"studio_asset_id": str(row.id), "shoot_id": shoot["id"]}),
        (
            "POST",
            f"{studio}/rights",
            {
                "workspace_id": shop,
                "media_asset_id": media_id,
                "subject_type": "footage",
                "subject_label": "x",
            },
        ),
        (
            "POST",
            f"{studio}/reuse/check",
            {"project_id": project["id"], "media_asset_id": media_id, "usage": "any"},
        ),
    ):
        response = api.request(method, path, json=body)
        assert response.status_code in (404, 422), f"{method} {path}: {response.text}"


def test_sources_folder_is_never_scanned(reup_world: Reup, db_session, organization) -> None:
    write_bytes(reup_world.root / str(reup_world.shop.id) / "loose.mp4", 4_000, seed=9)
    with pytest.raises(NotFoundError):
        enqueue_scan(
            db_session,
            organization.id,
            reup_world.registry,
            root_key="sources",
            trigger=ScanTrigger.CLI,
        )
    db_session.rollback()
    scan_root(db_session, organization.id, reup_world.dirs, "originals")
    assert (
        db_session.scalar(
            select(func.count())
            .select_from(MediaAsset)
            .where(MediaAsset.organization_id == organization.id)
        )
        == 0
    )


# ---------------------------------------------------------------------- classification


def test_operators_classify_and_every_change_is_audited(
    api, reup_world: Reup, db_session, organization
) -> None:
    row = reup_world.source("unknown")
    path = f"{API}/sources/{row.id}"
    editor = create_member(db_session, organization, role=MembershipRole.EDITOR)
    viewer = create_member(db_session, organization, role=MembershipRole.VIEWER)
    login(api, viewer)
    assert api.get(path).json()["source_class"] == "unknown"
    assert api.patch(path, json={"source_class": "owned"}).status_code == 403
    login(api, editor)
    for value in ("owned", "seller_provided", "client_provided", "third_party"):
        body = api.patch(path, json={"source_class": value}).json()
        assert (body["source_class"], body["classification_origin"]) == (value, "operator")
    assert api.patch(path, json={"source_class": "licensed"}).status_code == 422
    events = audits(db_session, organization, "reup.source_classified")
    assert [(e.data["before"], e.data["after"]) for e in events][:1] == [("unknown", "owned")]
    assert len(events) == 4 and {e.actor_user_id for e in events} == {editor.id}
    login(api, editor)
    secret = reup_world.source(workspace=reup_world.client)
    assert api.get(f"{API}/sources/{secret.id}").status_code == 404
    denied = api.patch(f"{API}/sources/{secret.id}", json={"source_class": "owned"})
    assert denied.status_code == 404


# ----------------------------------------------------------------------------- lineage


def test_lineage_is_what_the_editor_confirmed(
    api, reup_world: Reup, db_session, organization, media_dirs
) -> None:
    a, b = reup_world.source(), reup_world.source("owned")
    final = make_final(db_session, organization, media_dirs)
    empty = state(api, final)
    assert empty["sources"] == [] and not empty["confirmation_required"]
    assert empty["blocked_code"] is None
    body = put_sources(api, final, a, b)
    assert {x["media_asset_id"] for x in body["sources"]} == {
        str(a.media_asset_id), str(b.media_asset_id),
    }  # fmt: skip
    # No longer held (owner, 2026-12-16; ADR 0018 amended)
    assert body["blocked_code"] is None and not body["confirmation_required"]
    stale = put_sources(api, final, a, expect=409, fingerprint=empty["lineage_fingerprint"])
    assert stale["error"]["code"] == "lineage_changed"
    # Taking a declared source away needs a reason; adding one does not.
    refused = put_sources(api, final, b, expect=422)
    assert refused["error"]["code"] == "lineage_invalid"
    put_sources(api, final, b, expect=422, reason="  ")
    only_b = put_sources(api, final, b, reason="Not in this edit")
    assert only_b["blocked_code"] is None and not only_b["confirmation_required"]
    emptied = put_sources(api, final, reason="Wrong video")
    assert emptied["lineage_fingerprint"] == empty["lineage_fingerprint"]
    events = audits(db_session, organization, "reup.lineage_changed")
    assert [(len(e.data["before"]), len(e.data["after"]), e.data["reason"]) for e in events] == [
        (0, 2, None), (2, 1, "Not in this edit"), (1, 0, "Wrong video"),
    ]  # fmt: skip
    footage = StudioAsset(media_asset_id=final.id)
    put_sources(api, final, footage, expect=404)  # only sources can be sources
    client_source = reup_world.source(workspace=reup_world.client)
    put_sources(api, final, a, client_source, expect=422)
    viewer = create_member(db_session, organization, role=MembershipRole.VIEWER)
    login(api, viewer)
    put_sources(api, final, a, expect=403)
    login(api, create_member(db_session, organization, role=MembershipRole.EDITOR))
    put_sources(api, final, client_source, expect=404)  # not a workspace of theirs


def test_fingerprint_is_deterministic_and_final_specific(reup_world: Reup) -> None:
    def ref(i: int, c: SourceClass = SourceClass.OWNED) -> usage.SourceRef:
        return usage.SourceRef(
            uuid.UUID(int=i), MediaAssetKind.SOURCE, c, uuid.UUID(int=9), None,
            LineageMethod.DECLARED,
        )  # fmt: skip

    one, two = uuid.UUID(int=1), uuid.UUID(int=2)
    base = usage.fingerprint(one, [ref(5), ref(6)])
    assert base == usage.fingerprint(one, [ref(6), ref(5)])
    assert len({
        base,
        usage.fingerprint(two, [ref(5), ref(6)]),
        usage.fingerprint(one, [ref(5)]),
        usage.fingerprint(one, [ref(5), ref(6, SourceClass.THIRD_PARTY)]),
    }) == 4  # fmt: skip


def test_source_bytes_published_as_they_are_are_recognised(
    api, reup_world: Reup, db_session, organization, media_dirs
) -> None:
    """Whatever the uploader says, and whichever of the two arrived first."""
    row = reup_world.source()
    path = reup_world.root / str(reup_world.shop.id) / "s1.mp4"
    shutil.copy(path, media_dirs.finals / "copied.mp4")
    scan_root(db_session, organization.id, media_dirs, "finals")
    final = db_session.scalar(
        select(MediaAsset).where(
            MediaAsset.organization_id == organization.id,
            MediaAsset.asset_kind == MediaAssetKind.FINAL,
        )
    )
    body = state(api, final)
    assert [(x["media_asset_id"], x["method"]) for x in body["sources"]] == [
        (str(row.media_asset_id), "content_match")
    ]
    # No longer held (owner, 2026-12-16; ADR 0018 amended)
    assert body["blocked_code"] is None and not body["confirmation_required"]
    assert len(put_sources(api, final)["sources"]) == 1  # a fact, not an opinion
    later = make_final(db_session, organization, media_dirs, "later.mp4")
    second = reup_world.source(content=(media_dirs.finals / "later.mp4").read_bytes())
    found = state(api, later)
    assert [(x["media_asset_id"], x["method"]) for x in found["sources"]] == [
        (str(second.media_asset_id), "content_match")
    ]
    assert found["blocked_code"] is None


def test_changed_final_file_is_matched_again(
    api, reup_world: Reup, db_session, organization, media_dirs
) -> None:
    row = reup_world.source()
    final = make_final(db_session, organization, media_dirs, "f.mp4")
    assert state(api, final)["sources"] == []
    shutil.copy(reup_world.root / str(reup_world.shop.id) / "s1.mp4", media_dirs.finals / "f.mp4")
    scan_root(db_session, organization.id, media_dirs, "finals")
    body = state(api, final)
    assert [(x["media_asset_id"], x["method"]) for x in body["sources"]] == [
        (str(row.media_asset_id), "content_match")
    ]
    # No longer held (owner, 2026-12-16; ADR 0018 amended)
    assert body["blocked_code"] is None


# ------------------------------------------------------------------------ confirmation


def test_confirmation_belongs_to_one_final_and_one_lineage(
    api, reup_world: Reup, db_session, organization, media_dirs
) -> None:
    a, b = reup_world.source("third_party"), reup_world.source("unknown")
    final = make_final(db_session, organization, media_dirs)
    other = make_final(db_session, organization, media_dirs, "other.mp4")
    confirm(api, final, expect=422)  # nothing to confirm
    put_sources(api, final, a)
    put_sources(api, other, a)
    before = state(api, final)
    first = before["lineage_fingerprint"]
    # No longer held (owner, 2026-12-16; ADR 0018 amended)
    assert before["blocked_code"] is None and before["confirmation"] is None
    confirm(api, final, expect=422, accept_statement=False)
    confirm(api, final, expect=422, usage_context="everything")
    done = confirm(api, final, note="Seller agreed by phone")
    assert done["blocked_code"] is None and "outside AFFILIO" in done["statement"]
    assert done["confirmation"]["id"]
    again = confirm(api, final, usage_context="paid_ads")
    assert again["confirmation"]["id"] == done["confirmation"]["id"]  # one is enough
    # The record is this final's alone; the other one is not held either.
    assert (state(api, other)["confirmation"], state(api, other)["blocked_code"]) == (None, None)

    # Another lineage: the record does not cover it, and nothing waits for a new one.
    changed = put_sources(api, final, a, b)
    assert (changed["confirmation"], changed["blocked_code"]) == (None, None)
    stale = confirm(api, final, expect=409, fingerprint=first)
    assert stale["error"]["code"] == "lineage_changed"
    second = confirm(api, final)
    assert second["confirmation"]["id"] != done["confirmation"]["id"]
    api.patch(f"{API}/sources/{b.id}", json={"source_class": "third_party"})
    reclassified = state(api, final)
    assert (reclassified["confirmation"], reclassified["blocked_code"]) == (None, None)
    put_sources(api, final, a, reason="b was not used")  # back to what was confirmed first
    back = state(api, final)
    assert back["confirmation"]["id"] == done["confirmation"]["id"] and back["blocked_code"] is None
    rows = db_session.scalars(
        select(MediaUsageConfirmation).where(MediaUsageConfirmation.final_asset_id == final.id)
    ).all()
    assert len(rows) == 2 and all(r.confirmed_by_user_id for r in rows)
    assert len(audits(db_session, organization, "reup.usage_confirmed")) == 2


@pytest.mark.parametrize("value", ["owned", "seller_provided", "client_provided"])
def test_other_classes_need_no_confirmation(
    api, reup_world: Reup, db_session, organization, media_dirs, value
) -> None:
    final = make_final(db_session, organization, media_dirs)
    put_sources(api, final, reup_world.source(value))
    body = state(api, final)
    assert not body["confirmation_required"] and body["blocked_code"] is None


def test_only_people_with_the_role_confirm(
    api, reup_world: Reup, db_session, organization, media_dirs, monkeypatch
) -> None:
    final = make_final(db_session, organization, media_dirs)
    put_sources(api, final, reup_world.source())
    fingerprint = state(api, final)["lineage_fingerprint"]
    login(api, create_member(db_session, organization, role=MembershipRole.VIEWER))
    confirm(api, final, expect=403)
    api.cookies.clear()
    body = {
        "expected_fingerprint": fingerprint,
        "usage_context": "other",
        "accept_statement": True,
    }
    path = f"{API}/finals/{final.id}/confirmation"
    assert api.post(path, json=body).status_code == 401
    monkeypatch.setenv("MEDIA_ADMIN_TOKEN", "t" * 40)
    get_settings.cache_clear()
    headers = {
        "X-Affilio-Admin-Token": "t" * 40,
        "X-Organization-Slug": organization.slug,
    }
    assert api.post(path, json=body, headers=headers).status_code == 403
    key = {"Authorization": "Bearer afk_not-a-key"}
    assert api.post(path, json=body, headers=key).status_code == 401
    with pytest.raises(usage.UsageBlockedError):
        reup.confirm(
            db_session,
            reup_world.actor,  # no user: a system identity
            final.id,
            s.ConfirmationCreate(**body),
            identity=None,
        )
    db_session.rollback()
    login(api, create_member(db_session, organization, role=MembershipRole.EDITOR))
    assert confirm(api, final)["blocked_code"] is None


def test_records_that_make_no_sense_are_refused(
    reup_world: Reup, db_session, organization, media_dirs
) -> None:
    final = make_final(db_session, organization, media_dirs)
    source = reup_world.source()
    reup_world.link(final, source)

    def code() -> str | None:
        found = usage.problem(db_session, final.id)
        return found.code if found else None

    user = create_member(db_session, organization, role=MembershipRole.EDITOR)
    db_session.add(
        MediaUsageConfirmation(
            organization_id=organization.id,
            final_asset_id=final.id,
            lineage_fingerprint="f" * 64,  # some other lineage
            sources=[],
            usage_context="other",
            confirmed_by_user_id=user.id,
        )
    )
    db_session.commit()
    # No longer held (owner, 2026-12-16; ADR 0018 amended)
    assert code() is None
    footage = make_final(db_session, organization, media_dirs, "not-a-source.mp4")
    db_session.add(
        MediaFinalSource(
            organization_id=organization.id,
            final_asset_id=final.id,
            source_asset_id=footage.id,
            method=LineageMethod.DECLARED,
        )
    )
    db_session.commit()
    assert code() == "usage_lineage_inconsistent"
    gone = usage.problem(db_session, uuid.uuid4())
    assert gone is usage.INCONSISTENT
    with pytest.raises(IntegrityError):  # a source with finals cannot be removed
        db_session.execute(
            text("DELETE FROM media_assets WHERE id = :i"), {"i": source.media_asset_id}
        )
    db_session.rollback()


# ---------------------------------------------------------------- publishing and export


def test_every_publishing_step_refuses_a_final_whose_records_make_no_sense(
    api, reup_world: Reup, db_session, organization, media_dirs
) -> None:
    final = make_final(db_session, organization, media_dirs)
    page = register_page(api)
    campaign = create_campaign(api, "C")
    clean = approve_flow(api, create_publication(api, campaign["id"], str(final.id), page["id"]))
    put_sources(api, final, reup_world.source())  # after it was approved
    # No longer held (owner, 2026-12-16; ADR 0018 amended)
    assert state(api, final)["blocked_code"] is None
    broken = reup_world.corrupt(final)  # this still stops every step
    path = f"/api/v1/publishing/publications/{clean['id']}"
    for action, extra in (
        ("schedule", {"scheduled_at": "2030-01-01T10:00:00Z"}),
        ("start", {}),
        ("revalidate", {}),
    ):
        refused = act(api, clean, action, expected=409, **extra)
        assert "source" in refused["error"]["message"].lower(), refused
    prepared = api.get(f"{path}/prepare")
    assert prepared.status_code == 409
    assert prepared.json()["error"]["code"] == "usage_lineage_inconsistent"
    shown = api.get(path).json()
    assert shown["target_blocked_reason"] == usage.INCONSISTENT.message
    assert not shown["revalidation_required"]
    listed = api.get("/api/v1/publishing/publications").json()["items"][0]
    assert listed["target_blocked_reason"] == shown["target_blocked_reason"]
    # R1E, ADR 0030: a video is posted once on a platform, so its second destination is a
    # channel on another platform.
    channel = register_page(api, "Clips channel", platform="tiktok", account_type="channel")
    second = create_publication(api, create_campaign(api, "D")["id"], str(final.id), channel["id"])
    second = act(api, second, "submit")  # a draft may be prepared …
    refused = act(api, second, "approve", expected=409)
    assert refused["error"]["code"] == "usage_lineage_inconsistent"
    assert refused["error"]["details"]["media_asset_id"] == str(final.id)
    export = api.post(f"/api/v1/media/assets/{final.id}/export")
    if export.status_code in (404, 405):
        with pytest.raises(usage.UsageBlockedError):
            exports.enqueue_export(db_session, organization.id, final.id)
        db_session.rollback()
    else:
        assert export.status_code == 409, export.text
        assert export.json()["error"]["code"] == "usage_lineage_inconsistent", export.text
    assert (
        exports.ensure_export(
            db_session, organization.id, final, reup_world.settings, by="publisher"
        )
        is None
    )

    # Corrected, every destination goes on; the third-party source is confirmed by nobody.
    reup_world.repair(broken)
    assert state(api, final)["confirmation"] is None
    second = act(api, second, "approve")
    assert api.get(f"{path}/prepare").status_code == 200
    started = act(api, refresh(api, clean["id"]), "start")
    assert started["status"] == "publishing"


def test_scheduled_release_and_dispatch_hold_the_post(
    api, reup_world: Reup, db_session, organization, media_dirs
) -> None:
    from tests.engine_helpers import past, set_scheduled

    pages = connect_pages(api)
    final = make_final(db_session, organization, media_dirs)
    job = make_job(api, create_campaign(api, "C")["id"], str(final.id), pages[ALPHA]["id"])
    set_scheduled(db_session, job["id"], past())
    put_sources(api, final, reup_world.source())
    broken = reup_world.corrupt(final)
    drive()
    assert refresh(api, job["id"])["status"] == "scheduled"  # not released
    db_session.execute(
        text("UPDATE publication_jobs SET status = 'ready_to_publish' WHERE id = :i"),
        {"i": job["id"]},
    )
    db_session.commit()
    drive()
    held = refresh(api, job["id"])
    assert held["status"] == "ready_to_publish" and held["uploads"] == []
    held_for = audits(db_session, organization, "publication.release_held")
    assert held_for and held_for[-1].data["reason"] == usage.INCONSISTENT.message
    reup_world.repair(broken)  # the third-party source stays, unconfirmed
    # No longer held (owner, 2026-12-16; ADR 0018 amended)
    drive()
    assert refresh(api, job["id"])["status"] == "published"


@pytest.mark.parametrize("phase", [UploadPhase.UPLOADING, UploadPhase.UPLOAD_COMPLETE])
def test_nothing_becomes_visible_when_the_sources_stop_making_sense_during_the_upload(
    api, reup_world: Reup, db_session, organization, media_dirs, phase
) -> None:
    pages = connect_pages(api)
    final = make_final(db_session, organization, media_dirs)
    job = start_job(
        api,
        make_job(api, create_campaign(api, "C")["id"], str(final.id), pages[ALPHA]["id"]),
    )
    reached = drive(stop_when=lambda r: r.phase_after == phase)
    assert reached[-1].phase_after == phase
    put_sources(api, final, reup_world.source())
    broken = reup_world.corrupt(final)
    drive()
    [upload] = upload_rows(db_session, job["id"])
    assert upload.phase == UploadPhase.FAILED
    assert upload.last_error_code == "usage_lineage_inconsistent"
    assert upload.publish_request_status.value == "not_sent"
    assert MockMetaProvider.finish_count(upload.provider_video_id) == 0
    assert refresh(api, job["id"])["status"] == "failed"
    # Corrected, the ordinary retry goes through without a prompt, as does the next
    # destination: the third-party source that was added needs nobody's confirmation.
    reup_world.repair(broken)
    # No longer held (owner, 2026-12-16; ADR 0018 amended)
    assert state(api, final)["confirmation"] is None
    retried = act(api, refresh(api, job["id"]), "retry")
    start_job(api, retried)
    drive()
    assert refresh(api, job["id"])["status"] == "published"
    # R1E, ADR 0030: the video has its Facebook post, so the next Page is refused and the
    # next destination is a channel on another platform, posted by hand.
    next_campaign = create_campaign(api, "D")
    refused = api.post(
        "/api/v1/publishing/publications",
        json={
            "campaign_id": next_campaign["id"],
            "media_asset_id": str(final.id),
            "social_account_id": pages[GAMMA]["id"],
        },
    )
    assert refused.status_code == 409, refused.text
    assert refused.json()["error"]["details"]["code"] == "posted_once"
    channel = register_page(api, "Clips channel", platform="tiktok", account_type="channel")
    other = start_job(api, make_job(api, next_campaign["id"], str(final.id), channel["id"]))
    assert other["status"] == "publishing" and other["publish_mode"] == "assisted"
    done = act(
        api, other, "confirm", external_post_url="https://www.tiktok.com/@clips/video/7300000001"
    )
    assert done["status"] == "published"


def test_upload_never_starts_for_a_blocked_final(
    api, reup_world: Reup, db_session, organization, media_dirs
) -> None:
    pages = connect_pages(api)
    final = make_final(db_session, organization, media_dirs)
    job = start_job(
        api,
        make_job(api, create_campaign(api, "C")["id"], str(final.id), pages[ALPHA]["id"]),
    )
    source = reup_world.source()
    put_sources(api, final, source)
    reup_world.hand_to_client(source)  # a client's material in the chain
    assert usage.problem(db_session, final.id) is usage.RESTRICTED
    drive()
    [upload] = upload_rows(db_session, job["id"])
    assert upload.phase == UploadPhase.FAILED and upload.provider_video_id is None
    assert upload.last_error_code == "usage_restricted"


def test_queued_export_is_checked_when_it_runs(
    reup_world: Reup, db_session, organization, media_dirs
) -> None:
    final = make_final(db_session, organization, media_dirs)
    job = exports.enqueue_export(db_session, organization.id, final.id)
    db_session.commit()
    reup_world.link(final, reup_world.source())
    reup_world.corrupt(final)
    claimed = exports.claim_next_export_job(db_session, "w")
    db_session.commit()
    assert claimed.id == job.id
    result = exports.ExportGenerator(
        reup_world.settings, reup_world.registry, worker_id="w", prober=FakeProber()
    ).run(db_session, claimed)
    assert result.status == ExportJobStatus.FAILED
    assert result.error_code == "usage_lineage_inconsistent"


def test_assisted_posting_requires_a_valid_final(
    api, reup_world: Reup, db_session, organization, media_dirs
) -> None:
    final = make_final(db_session, organization, media_dirs)
    page = register_page(api)
    campaign = create_campaign(api, "C")
    job = approve_flow(api, create_publication(api, campaign["id"], str(final.id), page["id"]))
    path = f"/api/v1/publishing/publications/{job['id']}/prepare"
    assert api.get(path).status_code == 200
    for values in (
        {"handoff_status": HandoffStatus.REJECTED},
        {"handoff_status": HandoffStatus.PENDING_REVIEW},
        {"handoff_status": HandoffStatus.APPROVED, "status": "missing"},
    ):
        db_session.execute(update(MediaAsset).where(MediaAsset.id == final.id).values(**values))
        db_session.commit()
        assert api.get(path).status_code == 422, values
        act(api, job, "start", expected=422)
    db_session.execute(
        update(MediaAsset)
        .where(MediaAsset.id == final.id)
        .values(handoff_status=HandoffStatus.APPROVED, status="active")
    )
    db_session.commit()
    job = act(api, job, "start")
    db_session.execute(
        update(MediaAsset)
        .where(MediaAsset.id == final.id)
        .values(handoff_status=HandoffStatus.REJECTED)
    )
    db_session.commit()
    assert api.get(path).status_code == 422  # the operator is about to post it
    job = act(
        api, job, "confirm",
        external_post_url="https://www.facebook.com/reel/1234567890",
    )  # fmt: skip
    assert api.get(path).status_code == 200  # already public: a record, nothing to stop


# --------------------------------------------------------------------------- autopilot


def test_autopilot_plans_videos_made_from_third_party_sources(
    monkeypatch, media_dirs, organization, schema, db_session, reup_world: Reup
) -> None:
    for api in autopilot_client(
        monkeypatch, media_dirs, organization, db_session, AUTOPILOT_AI_CAPTIONS="false"
    ):
        pages = pages_with_autopilot(api)
        api.patch(f"/api/v1/accounts/{pages[ALPHA]['id']}", json={"auto_approve": True})
        product = make_product(api, "Dress")
        made = make_final(db_session, organization, media_dirs, "reup.mp4")
        own = make_final(db_session, organization, media_dirs, "own.mp4")
        broken = make_final(db_session, organization, media_dirs, "odd.mp4")
        for asset in (made, own, broken):
            api.post(
                f"/api/v1/products/{product['id']}/media", json={"media_asset_id": str(asset.id)}
            )
        reup_world.link(made, reup_world.source())
        reup_world.link(broken, reup_world.source())
        mended = reup_world.corrupt(broken)
        result = make_plan(api)
        # No longer held (owner, 2026-12-16; ADR 0018 amended)
        assert {p["media_asset_id"] for p in result["planned"]} == {str(made.id), str(own.id)}
        assert not [x for x in result["skipped"] if x["media_asset_id"] == str(made.id)]
        # Records that make no sense are still left out, and planned once corrected.
        assert {
            x["reason"] for x in result["skipped"] if x["media_asset_id"] == str(broken.id)
        } == {"usage_lineage_inconsistent"}
        reup_world.repair(mended)
        result = make_plan(api)
        assert {p["media_asset_id"] for p in result["planned"]} == {str(broken.id)}


# ------------------------------------------------------------------- client isolation


def test_client_finals_stay_with_the_client_and_cannot_be_published(
    api, reup_world: Reup, db_session, organization, media_dirs
) -> None:
    final = make_final(db_session, organization, media_dirs, approve=False)
    source = reup_world.source("client_provided", workspace=reup_world.client)
    put_sources(api, final, source)
    db_session.expire_all()
    assert db_session.get(MediaAsset, final.id).workspace_id == reup_world.client.id
    assert state(api, final)["blocked_code"] == "usage_restricted"
    confirm(api, final, expect=409)
    assert api.get("/api/v1/media/assets").json()["total"] == 0
    assert api.get(f"/api/v1/media/assets/{final.id}").status_code == 404
    handoff = api.post(
        f"/api/v1/media/assets/{final.id}/handoff", json={"status": "approved", "note": "x"}
    )
    assert handoff.status_code in (404, 405)
    # Even with the approval forced in the database, every list and path leaves it out.
    db_session.execute(
        update(MediaAsset)
        .where(MediaAsset.id == final.id)
        .values(handoff_status=HandoffStatus.APPROVED)
    )
    db_session.commit()
    assert list_approved_finals(db_session, organization.id) == []
    assert reporting.load_rows(db_session, organization.id) == []
    with pytest.raises(usage.UsageBlockedError):
        exports.enqueue_export(db_session, organization.id, final.id)
    db_session.rollback()
    page = register_page(api)
    made = api.post(
        "/api/v1/publishing/publications",
        json={
            "campaign_id": create_campaign(api, "C")["id"],
            "media_asset_id": str(final.id),
            "social_account_id": page["id"],
        },
    )
    assert made.status_code == 404
    login(api, create_member(db_session, organization, role=MembershipRole.EDITOR))
    state(api, final, expect=404)
    put_sources_denied = api.put(
        f"{API}/finals/{final.id}/sources",
        json={"source_asset_ids": [], "expected_fingerprint": "0" * 64},
    )
    assert put_sources_denied.status_code == 404


def test_client_material_cannot_take_over_or_reveal_itself_in_shop_videos(
    api, reup_world: Reup, db_session, organization, media_dirs
) -> None:
    approved = make_final(db_session, organization, media_dirs, "shop.mp4")
    secret = reup_world.source("client_provided", workspace=reup_world.client)
    put_sources(api, approved, secret, expect=422)
    # A client importing the shop's own published bytes does not block the shop.
    reup_world.source(
        workspace=reup_world.client, content=(media_dirs.finals / "shop.mp4").read_bytes()
    )
    assert state(api, approved)["blocked_code"] is None
    # The shop presenting a client's bytes as its own does not get through, nor learn whose.
    shutil.copy(
        reup_world.root / str(reup_world.client.id) / "s1.mp4", media_dirs.finals / "leak.mp4"
    )
    scan_root(db_session, organization.id, media_dirs, "finals")
    leak = db_session.scalar(
        select(MediaAsset).where(
            MediaAsset.organization_id == organization.id, MediaAsset.title == "leak"
        )
    )
    login(api, create_member(db_session, organization, role=MembershipRole.EDITOR))
    seen = state(api, leak)
    assert seen["blocked_code"] == "usage_restricted" and seen["sources"] == []
    assert "client" not in seen["blocked_reason"].lower()
    confirm(api, leak, expect=409)
    put_sources(api, leak, expect=409)


def test_shop_copy_of_a_public_video_is_not_decided_by_a_client_s_copy(
    api, reup_world: Reup, db_session, organization, media_dirs
) -> None:
    content = b"public video" * 600
    reup_world.source(workspace=reup_world.client, content=content)
    own = reup_world.source(content=content)
    (media_dirs.finals / "p.mp4").write_bytes(content)
    scan_root(db_session, organization.id, media_dirs, "finals")
    final = db_session.scalar(
        select(MediaAsset).where(
            MediaAsset.organization_id == organization.id,
            MediaAsset.asset_kind == MediaAssetKind.FINAL,
        )
    )
    body = state(api, final)
    assert [x["media_asset_id"] for x in body["sources"]] == [str(own.media_asset_id)]
    # No longer held (owner, 2026-12-16; ADR 0018 amended)
    assert body["blocked_code"] is None  # in particular not "usage_restricted"


def test_other_organizations_see_nothing(
    api, reup_world: Reup, db_session, organization, media_dirs
) -> None:
    from tests.media_helpers import create_organization

    row = reup_world.source()
    final = make_final(db_session, organization, media_dirs)
    other = create_organization(db_session)
    db_session.commit()
    stranger = create_member(db_session, other, role=MembershipRole.OWNER)
    login(api, stranger)
    assert api.get(f"{API}/sources/{row.id}").status_code == 404
    state(api, final, expect=404)
    db_session.delete(other)
    db_session.commit()


# ------------------------------------------------------------------------- list costs


def test_publication_lists_ask_once(
    api, reup_world: Reup, db_session, organization, media_dirs, monkeypatch
) -> None:
    page = register_page(api)
    campaign = create_campaign(api, "C")
    for name in ("a.mp4", "b.mp4", "c.mp4"):
        final = make_final(db_session, organization, media_dirs, name)
        create_publication(api, campaign["id"], str(final.id), page["id"])
    calls = []
    real = usage.problems
    monkeypatch.setattr(usage, "problems", lambda *a: (calls.append(1), real(*a))[1])
    assert len(api.get("/api/v1/publishing/publications").json()["items"]) == 3
    assert len(calls) == 1


# ------------------------------------------------------------------------- downgrade


def test_downgrade_stops_what_the_check_would_have_stopped(
    schema: Engine, reup_world: Reup, db_session, organization, media_dirs, test_database_url
) -> None:
    final = make_final(db_session, organization, media_dirs)
    plain = make_final(db_session, organization, media_dirs, "plain.mp4")
    reup_world.link(final, reup_world.source())
    ids = (final.id, plain.id)
    db_session.refresh(reup_world.shop)
    file = reup_world.root / str(reup_world.shop.id) / "s1.mp4"
    config = Config(str(API_DIR / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", test_database_url)
    config.attributes["configure_logger"] = False
    db_session.commit()
    db_session.close()
    try:
        command.downgrade(config, "0030_studio_workers")
        with schema.connect() as connection:
            rows = dict(
                connection.execute(
                    text("SELECT id, handoff_status FROM media_assets WHERE id = ANY(:i)"),
                    {"i": list(ids)},
                ).all()
            )
            assert rows == {ids[0]: "pending_review", ids[1]: "approved"}
            left = connection.scalar(
                text("SELECT count(*) FROM media_assets WHERE asset_kind = 'source'")
            )
            assert left == 0
        assert file.exists()
    finally:
        command.upgrade(config, "head")


def test_older_rows_are_untouched(schema: Engine, reup_world: Reup, db_session, organization,
                                  media_dirs) -> None:  # fmt: skip
    final = make_final(db_session, organization, media_dirs)
    assert final.source_class is None and usage.problem(db_session, final.id) is None
    variant = db_session.scalar(
        select(MediaFileVariant).where(MediaFileVariant.asset_id == final.id)
    )
    assert variant is not None and datetime.now(UTC) > final.created_at
    # Never "sources"; "studio" holds the finals Studio rendered (sent as they are when they
    # need no export).
    assert {"finals", "uploads", "exports", "studio"} == engine.UPLOAD_ROOT_KEYS


# --------------------------------------------------------------------------- uploads


@pytest.fixture
def upload_api(
    monkeypatch, media_dirs, organization, schema, db_session, reup_world
) -> Iterator[TestClient]:
    (media_dirs.uploads / "staging").mkdir(mode=0o750)
    for key, value in media_dirs.env().items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("UPLOAD_CHUNK_BYTES", str(uploads.CHUNK))
    monkeypatch.setenv("DEFAULT_ORGANIZATION_SLUG", organization.slug)
    monkeypatch.delenv("MEDIA_ADMIN_TOKEN", raising=False)
    get_settings.cache_clear()
    with TestClient(create_app(), raise_server_exceptions=False) as client:
        yield client
    dispose_engine()
    get_settings.cache_clear()


@pytest.fixture
def upload_world(upload_api: TestClient, db_session: Session, organization) -> dict:
    return uploads.world.__wrapped__(upload_api, db_session, organization)


def deliver(api, w, session, dirs, seed: int, *, expect: str = "completed", **over) -> MediaAsset:
    data = over.pop("data", None) or uploads.payload(uploads.CHUNK * 2, seed=seed)
    made = uploads.create(api, w, filename=f"v{seed}.mp4", size=len(data), **over)
    uploads.upload_all(api, made, data)
    uploads.finalizer(session, dirs).run_next()
    session.expire_all()
    row = session.get(MediaUpload, uuid.UUID(made["id"]))
    assert row.status.value == expect, (row.status, row.failure_code, row.failure_detail)
    asset = session.get(MediaAsset, row.media_asset_id or row.duplicate_of_asset_id)
    return asset


def test_ordinary_upload_is_unchanged(
    upload_api, upload_world, reup_world, db_session, media_dirs
) -> None:
    final = deliver(upload_api, upload_world, db_session, media_dirs, 1)
    assert usage.lineage(db_session, final.id) == []
    assert usage.problem(db_session, final.id) is None and final.workspace_id is None


def test_upload_records_the_sources_its_editor_chose(
    upload_api, upload_world, reup_world: Reup, db_session, media_dirs
) -> None:
    a, b = reup_world.source(), reup_world.source("owned")
    reup_world.source()  # in the workspace, not chosen: not assigned
    final = deliver(
        upload_api,
        upload_world,
        db_session,
        media_dirs,
        2,
        source_asset_ids=[str(a.media_asset_id), str(b.media_asset_id)],
    )
    chain = usage.lineage(db_session, final.id)
    assert {x.asset_id for x in chain} == {a.media_asset_id, b.media_asset_id}
    assert {x.method for x in chain} == {LineageMethod.DECLARED}
    # No longer held (owner, 2026-12-16; ADR 0018 amended)
    assert usage.problem(db_session, final.id) is None
    [event] = audits(db_session, reup_world.organization, "reup.lineage_changed")
    assert event.data["user_id"] == str(upload_world["admin"].id)


def test_same_bytes_again_bring_their_sources_along(
    upload_api, upload_world, reup_world: Reup, db_session, media_dirs
) -> None:
    """A copy delivered as ordinary first cannot hide where it came from later."""
    data = uploads.payload(uploads.CHUNK * 2, seed=7)
    final = deliver(upload_api, upload_world, db_session, media_dirs, 7, data=data)
    source = reup_world.source()
    same = deliver(
        upload_api,
        upload_world,
        db_session,
        media_dirs,
        8,
        data=data,
        expect="duplicate",
        source_asset_ids=[str(source.media_asset_id)],
    )
    assert same.id == final.id
    assert [(x.asset_id, x.method) for x in usage.lineage(db_session, final.id)] == [
        (source.media_asset_id, LineageMethod.DECLARED)
    ]
    # No longer held (owner, 2026-12-16; ADR 0018 amended)
    assert usage.problem(db_session, final.id) is None


def test_upload_of_client_work_stays_with_the_client(
    upload_api, upload_world, reup_world: Reup, db_session, media_dirs
) -> None:
    source = reup_world.source("client_provided", workspace=reup_world.client)
    final = deliver(
        upload_api,
        upload_world,
        db_session,
        media_dirs,
        3,
        source_asset_ids=[str(source.media_asset_id)],
    )
    assert final.workspace_id == reup_world.client.id
    assert usage.problem(db_session, final.id) is usage.RESTRICTED
    assert upload_api.get(f"/api/v1/media/assets/{final.id}").status_code == 404


def test_upload_cannot_name_sources_it_may_not_use(
    upload_api, upload_world, reup_world: Reup, db_session, media_dirs
) -> None:
    own = reup_world.source()
    secret = reup_world.source(workspace=reup_world.client)
    ids = [str(own.media_asset_id), str(secret.media_asset_id)]
    uploads.create(upload_api, upload_world, expect=422, source_asset_ids=ids)
    uploads.create(upload_api, upload_world, expect=404, source_asset_ids=[str(uuid.uuid4())])
    login(upload_api, upload_world["editor"])
    uploads.create(upload_api, upload_world, expect=404, source_asset_ids=ids[1:])
    assert not list((media_dirs.uploads / "staging").rglob("*.part"))


def test_upload_whose_sources_no_longer_fit_fails_instead_of_losing_them(
    upload_api, upload_world, reup_world: Reup, db_session, media_dirs
) -> None:
    source = reup_world.source()
    data = uploads.payload(uploads.CHUNK * 2, seed=5)
    made = uploads.create(
        upload_api,
        upload_world,
        filename="v.mp4",
        size=len(data),
        source_asset_ids=[str(source.media_asset_id)],
    )
    uploads.upload_all(upload_api, made, data)
    db_session.execute(
        update(MediaUpload)
        .where(MediaUpload.id == uuid.UUID(made["id"]))
        .values(source_asset_ids=[str(uuid.uuid4())])
    )
    db_session.commit()
    uploads.finalizer(db_session, media_dirs).run_next()
    db_session.expire_all()
    row = db_session.get(MediaUpload, uuid.UUID(made["id"]))
    assert row.status.value == "failed" and row.failure_code == "lineage_invalid"
    finals = db_session.scalar(
        select(func.count())
        .select_from(MediaAsset)
        .where(
            MediaAsset.organization_id == reup_world.organization.id,
            MediaAsset.asset_kind == MediaAssetKind.FINAL,
        )
    )
    assert finals == 0
