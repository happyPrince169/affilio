"""Autopilot planner (R1.2). Pure helpers need nothing; the rest needs TEST_DATABASE_URL.

Nothing reaches Meta: Pages come from the mock provider and the planner never publishes.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from itertools import pairwise

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from affilio.app import create_app
from affilio.core.config import get_settings
from affilio.core.enums import MembershipRole
from affilio.db.session import dispose_engine, get_session_factory
from affilio.modules.autopilot import daily, planner
from affilio.modules.content.models import AffiliateLink
from affilio.modules.publishing.models import Campaign
from tests.auth_helpers import sign_in
from tests.autopilot_helpers import (
    DAY,
    TZ,
    autopilot_client,
)
from tests.autopilot_helpers import all_jobs as _jobs
from tests.autopilot_helpers import make_product as _product
from tests.autopilot_helpers import make_video as _video
from tests.autopilot_helpers import pages_with_autopilot as _pages
from tests.autopilot_helpers import plan as _plan
from tests.engine_helpers import ALPHA, GAMMA, engine_env

database = pytest.mark.database


# ---------------------------------------------------------------------------- pure helpers


class _Page:
    def __init__(self, limit=3, start=8, end=22, template=None, placement="first_comment"):
        self.daily_post_limit = limit
        self.posting_window_start_hour = start
        self.posting_window_end_hour = end
        self.caption_template = template
        self.link_placement = placement


class _Product:
    def __init__(self, name="Áo sweater", price=Decimal("225000"), category="Men's Fashion"):
        self.name = name
        self.observed_price = price
        self.category = category


def test_slots_spread_over_the_window():
    slots = planner.slot_times(
        day=date(2030, 1, 7),
        tz=TZ,
        account=_Page(limit=3),
        taken=[],
        min_gap=timedelta(minutes=30),
        not_before=datetime(2030, 1, 1, tzinfo=TZ),
    )
    assert [s.strftime("%H:%M") for s in slots] == ["08:00", "12:40", "17:20"]


def test_slots_respect_taken_times_past_and_limit():
    day = date(2030, 1, 7)
    taken = [datetime(2030, 1, 7, 8, 10, tzinfo=TZ)]
    slots = planner.slot_times(
        day=day,
        tz=TZ,
        account=_Page(limit=3),
        taken=taken,
        min_gap=timedelta(minutes=30),
        not_before=datetime(2030, 1, 7, 12, 0, tzinfo=TZ),
    )
    # 08:00 is too close to 08:10 and in the past; one post already uses the day's limit.
    assert [s.strftime("%H:%M") for s in slots] == ["12:40", "17:20"]


def test_caption_default_drops_empty_lines_and_appends_hashtags():
    caption, tags = planner.caption_for(_Page(), _Product(price=None))
    assert caption.startswith("Áo sweater\n")
    assert "Giá" not in caption  # no price: the line disappears
    assert "bình luận đầu tiên" in caption and "tiếp thị liên kết" in caption
    assert tags == ["shopee", "mensfashion"]


def test_caption_template_with_inline_hashtags():
    page = _Page(template="{product_name} chỉ {price}đ\n{hashtags}")
    caption, tags = planner.caption_for(page, _Product())
    assert caption == "Áo sweater chỉ 225.000đ\n#shopee #mensfashion"
    assert tags == []  # already in the caption


def test_caption_for_caption_placement_does_not_promise_a_comment():
    caption, _ = planner.caption_for(_Page(placement="caption"), _Product())
    assert "bình luận" not in caption


def test_week_campaign_name():
    assert planner.week_campaign_name(date(2026, 11, 27)) == "Autopilot 2026-W48"


# ---------------------------------------------------------------------------- API


@pytest.fixture
def api(monkeypatch, media_dirs, organization, schema, db_session) -> Iterator[TestClient]:
    yield from autopilot_client(monkeypatch, media_dirs, organization, db_session)


@database
def test_plans_a_post_for_a_video_with_a_product(api, db_session, organization, media_dirs):
    pages = _pages(api)
    product = _product(api, "Áo sweater bóng chày")
    asset = _video(db_session, organization, media_dirs, product, api)

    plan = _plan(api)
    [post] = plan["planned"]
    assert post["media_asset_id"] == str(asset.id)
    assert post["social_account_id"] == pages[ALPHA]["id"]
    assert post["status"] == "ready_for_review" and post["auto_approved"] is False
    local = datetime.fromisoformat(post["scheduled_at"]).astimezone(TZ)
    assert local.date() == DAY and 8 <= local.hour < 22

    [job] = _jobs(db_session)
    assert job.planned_by == "autopilot" and job.planned_for == DAY
    assert job.status == "ready_for_review"
    assert "Áo sweater bóng chày" in job.caption and "bình luận đầu tiên" in job.caption
    assert job.hashtags == ["shopee", "mensfashion"]
    [pl] = job.links
    assert pl.affiliate_link.url == product["affiliate_url"]
    assert str(pl.affiliate_link.product_id) == product["id"]  # link made from the product
    campaign = db_session.get(Campaign, job.campaign_id)
    assert campaign.name == planner.week_campaign_name(DAY)
    # Gamma has autopilot off: it is not even considered.
    assert pages[GAMMA]["id"] not in {p["social_account_id"] for p in plan["pages"]}


@database
def test_videos_that_cannot_be_used_are_explained(api, db_session, organization, media_dirs):
    _pages(api)
    no_product = _video(db_session, organization, media_dirs, None, api)
    two = _video(db_session, organization, media_dirs, _product(api, "A"), api)
    api.post(
        f"/api/v1/products/{_product(api, 'B')['id']}/media", json={"media_asset_id": str(two.id)}
    )
    no_link = _video(
        db_session, organization, media_dirs, _product(api, "C", affiliate_url=None), api
    )
    paused_product = _product(api, "D")
    status = api.post(
        f"/api/v1/products/{paused_product['id']}/status", json={"status": "archived"}
    )
    assert status.status_code == 200, status.text
    paused = _video(db_session, organization, media_dirs, paused_product, api)

    plan = _plan(api)
    reasons = {s["media_asset_id"]: s["reason"] for s in plan["skipped"]}
    assert reasons[str(paused.id)] == "product_inactive"
    # R1.8: the link is optional; R1.9: a video with two products carries both links.
    planned = {p["media_asset_id"] for p in plan["planned"]}
    assert planned == {str(no_product.id), str(no_link.id), str(two.id)}
    links = {str(j.media_asset_id): len(j.links) for j in _jobs(db_session)}
    assert links == {str(no_product.id): 0, str(no_link.id): 0, str(two.id): 2}


@database
def test_daily_limit_spacing_and_one_page_per_video(api, db_session, organization, media_dirs):
    pages = _pages(api, autopilot=(ALPHA, GAMMA))
    for page in (ALPHA, GAMMA):
        api.patch(f"/api/v1/accounts/{pages[page]['id']}", json={"daily_post_limit": 1})
    videos = [
        _video(db_session, organization, media_dirs, _product(api, f"P{i}"), api) for i in range(3)
    ]
    plan = _plan(api)
    assert len(plan["planned"]) == 2  # one per Page
    assert {p["social_account_id"] for p in plan["planned"]} == {
        pages[ALPHA]["id"],
        pages[GAMMA]["id"],
    }
    assert len({p["media_asset_id"] for p in plan["planned"]}) == 2  # different videos
    leftover = {
        s["reason"] for s in plan["skipped"] if s["media_asset_id"] in {str(v.id) for v in videos}
    }
    assert leftover == {"no_page_capacity"}


@database
def test_posts_on_one_page_keep_the_minimum_gap(api, db_session, organization, media_dirs):
    pages = _pages(api)
    api.patch(f"/api/v1/accounts/{pages[ALPHA]['id']}", json={"daily_post_limit": 4})
    for i in range(4):
        _video(db_session, organization, media_dirs, _product(api, f"G{i}"), api)
    times = sorted(datetime.fromisoformat(p["scheduled_at"]) for p in _plan(api)["planned"])
    assert len(times) == 4
    assert all(b - a >= timedelta(minutes=30) for a, b in pairwise(times))


@database
def test_running_twice_adds_nothing(api, db_session, organization, media_dirs):
    _pages(api)
    _video(db_session, organization, media_dirs, _product(api, "Once"), api)
    assert len(_plan(api)["planned"]) == 1
    again = _plan(api)
    assert again["planned"] == []
    # R1E, ADR 0030: the video has its post, so it is not planned again and not reported.
    assert again["skipped"] == []
    assert len(_jobs(db_session)) == 1


@database
def test_dry_run_creates_nothing(api, db_session, organization, media_dirs):
    _pages(api)
    product = _product(api, "Preview")
    _video(db_session, organization, media_dirs, product, api)
    plan = _plan(api, dry_run=True)
    assert plan["dry_run"] is True and len(plan["planned"]) == 1
    assert _jobs(db_session) == []
    db_session.expire_all()
    assert (
        db_session.scalar(
            select(AffiliateLink).where(AffiliateLink.url == product["affiliate_url"])
        )
        is None
    )


@database
def test_fully_automatic_page_is_scheduled_at_once(api, db_session, organization, media_dirs):
    pages = _pages(api)
    api.patch(f"/api/v1/accounts/{pages[ALPHA]['id']}", json={"auto_approve": True})
    _video(db_session, organization, media_dirs, _product(api, "Auto"), api)
    [post] = _plan(api)["planned"]
    assert post["auto_approved"] is True and post["status"] == "scheduled"
    [job] = _jobs(db_session)
    assert job.approved_snapshot is not None
    assert job.approved_snapshot.approved_by_label == "autopilot"
    assert job.approved_snapshot.link_delivery["affiliate_url"].startswith("https://s.shopee.vn/")


@database
def test_existing_manual_link_is_reused_and_tied_to_the_product(
    api, db_session, organization, media_dirs
):
    _pages(api)
    url = "https://s.shopee.vn/ManualOne"
    manual = api.post(
        "/api/v1/content/links", json={"platform": "shopee", "label": "manual", "url": url}
    )
    assert manual.status_code == 201, manual.text
    product = _product(api, "Linked", affiliate_url=url)
    _video(db_session, organization, media_dirs, product, api)
    _plan(api)
    db_session.expire_all()
    links = list(db_session.scalars(select(AffiliateLink).where(AffiliateLink.url == url)))
    assert len(links) == 1 and str(links[0].product_id) == product["id"]


@database
def test_disconnected_or_off_pages_get_nothing(api, db_session, organization, media_dirs):
    _pages(api, autopilot=())
    _video(db_session, organization, media_dirs, _product(api, "Nowhere"), api)
    plan = _plan(api)
    assert plan["planned"] == [] and plan["pages"] == []
    assert {s["reason"] for s in plan["skipped"]} == {"no_page_capacity"}


@database
def test_only_admins_can_plan(monkeypatch, media_dirs, organization, schema, db_session):
    engine_env(monkeypatch, media_dirs, organization)
    get_settings.cache_clear()
    with TestClient(create_app(), raise_server_exceptions=False) as editor:
        sign_in(editor, db_session, organization, role=MembershipRole.EDITOR)
        assert editor.post("/api/v1/autopilot/plan", json={}).status_code == 403
    dispose_engine()
    get_settings.cache_clear()


@database
def test_daily_run_is_off_by_default_and_runs_once(api, db_session, organization, media_dirs):
    _pages(api)
    _video(db_session, organization, media_dirs, _product(api, "Daily"), api)
    factory = get_session_factory()
    at_nine = datetime.combine(DAY, datetime.min.time(), tzinfo=TZ).replace(hour=5)
    assert daily.maybe_run(factory, get_settings(), now=at_nine) == 0  # disabled by default

    # Switched on in Settings (R1.7); the hour stays the default 6.
    organization.daily_plan_enabled = True
    db_session.commit()
    enabled = get_settings()
    assert daily.maybe_run(factory, enabled, now=at_nine) == 0  # before 06:00
    at_seven = at_nine.replace(hour=7)
    assert daily.maybe_run(factory, enabled, now=at_seven) == 1
    assert daily.maybe_run(factory, enabled, now=at_seven + timedelta(hours=1)) == 0
    jobs = _jobs(db_session)
    assert len(jobs) == 1 and jobs[0].planned_for == DAY
    assert jobs[0].scheduled_at > at_seven.astimezone(UTC)


def test_a_caption_can_say_the_videos_own_title() -> None:
    """Owner, 2026-12-16: a caption carries the Vietnamese title of the film or video."""
    from affilio.modules.accounts import autopilot as page_rules

    page = _Page(template="{title}\n{product_name} chỉ {price}đ\n{hashtags}")
    caption, tags = planner.caption_for(page, _Product(), "Nhị Đản cứu Đậu Đậu (2/8)")
    assert caption.splitlines()[0] == "Nhị Đản cứu Đậu Đậu (2/8)"
    assert "Áo sweater" in caption and tags == []
    assert "title" in page_rules.CAPTION_PLACEHOLDERS
    # A template without it is what it was.
    plain, _ = planner.caption_for(_Page(template="{product_name}"), _Product(), "x")
    assert plain == "Áo sweater"


def test_posts_whose_time_passed_unapproved_go_first_when_the_plan_is_made_again(
    api, db_session, organization, media_dirs
):
    """Owner, 2026-12-17: a late post takes the earliest free time, the waiting ones follow in
    their order, an approved post keeps its time, and new videos come after them."""
    _pages(api)
    for _ in range(3):
        _video(db_session, organization, media_dirs, None, api)
    assert len(_plan(api)["planned"]) == 3
    first, second, third = _jobs(db_session)
    slots = [job.scheduled_at for job in (first, second, third)]
    # The first post's day went by without anyone approving it.
    first.scheduled_at = datetime.now(TZ) - timedelta(days=1)
    first.planned_for = first.scheduled_at.date()
    db_session.commit()

    again = _plan(api)
    assert again["moved"] == 1 and again["planned"] == []
    for job in (first, second, third):
        db_session.refresh(job)
    # It is back on the first free time, ahead of the two that waited; they keep their order.
    assert [first.scheduled_at, second.scheduled_at, third.scheduled_at] == slots
    assert first.planned_for == DAY
    assert _plan(api)["moved"] == 0  # nothing is late now


def test_a_late_post_does_not_take_the_time_of_an_approved_one(
    api, db_session, organization, media_dirs
):
    _pages(api)
    for _ in range(2):
        _video(db_session, organization, media_dirs, None, api)
    _plan(api)
    late, approved = _jobs(db_session)
    board = api.get("/api/v1/autopilot/today", params={"day": DAY.isoformat()}).json()
    card = next(c for c in board["cards"] if c["publication"]["id"] == str(approved.id))
    done = api.post(
        "/api/v1/autopilot/today/approve",
        json={"items": [{"id": str(approved.id), "version": card["publication"]["version"]}]},
    )
    assert done.status_code == 200 and done.json()[0]["ok"], done.text
    db_session.refresh(approved)
    kept, taken = approved.scheduled_at, late.scheduled_at
    late.scheduled_at = datetime.now(TZ) - timedelta(hours=3)
    late.planned_for = late.scheduled_at.date()
    db_session.commit()

    assert _plan(api, dry_run=True)["moved"] == 1
    db_session.refresh(late)
    assert late.scheduled_at < kept  # a dry run moves nothing
    assert _plan(api)["moved"] == 1
    db_session.refresh(late), db_session.refresh(approved)
    assert approved.scheduled_at == kept
    assert late.scheduled_at == taken and late.planned_for == DAY


def test_a_waiting_post_that_no_longer_fits_in_the_planned_days_is_taken_off_the_plan(
    api, db_session, organization, media_dirs
):
    """Owner, 2026-12-17: late posts go first; what then falls past the planned days is
    skipped, and its video is planned again when there is room."""
    pages = _pages(api)
    for _ in range(2):
        _video(db_session, organization, media_dirs, None, api)
    assert len(_plan(api)["planned"]) == 2
    late, last = _jobs(db_session)
    only_time = last.scheduled_at
    late.scheduled_at = datetime.now(TZ) - timedelta(days=1)
    late.planned_for = late.scheduled_at.date()
    db_session.commit()
    # The Page now takes one post a day, so the day has room for one of the two.
    saved = api.patch(f"/api/v1/accounts/{pages[ALPHA]['id']}", json={"daily_post_limit": 1})
    assert saved.status_code == 200, saved.text

    again = _plan(api)
    assert (again["moved"], again["dropped"], again["planned"]) == (1, 1, [])
    db_session.refresh(late), db_session.refresh(last)
    assert late.scheduled_at == only_time and late.status.value != "cancelled"
    assert last.status.value == "cancelled" and last.scheduled_at is None
    # The next day has room: the video taken off is planned again.
    tomorrow = _plan(api, day=(DAY + timedelta(days=1)).isoformat())
    assert [p["media_asset_id"] for p in tomorrow["planned"]] == [str(last.media_asset_id)]
