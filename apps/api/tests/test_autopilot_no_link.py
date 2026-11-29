"""Videos without an affiliate link (R1.8). Needs TEST_DATABASE_URL. Nothing reaches Meta."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from affilio.core.config import get_settings
from affilio.db.session import get_session_factory
from affilio.modules.publishing import link_delivery
from affilio.modules.publishing.models import PublicationJob, PublicationLinkDelivery
from tests.autopilot_helpers import all_jobs as _jobs
from tests.autopilot_helpers import autopilot_client
from tests.autopilot_helpers import make_product as _product
from tests.autopilot_helpers import make_video as _video
from tests.autopilot_helpers import pages_with_autopilot as _pages
from tests.autopilot_helpers import plan as _plan
from tests.engine_helpers import ALPHA, drive

pytestmark = pytest.mark.database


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


def _allow(api: TestClient, page: dict, **extra) -> dict:
    response = api.patch(f"/api/v1/accounts/{page['id']}", json=extra)
    assert response.status_code == 200, response.text
    return response.json()


def test_a_video_without_a_link_is_planned_with_its_title(
    api, db_session, organization, media_dirs
):
    _pages(api)
    asset = _video(db_session, organization, media_dirs, None, api)
    [post] = _plan(api)["planned"]
    assert post["media_asset_id"] == str(asset.id) and post["product_id"] is None
    [job] = _jobs(db_session)
    assert job.caption == asset.title and job.links == []


def test_videos_without_a_link_wait_when_the_day_is_full(api, db_session, organization, media_dirs):
    pages = _pages(api)
    _allow(api, pages[ALPHA], daily_post_limit=1)
    old = _video(db_session, organization, media_dirs, None, api)
    product_video = _video(db_session, organization, media_dirs, _product(api, "Polo"), api)
    result = _plan(api)
    assert [p["media_asset_id"] for p in result["planned"]] == [str(product_video.id)]
    assert (str(old.id), "no_page_capacity") in {
        (s["media_asset_id"], s["reason"]) for s in result["skipped"]
    }


def test_free_slots_go_to_videos_without_link_after_product_videos(
    api, db_session, organization, media_dirs
):
    pages = _pages(api)
    _allow(api, pages[ALPHA], daily_post_limit=3, no_link_caption_template="{title}\nXem thêm")
    old = _video(db_session, organization, media_dirs, None, api)
    nameless = _product(api, "Áo khoác gió", affiliate_url=None)
    unlinked = _video(db_session, organization, media_dirs, nameless, api)
    with_link = _video(db_session, organization, media_dirs, _product(api, "Polo"), api)

    planned = _plan(api)["planned"]
    ids = [p["media_asset_id"] for p in planned]
    assert ids[0] == str(with_link.id)  # product videos first
    assert set(ids) == {str(old.id), str(unlinked.id), str(with_link.id)}
    jobs = {str(j.media_asset_id): j for j in _jobs(db_session)}
    assert jobs[str(unlinked.id)].caption == "Áo khoác gió\nXem thêm"
    assert jobs[str(old.id)].caption.startswith(old.title)
    for asset in (old, unlinked):
        assert jobs[str(asset.id)].links == []
        assert jobs[str(asset.id)].hashtags == []


def test_unknown_placeholder_in_no_link_template_is_refused(api):
    pages = _pages(api)
    response = api.patch(
        f"/api/v1/accounts/{pages[ALPHA]['id']}",
        json={"no_link_caption_template": "{product_name}"},
    )
    assert response.status_code == 422


def test_published_without_a_link_comment(api, db_session, organization, media_dirs):
    _pages(api)
    _video(db_session, organization, media_dirs, None, api)
    [post] = _plan(api)["planned"]
    detail = api.get(f"/api/v1/publishing/publications/{post['publication_id']}").json()
    items = [{"id": detail["id"], "version": detail["version"]}]
    [result] = api.post("/api/v1/autopilot/today/approve", json={"items": items}).json()
    assert result["ok"] is True, result
    db_session.expire_all()
    job = db_session.get(PublicationJob, detail["id"])
    job.scheduled_at = datetime.now(UTC) - timedelta(minutes=1)
    db_session.commit()
    drive()
    for _ in range(3):
        link_delivery.run_due(get_session_factory(), get_settings(), worker_id="t")
    db_session.expire_all()
    assert db_session.get(PublicationJob, detail["id"]).status == "published"
    delivery = db_session.scalar(
        select(PublicationLinkDelivery).where(PublicationLinkDelivery.job_id == detail["id"])
    )
    assert delivery is None  # nothing to deliver, no task for a person
    assert api.get("/api/v1/autopilot/exceptions").json()["items"] == []
