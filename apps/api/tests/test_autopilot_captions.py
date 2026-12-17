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
        json={
            "caption_voice": "Trẻ trung, hài hước, cho dân văn phòng",
            "caption_template": "{product_name}\n{hashtags}\n" + captions.DISCLOSURE_COMMENT,
            "no_link_caption_template": "{title} xem là mê",
        },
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
    # The video has a product of its own: the Page's product template, not the no-link one.
    assert request.page_template.startswith("{product_name}\n{hashtags}\n")
    assert request.links_line is True  # the Page's template speaks of the link
    assert request.products == [
        {"name": "Áo polo", "price_vnd": "350.000", "category": "Men's Fashion"}
    ]
    assert request.has_links is True
    db_session.expire_all()
    job = db_session.get(PublicationJob, job.id)
    assert job.caption_source == "ai" and job.status == "ready_for_review"
    assert job.caption.startswith("Hook cho")
    assert captions.DISCLOSURE_COMMENT in job.caption  # kept: the Page's settings name it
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


class FakeStyleWriter(FakeWriter):
    def suggest_style(self, request):
        self.requests.append(request)
        return captions.StyleSuggestion(
            voice="Trẻ trung, cho dân văn phòng",
            caption_template="{product_name} chỉ {price}đ 🔥\n{hashtags}",
            no_link_template="{title}\nFollow Page nhé 👍",
        )


def test_style_suggestion_is_valid_and_not_saved(api, db_session, organization, monkeypatch):
    pages = _pages(api)
    writer = FakeStyleWriter()
    monkeypatch.setattr(captions, "_writer", lambda settings: writer)
    response = api.post(f"/api/v1/autopilot/pages/{pages[ALPHA]['id']}/style-suggestion")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["voice"] == "Trẻ trung, cho dân văn phòng"
    assert captions.DISCLOSURE_COMMENT in body["caption_template"]  # always added
    assert body["no_link_template"].startswith("{title}")
    account = api.get(f"/api/v1/accounts/{pages[ALPHA]['id']}").json()
    assert account["caption_voice"] is None  # nothing saved until the person saves


def test_rewrite_asks_ai_again_even_for_edited_captions(api, db_session, organization, media_dirs):
    _pages(api)
    _video(db_session, organization, media_dirs, _product(api, "Polo"), api)
    [post] = _plan(api)["planned"]
    _fill(FakeWriter())
    response = api.post(
        "/api/v1/autopilot/today/captions/rewrite", json={"ids": [post["publication_id"]]}
    )
    assert response.status_code == 200 and response.json() == {"marked": 1}
    db_session.expire_all()
    assert db_session.get(PublicationJob, post["publication_id"]).caption_source == "pending_ai"
    assert _fill(FakeWriter()) == 1


def test_rewrite_is_refused_when_ai_is_off(api, db_session, organization, media_dirs):
    organization.ai_captions_enabled = False
    db_session.commit()
    missing = "00000000-0000-0000-0000-000000000000"
    response = api.post("/api/v1/autopilot/today/captions/rewrite", json={"ids": [missing]})
    assert response.status_code == 409


def test_planning_queues_the_export_a_video_needs(api, db_session, organization, media_dirs):
    from sqlalchemy import select

    from affilio.modules.media import exports as media_exports
    from affilio.modules.media.models import MediaExportJob

    _pages(api)
    asset = _video(db_session, organization, media_dirs, _product(api, "Polo"), api)
    state, _ = media_exports.readiness_from_db(asset, get_settings())
    _plan(api)
    db_session.expire_all()
    queued = db_session.scalars(
        select(MediaExportJob).where(MediaExportJob.media_asset_id == asset.id)
    ).all()
    if state in ("needs_export", "export_stale"):
        assert len(queued) == 1 and queued[0].trigger == "publish"
    else:
        assert queued == []
    _plan(api, days=2)  # planning again never queues a second one
    db_session.expire_all()
    again = db_session.scalars(
        select(MediaExportJob).where(MediaExportJob.media_asset_id == asset.id)
    ).all()
    assert len(again) == len(queued)


def test_a_rewrite_carries_what_the_person_asked_and_the_caption_they_read(
    api, db_session, organization, media_dirs
):
    _pages(api)
    _video(db_session, organization, media_dirs, _product(api, "Polo"), api)
    [post] = _plan(api)["planned"]
    first = FakeWriter()
    _fill(first)
    assert first.requests[0].instruction is None and first.requests[0].current_caption is None
    url = "/api/v1/autopilot/today/captions/rewrite"
    asked = api.post(url, json={"ids": [post["publication_id"]], "instruction": "  Ngắn   hơn "})
    assert asked.status_code == 200, asked.text
    writer = FakeWriter()
    assert _fill(writer) == 1
    [request] = writer.requests
    assert request.instruction == "Ngắn hơn"
    # The caption as it was saved: with the links line the post carries.
    assert request.current_caption.startswith(f"Hook cho {request.page_name}!")
    prompt = captions.user_prompt(request)
    assert '"operator_instruction": "Ngắn hơn"' in prompt and '"current_caption"' in prompt
    # Asked again without words: a fresh caption, the old instruction is not carried along.
    api.post(url, json={"ids": [post["publication_id"]]})
    plain = FakeWriter()
    _fill(plain)
    assert plain.requests[0].instruction is None
    assert "operator_instruction" not in captions.user_prompt(plain.requests[0])
    too_long = api.post(url, json={"ids": [post["publication_id"]], "instruction": "x" * 501})
    assert too_long.status_code == 422


