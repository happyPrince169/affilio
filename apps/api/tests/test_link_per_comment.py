"""One comment per affiliate link (R1.9). Needs TEST_DATABASE_URL. Nothing reaches Meta."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from affilio.core.config import get_settings
from affilio.db.session import get_session_factory
from affilio.modules.accounts.providers.mock import MockMetaProvider
from affilio.modules.publishing import link_delivery
from affilio.modules.publishing.models import PublicationJob, PublicationLinkDelivery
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
        LINK_COMMENT_GAP_SECONDS="0",
    )


def _publish(api: TestClient, db_session, publication_id: str) -> PublicationJob:
    detail = api.get(f"/api/v1/publishing/publications/{publication_id}").json()
    items = [{"id": detail["id"], "version": detail["version"]}]
    [result] = api.post("/api/v1/autopilot/today/approve", json={"items": items}).json()
    assert result["ok"] is True, result
    db_session.expire_all()
    job = db_session.get(PublicationJob, publication_id)
    job.scheduled_at = datetime.now(UTC) - timedelta(minutes=1)
    db_session.commit()
    drive()
    for _ in range(20):
        if not link_delivery.run_due(get_session_factory(), get_settings(), worker_id="t"):
            break
    db_session.expire_all()
    return db_session.get(PublicationJob, publication_id)


def test_each_product_link_gets_its_own_comment(api, db_session, organization, media_dirs):
    pages = _pages(api)
    shirt = _product(api, "Áo polo")
    shorts = _product(api, "Quần short")
    asset = _video(db_session, organization, media_dirs, shirt, api)
    linked = api.post(
        f"/api/v1/products/{shorts['id']}/media", json={"media_asset_id": str(asset.id)}
    )
    assert linked.status_code == 201, linked.text

    [post] = _plan(api)["planned"]
    assert post["social_account_id"] == pages[ALPHA]["id"]
    job = _publish(api, db_session, post["publication_id"])
    assert job.status == "published"

    deliveries = list(
        db_session.scalars(
            select(PublicationLinkDelivery)
            .where(PublicationLinkDelivery.job_id == job.id)
            .order_by(PublicationLinkDelivery.position)
        )
    )
    assert [d.position for d in deliveries] == [0, 1]
    assert [d.affiliate_url for d in deliveries] == [
        shirt["affiliate_url"],
        shorts["affiliate_url"],
    ]
    assert all(d.link_status == "posted" and d.verification == "api_read_back" for d in deliveries)
    comments = MockMetaProvider.comments_on(deliveries[0].reel_video_id)
    messages = sorted(c["message"] for c in comments)
    assert messages == sorted(
        [f"Áo polo\n{shirt['affiliate_url']}", f"Quần short\n{shorts['affiliate_url']}"]
    )
    assert {c["from_id"] for c in comments} == {ALPHA}
    detail = api.get(f"/api/v1/publishing/publications/{job.id}").json()
    assert [d["affiliate_url"] for d in detail["link_deliveries"]] == [
        shirt["affiliate_url"],
        shorts["affiliate_url"],
    ]
    assert api.get("/api/v1/autopilot/exceptions").json()["items"] == []


def test_a_single_link_keeps_the_plain_comment(api, db_session, organization, media_dirs):
    _pages(api)
    product = _product(api, "Polo")
    _video(db_session, organization, media_dirs, product, api)
    [post] = _plan(api)["planned"]
    job = _publish(api, db_session, post["publication_id"])
    [delivery] = link_delivery.all_for_job(db_session, job.id)
    assert delivery.expected_comment == product["affiliate_url"]


def test_comments_are_spaced_when_a_gap_is_set(
    api, db_session, organization, media_dirs, monkeypatch
):
    monkeypatch.setenv("LINK_COMMENT_GAP_SECONDS", "120")
    get_settings.cache_clear()
    _pages(api)
    first, second = _product(api, "A"), _product(api, "B")
    asset = _video(db_session, organization, media_dirs, first, api)
    api.post(f"/api/v1/products/{second['id']}/media", json={"media_asset_id": str(asset.id)})
    [post] = _plan(api)["planned"]
    job = _publish(api, db_session, post["publication_id"])
    one, two = link_delivery.all_for_job(db_session, job.id)
    assert one.link_status == "posted"
    assert two.link_status == "pending"  # its turn comes two minutes later
    assert two.next_action_at - one.created_at >= timedelta(seconds=110)
