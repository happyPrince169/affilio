"""Edit posts on Today without opening the publication. Needs TEST_DATABASE_URL."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from affilio.app import create_app
from affilio.core.enums import MembershipRole
from tests.auth_helpers import sign_in
from tests.autopilot_helpers import DAY, TZ, autopilot_client
from tests.autopilot_helpers import make_product as _product
from tests.autopilot_helpers import make_video as _video
from tests.autopilot_helpers import pages_with_autopilot as _pages
from tests.autopilot_helpers import plan as _plan

pytestmark = pytest.mark.database
BOARD = "/api/v1/autopilot/today"


@pytest.fixture
def api(monkeypatch, media_dirs, organization, schema, db_session) -> Iterator[TestClient]:
    yield from autopilot_client(monkeypatch, media_dirs, organization, db_session)


def _card(api: TestClient, job_id: str) -> dict:
    board = api.get(BOARD, params={"day": DAY.isoformat()}).json()
    return next(c for c in board["cards"] if c["publication"]["id"] == job_id)


def _edit(api: TestClient, card: dict, expected: int = 200, **body) -> dict:
    response = api.post(
        f"{BOARD}/{card['publication']['id']}/edit",
        json={"version": card["publication"]["version"], **body},
    )
    assert response.status_code == expected, response.text
    return response.json()


def test_add_products_and_approve_in_one_step(api, db_session, organization, media_dirs):
    _pages(api)
    _video(db_session, organization, media_dirs, None, api)  # posted without a link
    shirt, shorts = _product(api, "Áo"), _product(api, "Quần")
    [post] = _plan(api)["planned"]
    card = _card(api, post["publication_id"])
    assert card["links"] == [] and card["editable"] is True

    edited = _edit(
        api,
        card,
        caption="Combo đi làm",
        product_ids=[shirt["id"], shorts["id"]],
        approve=True,
    )
    assert edited["publication"]["status"] == "scheduled"
    assert edited["caption"] == "Combo đi làm"
    assert [link["url"] for link in edited["links"]] == [
        shirt["affiliate_url"],
        shorts["affiliate_url"],
    ]


def test_an_approved_post_stays_approved_after_an_edit(api, db_session, organization, media_dirs):
    _pages(api)
    _video(db_session, organization, media_dirs, _product(api, "Polo"), api)
    [post] = _plan(api)["planned"]
    card = _card(api, post["publication_id"])
    scheduled = _edit(api, card, approve=True)
    assert scheduled["publication"]["status"] == "scheduled"
    when = scheduled["publication"]["scheduled_at"]

    edited = _edit(api, scheduled, caption="Caption mới")
    assert edited["publication"]["status"] == "scheduled"
    assert edited["publication"]["scheduled_at"] == when  # same time kept
    assert edited["caption"] == "Caption mới"

    later = datetime.combine(DAY, datetime.min.time(), tzinfo=TZ) + timedelta(hours=20)
    moved = _edit(api, edited, scheduled_at=later.isoformat())
    assert moved["publication"]["status"] == "scheduled"
    assert datetime.fromisoformat(moved["publication"]["scheduled_at"]) == later


def test_editors_edit_pending_posts_only(api, db_session, organization, media_dirs):
    _pages(api)
    product = _product(api, "Polo")
    _video(db_session, organization, media_dirs, product, api)
    [post] = _plan(api)["planned"]
    with TestClient(create_app(), raise_server_exceptions=False) as editor:
        sign_in(editor, db_session, organization, role=MembershipRole.EDITOR)
        card = _card(editor, post["publication_id"])
        edited = _edit(editor, card, caption="Sửa bởi editor")
        assert edited["pending"] is True
        _edit(editor, edited, expected=409, approve=True)


def test_a_product_without_a_link_is_refused(api, db_session, organization, media_dirs):
    _pages(api)
    _video(db_session, organization, media_dirs, None, api)
    nolink = _product(api, "Không link", affiliate_url=None)
    [post] = _plan(api)["planned"]
    card = _card(api, post["publication_id"])
    response = _edit(api, card, expected=409, product_ids=[nolink["id"]])
    assert "no affiliate link" in response["error"]["message"]


def test_a_post_asks_for_the_ai_label_as_its_page_says_until_a_person_says_otherwise(
    api, db_session, organization, media_dirs
):
    pages = _pages(api)
    _video(db_session, organization, media_dirs, None, api)
    [post] = _plan(api)["planned"]
    card = _card(api, post["publication_id"])
    assert (card["ai_label"], card["ai_label_from"]) == (False, "page")

    page_id = next(iter(pages.values()))["id"]
    saved = api.patch(f"/api/v1/accounts/{page_id}", json={"ai_content": True})
    assert saved.status_code == 200 and saved.json()["ai_content"] is True
    card = _card(api, post["publication_id"])
    assert (card["ai_label"], card["ai_label_from"]) == (True, "page")  # also posts waiting

    edited = _edit(api, card, ai_generated=False)
    assert (edited["ai_label"], edited["ai_label_from"]) == (False, "person")
    # Another edit that does not mention it leaves the person's choice alone.
    again = _edit(api, _card(api, post["publication_id"]), caption="Chó mèo")
    assert (again["ai_label"], again["ai_label_from"]) == (False, "person")
