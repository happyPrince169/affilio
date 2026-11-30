"""Exceptions (R1.4): one list of everything that needs a person, most urgent first.

Read-only. Each item says what is wrong, where, since when, and where to fix it; the fixing
happens on the existing screens (link tasks, the publication, Accounts, Today).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy.orm import Session

from affilio.core.config import Settings
from affilio.core.enums import (
    LinkExceptionKind,
    Platform,
    PublicationStatus,
    SocialAccountSource,
)
from affilio.modules.accounts import service as accounts_service
from affilio.modules.autopilot.schemas import ExceptionCounts, ExceptionItem, ExceptionList
from affilio.modules.identity.models import Organization
from affilio.modules.media import exports as media_exports
from affilio.modules.publishing import link_delivery
from affilio.modules.publishing import service as publishing_service

SEVERITY_ORDER = {"critical": 0, "warning": 1, "info": 2}

LINK_TITLES = {
    LinkExceptionKind.LINK_INCOMPLETE: "Affiliate link not delivered",
    LinkExceptionKind.PERMISSION_FAILURE: "Comment permission problem",
    LinkExceptionKind.UNSUPPORTED_TARGET: "Facebook refused the comment target",
    LinkExceptionKind.RECONCILIATION_REQUIRED: "Comment outcome uncertain",
}


def _link_items(session: Session, organization: Organization) -> list[ExceptionItem]:
    items = []
    for d in link_delivery.work_queue(session, organization.id):
        kind = d.exception_kind
        critical = kind == LinkExceptionKind.RECONCILIATION_REQUIRED
        items.append(
            ExceptionItem(
                kind="link",
                severity="critical" if critical else "warning",
                title=LINK_TITLES.get(kind, "Link automation stalled")
                if kind
                else "Link automation stalled",
                detail=d.failure_reason or "The comment was not confirmed in time.",
                page_name=d.page_name,
                since=d.exception_opened_at or d.reel_published_at,
                due_at=d.sla_due_at,
                href="/distribution/link-tasks",
                ref_id=d.id,
            )
        )
    return items


def _publication_items(
    session: Session, organization: Organization, now: datetime
) -> list[ExceptionItem]:
    items = []
    for job in publishing_service.attention_jobs(session, organization.id, now=now):
        page = job.social_account.display_name
        if job.status == PublicationStatus.NEEDS_RECONCILIATION:
            item = (
                "critical",
                "Publication outcome uncertain",
                "It may or may not be on Facebook. Check the Page before anything else.",
            )
        elif job.status == PublicationStatus.FAILED:
            item = ("warning", "Publication failed", job.last_error or "The attempt failed.")
        elif job.status == PublicationStatus.SCHEDULED:
            item = (
                "warning",
                "Missed schedule held for review",
                "Its time passed while publishing was down; release or reschedule it.",
            )
        else:
            item = (
                "info",
                "Planned post still waiting for approval",
                "Its planned time has passed. Approve it on Today to move it to the next "
                "free time, or skip it.",
            )
        severity, title, detail = item
        items.append(
            ExceptionItem(
                kind="approval" if severity == "info" else "publication",
                severity=severity,
                title=title,
                detail=f"{job.title or job.media_asset.title}: {detail}",
                page_name=page,
                since=job.scheduled_at if severity == "info" else job.status_changed_at,
                due_at=None,
                href="/today" if severity == "info" else f"/distribution/publications/{job.id}",
                ref_id=job.id,
            )
        )
    return items


def _page_items(session: Session, organization: Organization) -> list[ExceptionItem]:
    items = []
    for a in accounts_service.list_accounts_with_routing(session, organization.id):
        if a.platform != Platform.FACEBOOK:
            continue
        if a.disconnect_reason and a.source == SocialAccountSource.OAUTH:
            items.append(
                ExceptionItem(
                    kind="page",
                    severity="critical",
                    title="Page disconnected",
                    detail=f"Reason: {a.disconnect_reason.replace('_', ' ')}. Reconnect it.",
                    page_name=a.display_name,
                    since=a.last_verified_at,
                    due_at=None,
                    href="/accounts",
                    ref_id=a.id,
                )
            )
        elif a.autopilot_enabled and not (a.is_connected and a.can_publish):
            items.append(
                ExceptionItem(
                    kind="page",
                    severity="warning",
                    title="Autopilot Page cannot publish",
                    detail=f"Permission status: {a.permission_status.replace('_', ' ')}.",
                    page_name=a.display_name,
                    since=None,
                    due_at=None,
                    href="/accounts",
                    ref_id=a.id,
                )
            )
    return items


STUCK_EXPORT_AFTER = timedelta(minutes=30)


def _export_items(session: Session, organization: Organization) -> list[ExceptionItem]:
    count, oldest = media_exports.stuck_exports(
        session, organization.id, older_than=STUCK_EXPORT_AFTER
    )
    if not count:
        return []
    return [
        ExceptionItem(
            kind="page",
            severity="critical",
            title="Videos are not being converted for Facebook",
            detail=(
                f"{count} video(s) have waited more than 30 minutes for conversion and nothing "
                "is converting. Check that the exporter runs on the NAS "
                "(COMPOSE_PROFILES=exports). Posts wait for their video, then fail."
            ),
            page_name=None,
            since=oldest,
            due_at=None,
            href="/content",
            ref_id=organization.id,
        )
    ]


def collect(
    session: Session,
    settings: Settings,
    organization: Organization,
    *,
    now: datetime | None = None,
) -> ExceptionList:
    now = now or datetime.now(UTC)
    items = [
        *_link_items(session, organization),
        *_publication_items(session, organization, now),
        *_page_items(session, organization),
        *_export_items(session, organization),
    ]
    for item in items:
        item.overdue = bool(item.due_at and item.due_at < now)
    far_past = datetime.min.replace(tzinfo=UTC)
    items.sort(key=lambda i: (SEVERITY_ORDER[i.severity], not i.overdue, i.since or far_past))
    return ExceptionList(
        items=items,
        counts=ExceptionCounts(
            critical=sum(i.severity == "critical" for i in items),
            warning=sum(i.severity == "warning" for i in items),
            info=sum(i.severity == "info" for i in items),
        ),
        notifications_enabled=False,
    )