def test_products_autopilot_added_are_linked_not_written_about(
    api, db_session, organization, media_dirs
):
    page = _pages(api)[ALPHA]
    _product(api, "Cốt mía sả gừng")
    api.patch(f"/api/v1/accounts/{page['id']}", json={"products_per_post": 1})
    _video(db_session, organization, media_dirs, None, api)
    [post] = _plan(api)["planned"]
    writer = FakeWriter()
    _fill(writer)
    [request] = writer.requests
    assert request.products_only_linked is True and request.has_links is True
    assert '"products_only_linked": true' in captions.user_prompt(request)
    # Once a person chooses the products, the caption may be about them again.
    board = api.get("/api/v1/autopilot/today", params={"day": DAY.isoformat()}).json()
    [card] = board["cards"]
    other = _product(api, "Polo")
    api.post(
        f"/api/v1/autopilot/today/{post['publication_id']}/edit",
        json={"version": card["publication"]["version"], "product_ids": [other["id"]]},
    )
    api.post("/api/v1/autopilot/today/captions/rewrite", json={"ids": [post["publication_id"]]})
    chosen = FakeWriter()
    _fill(chosen)
    assert chosen.requests[0].products_only_linked is False
    assert "products_only_linked" not in captions.user_prompt(chosen.requests[0])
    assert "products_only_linked" in captions.SYSTEM_PROMPT


def test_planning_again_after_the_page_s_caption_settings_changed_rewrites_waiting_captions(
    api, db_session, organization, media_dirs
):
    """Owner, 2026-12-17: each Plan now, a waiting post whose caption was written from other
    settings than the Page has now goes back to AI. A person's caption stays theirs."""
    pages = _pages(api)
    for _ in range(2):
        _video(db_session, organization, media_dirs, None, api)
    _plan(api)
    writer = FakeWriter()
    assert _fill(writer) == 2
    kept, rewritten = _jobs(db_session)
    assert {j.caption_source for j in (kept, rewritten)} == {"ai"}
    assert _plan(api)["captions_refreshed"] == 0  # nothing changed: nothing is written again

    # A person edits one caption; then the Page's instructions for AI change.
    board = api.get("/api/v1/autopilot/today", params={"day": DAY.isoformat()}).json()
    card = next(c for c in board["cards"] if c["publication"]["id"] == str(kept.id))
    edited = api.post(
        f"/api/v1/autopilot/today/{kept.id}/edit",
        json={"version": card["publication"]["version"], "caption": "Của tôi"},
    )
    assert edited.status_code == 200, edited.text
    saved = api.patch(
        f"/api/v1/accounts/{pages[ALPHA]['id']}", json={"caption_voice": "Chỉ tiêu đề"}
    )
    assert saved.status_code == 200, saved.text

    assert _plan(api, dry_run=True)["captions_refreshed"] == 1
    assert _plan(api)["captions_refreshed"] == 1
    db_session.refresh(kept), db_session.refresh(rewritten)
    assert (kept.caption_source, kept.caption) == ("human", "Của tôi")
    assert rewritten.caption_source == "pending_ai"
    assert _fill(writer) == 1 and writer.requests[-1].page_voice == "Chỉ tiêu đề"
    assert _plan(api)["captions_refreshed"] == 0


def test_a_page_that_asks_for_the_title_and_hashtags_only_gets_no_links_line(
    api, db_session, organization, media_dirs
):
    """Owner, 2026-12-17: "only the title and hashtags" was written in the Page's settings
    and the links line was still added. The Page's settings decide; a Page that set nothing
    keeps the line."""
    pages = _pages(api)
    product = _product(api, "Áo polo", observed_price="350000")
    _video(db_session, organization, media_dirs, product, api)
    _plan(api)

    class WritesTheLineAnyway(FakeWriter):
        def write(self, request):
            self.requests.append(request)
            return CaptionResult(
                caption=f"Tiêu đề 🐱\n{captions.DISCLOSURE_COMMENT}", hashtags=["phimAI"]
            )

    writer = WritesTheLineAnyway()
    assert _fill(writer) == 1
    [job] = _jobs(db_session)
    assert writer.requests[-1].links_line is True  # nothing set on the Page: as before
    assert captions.DISCLOSURE_COMMENT in job.caption

    saved = api.patch(
        f"/api/v1/accounts/{pages[ALPHA]['id']}",
        json={"caption_voice": "Caption ngắn gọn. Chỉ bao gồm title và hashtags"},
    )
    assert saved.status_code == 200, saved.text
    assert _plan(api)["captions_refreshed"] == 1
    assert _fill(writer) == 1
    request = writer.requests[-1]
    assert request.has_links is True and request.links_line is False
    assert '"links_line": false' in captions.user_prompt(request)
    db_session.expire_all()
    [job] = _jobs(db_session)
    assert job.caption == "Tiêu đề 🐱"  # taken out even when the model writes it
