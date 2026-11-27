"""Autopilot routes (R1.2)."""

from __future__ import annotations

import uuid
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Query

from affilio.api.deps import CurrentIdentity, DbSession, RequireAdmin, RequireEditor, SettingsDep
from affilio.modules.autopilot import exceptions, planner, today
from affilio.modules.autopilot.schemas import (
    ApproveRequest,
    ApproveResult,
    ExceptionList,
    MoveRequest,
    PlanRequest,
    PlanResponse,
    TodayBoard,
    TodayCard,
)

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


def _thumbs(settings) -> str:
    return f"{settings.api_v1_prefix}/media/assets"


@router.get("/today", response_model=TodayBoard, summary="The day's planned posts")
def today_board(
    identity: CurrentIdentity,
    session: DbSession,
    settings: SettingsDep,
    day: Annotated[date | None, Query()] = None,
) -> TodayBoard:
    return today.board(
        session, settings, identity.organization, day=day, thumbnail_url_prefix=_thumbs(settings)
    )


@router.post(
    "/today/approve",
    response_model=list[ApproveResult],
    summary="Approve and schedule the listed posts (admin); each item succeeds or fails alone",
)
def approve_all(
    body: ApproveRequest, identity: RequireAdmin, session: DbSession, settings: SettingsDep
) -> list[ApproveResult]:
    results = today.approve_all(
        session, settings, identity.organization, body.items, identity=identity
    )
    session.commit()
    return results


@router.post(
    "/today/{job_id}/time",
    response_model=TodayCard,
    summary="Move a post waiting for review to another time (editor)",
)
def move_post(
    job_id: uuid.UUID,
    body: MoveRequest,
    identity: RequireEditor,
    session: DbSession,
    settings: SettingsDep,
) -> TodayCard:
    job = today.move(
        session,
        settings,
        identity.organization,
        job_id,
        version=body.version,
        when=body.scheduled_at,
        identity=identity,
    )
    session.commit()
    return today.card_for(
        session, identity.organization, job.id, thumbnail_url_prefix=_thumbs(settings)
    )


@router.get(
    "/exceptions",
    response_model=ExceptionList,
    summary="Everything that needs a person, most urgent first",
)
def list_exceptions(
    identity: CurrentIdentity, session: DbSession, settings: SettingsDep
) -> ExceptionList:
    return exceptions.collect(session, settings, identity.organization)
