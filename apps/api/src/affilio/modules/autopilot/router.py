"""Autopilot routes (R1.2)."""

from __future__ import annotations

from fastapi import APIRouter

from affilio.api.deps import DbSession, RequireAdmin, SettingsDep
from affilio.modules.autopilot import planner
from affilio.modules.autopilot.schemas import PlanRequest, PlanResponse

router = APIRouter(prefix="/autopilot", tags=["autopilot"])


@router.post(
    "/plan",
    response_model=PlanResponse,
    summary="Plan a day's posts now (admin); dry_run reports without creating anything",
)
def plan(
    body: PlanRequest, identity: RequireAdmin, session: DbSession, settings: SettingsDep
) -> PlanResponse:
    result = planner.plan_day(
        session, settings, identity.organization, day=body.day, dry_run=body.dry_run
    )
    session.commit()
    return PlanResponse.model_validate(planner.as_dict(result))
