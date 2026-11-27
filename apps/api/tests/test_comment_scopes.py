"""Publishing and comment permissions are separate (D2.2B.1). Needs TEST_DATABASE_URL for the
API tests; the settings and login-URL tests need nothing.

Invariant under test: asking for, granting or lacking a comment permission never changes
whether a Page can publish, and automation never comments without the permission and task.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from affilio.app import create_app
from affilio.core.config import Settings, get_settings
from affilio.core.enums import MembershipRole
from affilio.db.session import dispose_engine, get_session_factory
from affilio.modules.accounts import permissions
from affilio.modules.accounts.models import OAuthState, PlatformConnection, SocialAccount
from affilio.modules.accounts.providers.live import LiveMetaProvider
from affilio.modules.accounts.providers.mock import MockMetaProvider
from affilio.modules.publishing import link_delivery
from affilio.modules.publishing.models import PublicationLinkDelivery
from tests.auth_helpers import sign_in
from tests.connection_helpers import connect, enable_autopilot, link
from tests.engine_helpers import ALPHA, drive, engine_env, refresh, start_job
from tests.publishing_helpers import (
    add_link,
    approve_flow,
    create_campaign,
    create_publication,
    make_final,
)

LIVE = dict(
    meta_app_id="123456",
    meta_app_secret="shh-app-secret",
    meta_oauth_redirect_uri="https://affilio.test/api/v1/accounts/connect/facebook/callback",
    _env_file=None,
)
PUBLISHING = ["pages_show_list", "pages_read_engagement", "pages_manage_posts"]
COMMENT = ["pages_manage_engagement", "pages_read_user_content"]


# ---------------------------------------------------------------------------- settings


def test_publishing_scopes_never_include_comment_scopes():
    # Even if an operator lists the comment permission among the publishing scopes.
    s = Settings(meta_oauth_scopes=[*PUBLISHING, "pages_manage_engagement"], _env_file=None)
    assert s.meta_publishing_scopes == PUBLISHING
    assert "pages_manage_engagement" in s.meta_comment_scopes


def test_login_asks_for_comment_scopes_only_when_enabled():
    assert Settings(_env_file=None).meta_login_scopes == PUBLISHING
    on = Settings(meta_comment_request_on_login=True, _env_file=None)
    assert on.meta_login_scopes == [*PUBLISHING, *COMMENT]
    assert on.meta_publishing_scopes == PUBLISHING  # what publishing requires is unchanged


def test_login_mode_follows_the_login_configuration():
    assert Settings(_env_file=None).meta_login_mode == "standard"
    assert Settings(meta_login_config_id="cfg-1", _env_file=None).meta_login_mode == (
        "login_for_business"
    )


# ---------------------------------------------------------------------------- login URL


def _authorize_params(settings: Settings) -> dict[str, list[str]]:
    provider = LiveMetaProvider(settings)
    request = provider.authorize_url(
        state="s",
        redirect_uri=settings.meta_oauth_redirect_uri,
        scopes=settings.meta_login_scopes,
        mock_scenario=None,
    )
    return parse_qs(urlsplit(request.url).query)


def test_standard_login_without_comment_scopes_is_unchanged():
    params = _authorize_params(Settings(**LIVE))
    assert params["scope"] == [",".join(PUBLISHING)]
    assert "config_id" not in params


def test_standard_login_asks_for_comment_scopes_when_enabled():
    params = _authorize_params(Settings(**LIVE, meta_comment_request_on_login=True))
    assert params["scope"] == [",".join([*PUBLISHING, *COMMENT])]


@pytest.mark.parametrize("request_on_login", [False, True])
def test_login_for_business_sends_only_the_configuration(request_on_login):
    params = _authorize_params(
        Settings(
            **LIVE, meta_login_config_id="cfg-42", meta_comment_request_on_login=request_on_login
        )
    )
    assert params["config_id"] == ["cfg-42"]
    assert "scope" not in params  # the Meta configuration decides, not AFFILIO


# ---------------------------------------------------------------------------- API (mock)

pytestmark_db = pytest.mark.database


def _client(monkeypatch, media_dirs, organization, db_session, **env: str) -> Iterator[TestClient]:
    engine_env(monkeypatch, media_dirs, organization)
    monkeypatch.setenv("META_COMMENT_AUTOMATION_ENABLED", "true")
    monkeypatch.setenv("LINK_VERIFY_DELAYS_SECONDS", "0,0")
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    MockMetaProvider.reset()
    get_settings.cache_clear()
    with TestClient(create_app(), raise_server_exceptions=False) as client:
        sign_in(client, db_session, organization, role=MembershipRole.ADMIN)
        yield client
    dispose_engine()
    MockMetaProvider.reset()
    get_settings.cache_clear()


@pytest.fixture
def api(monkeypatch, media_dirs, organization, schema, db_session) -> Iterator[TestClient]:
    yield from _client(monkeypatch, media_dirs, organization, db_session)


def _account(api: TestClient, account_id: str) -> dict:
    response = api.get(f"/api/v1/accounts/{account_id}")
    assert response.status_code == 200, response.text
    return response.json()


def _connection(api: TestClient, connection_id: str) -> dict:
    response = api.get("/api/v1/accounts/connections")
    assert response.status_code == 200, response.text
    return next(c for c in response.json() if c["id"] == connection_id)


def _connect_alpha(api: TestClient, scenario: str) -> tuple[str, dict]:
    connection_id = connect(api, scenario)
    [account] = enable_autopilot(api, link(api, connection_id, [ALPHA]))
    return connection_id, account


def _publish(api, db_session, organization, media_dirs, account_id: str, **content) -> dict:
    asset = make_final(db_session, organization, media_dirs, f"{uuid.uuid4().hex[:6]}.mp4")
    campaign = create_campaign(api, f"Scopes {uuid.uuid4().hex[:6]}")
    url = add_link(api, url=f"https://s.shopee.vn/{uuid.uuid4().hex[:8]}")
    job = approve_flow(
        api,
        create_publication(
            api, campaign["id"], str(asset.id), account_id, link_ids=[url["id"]], **content
        ),
    )
    start_job(api, job)
    drive()
    job = refresh(api, job["id"])
    assert job["status"] == "published", job  # the Reel always publishes
    return job


def _run_links() -> None:
    settings, factory = get_settings(), get_session_factory()
    for _ in range(10):
        if not link_delivery.run_due(factory, settings, worker_id="scopes-test"):
            return


def _delivery(db_session: Session, job_id: str) -> PublicationLinkDelivery:
    db_session.expire_all()
    return db_session.scalar(
        select(PublicationLinkDelivery).where(PublicationLinkDelivery.job_id == uuid.UUID(job_id))
    )


@pytestmark_db
def test_publishing_only_page_publishes_and_gets_a_permission_task(
    api, db_session, organization, media_dirs
):
    connection_id, account = _connect_alpha(api, "publishing_only")
    connection = _connection(api, connection_id)
    assert connection["missing_scopes"] == []  # nothing missing for publishing
    assert connection["missing_comment_scopes"] == ["pages_manage_engagement"]
    account = _account(api, account["id"])
    assert account["can_publish"] is True and account["permission_status"] == "ok"
    assert account["can_comment"] is False
    assert account["comment_permission_status"] == "missing_comment_scopes"
    assert account["missing_comment_scopes"] == ["pages_manage_engagement"]

    job = _publish(api, db_session, organization, media_dirs, account["id"])
    _run_links()
    delivery = _delivery(db_session, job["id"])
    assert delivery.link_status == "link_incomplete"
    assert delivery.exception_kind == "permission_failure"
    assert delivery.failure_code == "permission_missing"
    assert "pages_manage_engagement" in delivery.failure_reason
    assert MockMetaProvider.comment_calls(delivery.reel_video_id) == 0  # nothing unauthorized
    [task] = api.get("/api/v1/publishing/link-deliveries/queue").json()["items"]
    assert task["exception_kind"] == "permission_failure" and task["retry_eligible"] is True


@pytestmark_db
def test_publishing_and_commenting_page(api, db_session, organization, media_dirs):
    connection_id, account = _connect_alpha(api, "success")
    assert _connection(api, connection_id)["missing_comment_scopes"] == []
    account = _account(api, account["id"])
    assert account["can_publish"] is True and account["can_comment"] is True
    assert account["comment_permission_status"] == "ok"
    job = _publish(api, db_session, organization, media_dirs, account["id"])
    _run_links()
    assert _delivery(db_session, job["id"]).link_status == "posted"


@pytestmark_db
def test_missing_moderate_task_blocks_comments_not_publishing(
    api, db_session, organization, media_dirs
):
    _, account = _connect_alpha(api, "success")
    row = db_session.get(SocialAccount, uuid.UUID(account["id"]))
    row.page_tasks = ["CREATE_CONTENT", "ANALYZE"]  # can publish, cannot moderate
    db_session.commit()
    account = _account(api, account["id"])
    assert account["can_publish"] is True
    assert account["can_comment"] is False
    assert account["comment_permission_status"] == "missing_moderate_task"

    job = _publish(api, db_session, organization, media_dirs, account["id"])
    _run_links()
    delivery = _delivery(db_session, job["id"])
    assert delivery.link_status == "link_incomplete"
    assert delivery.failure_code == "moderate_task_missing"
    assert "MODERATE" in delivery.failure_reason
    assert MockMetaProvider.comment_calls(delivery.reel_video_id) == 0


@pytestmark_db
def test_caption_placement_needs_no_comment_permission(api, db_session, organization, media_dirs):
    _, account = _connect_alpha(api, "publishing_only")
    job = _publish(
        api, db_session, organization, media_dirs, account["id"], link_placement="caption"
    )
    _run_links()
    delivery = _delivery(db_session, job["id"])
    assert delivery.link_status == "posted" and delivery.caption_verified is True


@pytestmark_db
def test_reconnect_grants_comments_and_keeps_the_page(api, db_session, organization, media_dirs):
    first, account = _connect_alpha(api, "publishing_only")
    assert _account(api, account["id"])["can_comment"] is False
    _, again = _connect_alpha(api, "success")
    assert again["id"] == account["id"]  # same Page record, not a new one
    refreshed = _account(api, account["id"])
    assert refreshed["can_publish"] is True and refreshed["can_comment"] is True
    # The publishing-only grant was never marked as missing anything for publishing.
    db_session.expire_all()
    old = db_session.get(PlatformConnection, uuid.UUID(first))
    assert old.missing_scopes == []


@pytestmark_db
def test_existing_connection_is_not_altered(
    monkeypatch, media_dirs, organization, schema, db_session
):
    """A connection made before D2.2B.1 (publishing scopes only) keeps its status and its
    publishing capability when comment scopes are configured and requested."""
    for api in _client(monkeypatch, media_dirs, organization, db_session):
        connection_id, account = _connect_alpha(api, "publishing_only")
    vault_key = os.environ["CREDENTIAL_ENCRYPTION_KEYS"]  # same vault in the "new release"
    db_session.expire_all()
    conn = db_session.get(PlatformConnection, uuid.UUID(connection_id))
    before = (conn.status, list(conn.missing_scopes), list(conn.granted_scopes), conn.updated_at)

    for api in _client(
        monkeypatch,
        media_dirs,
        organization,
        db_session,
        CREDENTIAL_ENCRYPTION_KEYS=vault_key,
        META_COMMENT_REQUEST_ON_LOGIN="true",
        # an operator mistake the code must tolerate:
        META_OAUTH_SCOPES="pages_show_list,pages_read_engagement,pages_manage_posts,pages_manage_engagement",
    ):
        for _ in range(3):  # reading never writes
            assert _account(api, account["id"])["can_publish"] is True
            _connection(api, connection_id)
        db_session.expire_all()
        conn = db_session.get(PlatformConnection, uuid.UUID(connection_id))
        assert (
            conn.status,
            list(conn.missing_scopes),
            list(conn.granted_scopes),
            conn.updated_at,
        ) == before

        # An explicit verification recomputes against publishing scopes only.
        response = api.post(f"/api/v1/accounts/connections/{connection_id}/verify")
        assert response.status_code == 200, response.text
        db_session.expire_all()
        conn = db_session.get(PlatformConnection, uuid.UUID(connection_id))
        assert conn.missing_scopes == []
        refreshed = _account(api, account["id"])
        assert refreshed["can_publish"] is True
        assert refreshed["permission_status"] == "ok"
        assert refreshed["comment_permission_status"] == "missing_comment_scopes"


@pytestmark_db
def test_login_records_comment_scopes_only_when_requested(
    monkeypatch, media_dirs, organization, schema, db_session
):
    for flag in ("false", "true"):
        for api in _client(
            monkeypatch, media_dirs, organization, db_session, META_COMMENT_REQUEST_ON_LOGIN=flag
        ):
            config = api.get("/api/v1/accounts/connect/facebook/config").json()
            assert config["login_mode"] == "standard"
            assert config["publishing_scopes"] == PUBLISHING
            assert config["comment_scopes"] == ["pages_manage_engagement"]
            assert config["comment_scopes_requested_on_login"] is (flag == "true")
            connect(api, "success")
        db_session.expire_all()
        attempt = db_session.scalars(
            select(OAuthState)
            .where(OAuthState.organization_id == organization.id)
            .order_by(OAuthState.created_at.desc())
        ).first()
        expected = [*PUBLISHING, *COMMENT] if flag == "true" else PUBLISHING
        assert attempt.requested_scopes == expected


def test_permission_verdict_order():
    """Scopes are reported before tasks, so the operator fixes the grant first."""
    s = Settings(_env_file=None)

    class Conn:
        granted_scopes = PUBLISHING

    class Acct:
        is_connected = True
        connection = Conn()
        page_tasks = ["CREATE_CONTENT"]

    verdict = permissions.comment_permission(s, Acct())
    assert verdict.status == "missing_comment_scopes"
    Conn.granted_scopes = [*PUBLISHING, "pages_manage_engagement"]
    assert permissions.comment_permission(s, Acct()).status == "missing_moderate_task"
    Acct.page_tasks = None
    assert permissions.comment_permission(s, Acct()).status == "unknown"
    Acct.page_tasks = ["CREATE_CONTENT", "MODERATE"]
    assert permissions.comment_permission(s, Acct()).ok


@pytestmark_db
def test_permission_failures_never_loop(api, db_session, organization, media_dirs):
    """Worker ticks never resend after a permission failure, and an operator retry costs at
    most one call, or none when the pre-check already knows the permission is missing."""
    # 1. The grant looks complete, but Meta refuses (e.g. a grant limited to other Pages).
    _, account = _connect_alpha(api, "success")
    job = _publish(api, db_session, organization, media_dirs, account["id"])
    MockMetaProvider.script_fault(ALPHA, "comment_permission_denied")
    _run_links()
    first = _delivery(db_session, job["id"])
    assert first.link_status == "link_incomplete" and first.failure_code == "permission_denied"
    assert MockMetaProvider.comment_calls(first.reel_video_id) == 1
    for _ in range(5):  # the worker keeps ticking
        assert link_delivery.run_due(get_session_factory(), get_settings(), worker_id="w") == 0
    assert MockMetaProvider.comment_calls(first.reel_video_id) == 1

    # 2. The scope is missing: retries by an operator make no call at all.
    row = db_session.get(SocialAccount, uuid.UUID(account["id"]))
    row.connection.granted_scopes = PUBLISHING
    db_session.commit()
    path = f"/api/v1/publishing/link-deliveries/{first.id}/retry"
    for _ in range(3):
        assert api.post(path, json={}).status_code == 200
        _run_links()
        again = _delivery(db_session, job["id"])
        assert again.link_status == "link_incomplete"
        assert again.failure_code == "permission_missing"
    assert MockMetaProvider.comment_calls(first.reel_video_id) == 1  # still only the first
