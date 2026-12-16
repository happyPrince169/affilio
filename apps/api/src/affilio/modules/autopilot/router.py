"""Autopilot routes (R1.2)."""

from __future__ import annotations

import uuid
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Query

from affilio.api.deps import CurrentIdentity, DbSession, RequireAdmin, RequireEditor, SettingsDep
from affilio.core.audit import record_audit
from affilio.core.enums import MembershipRole
from affilio.core.errors import AppError
from affilio.modules.accounts import service as accounts_service
from affilio.modules.autopilot import (
    captions,
    exceptions,
    planner,
    product_removal,
    steps,
    today,
)
from affilio.modules.autopilot.schemas import (
    ApproveRequest,
    ApproveResult,
    AutomationSwitches,
    AutomationSwitchesUpdate,
    CaptionRewriteRequest,
    CaptionRewriteResult,
    ExceptionList,
    MoveRequest,
    PageStyleSuggestion,
    PlanRequest,
    PlanResponse,
    ProductRemoval,
    ProductRemovalRequest,
    ProductStepList,
    TodayBoard,
    TodayCard,
    TodayEdit,
    VideoDeletionCheck,
    VideoDeletionRequested,
)
from affilio.modules.identity import automation
from affilio.modules.identity.service import role_at_least
from affilio.modules.publishing import service as publishing_service

router = APIRouter(prefix="/autopilot", tags=["autopilot"])


