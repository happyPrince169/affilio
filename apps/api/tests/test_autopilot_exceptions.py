"""Exceptions (R1.4): one list of what needs a person. Needs TEST_DATABASE_URL."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from affilio.core.config import get_settings
from affilio.db.session import get_session_factory
from affilio.modules.accounts.models import SocialAccount
from affilio.modules.accounts.providers.mock import MockMetaProvider
from affilio.modules.publishing import link_delivery
from affilio.modules.publishing.models import PublicationJob
from tests.autopilot_helpers import all_jobs as _jobs
from tests.autopilot_helpers import autopilot_client
from tests.autopilot_helpers import make_product as _product
from tests.autopilot_helpers import make_video as _video
from tests.autopilot_helpers import pages_with_autopilot as _pages
from tests.autopilot_helpers import plan as _plan
from tests.engine_helpers import ALPHA, drive

pytestmark = pytest.mark.database
URL = "/api/v1/autopilot/exceptions"


@pytest.fixture
def api(monkeypatch, media_dirs, organization, schema, db_session) -> Iterator[TestClient]:
    yield from autopilot_client(
        monkeypatch,
        media_dirs,
        organization,
        db_session,
        META_COMMENT_AUTOMATION_ENABLED="true",
        LINK_VERIFY_DELAYS_SECONDS="0,0",
    )


def _exceptions(api: TestClient) -> dict:
    response = api.get(URL)
    assert response.status_code == 200, response.text
    return response.json()


def _one_planned(api, db_session, organization, media_dirs) -> PublicationJob:
    _pages(api)
    _video(db_session, organization, media_dirs, _product(api, "Exc"), api)
    _plan(api)
    [job] = _jobs(db_session)
    return job


def _set(db_session: Session, job_id: uuid.UUID, **fields) -> None:
    job = db_session.get(PublicationJob, job_id)
    for key, value in fields.items():
        setattr(job, key, value)
    db_session.commit()


def test_nothing_wrong_means_an_empty_list(api, db_session, organization, media_dirs):
    _one_planned(api, db_session, organization, media_dirs)  # planned, in the future: fine
    body = _exceptions(api)
    assert body["items"] == [] and body["counts"] == {"critical": 0, "warning": 0, "info": 0}
    assert body["notifications_enabled"] is False


def test_publication_problems_are_listed_most_urgent_first(
    api, db_session, organization, media_dirs
):
    pages = _pages(api)
    api.patch(f"/api/v1/accounts/{pages[ALPHA]['id']}", json={"daily_post_limit": 3})
    for i in range(3):
        _video(db_session, organization, media_dirs, _product(api, f"E{i}"), api)
    _plan(api)
    failed, uncertain, late = _jobs(db_session)
    _set(db_session, failed.id, status="failed", last_error="Meta said no")
    _set(db_session, uncertain.id, status="needs_reconciliation")
    _set(db_session, late.id, scheduled_at=datetime.now(UTC) - timedelta(hours=1))

    items = _exceptions(api)["items"]
    assert [i["severity"] for i in items] == ["critical", "warning", "info"]
    assert items[0]["title"] == "Publication outcome uncertain"
    assert items[0]["href"] == f"/distribution/publications/{uncertain.id}"
    assert "Meta said no" in items[1]["detail"]
    assert items[2]["kind"] == "approval" and items[2]["href"] == "/today"
    assert all(i["page_name"] == pages[ALPHA]["display_name"] for i in items)


def test_link_tasks_are_included(api, db_session, organization, media_dirs):
    job = _one_planned(api, db_session, organization, media_dirs)
    approved = api.post(
        "/api/v1/autopilot/today/approve",
        json={"items": [{"id": str(job.id), "version": job.version}]},
    )
    assert approved.json()[0]["ok"] is True
    _set(db_session, job.id, scheduled_at=datetime.now(UTC) - timedelta(minutes=1))
    db_session.expire_all()
    job = db_session.get(PublicationJob, job.id)
    MockMetaProvider.script_fault(
        job.social_account.external_account_id, "comment_permission_denied"
    )
    drive()
    for _ in range(5):
        if not link_delivery.run_due(get_session_factory(), get_settings(), worker_id="exc"):
            break
    items = _exceptions(api)["items"]
    links = [i for i in items if i["kind"] == "link"]
    assert len(links) == 1
    assert links[0]["title"] == "Comment permission problem"
    assert links[0]["href"] == "/distribution/link-tasks" and links[0]["due_at"]


def test_page_problems(api, db_session, organization, media_dirs):
    pages = _pages(api)
    account = db_session.get(SocialAccount, uuid.UUID(pages[ALPHA]["id"]))
    account.page_tasks = ["ANALYZE"]  # lost CREATE_CONTENT
    db_session.commit()
    [item] = _exceptions(api)["items"]
    assert item["kind"] == "page" and item["severity"] == "warning"
    assert item["title"] == "Autopilot Page cannot publish" and item["href"] == "/accounts"

    account.status = "disconnected"
    account.disconnect_reason = "token_invalid"
    db_session.commit()
    [item] = _exceptions(api)["items"]
    assert item["severity"] == "critical" and item["title"] == "Page disconnected"
    assert "token invalid" in item["detail"]
