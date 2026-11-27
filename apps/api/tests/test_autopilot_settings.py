"""Per-Page autopilot settings (R1.1). Needs TEST_DATABASE_URL for the API tests."""

from __future__ import annotations

import uuid
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from affilio.app import create_app
from affilio.core.config import get_settings
from affilio.core.enums import MembershipRole
from affilio.db.session import dispose_engine
from affilio.modules.accounts import autopilot
from affilio.modules.accounts.models import SocialAccount
from affilio.modules.identity.models import AuditEvent
from tests.auth_helpers import sign_in
from tests.publishing_helpers import register_page

database = pytest.mark.database


# ---------------------------------------------------------------------------- pure rules


@pytest.mark.parametrize(
    "template",
    [
        "Plain text, no placeholders",
        "{product_name} - chỉ {price}đ\nLink ở bình luận 👇 {hashtags}",
        "{category} {product_name}",
    ],
)
def test_valid_caption_templates(template):
    assert autopilot.validate_caption_template(template) == template


@pytest.mark.parametrize(
    "template",
    ["{name}", "{product_name!r}", "{price:,}", "{}", "{product_name", "{0}"],
)
def test_invalid_caption_templates(template):
    with pytest.raises(ValueError):
        autopilot.validate_caption_template(template)


@pytest.mark.parametrize(("start", "end"), [(8, 22), (0, 24), (23, 24)])
def test_valid_windows(start, end):
    autopilot.validate_window(start, end)


@pytest.mark.parametrize(("start", "end"), [(22, 8), (10, 10), (-1, 5), (5, 25)])
def test_invalid_windows(start, end):
    with pytest.raises(ValueError):
        autopilot.validate_window(start, end)


# ---------------------------------------------------------------------------- API


def _client(monkeypatch, media_dirs, organization, db_session, role) -> Iterator[TestClient]:
    for key, value in media_dirs.env().items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("DEFAULT_ORGANIZATION_SLUG", organization.slug)
    monkeypatch.delenv("MEDIA_ADMIN_TOKEN", raising=False)
    get_settings.cache_clear()
    with TestClient(create_app(), raise_server_exceptions=False) as client:
        sign_in(client, db_session, organization, role=role)
        yield client
    dispose_engine()
    get_settings.cache_clear()


@pytest.fixture
def api(monkeypatch, media_dirs, organization, schema, db_session) -> Iterator[TestClient]:
    yield from _client(monkeypatch, media_dirs, organization, db_session, MembershipRole.ADMIN)


def _patch(api: TestClient, page: dict, expected: int = 200, **body) -> dict:
    response = api.patch(f"/api/v1/accounts/{page['id']}", json=body)
    assert response.status_code == expected, response.text
    return response.json()


@database
def test_new_pages_start_with_autopilot_off(api):
    page = register_page(api, "Fresh Page")
    assert page["autopilot_enabled"] is False
    assert page["auto_approve"] is False
    assert page["daily_post_limit"] == 3
    assert (page["posting_window_start_hour"], page["posting_window_end_hour"]) == (8, 22)
    assert page["caption_template"] is None


@database
def test_admin_configures_autopilot(api, db_session, organization):
    page = register_page(api, "Auto Page")
    body = _patch(
        api,
        page,
        autopilot_enabled=True,
        daily_post_limit=5,
        posting_window_start_hour=9,
        posting_window_end_hour=21,
        caption_template="  {product_name} - {price}đ\nLink ở bình luận đầu tiên 👇  ",
    )
    assert body["autopilot_enabled"] is True and body["daily_post_limit"] == 5
    assert (body["posting_window_start_hour"], body["posting_window_end_hour"]) == (9, 21)
    assert body["caption_template"] == "{product_name} - {price}đ\nLink ở bình luận đầu tiên 👇"
    # Only the fields sent change.
    again = _patch(api, page, daily_post_limit=2)
    assert again["autopilot_enabled"] is True and again["posting_window_start_hour"] == 9
    # Audited with the changed fields.
    db_session.expire_all()
    events = (
        db_session.query(AuditEvent)
        .filter(
            AuditEvent.entity_id == uuid.UUID(page["id"]), AuditEvent.action == "account.updated"
        )
        .all()
    )
    assert any(e.data.get("autopilot_enabled") is True for e in events)


@database
def test_fully_automatic_needs_autopilot(api):
    page = register_page(api, "Strict Page")
    error = _patch(api, page, 422, auto_approve=True)
    assert error["error"]["code"] == "autopilot_settings_invalid"
    _patch(api, page, autopilot_enabled=True, auto_approve=True)
    # Switching autopilot off also ends automatic approval.
    off = _patch(api, page, autopilot_enabled=False)
    assert off["autopilot_enabled"] is False and off["auto_approve"] is False


@database
@pytest.mark.parametrize(
    "body",
    [
        {"daily_post_limit": 0},
        {"daily_post_limit": 31},
        {"posting_window_start_hour": 22, "posting_window_end_hour": 8},
        {"posting_window_start_hour": 23},  # merged with the stored end (22): start after end
        {"caption_template": "{unknown}"},
        {"caption_template": "x" * 2_001},
    ],
)
def test_invalid_settings_are_refused(api, body):
    page = register_page(api, "Guarded Page")
    response = api.patch(f"/api/v1/accounts/{page['id']}", json=body)
    assert response.status_code == 422, response.text
    unchanged = api.get(f"/api/v1/accounts/{page['id']}").json()
    assert unchanged["daily_post_limit"] == 3 and unchanged["posting_window_start_hour"] == 8


@database
def test_autopilot_is_for_facebook_pages_only(api):
    response = api.post(
        "/api/v1/accounts",
        json={
            "platform": "tiktok",
            "account_type": "creator",
            "display_name": "TT",
            "handle": "tt",
        },
    )
    if response.status_code != 201:  # account type naming differs per platform
        response = api.post(
            "/api/v1/accounts", json={"platform": "tiktok", "display_name": "TT", "handle": "tt"}
        )
    assert response.status_code == 201, response.text
    error = _patch(api, response.json(), 422, autopilot_enabled=True)
    assert "Facebook" in error["error"]["message"]


@database
def test_only_admins_change_autopilot(monkeypatch, media_dirs, organization, schema, db_session):
    for admin in _client(monkeypatch, media_dirs, organization, db_session, MembershipRole.ADMIN):
        page = register_page(admin, "Guarded")
    for editor in _client(monkeypatch, media_dirs, organization, db_session, MembershipRole.EDITOR):
        response = editor.patch(f"/api/v1/accounts/{page['id']}", json={"autopilot_enabled": True})
        assert response.status_code == 403
        assert editor.get(f"/api/v1/accounts/{page['id']}").json()["autopilot_enabled"] is False


@database
def test_database_refuses_inconsistent_rows(api, db_session):
    """The CHECK constraints hold even for writes that bypass the API."""
    page = register_page(api, "Raw Page")
    account = db_session.get(SocialAccount, uuid.UUID(page["id"]))
    for statement in (
        "update social_accounts set auto_approve = true where id = :id",
        "update social_accounts set daily_post_limit = 99 where id = :id",
        "update social_accounts set posting_window_start_hour = 23 where id = :id",
    ):
        with pytest.raises(IntegrityError):
            db_session.execute(text(statement), {"id": account.id})
            db_session.flush()
        db_session.rollback()
