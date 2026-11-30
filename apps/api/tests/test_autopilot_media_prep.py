"""Videos Facebook would not take as is: converted ahead, waited for, alerted (R1.11c).
Needs TEST_DATABASE_URL. Nothing reaches Meta."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from affilio.core.config import get_settings
from affilio.db.session import get_session_factory
from affilio.modules.autopilot import media_prep
from affilio.modules.media.models import MediaAsset, MediaExportJob
from affilio.modules.publishing.models import PublicationJob, PublicationUpload
from tests.autopilot_helpers import DAY, autopilot_client
from tests.autopilot_helpers import make_product as _product
from tests.autopilot_helpers import make_video as _video
from tests.autopilot_helpers import pages_with_autopilot as _pages
from tests.autopilot_helpers import plan as _plan
from tests.engine_helpers import drive

pytestmark = pytest.mark.database


@pytest.fixture
def api(monkeypatch, media_dirs, organization, schema, db_session) -> Iterator[TestClient]:
    yield from autopilot_client(monkeypatch, media_dirs, organization, db_session)


def _ten_bit(db_session, asset: MediaAsset) -> None:
    """Make the final look like an HEVC 10-bit file, as most finals on the NAS are."""
    for variant in asset.variants:
        if variant.kind == "final":
            variant.video_codec, variant.pixel_format, variant.bit_depth = (
                "hevc",
                "yuv420p10le",
                10,
            )
    db_session.commit()


def _exports(db_session, asset_id) -> list[MediaExportJob]:
    db_session.expire_all()
    return list(
        db_session.scalars(select(MediaExportJob).where(MediaExportJob.media_asset_id == asset_id))
    )


def _approve_due(api, db_session, job_id) -> None:
    detail = api.get(f"/api/v1/publishing/publications/{job_id}").json()
    items = [{"id": detail["id"], "version": detail["version"]}]
    [result] = api.post("/api/v1/autopilot/today/approve", json={"items": items}).json()
    assert result["ok"], result
    db_session.expire_all()
    job = db_session.get(PublicationJob, job_id)
    job.scheduled_at = datetime.now(UTC) - timedelta(minutes=1)
    db_session.commit()


def test_upcoming_posts_get_their_export_queued_once(api, db_session, organization, media_dirs):
    _pages(api)
    asset = _video(db_session, organization, media_dirs, _product(api, "Polo"), api)
    _ten_bit(db_session, asset)
    db_session.execute(MediaExportJob.__table__.delete())  # as if planned before R1.11b
    db_session.commit()
    _plan(api)
    db_session.execute(MediaExportJob.__table__.delete())
    db_session.commit()

    assert media_prep.ensure_upcoming_exports(get_session_factory(), get_settings()) == 1
    assert media_prep.ensure_upcoming_exports(get_session_factory(), get_settings()) == 0
    [job] = _exports(db_session, asset.id)
    assert job.status == "queued" and job.trigger == "publish"


def test_a_post_waits_for_its_video_instead_of_failing(
    api, db_session, organization, media_dirs, monkeypatch
):
    from affilio.modules.publishing import engine

    class NotReady:
        ok = False

        def summary(self) -> str:
            return "yuv420p10le is not accepted; export needed"

    # The file check reads the real file (the test prober says H.264); make it say "not
    # publish-ready", as an HEVC 10-bit final does on the NAS.
    monkeypatch.setattr(engine, "check_reel_media", lambda *a, **k: NotReady())
    _pages(api)
    asset = _video(db_session, organization, media_dirs, _product(api, "Polo"), api)
    _ten_bit(db_session, asset)
    [post] = _plan(api)["planned"]
    _approve_due(api, db_session, post["publication_id"])

    drive()
    db_session.expire_all()
    job = db_session.get(PublicationJob, post["publication_id"])
    upload = db_session.scalar(select(PublicationUpload).where(PublicationUpload.job_id == job.id))
    assert job.status == "publishing"  # not failed
    assert upload.phase == "validating" and "waiting_for_export" in upload.last_status
    assert upload.next_action_at > datetime.now(UTC)

    # Past the wait, it fails with the real reason.
    monkeypatch.setenv("PUBLISHER_EXPORT_WAIT_MINUTES", "0")
    get_settings.cache_clear()
    upload.started_at = datetime.now(UTC) - timedelta(minutes=5)
    upload.next_action_at = datetime.now(UTC) - timedelta(seconds=1)
    db_session.commit()
    drive()
    db_session.expire_all()
    assert db_session.get(PublicationJob, job.id).status == "failed"


def test_a_stuck_exporter_shows_on_needs_attention(api, db_session, organization, media_dirs):
    _pages(api)
    asset = _video(db_session, organization, media_dirs, _product(api, "Polo"), api)
    _ten_bit(db_session, asset)
    _plan(api)
    media_prep.ensure_upcoming_exports(get_session_factory(), get_settings())
    for job in _exports(db_session, asset.id):
        job.created_at = datetime.now(UTC) - timedelta(hours=1)
    db_session.commit()
    items = api.get("/api/v1/autopilot/exceptions").json()["items"]
    assert any(i["title"] == "Videos are not being converted for Facebook" for i in items)
    assert DAY  # planned for a future day: still prepared ahead
