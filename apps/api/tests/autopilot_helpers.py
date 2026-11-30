"""Shared helpers for autopilot tests (R1.2, R1.3)."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from affilio.app import create_app
from affilio.core.config import get_settings
from affilio.core.enums import MembershipRole
from affilio.db.session import dispose_engine
from affilio.modules.accounts.providers.mock import MockMetaProvider
from affilio.modules.autopilot import daily
from affilio.modules.publishing.models import PublicationJob
from tests.auth_helpers import sign_in
from tests.connection_helpers import connect, enable_autopilot, link
from tests.engine_helpers import ALPHA, GAMMA, engine_env
from tests.publishing_helpers import make_final

TZ = ZoneInfo("Asia/Ho_Chi_Minh")
DAY = (datetime.now(TZ) + timedelta(days=3)).date()  # always in the future: every slot is free


def autopilot_client(
    monkeypatch, media_dirs, organization, db_session, **env: str
) -> Iterator[TestClient]:
    engine_env(monkeypatch, media_dirs, organization)
    monkeypatch.setenv("PUBLICATION_MIN_GAP_MINUTES", "30")
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    MockMetaProvider.reset()
    get_settings.cache_clear()
    daily.reset()
    with TestClient(create_app(), raise_server_exceptions=False) as client:
        sign_in(client, db_session, organization, role=MembershipRole.ADMIN)
        yield client
    dispose_engine()
    MockMetaProvider.reset()
    get_settings.cache_clear()
    daily.reset()


def pages_with_autopilot(api: TestClient, autopilot=(ALPHA,)) -> dict[str, dict]:
    accounts = link(api, connect(api, "success"), [ALPHA, GAMMA])
    by_id = {a["external_account_id"]: a for a in accounts}
    enable_autopilot(api, [by_id[p] for p in autopilot])
    return by_id


def make_product(api: TestClient, name: str, **extra) -> dict:
    body = {
        "name": name,
        "affiliate_url": f"https://s.shopee.vn/{uuid.uuid4().hex[:10]}",
        "observed_price": "199000",
        "category": "Men's Fashion",
    }
    body.update(extra)
    response = api.post("/api/v1/products", json=body)
    assert response.status_code == 201, response.text
    return response.json()


def make_video(db_session, organization, media_dirs, product: dict | None, api: TestClient):
    asset = make_final(db_session, organization, media_dirs, f"{uuid.uuid4().hex[:8]}.mp4")
    if product is not None:
        response = api.post(
            f"/api/v1/products/{product['id']}/media", json={"media_asset_id": str(asset.id)}
        )
        assert response.status_code == 201, response.text
    return asset


def plan(api: TestClient, expected: int = 200, **body) -> dict:
    body.setdefault("day", DAY.isoformat())
    body.setdefault("days", 1)  # these tests describe one day; R1.11 plans the horizon
    response = api.post("/api/v1/autopilot/plan", json=body)
    assert response.status_code == expected, response.text
    return response.json()


def all_jobs(db_session: Session) -> list[PublicationJob]:
    db_session.expire_all()
    return list(db_session.scalars(select(PublicationJob).order_by(PublicationJob.scheduled_at)))
