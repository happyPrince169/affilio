"""Settings → Automation (R1.7): organization switches capped by the server. Needs
TEST_DATABASE_URL. Nothing reaches Meta."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from affilio.app import create_app
from affilio.core.config import get_settings
from affilio.core.enums import MembershipRole
from affilio.db.session import get_session_factory
from affilio.modules.autopilot import daily
from affilio.modules.identity.models import AuditEvent
from affilio.modules.publishing.models import PublicationJob, PublicationLinkDelivery
from tests.auth_helpers import sign_in
from tests.autopilot_helpers import DAY, TZ, autopilot_client
from tests.autopilot_helpers import all_jobs as _jobs
from tests.autopilot_helpers import make_product as _product
from tests.autopilot_helpers import make_video as _video
from tests.autopilot_helpers import pages_with_autopilot as _pages
from tests.autopilot_helpers import plan as _plan
from tests.engine_helpers import drive

pytestmark = pytest.mark.database
URL = "/api/v1/autopilot/switches"


@pytest.fixture
def api(monkeypatch, media_dirs, organization, schema, db_session) -> Iterator[TestClient]:
    organization.live_publishing_enabled = False
    organization.comment_automation_enabled = False
    db_session.commit()
    yield from autopilot_client(
        monkeypatch,
        media_dirs,
        organization,
        db_session,
        META_COMMENT_AUTOMATION_ENABLED="true",
        LINK_VERIFY_DELAYS_SECONDS="0,0",
    )


def test_everything_starts_off_and_shows_the_server_caps(api):
    body = api.get(URL).json()
    assert body == {
        "live_publishing": False,
        "live_publishing_allowed": False,  # META_LIVE_PUBLISHING_ENABLED unset in tests
        "comment_automation": False,
        "comment_automation_allowed": True,
        "daily_plan": False,
        "daily_plan_hour": 6,
        "plan_horizon_days": 3,
        "ai_captions": False,
        "ai_captions_available": False,  # no ANTHROPIC_API_KEY in tests
        "auto_localization": False,  # S1.2: off, and capped off, until someone turns both on
        "auto_localization_allowed": False,
        # ADR 0026: asked about cost unless this is on; the two amounts are the server's.
        "auto_localization_any_cost": False,
        "localization_cost_limit_micro_usd": 200_000,
        "localization_cost_stop_micro_usd": 5_000_000,
    }


def test_admin_turns_switches_on_and_each_change_is_audited(api, db_session, organization):
    response = api.put(URL, json={"comment_automation": True, "daily_plan_hour": 9})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["comment_automation"] is True and body["daily_plan_hour"] == 9
    assert body["live_publishing"] is False  # untouched
    db_session.expire_all()
    [event] = db_session.scalars(
        select(AuditEvent).where(
            AuditEvent.organization_id == organization.id,
            AuditEvent.action == "organization.automation_switches",
        )
    ).all()
    assert event.data == {
        "comment_automation_enabled": {"from": False, "to": True},
        "daily_plan_hour": {"from": 6, "to": 9},
    }
    # Repeating the same values changes nothing and records nothing.
    assert api.put(URL, json={"comment_automation": True}).status_code == 200
    db_session.expire_all()
    count = db_session.scalars(
        select(AuditEvent).where(AuditEvent.action == "organization.automation_switches")
    ).all()
    assert len(count) == 1


def test_invalid_hour_and_unknown_fields_are_refused(api):
    assert api.put(URL, json={"daily_plan_hour": 24}).status_code == 422
    assert api.put(URL, json={"meta_live_publishing_enabled": True}).status_code == 422


def test_editors_can_read_but_not_change(api, db_session, organization):
    with TestClient(create_app(), raise_server_exceptions=False) as editor:
        sign_in(editor, db_session, organization, role=MembershipRole.EDITOR)
        assert editor.get(URL).status_code == 200
        assert editor.put(URL, json={"live_publishing": True}).status_code == 403
    db_session.expire_all()
    assert organization.live_publishing_enabled is False


def test_comments_off_in_settings_means_no_link_comment(api, db_session, organization, media_dirs):
    _pages(api)
    product = _product(api, "Polo", observed_price="350000")
    _video(db_session, organization, media_dirs, product, api)
    [post] = _plan(api)["planned"]
    job_id = post["publication_id"]
    [result] = api.post(
        "/api/v1/autopilot/today/approve",
        json={"items": [{"id": job_id, "version": _version(api, job_id)}]},
    ).json()
    assert result["ok"] is True
    db_session.expire_all()
    job = db_session.get(PublicationJob, job_id)
    job.scheduled_at = datetime.now(UTC) - timedelta(minutes=1)
    db_session.commit()
    drive()
    db_session.expire_all()
    assert db_session.get(PublicationJob, job_id).status == "published"
    delivery = db_session.scalar(
        select(PublicationLinkDelivery).where(PublicationLinkDelivery.job_id == job_id)
    )
    assert delivery is None  # server cap on, Settings switch off: nothing commented
    assert (
        api.get("/api/v1/autopilot/today", params={"day": DAY.isoformat()}).json()[
            "comment_automation_enabled"
        ]
        is False
    )


def test_daily_plan_follows_the_settings_switch_and_hour(api, db_session, organization, media_dirs):
    _pages(api)
    _video(db_session, organization, media_dirs, _product(api, "Daily"), api)
    factory = get_session_factory()
    at = datetime.combine(DAY, datetime.min.time(), tzinfo=TZ)
    assert daily.maybe_run(factory, get_settings(), now=at.replace(hour=10)) == 0  # off
    assert api.put(URL, json={"daily_plan": True, "daily_plan_hour": 11}).status_code == 200
    assert daily.maybe_run(factory, get_settings(), now=at.replace(hour=10)) == 0  # too early
    assert daily.maybe_run(factory, get_settings(), now=at.replace(hour=11)) == 1
    assert len(_jobs(db_session)) == 1


def _version(api: TestClient, job_id: str) -> int:
    return api.get(f"/api/v1/publishing/publications/{job_id}").json()["version"]
