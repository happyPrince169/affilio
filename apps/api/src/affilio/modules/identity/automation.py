"""Automation switches (R1.7): what an organization has turned on, capped by the server.

A feature runs only when BOTH are on:
- the server cap in the environment (`META_LIVE_PUBLISHING_ENABLED`,
  `META_COMMENT_AUTOMATION_ENABLED`): set once by the operator, and the emergency off that works
  without the app;
- the organization's switch, changed by admins in Settings.

Daily planning has no server cap: it creates posts only, never publishes them by itself.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy.orm import Session, object_session
from sqlalchemy.orm.exc import UnmappedInstanceError

from affilio.core.config import Settings
from affilio.modules.identity.models import Organization


@dataclass(frozen=True, slots=True)
class Switches:
    live_publishing: bool
    comment_automation: bool
    daily_plan: bool
    daily_plan_hour: int
    live_publishing_cap: bool
    comment_automation_cap: bool


def switches(settings: Settings, organization: Organization | None) -> Switches:
    live_cap = bool(settings.meta_live_publishing_enabled)
    comment_cap = bool(settings.meta_comment_automation_enabled)
    if organization is None:
        return Switches(False, False, False, 6, live_cap, comment_cap)
    return Switches(
        live_publishing=live_cap and organization.live_publishing_enabled,
        comment_automation=comment_cap and organization.comment_automation_enabled,
        daily_plan=organization.daily_plan_enabled,
        daily_plan_hour=organization.daily_plan_hour,
        live_publishing_cap=live_cap,
        comment_automation_cap=comment_cap,
    )


def for_organization_id(
    session: Session | None, settings: Settings, organization_id: uuid.UUID | None
) -> Switches:
    organization = (
        session.get(Organization, organization_id)
        if session is not None and organization_id is not None
        else None
    )
    return switches(settings, organization)


def for_row(settings: Settings, row) -> Switches:
    """Switches for a tenant row: its loaded `organization`, else looked up by `organization_id`
    in the row's session. Anything that cannot be resolved counts as switched off."""
    organization = getattr(row, "organization", None)
    if isinstance(organization, Organization):
        return switches(settings, organization)
    try:
        session = object_session(row)
    except UnmappedInstanceError:
        session = None
    return for_organization_id(session, settings, getattr(row, "organization_id", None))


def live_publishing_on(settings: Settings, row) -> bool:
    return settings.meta_live_publishing_enabled and for_row(settings, row).live_publishing


def comment_automation_on(settings: Settings, row) -> bool:
    return settings.meta_comment_automation_enabled and for_row(settings, row).comment_automation


def update_switches(
    organization: Organization,
    *,
    live_publishing: bool | None = None,
    comment_automation: bool | None = None,
    daily_plan: bool | None = None,
    daily_plan_hour: int | None = None,
    plan_horizon_days: int | None = None,
    ai_captions: bool | None = None,
    auto_localization: bool | None = None,
    auto_localization_any_cost: bool | None = None,
) -> dict[str, dict[str, bool | int]]:
    """Apply the given changes; returns {field: {"from": old, "to": new}} for the audit trail."""
    wanted = {
        "live_publishing_enabled": live_publishing,
        "comment_automation_enabled": comment_automation,
        "daily_plan_enabled": daily_plan,
        "daily_plan_hour": daily_plan_hour,
        "plan_horizon_days": plan_horizon_days,
        "ai_captions_enabled": ai_captions,
        "auto_localization_enabled": auto_localization,
        "auto_localization_any_cost": auto_localization_any_cost,
    }
    changes: dict[str, dict[str, bool | int]] = {}
    for field, value in wanted.items():
        if value is None or getattr(organization, field) == value:
            continue
        changes[field] = {"from": getattr(organization, field), "to": value}
        setattr(organization, field, value)
    return changes
