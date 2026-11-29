"""Product steps (R2.1): one next step per product. Needs TEST_DATABASE_URL."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from affilio.modules.publishing.models import PublicationJob
from tests.autopilot_helpers import autopilot_client
from tests.autopilot_helpers import make_product as _product
from tests.autopilot_helpers import make_video as _video
from tests.autopilot_helpers import pages_with_autopilot as _pages
from tests.autopilot_helpers import plan as _plan
from tests.engine_helpers import drive

pytestmark = pytest.mark.database
URL = "/api/v1/autopilot/product-steps"


@pytest.fixture
def api(monkeypatch, media_dirs, organization, schema, db_session) -> Iterator[TestClient]:
    yield from autopilot_client(monkeypatch, media_dirs, organization, db_session)


def _steps(api: TestClient) -> dict[str, dict]:
    response = api.get(URL)
    assert response.status_code == 200, response.text
    return {item["product_id"]: item for item in response.json()["items"]}


def test_each_product_shows_its_next_step(api, db_session, organization, media_dirs):
    no_link = _product(api, "Không link", affiliate_url=None)
    needs_video = _product(api, "Cần video")
    waiting = _product(api, "Chờ mẫu")
    request = api.post("/api/v1/procurement/requests", json={"product_id": waiting["id"]})
    assert request.status_code == 201, request.text
    ready = _product(api, "Sẵn sàng")
    _video(db_session, organization, media_dirs, ready, api)
    archived = _product(api, "Lưu trữ")
    assert api.post(
        f"/api/v1/products/{archived['id']}/status", json={"status": "archived"}
    ).status_code in (200, 201)

    steps = _steps(api)
    assert steps[no_link["id"]]["step"] == "needs_video"  # the link is optional (R1.8)
    assert steps[no_link["id"]]["has_link"] is False
    assert steps[needs_video["id"]]["step"] == "needs_video"
    assert steps[waiting["id"]]["step"] == "waiting_sample"
    assert steps[ready["id"]] | {"product_id": None} == {
        "product_id": None,
        "step": "ready",
        "has_link": True,
        "videos": 1,
        "approved_videos": 1,
        "published_posts": 0,
    }
    assert archived["id"] not in steps


def test_a_published_post_moves_the_product_to_published(api, db_session, organization, media_dirs):
    _pages(api)
    product = _product(api, "Đã đăng")
    _video(db_session, organization, media_dirs, product, api)
    [post] = _plan(api)["planned"]
    detail = api.get(f"/api/v1/publishing/publications/{post['publication_id']}").json()
    items = [{"id": detail["id"], "version": detail["version"]}]
    assert api.post("/api/v1/autopilot/today/approve", json={"items": items}).status_code == 200
    db_session.expire_all()
    job = db_session.get(PublicationJob, detail["id"])
    job.scheduled_at = datetime.now(UTC) - timedelta(minutes=1)
    db_session.commit()
    drive()
    step = _steps(api)[product["id"]]
    assert step["step"] == "published" and step["published_posts"] == 1
