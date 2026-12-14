"""What Vietnamese versions have cost: today, this month, day by day, and which videos most.

Read from `studio_provider_calls`, where every paid request is written with what it cost at the
list prices in settings. So these are AFFILIO's own figures, not the provider's invoice, and
they cover localization only: captions and categorising are not recorded there.

Days are the organization's days (its timezone), because "today" is a person's word.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import Date, cast, func, select
from sqlalchemy.orm import Session

from affilio.core.config import Settings
from affilio.core.enums import StudioLocalizationState
from affilio.modules.identity.models import Organization
from affilio.modules.media.models import MediaAsset
from affilio.modules.studio.models import StudioAsset, StudioLocalization, StudioProviderCall

DAYS = 30
TOP = 10


def _zone(name: str | None) -> tuple[str, ZoneInfo]:
    try:
        return (name or "UTC"), ZoneInfo(name or "UTC")
    except (ZoneInfoNotFoundError, ValueError):
        return "UTC", ZoneInfo("UTC")


def summary(
    session: Session, organization: Organization, settings: Settings, *, now: datetime | None = None
) -> dict[str, Any]:
    zone_name, zone = _zone(organization.timezone)
    today = (now or datetime.now(UTC)).astimezone(zone).date()
    month_start = today.replace(day=1)
    previous_start = (month_start - timedelta(days=1)).replace(day=1)
    first_day = today - timedelta(days=DAYS - 1)
    call = StudioProviderCall
    day = cast(func.timezone(zone_name, call.created_at), Date)
    mine = call.organization_id == organization.id
    paid = call.cost_micro_usd > 0

    by_day: dict[date, tuple[int, int]] = {
        d: (int(cost), int(videos))
        for d, cost, videos in session.execute(
            select(day, func.sum(call.cost_micro_usd), func.count(call.localization_id.distinct()))
            .where(mine, paid, day >= min(first_day, previous_start))
            .group_by(day)
        )
    }

    def total(start: date, end: date) -> int:
        return sum(cost for d, (cost, _n) in by_day.items() if start <= d <= end)

    month_videos = int(
        session.scalar(
            select(func.count(call.localization_id.distinct())).where(
                mine, paid, day >= month_start
            )
        )
        or 0
    )
    month = total(month_start, today)
    spent = func.sum(call.cost_micro_usd)
    top = session.execute(
        select(
            StudioLocalization.id,
            MediaAsset.title,
            spent,
            StudioLocalization.cost_micro_usd,
            StudioLocalization.revision,
            StudioLocalization.state,
        )
        .join(StudioLocalization, StudioLocalization.id == call.localization_id)
        .join(StudioAsset, StudioAsset.id == StudioLocalization.source_asset_id)
        .join(MediaAsset, MediaAsset.id == StudioAsset.media_asset_id)
        .where(mine, paid, day >= month_start)
        .group_by(StudioLocalization.id, MediaAsset.title)
        .order_by(spent.desc(), StudioLocalization.id)
        .limit(TOP)
    )
    waiting = int(
        session.scalar(
            select(func.count())
            .select_from(StudioLocalization)
            .where(
                StudioLocalization.organization_id == organization.id,
                StudioLocalization.state == StudioLocalizationState.AWAITING_APPROVAL,
            )
        )
        or 0
    )
    return {
        "timezone": zone_name,
        "today": today,
        "today_micro_usd": by_day.get(today, (0, 0))[0],
        "month_micro_usd": month,
        "previous_month_micro_usd": total(previous_start, month_start - timedelta(days=1)),
        "month_videos": month_videos,
        "month_average_micro_usd": round(month / month_videos) if month_videos else None,
        "awaiting_approval": waiting,
        "limit_micro_usd": settings.studio_localization_max_cost_micro_usd,
        "stop_micro_usd": settings.studio_localization_stop_cost_micro_usd or None,
        "days": [
            {
                "day": d,
                "cost_micro_usd": by_day.get(d, (0, 0))[0],
                "videos": by_day.get(d, (0, 0))[1],
            }
            for d in (first_day + timedelta(days=n) for n in range(DAYS))
        ],
        "top": [
            {
                "localization_id": row_id,
                "title": title,
                "month_micro_usd": int(month_cost),
                "total_micro_usd": int(total_cost),
                "revision": revision,
                "state": state.value,
            }
            for row_id, title, month_cost, total_cost, revision, state in top
        ],
    }
