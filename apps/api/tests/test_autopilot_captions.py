"""AI captions and multi-day plans (R1.11). Needs TEST_DATABASE_URL. Never calls Claude: a fake
writer stands in for the model."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from affilio.core.config import get_settings
from affilio.db.session import get_session_factory
from affilio.modules.autopilot import captions
from affilio.modules.autopilot.captions import CaptionResult, CaptionWriterError
from affilio.modules.publishing.models import PublicationJob
from tests.autopilot_helpers import DAY, autopilot_client
from tests.autopilot_helpers import all_jobs as _jobs
from tests.autopilot_helpers import make_product as _product
from tests.autopilot_helpers import make_video as _video
from tests.autopilot_helpers import pages_with_autopilot as _pages
from tests.autopilot_helpers import plan as _plan
from tests.engine_helpers import ALPHA

pytestmark = pytest.mark.database


class FakeWriter:
    def __init__(self, fail: int = 0) -> None:
        self.requests = []
        self.fail = fail

    def write(self, request):
        self.requests.append(request)
        if self.fail:
            self.fail -= 1
            raise CaptionWriterError("boom")
        return CaptionResult(caption=f"Hook cho {request.page_name}!", hashtags=["#polo", "di lam"])


@pytest.fixture
def api(monkeypatch, media_dirs, organization, schema, db_session) -> Iterator[TestClient]:
    organization.ai_captions_enabled = True
    db_session.commit()
    yield from autopilot_client(
        monkeypatch, media_dirs, organization, db_session, ANTHROPIC_API_KEY="test-key"
    )


def _fill(writer) -> int:
    return captions.fill_pending(get_session_factory(), get_settings(), writer=writer)


def test_placeholder_then_ai_caption_in_the_page_voice(api, db_session, organization, media_dirs):
    pages = _pages(api)
    api.patch(
        f"/api/v1/accounts/{pages[ALPHA]['id']}",
        json={"caption_voice": "Trẻ trung, hài hước, cho dân văn phòng"},
    )
    product = _product(api, "Áo polo", observed_price="350000")
    _video(db_session, organization, media_dirs, product, api)
    _plan(api)
    [job] = _jobs(db_session)
    assert job.caption_source == "pending_ai" and job.status == "ready_for_review"

    writer = FakeWriter()
    assert _fill(writer) == 1
    [request] = writer.requests
    assert request.page_voice == "Trẻ trung, hài hước, cho dân văn phòng"
    assert request.products == [
        {"name": "Áo polo", "price_vnd": "350.000", "category": "Men's Fashion"}
    ]
    assert request.has_links is True
    db_session.expire_all()
    job = db_session.get(PublicationJob, job.id)
    assert job.caption_source == "ai" and job.status == "ready_for_review"
    assert job.caption.startswith("Hook cho")
    assert captions.DISCLOSURE_COMMENT in job.caption  # always kept with links
    assert job.hashtags == ["polo", "dilam"]
    assert _fill(writer) == 0  # nothing left


def test_a_human_edit_is_never_overwritten(api, db_session, organization, media_dirs):
    _pages(api)
    _video(db_session, organization, media_dirs, _product(api, "Polo"), api)
    [post] = _plan(api)["planned"]
    board = api.get("/api/v1/autopilot/today", params={"day": DAY.isoformat()}).json()
    [card] = board["cards"]
    response = api.post(
        f"/api/v1/autopilot/today/{post['publication_id']}/edit",
        json={"version": card["publication"]["version"], "caption": "Tôi tự viết"},
    )
    assert response.status_code == 200, response.text
    assert _fill(FakeWriter()) == 0
    db_session.expire_all()
    job = db_session.get(PublicationJob, post["publication_id"])
    assert job.caption == "Tôi tự viết" and job.caption_source == "human"


def test_failures_fall_back_to_the_template(api, db_session, organization, media_dirs):
    _pages(api)
    _video(db_session, organization, media_dirs, _product(api, "Polo"), api)
    _plan(api)
    [job] = _jobs(db_session)
    template = job.caption
    writer = FakeWriter(fail=10)
    for _ in range(get_settings().ai_caption_max_attempts):
        _fill(writer)
    db_session.expire_all()
    job = db_session.get(PublicationJob, job.id)
    assert job.caption_source == "template" and job.caption == template


def test_fully_automatic_pages_are_approved_after_the_caption(
    api, db_session, organization, media_dirs
):
    pages = _pages(api)
    api.patch(f"/api/v1/accounts/{pages[ALPHA]['id']}", json={"auto_approve": True})
    _video(db_session, organization, media_dirs, _product(api, "Polo"), api)
    _plan(api)
    [job] = _jobs(db_session)
    assert job.status == "ready_for_review"  # not approved with the placeholder
    _fill(FakeWriter())
    db_session.expire_all()
    job = db_session.get(PublicationJob, job.id)
    assert job.caption_source == "ai" and job.status == "scheduled"


def test_a_plan_covers_the_horizon(api, db_session, organization, media_dirs):
    _pages(api)
    for i in range(9):  # 3 posts a day (default) x 3 days
        _video(db_session, organization, media_dirs, _product(api, f"P{i}"), api)
    result = _plan(api, days=3)
    days = {post["scheduled_at"][:10] for post in result["planned"]}
    assert len(days) == 3
    again = _plan(api, days=3)
    assert again["planned"] == []  # each day only fills its free slots