@router.post(
    "/plan",
    response_model=PlanResponse,
    summary="Plan a day's posts now (admin); dry_run reports without creating anything",
)
def plan(
    body: PlanRequest, identity: RequireAdmin, session: DbSession, settings: SettingsDep
) -> PlanResponse:
    result = planner.plan_days(
        session,
        settings,
        identity.organization,
        start=body.day,
        days=body.days,
        dry_run=body.dry_run,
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
    days: Annotated[int | None, Query(ge=1, le=14)] = None,
) -> TodayBoard:
    return today.board(
        session,
        settings,
        identity.organization,
        day=day,
        days=days,
        thumbnail_url_prefix=_thumbs(settings),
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


@router.post(
    "/today/{job_id}/edit",
    response_model=TodayCard,
    summary="Edit a post on Today: caption, products (links), time; optionally approve",
)
def edit_post(
    job_id: uuid.UUID,
    body: TodayEdit,
    identity: RequireEditor,
    session: DbSession,
    settings: SettingsDep,
) -> TodayCard:
    job = today.edit(
        session,
        settings,
        identity.organization,
        job_id,
        body,
        identity=identity,
        can_approve=role_at_least(identity.role, MembershipRole.ADMIN),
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


# ====================================================================== switches (R1.7)


def _switches(settings, organization) -> AutomationSwitches:
    org = organization
    return AutomationSwitches(
        live_publishing=org.live_publishing_enabled,
        live_publishing_allowed=bool(settings.meta_live_publishing_enabled),
        comment_automation=org.comment_automation_enabled,
        comment_automation_allowed=bool(settings.meta_comment_automation_enabled),
        daily_plan=org.daily_plan_enabled,
        daily_plan_hour=org.daily_plan_hour,
        plan_horizon_days=org.plan_horizon_days,
        ai_captions=org.ai_captions_enabled,
        ai_captions_available=settings.anthropic_api_key is not None,
        auto_localization=org.auto_localization_enabled,
        auto_localization_allowed=bool(settings.studio_auto_localization_enabled),
        auto_localization_any_cost=org.auto_localization_any_cost,
        localization_cost_limit_micro_usd=settings.studio_localization_max_cost_micro_usd,
        localization_cost_stop_micro_usd=(settings.studio_localization_stop_cost_micro_usd or None),
    )


@router.get(
    "/switches",
    response_model=AutomationSwitches,
    summary="Automation switches for the organization and the server caps",
)
def get_switches(identity: CurrentIdentity, settings: SettingsDep) -> AutomationSwitches:
    return _switches(settings, identity.organization)


@router.put(
    "/switches",
    response_model=AutomationSwitches,
    summary="Turn live publishing, link comments or daily planning on or off (admin, audited)",
)
def put_switches(
    body: AutomationSwitchesUpdate,
    identity: RequireAdmin,
    session: DbSession,
    settings: SettingsDep,
) -> AutomationSwitches:
    organization = identity.organization
    changes = automation.update_switches(
        organization,
        live_publishing=body.live_publishing,
        comment_automation=body.comment_automation,
        daily_plan=body.daily_plan,
        daily_plan_hour=body.daily_plan_hour,
        plan_horizon_days=body.plan_horizon_days,
        ai_captions=body.ai_captions,
        auto_localization=body.auto_localization,
        auto_localization_any_cost=body.auto_localization_any_cost,
    )
    if changes:
        record_audit(
            session,
            organization_id=organization.id,
            identity=identity,
            action="organization.automation_switches",
            entity_type="organization",
            entity_id=organization.id,
            data=changes,
        )
    session.commit()
    return _switches(settings, organization)


@router.get(
    "/product-steps",
    response_model=ProductStepList,
    summary="The next workflow step of every product that is not archived (R2.1)",
)
def product_steps(identity: CurrentIdentity, session: DbSession) -> ProductStepList:
    return steps.product_steps(session, identity.organization.id)


# ====================================================================== delete a video


@router.get(
    "/videos/{asset_id}/deletion",
    response_model=VideoDeletionCheck,
    summary="Can this video be deleted? (admin)",
)
def video_deletion_check(
    asset_id: uuid.UUID, identity: RequireAdmin, session: DbSession
) -> VideoDeletionCheck:
    asset, reason = publishing_service.deletion_check(session, identity.organization.id, asset_id)
    return VideoDeletionCheck(
        asset_id=asset.id, title=asset.title, allowed=reason is None, reason=reason
    )


@router.delete(
    "/videos/{asset_id}",
    response_model=VideoDeletionRequested,
    status_code=202,
    summary="Delete a video uploaded through AFFILIO that was never used (admin, audited)",
)
def delete_video(
    asset_id: uuid.UUID, identity: RequireAdmin, session: DbSession
) -> VideoDeletionRequested:
    asset = publishing_service.request_video_deletion(
        session, identity.organization.id, asset_id, identity=identity
    )
    session.commit()
    assert asset.deletion_requested_at is not None  # noqa: S101
    return VideoDeletionRequested(
        asset_id=asset.id, deletion_requested_at=asset.deletion_requested_at
    )


@router.post(
    "/products/remove",
    response_model=ProductRemoval,
    summary="Delete products that nothing uses; the others are kept with the reason (admin)",
)
def remove_products(
    body: ProductRemovalRequest, identity: RequireAdmin, session: DbSession
) -> ProductRemoval:
    result = product_removal.remove(session, identity.organization.id, body.ids, identity)
    session.commit()
    return result


# ====================================================================== AI captions (R1.11)


class AiCaptionError(AppError):
    status_code = 409
    code = "ai_captions"


@router.post(
    "/pages/{account_id}/style-suggestion",
    response_model=PageStyleSuggestion,
    summary="AI suggestion for a Page's voice and caption templates (admin; nothing is saved)",
)
def page_style_suggestion(
    account_id: uuid.UUID, identity: RequireAdmin, session: DbSession, settings: SettingsDep
) -> PageStyleSuggestion:
    account = accounts_service.get_account(session, identity.organization.id, account_id)
    try:
        suggestion = captions.suggest_style(session, settings, identity.organization.id, account)
    except captions.CaptionWriterError as exc:
        raise AiCaptionError(f"AI could not suggest a style: {exc}") from exc
    return PageStyleSuggestion(
        voice=suggestion.voice,
        caption_template=suggestion.caption_template,
        no_link_template=suggestion.no_link_template,
    )


@router.post(
    "/today/captions/rewrite",
    response_model=CaptionRewriteResult,
    summary="Ask AI to write new captions for these posts waiting for review (editor)",
)
def rewrite_captions(
    body: CaptionRewriteRequest, identity: RequireEditor, session: DbSession, settings: SettingsDep
) -> CaptionRewriteResult:
    if not planner.ai_captions_on(settings, identity.organization):
        raise AiCaptionError(
            "AI captions are off: add ANTHROPIC_API_KEY on the server and switch on "
            "Settings → Automation → AI captions"
        )
    marked = captions.request_rewrite(session, identity.organization.id, body.ids, body.instruction)
    session.commit()
    return CaptionRewriteResult(marked=marked)
