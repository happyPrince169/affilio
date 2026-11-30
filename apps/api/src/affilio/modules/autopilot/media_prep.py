"""Get planned videos ready for Facebook ahead of time (R1.11c).

Every planned post whose video Facebook would not take as is (HEVC 10-bit, 4K, a stale export)
gets its publish-ready export queued, so the exporter converts it before the post's time. Runs on
the publisher's background thread; posts planned before this existed are covered too.
"""

from __future__ import annotations

from datetime import timedelta

import structlog

from affilio.core.config import Settings
from affilio.modules.media import exports as media_exports
from affilio.modules.media.models import MediaAsset
from affilio.modules.publishing import service as publishing_service

log = structlog.get_logger("affilio.autopilot.media_prep")

LOOKAHEAD = timedelta(days=15)


def ensure_upcoming_exports(session_factory, settings: Settings) -> int:
    """Queue exports for upcoming posts that need one. Returns how many were queued now."""
    queued = 0
    with session_factory() as session:
        pairs = publishing_service.upcoming_autopilot_assets(session, within=LOOKAHEAD)
        for organization_id, asset_id in pairs:
            asset = session.get(MediaAsset, asset_id)
            if asset is None:
                continue
            before = media_exports.active_export_job(session, asset.id)
            job = media_exports.ensure_export(
                session, organization_id, asset, settings, by="autopilot"
            )
            if job is not None and before is None:
                queued += 1
        session.commit()
    if queued:
        log.info("autopilot.exports_queued", count=queued)
    return queued
