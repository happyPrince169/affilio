"""The Today board (R1.3): the day's planned posts, approved with one action.

Approve-all takes an explicit list of (publication, version) pairs, the ones the operator saw,
so a post planned or edited after the page loaded is never approved by accident. Each item is
handled in its own savepoint and reported on its own: one failure does not stop the rest.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta

from fastapi import status
from sqlalchemy.orm import Session

from affilio.api.deps import Identity
from affilio.core.config import Settings
from affilio.core.enums import PlannedBy, ProductsChosenBy, PublicationStatus
from affilio.core.errors import AppError
from affilio.modules.accounts import service as accounts_service
from affilio.modules.autopilot import planner
from affilio.modules.autopilot.schemas import (
    ApproveItem,
    ApproveResult,
    TodayBoard,
    TodayCard,
    TodayCounts,
    TodayEdit,
    TodayLink,
    TodayPage,
)
from affilio.modules.content import service as content_service
from affilio.modules.identity import automation
from affilio.modules.identity.models import Organization
from affilio.modules.media import usage as media_usage
from affilio.modules.products import service as products_service
from affilio.modules.publishing import link_delivery
from affilio.modules.publishing import service as publishing_service
from affilio.modules.publishing.models import PublicationJob
from affilio.modules.publishing.schemas import PublicationContentUpdate, ScheduleRequest

PENDING = (PublicationStatus.DRAFT, PublicationStatus.READY_FOR_REVIEW)
APPROVED = (
    PublicationStatus.APPROVED,
    PublicationStatus.SCHEDULED,
    PublicationStatus.READY_TO_PUBLISH,
    PublicationStatus.PUBLISHING,
)
PROBLEMS = (PublicationStatus.FAILED, PublicationStatus.NEEDS_RECONCILIATION)
# A post approved this close to (or after) its planned time moves to the next free time.
APPROVAL_LEAD = timedelta(minutes=5)


class TodayError(AppError):
    status_code = status.HTTP_409_CONFLICT
    code = "autopilot_today"


EDITABLE_ON_TODAY = (
    *PENDING,
    PublicationStatus.APPROVED,
    PublicationStatus.SCHEDULED,
    PublicationStatus.READY_TO_PUBLISH,
)


def _card(job: PublicationJob, *, thumbnail_url_prefix: str) -> TodayCard:
    links = sorted(job.links, key=lambda pl: pl.position)
    first = links[0].affiliate_link if links else None
    product = first.product if first is not None else None
    return TodayCard(
        links=[
            TodayLink(
                url=pl.affiliate_link.url,
                product_id=pl.affiliate_link.product.id if pl.affiliate_link.product else None,
                product_name=pl.affiliate_link.product.name if pl.affiliate_link.product else None,
            )
            for pl in links
            if pl.affiliate_link is not None
        ],
        editable=job.status in EDITABLE_ON_TODAY,
        planned_for=job.planned_for,
        caption_source=job.caption_source.value if job.caption_source else None,
        products_chosen_by=job.products_chosen_by.value if job.products_chosen_by else None,
        ai_label=(
            job.ai_generated if job.ai_generated is not None else job.social_account.ai_content
        ),
        ai_label_from="page" if job.ai_generated is None else "person",
        publication=publishing_service.job_summary(job, thumbnail_url_prefix=thumbnail_url_prefix),
        caption=job.caption,
        hashtags=list(job.hashtags or []),
        affiliate_url=first.url if first is not None else None,
        product_id=product.id if product is not None else None,
        product_name=product.name if product is not None else None,
        pending=job.status in PENDING,
    )


def board(
    session: Session,
    settings: Settings,
    organization: Organization,
    *,
    day: date | None,
    thumbnail_url_prefix: str,
    days: int | None = None,
) -> TodayBoard:
    tz = planner.organization_zone(organization)
    day = day or datetime.now(tz).date()
    days = max(1, min(days or organization.plan_horizon_days or 1, 14))
    jobs = publishing_service.autopilot_jobs(session, organization.id, day, days)
    with media_usage.prefetched(session, [job.media_asset_id for job in jobs]):
        cards = [_card(job, thumbnail_url_prefix=thumbnail_url_prefix) for job in jobs]
    pages = [
        TodayPage(
            social_account_id=a.id,
            page_name=a.display_name,
            auto_approve=a.auto_approve,
            daily_post_limit=a.daily_post_limit,
            posting_window_start_hour=a.posting_window_start_hour,
            posting_window_end_hour=a.posting_window_end_hour,
            usable=a.is_connected and a.can_publish,
        )
        for a in accounts_service.list_accounts_with_routing(session, organization.id)
        if a.autopilot_enabled
    ]
    statuses = [job.status for job in jobs]
    counts = TodayCounts(
        to_review=sum(s in PENDING for s in statuses),
        approved=sum(s in APPROVED for s in statuses),
        published=sum(s == PublicationStatus.PUBLISHED for s in statuses),
        skipped=sum(s == PublicationStatus.CANCELLED for s in statuses),
        problems=sum(s in PROBLEMS for s in statuses),
        link_tasks=len(link_delivery.work_queue(session, organization.id)),
    )
    switches = automation.switches(settings, organization)
    return TodayBoard(
        day=day,
        days=days,
        timezone=tz.key,
        daily_plan_enabled=switches.daily_plan,
        plan_hour=switches.daily_plan_hour,
        live_publishing_enabled=switches.live_publishing,
        comment_automation_enabled=switches.comment_automation,
        ai_captions_enabled=planner.ai_captions_on(settings, organization),
        counts=counts,
        pages=pages,
        cards=cards,
    )


def _next_free_time(
    session: Session,
    organization: Organization,
    job: PublicationJob,
    *,
    earliest: datetime,
    min_gap: timedelta,
    start: datetime | None = None,
) -> datetime:
    """`start` (default: the planned time) if still ahead, otherwise the first free time later
    that day."""
    tz = planner.organization_zone(organization)
    account = job.social_account
    base = start if start is not None else job.scheduled_at
    when = base if base and base >= earliest else earliest
    local_day = when.astimezone(tz).date()
    _, window_end = planner.local_day_bounds(
        local_day, tz, account.posting_window_start_hour, account.posting_window_end_hour
    )
    while when < window_end:
        conflicts = publishing_service.find_conflicts(
            session,
            organization.id,
            account_id=job.social_account_id,
            when=when,
            gap=min_gap,
            exclude_id=job.id,
        )
        if not conflicts:
            return when
        when = max(c.scheduled_at for c in conflicts if c.scheduled_at) + min_gap
    raise TodayError(
        "No free time left in this Page's posting window today; move the post to another day",
        details={"window_end": window_end.isoformat()},
    )


def approve_all(
    session: Session,
    settings: Settings,
    organization: Organization,
    items: list[ApproveItem],
    *,
    identity: Identity,
    now: datetime | None = None,
) -> list[ApproveResult]:
    min_gap = timedelta(minutes=settings.publication_min_gap_minutes)
    earliest = (now or datetime.now(planner.organization_zone(organization))) + APPROVAL_LEAD
    results: list[ApproveResult] = []
    for item in items:
        try:
            with session.begin_nested():
                job = publishing_service.get_job(session, organization.id, item.id)
                if job.planned_by != PlannedBy.AUTOPILOT:
                    raise TodayError("Only posts planned by autopilot are approved here")
                if job.version != item.version:
                    raise TodayError("This post changed since the page loaded; reload and check it")
                if job.status not in PENDING:
                    raise TodayError(f"This post is already {job.status.value}")
                version = job.version
                if job.status == PublicationStatus.DRAFT:
                    job = publishing_service.submit(
                        session,
                        organization.id,
                        job.id,
                        version=version,
                        note=None,
                        identity=identity,
                    )
                job = publishing_service.approve(
                    session,
                    organization.id,
                    job.id,
                    version=job.version,
                    note="approved on Today",
                    identity=identity,
                )
                when = _next_free_time(
                    session, organization, job, earliest=earliest, min_gap=min_gap
                )
                job = publishing_service.schedule(
                    session,
                    organization.id,
                    job.id,
                    ScheduleRequest(version=job.version, scheduled_at=when),
                    identity=identity,
                    min_gap=min_gap,
                )
            results.append(
                ApproveResult(
                    id=item.id, ok=True, status=job.status.value, scheduled_at=job.scheduled_at
                )
            )
        except AppError as exc:
            results.append(ApproveResult(id=item.id, ok=False, error=exc.message))
    return results


def move(
    session: Session,
    settings: Settings,
    organization: Organization,
    job_id: uuid.UUID,
    *,
    version: int,
    when: datetime,
    identity: Identity,
) -> PublicationJob:
    job = publishing_service.get_job(session, organization.id, job_id)
    if job.planned_by != PlannedBy.AUTOPILOT:
        raise TodayError("Only posts planned by autopilot are moved here")
    job = publishing_service.set_proposed_time(
        session,
        organization.id,
        job_id,
        version=version,
        when=when,
        min_gap=timedelta(minutes=settings.publication_min_gap_minutes),
        identity=identity,
    )
    return _on_its_day(job, organization)


def _on_its_day(job: PublicationJob, organization: Organization) -> PublicationJob:
    """A post a person moved to another day is shown on Today under that day."""
    if job.scheduled_at is not None:
        job.planned_for = job.scheduled_at.astimezone(
            planner.organization_zone(organization)
        ).date()
    return job


def card_for(
    session: Session, organization: Organization, job_id: uuid.UUID, *, thumbnail_url_prefix: str
) -> TodayCard:
    job = publishing_service.get_job(session, organization.id, job_id)
    return _card(job, thumbnail_url_prefix=thumbnail_url_prefix)


def edit(
    session: Session,
    settings: Settings,
    organization: Organization,
    job_id: uuid.UUID,
    body: TodayEdit,
    *,
    identity: Identity,
    can_approve: bool,
    now: datetime | None = None,
) -> PublicationJob:
    """Save caption, products (their affiliate links) and time; keep or give approval.

    An approved post that is edited goes back through submit → approve → schedule in the same
    transaction, so it never sits unapproved; that needs the approve permission.
    """
    job = publishing_service.get_job(session, organization.id, job_id)
    if job.planned_by != PlannedBy.AUTOPILOT:
        raise TodayError("Only posts planned by autopilot are edited here")
    if job.version != body.version:
        raise TodayError("This post changed since the page loaded; reload and check it")
    if job.status not in EDITABLE_ON_TODAY:
        raise TodayError(f"This post is already {job.status.value} and can no longer be edited")
    was_approved = job.status not in PENDING
    if (was_approved or body.approve) and not can_approve:
        raise TodayError("Only admins can approve posts or edit approved ones")
    min_gap = timedelta(minutes=settings.publication_min_gap_minutes)
    tz = planner.organization_zone(organization)
    earliest = (now or datetime.now(tz)) + APPROVAL_LEAD
    when = body.scheduled_at or job.scheduled_at

    content: dict = {}
    products_changed = False
    if body.caption is not None and (body.caption.strip() or None) != (job.caption or None):
        content["caption"] = body.caption
    if body.product_ids is not None:
        link_ids = []
        for product_id in dict.fromkeys(body.product_ids):
            product = products_service.get_product(session, organization.id, product_id)
            if not (product.affiliate_url or "").strip():
                raise TodayError(f"{product.name} has no affiliate link")
            link = content_service.ensure_product_link(
                session, organization.id, product, actor=identity.label
            )
            if link is not None:
                link_ids.append(link.id)
        current = [pl.affiliate_link_id for pl in sorted(job.links, key=lambda pl: pl.position)]
        if link_ids != current:
            content["link_ids"] = link_ids
            products_changed = True
    if content:
        job = publishing_service.update_content(
            session,
            organization.id,
            job.id,
            PublicationContentUpdate(version=job.version, **content),
            identity=identity,
        )
        if products_changed:
            job.products_chosen_by = ProductsChosenBy.HUMAN  # a person chose them now
            session.flush()  # the steps below re-read the row

    if body.ai_generated is not None:
        job.ai_generated = body.ai_generated
        session.flush()

    if was_approved or body.approve:
        if job.status == PublicationStatus.DRAFT:
            job = publishing_service.submit(
                session, organization.id, job.id, version=job.version, note=None, identity=identity
            )
        if job.status in PENDING:
            job = publishing_service.approve(
                session,
                organization.id,
                job.id,
                version=job.version,
                note="edited on Today" if was_approved else "approved on Today",
                identity=identity,
            )
        if when is None or when < earliest or body.scheduled_at is None:
            when = _next_free_time(
                session, organization, job, earliest=earliest, min_gap=min_gap, start=when
            )
        if job.status != PublicationStatus.SCHEDULED or job.scheduled_at != when:
            job = publishing_service.schedule(
                session,
                organization.id,
                job.id,
                ScheduleRequest(version=job.version, scheduled_at=when),
                identity=identity,
                min_gap=min_gap,
            )
    elif body.scheduled_at is not None and body.scheduled_at != job.scheduled_at:
        job = publishing_service.set_proposed_time(
            session,
            organization.id,
            job.id,
            version=job.version,
            when=body.scheduled_at,
            min_gap=min_gap,
            identity=identity,
        )
    return _on_its_day(job, organization)
