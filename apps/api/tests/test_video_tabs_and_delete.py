"""Videos tabs (library hides published and rejected) and deleting an uploaded video.
Needs TEST_DATABASE_URL. Nothing reaches Meta."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from affilio.app import create_app
from affilio.core.config import get_settings
from affilio.core.enums import IngestSource, MembershipRole
from affilio.db.session import get_session_factory
from affilio.modules.identity.models import AuditEvent
from affilio.modules.media.models import MediaAsset, MediaRoot
from affilio.modules.media.roots import MediaRootRegistry
from affilio.modules.publishing.models import PublicationJob
from affilio.worker import deletions
from tests.auth_helpers import sign_in
from tests.autopilot_helpers import autopilot_client
from tests.autopilot_helpers import make_product as _product
from tests.autopilot_helpers import make_video as _video
from tests.autopilot_helpers import pages_with_autopilot as _pages
from tests.autopilot_helpers import plan as _plan
from tests.engine_helpers import drive
from tests.publishing_helpers import make_final

pytestmark = pytest.mark.database
LIST = "/api/v1/media/assets"


@pytest.fixture
def api(monkeypatch, media_dirs, organization, schema, db_session) -> Iterator[TestClient]:
    yield from autopilot_client(monkeypatch, media_dirs, organization, db_session)


def _ids(api: TestClient, **params) -> set[str]:
    response = api.get(LIST, params={"page_size": 100, **params})
    assert response.status_code == 200, response.text
    return {a["id"] for a in response.json()["items"]}


def _uploaded(db_session, organization, media_dirs) -> MediaAsset:
    """A final stored in the uploads root and marked as uploaded through AFFILIO (the
    finalizer's end state, built directly: the uploads root is not scanned)."""
    name = f"{uuid.uuid4().hex[:8]}.mp4"
    asset = make_final(db_session, organization, media_dirs, name, approve=False)
    registry = MediaRootRegistry.from_settings(get_settings())
    registry.ensure_db_roots(db_session, organization.id)
    uploads = db_session.scalar(
        select(MediaRoot).where(
            MediaRoot.organization_id == organization.id, MediaRoot.key == "uploads"
        )
    )
    target = media_dirs.uploads / "ready" / name
    target.parent.mkdir(parents=True, exist_ok=True)
    (media_dirs.finals / name).rename(target)
    for variant in asset.variants:
        if variant.kind == "final":
            variant.media_root_id = uploads.id
            variant.relative_path = f"ready/{name}"
    asset.ingest_source = IngestSource.UPLOAD
    db_session.commit()
    db_session.expire_all()
    return db_session.get(MediaAsset, asset.id)


def test_library_hides_published_and_rejected(api, db_session, organization, media_dirs):
    _pages(api)
    product = _product(api, "Polo")
    posted = _video(db_session, organization, media_dirs, product, api)
    [post] = _plan(api)["planned"]
    detail = api.get(f"/api/v1/publishing/publications/{post['publication_id']}").json()
    api.post(
        "/api/v1/autopilot/today/approve",
        json={"items": [{"id": detail["id"], "version": detail["version"]}]},
    )
    db_session.expire_all()
    job = db_session.get(PublicationJob, detail["id"])
    job.scheduled_at = datetime.now(UTC) - timedelta(minutes=1)
    db_session.commit()
    drive()
    rejected = make_final(db_session, organization, media_dirs, "bad.mp4", approve=False)
    api.post(
        f"/api/v1/media/assets/{rejected.id}/handoff", json={"status": "rejected", "note": "x"}
    )
    waiting = make_final(db_session, organization, media_dirs, "new.mp4", approve=False)

    db_session.expire_all()
    assert db_session.get(MediaAsset, posted.id).published_count == 1
    library = _ids(api, view="library")
    assert str(waiting.id) in library
    assert str(posted.id) not in library and str(rejected.id) not in library
    assert str(rejected.id) in _ids(api, view="library", handoff_status="rejected")
    assert _ids(api, view="published") == {str(posted.id)}
    assert {str(posted.id), str(rejected.id), str(waiting.id)} <= _ids(api)  # no view: all


def test_delete_an_unused_upload(api, db_session, organization, media_dirs):
    asset = _uploaded(db_session, organization, media_dirs)
    [path] = [media_dirs.uploads / v.relative_path for v in asset.variants if v.kind == "final"]
    assert path.exists()

    check = api.get(f"/api/v1/autopilot/videos/{asset.id}/deletion").json()
    assert check["allowed"] is True and check["reason"] is None
    response = api.delete(f"/api/v1/autopilot/videos/{asset.id}")
    assert response.status_code == 202, response.text
    assert str(asset.id) not in _ids(api)  # hidden at once

    registry = MediaRootRegistry.from_settings(get_settings())
    asset_id = asset.id
    assert deletions.process_next(get_session_factory(), registry) is True
    db_session.expunge_all()
    assert db_session.get(MediaAsset, asset_id) is None
    assert not path.exists()
    actions = set(
        db_session.scalars(select(AuditEvent.action).where(AuditEvent.entity_id == asset_id)).all()
    )
    assert {"media.delete_requested", "media.deleted"} <= actions
    assert deletions.process_next(get_session_factory(), registry) is False


def test_used_or_shared_videos_are_never_deleted(api, db_session, organization, media_dirs):
    _pages(api)
    used = _uploaded(db_session, organization, media_dirs)
    api.post(f"/api/v1/media/assets/{used.id}/handoff", json={"status": "approved", "note": "ok"})
    api.post(
        f"/api/v1/products/{_product(api, 'P')['id']}/media", json={"media_asset_id": str(used.id)}
    )
    assert _plan(api)["planned"]  # now used in a publication
    response = api.delete(f"/api/v1/autopilot/videos/{used.id}")
    assert response.status_code == 409 and "publication" in response.json()["error"]["message"]

    shared = make_final(db_session, organization, media_dirs, "legacy.mp4")
    check = api.get(f"/api/v1/autopilot/videos/{shared.id}/deletion").json()
    assert check["allowed"] is False and "FINAL" in check["reason"]
    assert api.delete(f"/api/v1/autopilot/videos/{shared.id}").status_code == 409
    assert (media_dirs.finals / "legacy.mp4").exists()


def test_only_admins_delete(api, db_session, organization, media_dirs):
    asset = _uploaded(db_session, organization, media_dirs)
    with TestClient(create_app(), raise_server_exceptions=False) as editor:
        sign_in(editor, db_session, organization, role=MembershipRole.EDITOR)
        assert editor.delete(f"/api/v1/autopilot/videos/{asset.id}").status_code == 403
    db_session.expire_all()
    assert db_session.get(MediaAsset, asset.id).deletion_requested_at is None
    assert MediaRoot  # imported for clarity of the roots involved
