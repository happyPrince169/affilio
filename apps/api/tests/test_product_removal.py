"""Removing products (owner, 2026-12-16): deleted for good when nothing uses them, kept with
the reason otherwise."""

from __future__ import annotations

import uuid
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from affilio.core.enums import MembershipRole
from affilio.modules.identity.models import AuditEvent
from affilio.modules.products.models import Product, ProductMediaLink
from tests.auth_helpers import sign_in
from tests.autopilot_helpers import autopilot_client, pages_with_autopilot
from tests.autopilot_helpers import make_product as _product
from tests.autopilot_helpers import make_video as _video
from tests.autopilot_helpers import plan as _plan
from tests.engine_helpers import ALPHA

pytestmark = pytest.mark.database
URL = "/api/v1/autopilot/products/remove"


@pytest.fixture
def api(monkeypatch, media_dirs, organization, db_session) -> Iterator[TestClient]:
    yield from autopilot_client(monkeypatch, media_dirs, organization, db_session)


def test_products_nothing_uses_are_deleted_and_the_rest_kept_with_the_reason(
    api, db_session, organization, media_dirs
) -> None:
    pages_with_autopilot(api, autopilot=(ALPHA,))
    unused = _product(api, "Không dùng")
    linked = _product(api, "Có video chưa đăng")
    posted = _product(api, "Đã lên lịch")
    # `linked` only has a video; `posted` has a video that Autopilot planned with its link.
    lonely = _video(db_session, organization, media_dirs, linked, api)
    api.delete(f"/api/v1/products/{linked['id']}/media/{lonely.id}")  # unlinked again: free
    _video(db_session, organization, media_dirs, posted, api)
    assert len(_plan(api)["planned"]) == 2  # both videos; one carries a product link

    stranger = str(uuid.uuid4())
    response = api.post(URL, json={"ids": [unused["id"], linked["id"], posted["id"], stranger]})
    assert response.status_code == 200, response.text
    body = response.json()
    assert sorted(body["deleted"]) == sorted([unused["id"], linked["id"]])
    assert body["kept"] == [
        {"product_id": posted["id"], "name": "Đã lên lịch", "reason": "on_posts"}
    ]
    assert body["not_found"] == [stranger]

    db_session.expire_all()
    left = {str(p.id) for p in db_session.scalars(select(Product))}
    assert left == {posted["id"]}
    assert api.get(f"/api/v1/products/{unused['id']}").status_code == 404
    events = list(
        db_session.scalars(select(AuditEvent).where(AuditEvent.action == "product.deleted"))
    )
    assert sorted(e.data["name"] for e in events) == ["Có video chưa đăng", "Không dùng"]
    # Asked again: nothing left to delete, and it says so instead of failing.
    again = api.post(URL, json={"ids": [unused["id"]]}).json()
    assert again == {"deleted": [], "kept": [], "not_found": [unused["id"]]}


def test_a_deleted_product_takes_its_video_links_with_it_not_the_videos(
    api, db_session, organization, media_dirs
) -> None:
    product = _product(api, "Có video")
    video = _video(db_session, organization, media_dirs, product, api)
    assert api.post(URL, json={"ids": [product["id"]]}).json()["deleted"] == [product["id"]]
    db_session.expire_all()
    assert db_session.scalar(select(ProductMediaLink)) is None
    assert api.get(f"/api/v1/media/assets/{video.id}").status_code == 200  # the video stays


def test_only_an_admin_deletes_products(api, db_session, organization) -> None:
    product = _product(api, "Giữ lại")
    sign_in(api, db_session, organization, role=MembershipRole.EDITOR)
    assert api.post(URL, json={"ids": [product["id"]]}).status_code == 403
    assert api.post(URL, json={"ids": []}).status_code in (403, 422)
    db_session.expire_all()
    assert db_session.scalar(select(Product)) is not None
