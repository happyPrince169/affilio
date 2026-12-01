"""The Today board and approve-all (R1.3). Needs TEST_DATABASE_URL. Nothing reaches Meta."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from affilio.app import create_app
from affilio.core.config import get_settings
from affilio.core.enums import MembershipRole
from affilio.db.session import dispose_engine
from affilio.modules.identity.models import Organization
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
from tests.engine_helpers import ALPHA, engine_env
from tests.publishing_helpers import create_campaign, create_publication

pytestmark = pytest.mark.database
BOARD = "/api/v1/autopilot/today"


@pytest.fixture
def api(monkeypatch, media_dirs, organization, schema, db_session) -> Iterator[TestClient]:
    yield from autopilot_client(monkeypatch, media_dirs, organization, db_session)


def _board(api: TestClient, day=DAY) -> dict:
    response = api.get(BOARD, params={"day": day.isoformat()})
    assert response.status_code == 200, response.text
    return response.json()


def _approve(api: TestClient, cards: list[dict], expected: int = 200) -> list[dict]:
    items = [{"id": c["publication"]["id"], "version": c["publication"]["version"]} for c in cards]
    response = api.post(f"{BOARD}/approve", json={"items": items})
    assert response.status_code == expected, response.text
    return response.json()


def _setup(api, db_session, organization, media_dirs, n=2) -> dict:
    pages = _pages(api)
    api.patch(f"/api/v1/accounts/{pages[ALPHA]['id']}", json={"daily_post_limit": max(n, 1)})
    for i in range(n):
        _video(db_session, organization, media_dirs, _product(api, f"Sản phẩm {i}"), api)
    _plan(api)
    return pages


def test_board_shows_the_planned_posts(api, db_session, organization, media_dirs):
    pages = _setup(api, db_session, organization, media_dirs, n=2)
    board = _board(api)
    assert board["day"] == DAY.isoformat() and board["timezone"] == "Asia/Ho_Chi_Minh"
    assert board["counts"]["to_review"] == 2 and board["counts"]["approved"] == 0
    assert [p["page_name"] for p in board["pages"]] == [pages[ALPHA]["display_name"]]
    first = board["cards"][0]
    assert first["pending"] is True
    assert first["product_name"].startswith("Sản phẩm")
    assert first["affiliate_url"].startswith("https://s.shopee.vn/")
    assert "bình luận đầu tiên" in first["caption"]
    assert first["publication"]["account_display_name"] == pages[ALPHA]["display_name"]
    times = [c["publication"]["scheduled_at"] for c in board["cards"]]
    assert times == sorted(times)
    assert board["daily_plan_enabled"] is False


def test_approve_all_approves_and_schedules(api, db_session, organization, media_dirs):
    _setup(api, db_session, organization, media_dirs, n=2)
    cards = _board(api)["cards"]
    results = _approve(api, cards)
    assert [r["ok"] for r in results] == [True, True]
    assert {r["status"] for r in results} == {"scheduled"}
    # Kept at the planned times (still ahead).
    planned = {c["publication"]["id"]: c["publication"]["scheduled_at"] for c in cards}
    for r in results:
        assert datetime.fromisoformat(r["scheduled_at"]) == datetime.fromisoformat(planned[r["id"]])
    board = _board(api)
    assert board["counts"]["to_review"] == 0 and board["counts"]["approved"] == 2
    for job in _jobs(db_session):
        assert job.approved_snapshot is not None
        assert job.approved_snapshot.link_delivery["placement"] == "first_comment"


def test_stale_cards_are_refused_one_by_one(api, db_session, organization, media_dirs):
    _setup(api, db_session, organization, media_dirs, n=2)
    cards = _board(api)["cards"]
    stale = dict(cards[0])
    stale["publication"] = {
        **cards[0]["publication"],
        "version": cards[0]["publication"]["version"] + 5,
    }
    results = _approve(api, [stale, cards[1]])
    assert results[0]["ok"] is False and "changed" in results[0]["error"]
    assert results[1]["ok"] is True


def test_edited_caption_is_approved_too(api, db_session, organization, media_dirs):
    _setup(api, db_session, organization, media_dirs, n=1)
    [card] = _board(api)["cards"]
    pub = card["publication"]
    edited = api.patch(
        f"/api/v1/publishing/publications/{pub['id']}",
        json={"version": pub["version"], "caption": "Caption sửa tay\nLink ở bình luận đầu tiên"},
    )
    assert edited.status_code == 200, edited.text
    [card] = _board(api)["cards"]
    assert card["publication"]["status"] == "draft" and card["pending"] is True
    [result] = _approve(api, [card])
    assert result["ok"] is True and result["status"] == "scheduled"
    [job] = _jobs(db_session)
    assert job.approved_snapshot.caption.startswith("Caption sửa tay")


def test_late_approval_moves_to_the_next_free_time(
    api, db_session, organization, media_dirs, monkeypatch
):
    # A fixed afternoon, whatever time the tests run; in the future for the rest of the system.
    clock = (datetime.now(TZ) + timedelta(days=2)).replace(hour=14, minute=0, second=0)

    class Afternoon(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock.astimezone(tz) if tz else clock.replace(tzinfo=None)

    _setup(api, db_session, organization, media_dirs, n=1)
    [job] = _jobs(db_session)
    # The planned time has already passed (the operator approves late in the day).
    job.scheduled_at = clock.replace(hour=0, minute=1)
    job.planned_for = clock.date()
    db_session.commit()
    monkeypatch.setattr("affilio.modules.autopilot.today.datetime", Afternoon)
    board = _board(api, day=clock.date())
    [result] = _approve(api, board["cards"])
    assert result["ok"] is True, result
    when = datetime.fromisoformat(result["scheduled_at"])
    assert clock + timedelta(minutes=4) <= when < clock.replace(hour=22)


def test_skipped_posts_are_counted_and_not_approved(api, db_session, organization, media_dirs):
    _setup(api, db_session, organization, media_dirs, n=1)
    [card] = _board(api)["cards"]
    pub = card["publication"]
    cancel = api.post(
        f"/api/v1/publishing/publications/{pub['id']}/cancel",
        json={"version": pub["version"], "note": "skipped on Today"},
    )
    assert cancel.status_code == 200, cancel.text
    board = _board(api)
    assert board["counts"]["skipped"] == 1 and board["counts"]["to_review"] == 0
    [result] = _approve(api, board["cards"])
    assert result["ok"] is False and "cancelled" in result["error"]


def test_move_a_pending_post(api, db_session, organization, media_dirs):
    _setup(api, db_session, organization, media_dirs, n=2)
    first, second = _board(api)["cards"]
    _approve(api, [first])  # approved posts block nearby times; pending ones do not
    second_pub = second["publication"]
    near = datetime.fromisoformat(first["publication"]["scheduled_at"]) + timedelta(minutes=10)
    clash = api.post(
        f"{BOARD}/{second_pub['id']}/time",
        json={"version": second_pub["version"], "scheduled_at": near.isoformat()},
    )
    assert clash.status_code == 409, clash.text
    later = datetime.fromisoformat(second_pub["scheduled_at"]) + timedelta(hours=1)
    moved = api.post(
        f"{BOARD}/{second_pub['id']}/time",
        json={"version": second_pub["version"], "scheduled_at": later.isoformat()},
    )
    assert moved.status_code == 200, moved.text
    assert datetime.fromisoformat(moved.json()["publication"]["scheduled_at"]) == later
    # An approved post is rescheduled elsewhere, not moved here.
    refused = api.post(
        f"{BOARD}/{first['publication']['id']}/time",
        json={"version": 99, "scheduled_at": later.isoformat()},
    )
    assert refused.status_code == 409


def test_hand_made_posts_are_not_approved_here(api, db_session, organization, media_dirs):
    pages = _pages(api)
    asset = _video(db_session, organization, media_dirs, None, api)
    campaign = create_campaign(api, "Manual")
    job = create_publication(api, campaign["id"], str(asset.id), pages[ALPHA]["id"])
    response = api.post(
        f"{BOARD}/approve", json={"items": [{"id": job["id"], "version": job["version"]}]}
    )
    assert response.status_code == 200
    assert response.json()[0]["ok"] is False


def test_planner_uses_the_organization_time_zone(api, db_session, organization, media_dirs):
    org = db_session.get(Organization, organization.id)
    org.timezone = "UTC"
    db_session.commit()
    _setup(api, db_session, organization, media_dirs, n=1)
    [job] = _jobs(db_session)
    assert job.scheduled_at.astimezone(UTC).hour == 8  # 08:00 in UTC, the window start
    assert _board(api)["timezone"] == "UTC"


def test_permissions(monkeypatch, media_dirs, organization, schema, db_session):
    engine_env(monkeypatch, media_dirs, organization)
    get_settings.cache_clear()
    with TestClient(create_app(), raise_server_exceptions=False) as editor:
        sign_in(editor, db_session, organization, role=MembershipRole.EDITOR)
        assert editor.get(BOARD).status_code == 200
        response = editor.post(
            f"{BOARD}/approve", json={"items": [{"id": str(uuid.uuid4()), "version": 1}]}
        )
        assert response.status_code == 403
    dispose_engine()
    get_settings.cache_clear()
