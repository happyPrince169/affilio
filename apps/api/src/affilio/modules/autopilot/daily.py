"""Run the planner once a day from the publisher worker (R1.2).

Runs for organizations that switched daily planning on in Settings (R1.7), at or after their
planning hour in their time zone, once per organization per day and per worker process. A
restart may run it again the same day, which is harmless: the planner re-reads what is already
planned and adds nothing twice.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime

import structlog

from affilio.core.config import Settings
from affilio.modules.accounts import service as accounts_service
from affilio.modules.autopilot import planner
from affilio.modules.identity.models import Organization

log = structlog.get_logger("affilio.autopilot.daily")

_done: dict[uuid.UUID, date] = {}


def reset() -> None:
    _done.clear()


def maybe_run(session_factory, settings: Settings, *, now: datetime | None = None) -> int:
    """Plan today for every organization that has not been planned yet. Returns how many ran."""
    moment = now or datetime.now(UTC)
    ran = 0
    with session_factory() as session:
        org_ids = accounts_service.organizations_with_autopilot(session)
    for org_id in org_ids:
        with session_factory() as session:
            organization = session.get(Organization, org_id)
            if organization is None or not organization.daily_plan_enabled:
                continue
            local = moment.astimezone(planner.organization_zone(organization))
            if local.hour < organization.daily_plan_hour or _done.get(org_id) == local.date():
                continue
            try:
                planner.plan_days(session, settings, organization, start=local.date(), now=local)
                session.commit()
            except Exception as exc:
                session.rollback()
                log.error("autopilot.daily_failed", organization=str(org_id), error=str(exc)[:300])
                continue
        _done[org_id] = local.date()
        ran += 1
    return ran
