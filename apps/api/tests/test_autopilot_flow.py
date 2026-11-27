"""R1 end to end on the mock provider (R1.5). Needs TEST_DATABASE_URL. Nothing reaches Meta.

Product with an affiliate link → video tagged with the product → autopilot on one Page →
plan → Today: approve all → the engine publishes at the planned time → the link is posted as
the first comment and read back → nothing left on Exceptions. A second Page with autopilot off
receives nothing throughout.
"""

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
from tests.engine_helpers import ALPHA, GAMMA, drive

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


def test_product_to_comment_without_manual_steps(api, db_session, organization, media_dirs):
    pages = _pages(api, autopilot=(ALPHA,))  # Gamma connected, autopilot off
    product = _product(api, "Áo sweater bóng chày", observed_price="225000")
    asset = _video(db_session, organization, media_dirs, product, api)

    # 1. Plan: one post on Alpha, waiting for review.
    plan = _plan(api)
    [post] = plan["planned"]
    assert post["social_account_id"] == pages[ALPHA]["id"]

    # 2. Today: approve all.
    board = api.get("/api/v1/autopilot/today", params={"day": plan["day"]}).json()
    [card] = board["cards"]
    items = [{"id": card["publication"]["id"], "version": card["publication"]["version"]}]
    [result] = api.post("/api/v1/autopilot/today/approve", json={"items": items}).json()
    assert result["ok"] is True and result["status"] == "scheduled"

    # 3. Its time comes (moved into the past instead of waiting days for it).
    db_session.expire_all()
    job = db_session.get(PublicationJob, card["publication"]["id"])
    job.scheduled_at = datetime.now(UTC) - timedelta(minutes=1)
    db_session.commit()
    drive()
    db_session.expire_all()
    job = db_session.get(PublicationJob, job.id)
    assert job.status == "published" and job.evidence_kind == "api_verified"

    # 4. The link goes into the first comment and is read back.
    for _ in range(10):
        if not link_delivery.run_due(get_session_factory(), get_settings(), worker_id="flow"):
            break
    db_session.expire_all()
    delivery = db_session.scalar(
        select(PublicationLinkDelivery).where(PublicationLinkDelivery.job_id == job.id)
    )
    assert delivery.link_status == "posted" and delivery.verification == "api_read_back"
    assert delivery.affiliate_url == product["affiliate_url"]
    assert str(delivery.product_id) == product["id"]
    comments = MockMetaProvider.comments_on(delivery.reel_video_id)
    assert [c["from_id"] for c in comments] == [ALPHA]
    assert comments[0]["message"] == product["affiliate_url"]  # CTA empty: link alone

    # 5. Nothing needs a person; the board shows it published.
    assert api.get("/api/v1/autopilot/exceptions").json()["items"] == []
    board = api.get("/api/v1/autopilot/today", params={"day": plan["day"]}).json()
    assert board["counts"]["published"] == 1 and board["counts"]["to_review"] == 0

    # 6. The Page with autopilot off never got anything.
    db_session.expire_all()
    on_gamma = db_session.scalars(
        select(PublicationJob).where(PublicationJob.social_account_id == pages[GAMMA]["id"])
    ).all()
    assert on_gamma == []
    assert asset.id == job.media_asset_id
