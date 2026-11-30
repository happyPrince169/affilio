"""Approve or reject several final videos at once. Needs TEST_DATABASE_URL."""

from __future__ import annotations

import uuid
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from affilio.app import create_app
from affilio.core.enums import MembershipRole
from affilio.modules.identity.models import AuditEvent
from affilio.modules.media.models import MediaAsset
from tests.auth_helpers import sign_in
from tests.autopilot_helpers import autopilot_client
from tests.publishing_helpers import make_final

pytestmark = pytest.mark.database
URL = "/api/v1/media/handoff/bulk"


@pytest.fixture
def api(monkeypatch, media_dirs, organization, schema, db_session) -> Iterator[TestClient]:
    yield from autopilot_client(monkeypatch, media_dirs, organization, db_session)


def _finals(db_session, organization, media_dirs, n: int) -> list[MediaAsset]:
    return [
        make_final(
            db_session, organization, media_dirs, f"{uuid.uuid4().hex[:8]}.mp4", approve=False
        )
        for _ in range(n)
    ]


def test_approves_each_selected_final_and_audits_each(api, db_session, organization, media_dirs):
    finals = _finals(db_session, organization, media_dirs, 3)
    ids = [str(a.id) for a in finals]
    response = api.post(
        URL, json={"asset_ids": ids, "status": "approved", "note": "Duyệt hàng loạt"}
    )
    assert response.status_code == 200, response.text
    assert [(r["asset_id"], r["ok"], r["status"]) for r in response.json()] == [
        (i, True, "approved") for i in ids
    ]
    db_session.expire_all()
    for asset in finals:
        row = db_session.get(MediaAsset, asset.id)
        assert row.handoff_status == "approved" and row.handoff_note == "Duyệt hàng loạt"
    events = db_session.scalars(
        select(AuditEvent).where(AuditEvent.action == "media.handoff_approved")
    ).all()
    assert {str(e.entity_id) for e in events} >= set(ids)


def test_one_bad_item_does_not_stop_the_others(api, db_session, organization, media_dirs):
    [final] = _finals(db_session, organization, media_dirs, 1)
    missing = str(uuid.uuid4())
    response = api.post(
        URL, json={"asset_ids": [missing, str(final.id)], "status": "rejected", "note": "Mờ"}
    )
    assert response.status_code == 200, response.text
    bad, good = response.json()
    assert bad["asset_id"] == missing and bad["ok"] is False and bad["error"]
    assert good["ok"] is True and good["status"] == "rejected"


def test_a_note_is_required_once(api, db_session, organization, media_dirs):
    [final] = _finals(db_session, organization, media_dirs, 1)
    response = api.post(URL, json={"asset_ids": [str(final.id)], "status": "approved"})
    assert response.status_code == 422
    db_session.expire_all()
    assert db_session.get(MediaAsset, final.id).handoff_status == "pending_review"


def test_limits_and_permissions(api, db_session, organization):
    too_many = [str(uuid.uuid4()) for _ in range(201)]
    body = {"asset_ids": too_many, "status": "approved", "note": "x"}
    assert api.post(URL, json=body).status_code == 422
    with TestClient(create_app(), raise_server_exceptions=False) as editor:
        sign_in(editor, db_session, organization, role=MembershipRole.EDITOR)
        body = {"asset_ids": [str(uuid.uuid4())], "status": "approved", "note": "x"}
        assert editor.post(URL, json=body).status_code == 403
