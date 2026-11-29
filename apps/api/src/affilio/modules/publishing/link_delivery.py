"""Affiliate link delivery for published Reels (D2.1).

Publish Reel -> post the affiliate comment -> read it back -> record the delivery status.

Rules this module enforces (docs/distribution/D2.1-technical-design.md):

- A published Reel is not a delivered link. `link_status` moves on its own and reaches
  `posted` only on evidence: the Page's own comment containing the exact link read back from
  the provider, or an operator's confirmation (labelled `operator_reported`).
- The comment request is persisted as `intent` and committed before it is sent.
- A request with an unknown outcome is never resent blindly. It is reconciled by reading the
  comments; one further send is allowed only after the read-backs found nothing, and a second
  unknown outcome goes to an operator.
- The link is never moved to another placement. The only fallback is `link_incomplete`.
- Meta offers no idempotency key for comments, so exactly-once delivery is not promised.
- Pinning has no documented API: `pin_status` resolves to `unsupported` and nothing is sent.

Everything here is inert unless `META_COMMENT_AUTOMATION_ENABLED=true`.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import structlog
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from affilio.core.audit import record_audit
from affilio.core.config import Settings
from affilio.core.enums import (
    CommentRequestStatus,
    CommentTargetStrategy,
    CommentVerification,
    CredentialKind,
    LinkDeliveryStatus,
    LinkExceptionKind,
    LinkPlacement,
    PinStatus,
    PlannedBy,
    Platform,
)
from affilio.core.redaction import redact_message
from affilio.modules.accounts import permissions, vault
from affilio.modules.accounts.crypto import CredentialUndecryptableError, CredentialVaultError
from affilio.modules.accounts.models import SocialAccount
from affilio.modules.accounts.providers import get_provider
from affilio.modules.accounts.providers.base import (
    CommentInfo,
    MetaProvider,
    ProviderError,
    ProviderUnavailableError,
    RateLimitedError,
    TokenInvalidError,
)
from affilio.modules.identity import automation
from affilio.modules.identity.models import Organization
from affilio.modules.publishing.errors import (
    CommentAutomationDisabledError,
    LinkDeliveryBusyError,
    LinkDeliveryNotFoundError,
    LinkDeliveryStateError,
)
from affilio.modules.publishing.models import (
    PublicationJob,
    PublicationLinkDelivery,
    PublicationUpload,
)
from affilio.modules.publishing.schemas import LinkDeliveryResponse, LinkWorkQueue

log = structlog.get_logger("affilio.publisher.link_delivery")

S = LinkDeliveryStatus
R = CommentRequestStatus
K = LinkExceptionKind

# Graph error codes (docs/distribution/D2.0-meta-api-capability-audit.md). 283 is the read
# permission error named on the comments edge; 368 is a policy or abuse block.
PERMISSION_CODES = frozenset(range(200, 300)) | {10}
UNSUPPORTED_TARGET_CODES = frozenset({100})
POLICY_BLOCK_CODE = 368
# Failures an operator retry cannot fix (the plan is frozen, or Meta blocked the Page).
NON_RETRYABLE_CODES = frozenset({"missing_affiliate_link", "policy_blocked"})
MAX_READ_RETRIES = 5


def _now() -> datetime:
    return datetime.now(UTC)


class _StopError(Exception):
    """Automation cannot finish: open an operator task."""

    def __init__(self, kind: LinkExceptionKind, code: str, reason: str) -> None:
        super().__init__(reason)
        self.kind, self.code, self.reason = kind, code, reason


class _LaterError(Exception):
    """Transient condition before any send (or during a read): try again after `delay`."""

    def __init__(self, code: str, reason: str, *, delay: float) -> None:
        super().__init__(reason)
        self.code, self.reason, self.delay = code, reason, delay


# ============================================================================ the frozen plan


def effective_settings(job: PublicationJob) -> tuple[LinkPlacement, bool]:
    """The Page's defaults, unless the publication overrides them."""
    account = job.social_account
    placement = job.link_placement or account.link_placement
    pin = job.pin_if_supported if job.pin_if_supported is not None else account.pin_if_supported
    return LinkPlacement(placement), bool(pin)


def expected_comment(cta: str | None, url: str) -> str:
    cta = (cta or "").strip()
    return f"{cta}\n{url}" if cta else url


# R1.9: one comment per affiliate link, at most this many per publication. More comments from
# the Page on its own Reel within minutes look like spam, so the list is capped and spaced.
MAX_LINK_COMMENTS = 5


def _product_ref(product) -> dict[str, Any] | None:
    if product is None:
        return None
    return {
        "id": str(product.id),
        "name": product.name,
        "platform": product.platform.value,
        "platform_product_id": product.platform_product_id,
    }


def comment_text(cta: str | None, url: str, *, product_name: str | None, several: bool) -> str:
    """What one link's comment says. A single link keeps the CTA rule (CTA + link, or the link
    alone); with several links each comment names its product so they can be told apart."""
    if not several:
        return expected_comment(cta, url)
    label = (product_name or "").strip() or (cta or "").strip()
    return f"{label}\n{url}" if label else url


def build_plan(job: PublicationJob) -> dict[str, Any] | None:
    """The link-delivery plan frozen into the approval snapshot. Facebook only.

    R1.9: every attached affiliate link (distinct URLs, in order, at most `MAX_LINK_COMMENTS`)
    gets its own comment, listed under `links`; the top-level fields describe the first one, as
    before. A publication without a link still gets a plan, so the missing link surfaces as an
    operator task instead of passing silently, unless autopilot planned it without one.
    """
    if job.platform != Platform.FACEBOOK:
        return None
    links = sorted(job.links, key=lambda item: item.position)
    if not links and job.planned_by == PlannedBy.AUTOPILOT:
        # R1.8: autopilot planned it without a link on purpose (the link is optional): there is
        # nothing to deliver, so no task for an operator either.
        return None
    placement, pin = effective_settings(job)
    distinct: list = []
    seen: set[str] = set()
    for item in links:
        link = item.affiliate_link
        if link is None or link.url in seen:
            continue
        seen.add(link.url)
        distinct.append(link)
    distinct = distinct[:MAX_LINK_COMMENTS]
    several = len(distinct) > 1
    entries = [
        {
            "affiliate_link_id": str(link.id),
            "affiliate_url": link.url,
            "expected_comment": comment_text(
                job.cta,
                link.url,
                product_name=link.product.name if link.product is not None else None,
                several=several,
            ),
            "product": _product_ref(link.product),
        }
        for link in distinct
    ]
    first = entries[0] if entries else {}
    account = job.social_account
    return {
        "placement": placement.value,
        "pin_if_supported": pin,
        "fallback": "link_incomplete",
        "affiliate_link_id": first.get("affiliate_link_id"),
        "affiliate_url": first.get("affiliate_url"),
        "expected_comment": first.get("expected_comment"),
        "product": first.get("product"),
        "links": entries,
        "target": {
            "social_account_id": str(account.id),
            "page_external_id": account.external_account_id,
            "page_name": account.display_name,
        },
    }


def caption_includes_links(settings: Settings, job: PublicationJob) -> bool:
    """Whether the Reel description must carry the link (placement `caption` or `both`)."""
    if not automation.comment_automation_on(settings, job):
        return False
    snapshot = job.approved_snapshot
    plan = snapshot.link_delivery if snapshot is not None else None
    return bool(plan) and plan.get("placement") in (
        LinkPlacement.CAPTION.value,
        LinkPlacement.BOTH.value,
    )


# ============================================================================ opening


def open_for_published(
    session: Session, settings: Settings, *, job: PublicationJob, upload: PublicationUpload
) -> PublicationLinkDelivery | None:
    """Create the delivery rows once the provider confirmed the Reel: one per affiliate link
    (R1.9), each with its own comment, spaced by `LINK_COMMENT_GAP_SECONDS`. Idempotent per
    job; returns the first link's delivery.

    Returns None when the feature is off or the approved snapshot carries no plan (approved
    before D2.1, or not a Facebook publication): such publications are left exactly as before.
    """
    if not automation.comment_automation_on(settings, job):
        return None
    snapshot = job.approved_snapshot
    plan = snapshot.link_delivery if snapshot is not None else None
    if not plan:
        return None
    existing = for_job(session, job.id)
    if existing is not None:
        return existing
    now = upload.published_at or _now()
    placement = LinkPlacement(plan["placement"])
    pin = bool(plan.get("pin_if_supported"))
    target = plan.get("target") or {}
    post_id = upload.external_post_id
    if post_id and post_id.startswith("video:"):
        post_id = None  # the engine's placeholder, not a provider post id
    # Plans approved before R1.9 carry one link at the top level.
    entries = plan.get("links") or [
        {
            "affiliate_link_id": plan.get("affiliate_link_id"),
            "affiliate_url": plan.get("affiliate_url"),
            "expected_comment": plan.get("expected_comment"),
            "product": plan.get("product"),
        }
    ]
    deliveries: list[PublicationLinkDelivery] = []
    for position, entry in enumerate(entries):
        product = entry.get("product") or None
        # Spaced out so the Page does not fire several comments at once (R1.9).
        start = _now() + timedelta(seconds=settings.link_comment_gap_seconds * position)
        delivery = PublicationLinkDelivery(
            id=uuid.uuid4(),
            organization_id=job.organization_id,
            job_id=job.id,
            social_account_id=job.social_account_id,
            snapshot_id=snapshot.id,
            position=position,
            is_mock=upload.is_mock,
            placement=placement,
            pin_if_supported=pin and position == 0,
            product_id=uuid.UUID(product["id"]) if product and product.get("id") else None,
            product=product,
            affiliate_link_id=(
                uuid.UUID(entry["affiliate_link_id"]) if entry.get("affiliate_link_id") else None
            ),
            affiliate_url=entry.get("affiliate_url"),
            expected_comment=entry.get("expected_comment"),
            page_external_id=target.get("page_external_id"),
            page_name=target.get("page_name"),
            reel_video_id=upload.provider_video_id,
            reel_post_id=post_id,
            reel_url=upload.external_post_url,
            reel_published_at=now,
            link_status=S.PENDING,
            request_status=R.NOT_SENT,
            verification=CommentVerification.NOT_VERIFIED,
            pin_status=(
                PinStatus.PENDING
                if pin and position == 0 and placement != LinkPlacement.CAPTION
                else PinStatus.NOT_REQUIRED
            ),
            evidence={},
            automation_deadline_at=start
            + timedelta(seconds=settings.link_automation_budget_seconds),
            next_action_at=start,
        )
        session.add(delivery)
        session.flush()
        _audit(
            session,
            delivery,
            "link_delivery.opened",
            {"placement": placement.value, "position": position, "of": len(entries)},
        )
        if not delivery.affiliate_url:
            _open_exception(
                session,
                settings,
                delivery,
                _StopError(
                    K.LINK_INCOMPLETE,
                    "missing_affiliate_link",
                    "The approved publication has no affiliate link attached",
                ),
            )
        deliveries.append(delivery)
    return deliveries[0] if deliveries else None


# ============================================================================ helpers


def _audit(
    session: Session,
    delivery: PublicationLinkDelivery,
    action: str,
    data: dict[str, Any] | None = None,
    *,
    identity: Any = None,
) -> None:
    record_audit(
        session,
        organization_id=delivery.organization_id,
        identity=identity,
        action=action,
        entity_type="publication_link_delivery",
        entity_id=delivery.id,
        data={"job_id": str(delivery.job_id), "mock": delivery.is_mock, **(data or {})},
    )


def _note(delivery: PublicationLinkDelivery, key: str, value: Any) -> None:
    delivery.evidence = {**(delivery.evidence or {}), key: value}


def _append(delivery: PublicationLinkDelivery, key: str, value: Any) -> None:
    items = list((delivery.evidence or {}).get(key) or [])
    items.append(value)
    _note(delivery, key, items[-20:])


def _uncertain(delivery: PublicationLinkDelivery) -> bool:
    """A comment may exist at the provider that AFFILIO has not been able to read."""
    return delivery.request_status in (R.INTENT, R.UNKNOWN, R.CONFIRMED)


def _open_exception(
    session: Session, settings: Settings, delivery: PublicationLinkDelivery, stop: _StopError
) -> None:
    now = _now()
    # Uncertainty outranks every other reason: the operator must look before anything is sent.
    kind = K.RECONCILIATION_REQUIRED if _uncertain(delivery) else stop.kind
    delivery.link_status = S.LINK_INCOMPLETE
    delivery.exception_kind = kind
    delivery.failure_code = stop.code[:64]
    delivery.failure_reason = redact_message(stop.reason, limit=2000)
    delivery.exception_opened_at = now
    delivery.sla_due_at = now + timedelta(seconds=settings.link_task_sla_seconds)
    delivery.resolved_at = None
    delivery.resolved_by_label = None
    delivery.lease_owner = None
    delivery.lease_expires_at = None
    _audit(
        session,
        delivery,
        "link_delivery.exception_opened",
        {"kind": kind.value, "code": delivery.failure_code, "sends": delivery.send_count},
    )
    log.warning(
        "link_delivery.exception",
        delivery_id=str(delivery.id),
        kind=kind.value,
        code=delivery.failure_code,
    )


def _posted(
    session: Session,
    delivery: PublicationLinkDelivery,
    *,
    verification: CommentVerification,
    comment: CommentInfo | None = None,
    pinning_supported: bool = False,
    identity: Any = None,
    note: str | None = None,
) -> None:
    now = _now()
    was_exception = delivery.link_status == S.LINK_INCOMPLETE
    delivery.link_status = S.POSTED
    delivery.verification = verification
    delivery.verified_at = now
    if comment is not None:
        delivery.comment_id = comment.id
        delivery.comment_url = comment.permalink_url or delivery.comment_url
        delivery.request_status = R.CONFIRMED
        _note(
            delivery,
            "read_back",
            {
                "comment_id": comment.id,
                "from_id": comment.from_id,
                "message": comment.message[:500],
                "created_time": comment.created_time,
                "read_at": now.isoformat(),
            },
        )
    if delivery.posted_at is None:
        delivery.posted_at = now
    if delivery.pin_status == PinStatus.PENDING and not pinning_supported:
        # No documented pin endpoint: recorded, never attempted, no task created.
        delivery.pin_status = PinStatus.UNSUPPORTED
    if was_exception or identity is not None:
        delivery.resolved_at = now
        delivery.resolved_by_label = identity.label[:255] if identity is not None else "publisher"
        delivery.resolution_note = note
    delivery.lease_owner = None
    delivery.lease_expires_at = None
    _audit(
        session,
        delivery,
        "link_delivery.posted",
        {"verification": verification.value, "comment_id": delivery.comment_id},
        identity=identity,
    )


def _page_token(session: Session, settings: Settings, delivery: PublicationLinkDelivery) -> str:
    account: SocialAccount = delivery.social_account
    if account.connection is None or not account.external_account_id:
        raise _StopError(K.PERMISSION_FAILURE, "account_not_connected", "The Page is not connected")
    credential = vault.active_credential(
        session,
        connection=account.connection,
        subject=account.external_account_id,
        kind=CredentialKind.META_PAGE,
    )
    if credential is None:
        raise _StopError(K.PERMISSION_FAILURE, "credential_missing", "No active Page credential")
    try:
        return vault.open_token(vault.ensure_vault(settings), credential)
    except (CredentialVaultError, CredentialUndecryptableError) as exc:
        raise _StopError(K.PERMISSION_FAILURE, "credential_unavailable", exc.message) from exc


# Comment permission verdicts -> (failure code, operator-facing reason). Nothing is sent when
# any of these applies; the Reel itself is unaffected (publishing has its own requirements).
_COMMENT_REFUSALS = {
    permissions.COMMENT_NOT_CONNECTED: (
        "account_not_connected",
        "The Page is not connected",
    ),
    permissions.COMMENT_MISSING_SCOPES: (
        "permission_missing",
        "The Page connection lacks {scopes}; reconnect the Page and grant this permission",
    ),
    permissions.COMMENT_TASKS_UNKNOWN: (
        "page_tasks_unknown",
        "AFFILIO does not know this Page's tasks; reconnect the Page so they are recorded",
    ),
    permissions.COMMENT_MISSING_MODERATE: (
        "moderate_task_missing",
        "The person who connected this Page lacks the MODERATE task on it; grant it in the "
        "Page's settings, then reconnect",
    ),
}


def _require_comment_permission(settings: Settings, delivery: PublicationLinkDelivery) -> None:
    verdict = permissions.comment_permission(settings, delivery.social_account)
    if verdict.ok:
        return
    code, reason = _COMMENT_REFUSALS[verdict.status]
    raise _StopError(
        K.PERMISSION_FAILURE, code, reason.format(scopes=", ".join(verdict.missing_scopes))
    )


def _resolve_target(settings: Settings, delivery: PublicationLinkDelivery) -> None:
    """Pick the object id by the configured strategy. No fallback between the two: whether
    a Reel accepts comments by video id or by post id is not verified live."""
    strategy = CommentTargetStrategy(settings.meta_comment_target_strategy)
    object_id = (
        delivery.reel_video_id
        if strategy == CommentTargetStrategy.VIDEO_ID
        else delivery.reel_post_id
    )
    if not object_id:
        raise _StopError(
            K.UNSUPPORTED_TARGET,
            "target_id_unavailable",
            f"The provider returned no {strategy.value} for this Reel",
        )
    delivery.target_strategy = strategy
    delivery.target_object_id = object_id


def _stop_for_error(exc: ProviderError) -> _StopError:
    """An explicit provider error: nothing was created."""
    code = exc.provider_code
    if isinstance(exc, TokenInvalidError):
        return _StopError(K.PERMISSION_FAILURE, "token_invalid", exc.message)
    if code == POLICY_BLOCK_CODE:
        return _StopError(K.LINK_INCOMPLETE, "policy_blocked", exc.message)
    if code in PERMISSION_CODES:
        return _StopError(K.PERMISSION_FAILURE, "permission_denied", exc.message)
    if code in UNSUPPORTED_TARGET_CODES:
        return _StopError(K.UNSUPPORTED_TARGET, "unsupported_target", exc.message)
    return _StopError(K.LINK_INCOMPLETE, f"provider_{code or 'error'}", exc.message)


def _read(settings: Settings, delivery: PublicationLinkDelivery, fn, **kwargs: Any):
    """A read call. Transient failures come back later; explicit errors stop."""
    try:
        return fn(**kwargs)
    except RateLimitedError as exc:
        delay = float(exc.retry_after_seconds or settings.publisher_backoff_max_seconds)
        raise _LaterError("rate_limited", exc.message, delay=delay) from exc
    except ProviderUnavailableError as exc:
        raise _LaterError(
            "provider_unavailable", exc.message, delay=settings.publisher_backoff_base_seconds
        ) from exc
    except ProviderError as exc:
        if exc.is_transient:
            raise _LaterError(
                "provider_error", exc.message, delay=settings.publisher_backoff_base_seconds
            ) from exc
        raise _stop_for_error(exc) from exc


def find_own_comment(
    delivery: PublicationLinkDelivery, comments: list[CommentInfo]
) -> tuple[CommentInfo | None, list[str]]:
    """The Page's own comment carrying the exact link, and the ids of any further matches.

    A comment is the Page's when its id is the one the provider returned, or when its author
    is the Page and its message contains the link. An author-less comment is never adopted
    on the link alone: anyone can paste a link.
    """
    url = delivery.affiliate_url or ""
    matches = [
        c
        for c in comments
        if (delivery.comment_id and c.id == delivery.comment_id)
        or (
            url
            and c.from_id is not None
            and c.from_id == delivery.page_external_id
            and url in c.message
        )
    ]
    if not matches:
        return None, []
    by_id = [c for c in matches if delivery.comment_id and c.id == delivery.comment_id]
    chosen = by_id[0] if by_id else matches[-1]  # listing is newest first: keep the oldest
    return chosen, [c.id for c in matches if c.id != chosen.id]


def _look(
    settings: Settings, delivery: PublicationLinkDelivery, provider: MetaProvider, token: str
) -> CommentInfo | None:
    comments = _read(
        settings,
        delivery,
        provider.list_comments,
        page_token=token,
        object_id=delivery.target_object_id,
    )
    found, duplicates = find_own_comment(delivery, comments)
    if duplicates:
        _note(delivery, "duplicate_comment_ids", duplicates)
    return found


# ============================================================================ the step


def claim_due(
    session: Session, *, worker_id: str, limit: int, lease_seconds: int
) -> list[uuid.UUID]:
    """Lease due deliveries. A leased row is skipped by other workers until the lease ends."""
    now = _now()
    stmt = (
        select(PublicationLinkDelivery)
        .where(
            PublicationLinkDelivery.link_status.in_([S.PENDING, S.POSTING]),
            PublicationLinkDelivery.next_action_at <= now,
            # Only organizations that turned comment automation on in Settings (R1.7).
            PublicationLinkDelivery.organization_id.in_(
                select(Organization.id).where(Organization.comment_automation_enabled.is_(True))
            ),
            (PublicationLinkDelivery.lease_expires_at.is_(None))
            | (PublicationLinkDelivery.lease_expires_at < now),
        )
        .order_by(PublicationLinkDelivery.next_action_at)
        .limit(limit)
        .with_for_update(skip_locked=True)
    )
    claimed: list[uuid.UUID] = []
    for delivery in session.scalars(stmt):
        delivery.lease_owner = worker_id
        delivery.lease_expires_at = now + timedelta(seconds=lease_seconds)
        claimed.append(delivery.id)
    session.flush()
    return claimed


def _load(session: Session, delivery_id: uuid.UUID) -> PublicationLinkDelivery | None:
    return session.scalar(
        select(PublicationLinkDelivery)
        .where(PublicationLinkDelivery.id == delivery_id)
        .options(
            selectinload(PublicationLinkDelivery.social_account).selectinload(
                SocialAccount.connection
            )
        )
        .with_for_update(of=PublicationLinkDelivery)
    )


def run_step(
    session: Session,
    settings: Settings,
    delivery_id: uuid.UUID,
    *,
    worker_id: str,
    provider: MetaProvider | None = None,
) -> LinkDeliveryStatus | None:
    """Advance one leased delivery by one step and commit. Returns the resulting status."""
    if not settings.meta_comment_automation_enabled:
        return None
    delivery = _load(session, delivery_id)
    if delivery is None or not delivery.is_open or delivery.lease_owner != worker_id:
        session.rollback()
        return None
    if not automation.comment_automation_on(settings, delivery):
        # Switched off in Settings after the claim: hand the row back untouched.
        delivery.lease_owner = None
        delivery.lease_expires_at = None
        session.commit()
        return None
    try:
        token = _page_token(session, settings, delivery)
        provider = provider or get_provider(settings)
        _advance(session, settings, delivery, provider, token, worker_id=worker_id)
    except _LaterError as later:
        delivery = _load(session, delivery_id) or delivery
        delivery.retry_count += 1
        _append(delivery, "transient", {"code": later.code, "at": _now().isoformat()})
        past_budget = _now() > delivery.automation_deadline_at
        if delivery.retry_count > MAX_READ_RETRIES or past_budget:
            _open_exception(
                session,
                settings,
                delivery,
                _StopError(
                    K.LINK_INCOMPLETE,
                    "automation_budget_exceeded" if past_budget else later.code,
                    later.reason,
                ),
            )
        else:
            delivery.next_action_at = _now() + timedelta(seconds=later.delay)
            delivery.lease_owner = None
            delivery.lease_expires_at = None
    except _StopError as stop:
        delivery = _load(session, delivery_id) or delivery
        _open_exception(session, settings, delivery, stop)
    status = delivery.link_status
    session.commit()
    return status


def _advance(
    session: Session,
    settings: Settings,
    delivery: PublicationLinkDelivery,
    provider: MetaProvider,
    token: str,
    *,
    worker_id: str,
) -> None:
    now = _now()

    # --- caption placement: read the published description back ---------------------------
    if delivery.placement in (LinkPlacement.CAPTION, LinkPlacement.BOTH) and (
        delivery.caption_verified is None
    ):
        if not delivery.affiliate_url:
            raise _StopError(K.LINK_INCOMPLETE, "missing_affiliate_link", "No affiliate link")
        description = _read(
            settings,
            delivery,
            provider.reel_description,
            page_token=token,
            video_id=delivery.reel_video_id,
        )
        delivery.caption_verified = bool(description) and delivery.affiliate_url in description
        _note(delivery, "caption_checked_at", now.isoformat())
    if delivery.placement == LinkPlacement.CAPTION:
        if not delivery.caption_verified:
            raise _StopError(
                K.LINK_INCOMPLETE,
                "caption_link_missing",
                "The published Reel description does not contain the affiliate link",
            )
        _posted(session, delivery, verification=CommentVerification.API_READ_BACK)
        return

    # --- comment placement ---------------------------------------------------------------
    if not delivery.affiliate_url or not delivery.expected_comment:
        raise _StopError(K.LINK_INCOMPLETE, "missing_affiliate_link", "No affiliate link")
    # Checked on every step, before any comment call: a permission revoked between steps stops
    # automation instead of producing an unauthorized request.
    _require_comment_permission(settings, delivery)
    if not delivery.target_object_id:
        _resolve_target(settings, delivery)

    if delivery.request_status == R.INTENT:
        # Claimed again while an intent is recorded: the worker died around the request.
        delivery.request_status = R.UNKNOWN
        _append(delivery, "notes", f"intent found without a response at {now.isoformat()}")

    if delivery.request_status in (R.NOT_SENT, R.REJECTED):
        _send(session, settings, delivery, provider, token, worker_id=worker_id)
        return

    # CONFIRMED or UNKNOWN: verify by reading back. Never by sending again.
    found = _look(settings, delivery, provider, token)
    if found is not None:
        _posted(
            session,
            delivery,
            verification=CommentVerification.API_READ_BACK,
            comment=found,
            pinning_supported=provider.supports_comment_pinning,
        )
        return
    delivery.verify_count += 1
    delays = settings.link_verify_delays_seconds
    past_budget = _now() > delivery.automation_deadline_at
    if delivery.verify_count < len(delays) and not past_budget:
        delivery.next_action_at = _now() + timedelta(seconds=delays[delivery.verify_count])
        delivery.lease_owner = None
        delivery.lease_expires_at = None
        return
    if delivery.request_status == R.CONFIRMED:
        raise _StopError(
            K.RECONCILIATION_REQUIRED,
            "comment_unverified",
            "The provider returned a comment id but the comment could not be read back",
        )
    if delivery.send_count < settings.link_max_comment_sends and not past_budget:
        # Every read-back found nothing: one more send is allowed, through read-first again.
        _append(delivery, "notes", f"no comment found after send {delivery.send_count}")
        delivery.request_status = R.NOT_SENT
        delivery.link_status = S.PENDING
        delivery.verify_count = 0
        delivery.next_action_at = _now()
        delivery.lease_owner = None
        delivery.lease_expires_at = None
        return
    raise _StopError(
        K.RECONCILIATION_REQUIRED,
        "comment_outcome_unknown",
        "The comment request may have been applied and could not be confirmed",
    )


def _send(
    session: Session,
    settings: Settings,
    delivery: PublicationLinkDelivery,
    provider: MetaProvider,
    token: str,
    *,
    worker_id: str,
) -> None:
    # 1. Read first: adopt an existing comment instead of creating a second one.
    found = _look(settings, delivery, provider, token)
    if found is not None:
        _posted(
            session,
            delivery,
            verification=CommentVerification.API_READ_BACK,
            comment=found,
            pinning_supported=provider.supports_comment_pinning,
        )
        return
    if _now() > delivery.automation_deadline_at:
        raise _StopError(
            K.LINK_INCOMPLETE,
            "automation_budget_exceeded",
            "The comment was not posted within the automation budget",
        )

    # 2. Persist the intent and commit before anything is sent.
    delivery_id = delivery.id
    delivery.link_status = S.POSTING
    delivery.request_status = R.INTENT
    delivery.intent_at = _now()
    delivery.send_count += 1
    delivery.verify_count = 0
    object_id, message = delivery.target_object_id, delivery.expected_comment
    _append(
        delivery,
        "sends",
        {"n": delivery.send_count, "object_id": object_id, "at": delivery.intent_at.isoformat()},
    )
    session.commit()

    # 3. Send once. The lease keeps other workers and operators away meanwhile.
    outcome: tuple[str, Any]
    try:
        result = provider.create_comment(page_token=token, object_id=object_id, message=message)
        outcome = ("confirmed", result)
    except RateLimitedError as exc:
        outcome = ("refused", exc)
    except ProviderUnavailableError as exc:
        outcome = ("unknown", exc)  # timeout, lost connection, 5xx: may have been applied
    except ProviderError as exc:
        outcome = ("unknown", exc) if exc.is_transient else ("rejected", exc)
    except Exception as exc:  # anything unexpected is treated as uncertain, never as "no"
        outcome = ("unknown", exc)

    # 4. Record the outcome.
    delivery = _load(session, delivery_id)
    if delivery is None or delivery.lease_owner != worker_id:
        session.rollback()
        return
    kind, value = outcome
    delays = settings.link_verify_delays_seconds
    first_check = _now() + timedelta(seconds=delays[0] if delays else 0)
    if kind == "confirmed":
        delivery.request_status = R.CONFIRMED
        delivery.comment_id = value.comment_id
        delivery.posted_at = _now()
        delivery.next_action_at = first_check
        _note(delivery, "create_response", {"comment_id": value.comment_id})
    elif kind == "unknown":
        delivery.request_status = R.UNKNOWN
        delivery.next_action_at = first_check
        _append(
            delivery,
            "notes",
            f"send {delivery.send_count} outcome unknown: {type(value).__name__}",
        )
    elif kind == "refused":
        # Throttled: an explicit refusal, so nothing was created. Wait, then read first again.
        delivery.request_status = R.NOT_SENT
        delivery.link_status = S.PENDING
        delivery.retry_count += 1
        if delivery.retry_count > MAX_READ_RETRIES:
            raise _StopError(K.LINK_INCOMPLETE, "rate_limited", value.message)
        delay = float(value.retry_after_seconds or settings.publisher_backoff_max_seconds)
        delivery.next_action_at = _now() + timedelta(seconds=delay)
        _append(delivery, "transient", {"code": "rate_limited", "at": _now().isoformat()})
    else:
        delivery.request_status = R.REJECTED
        _note(
            delivery,
            "create_error",
            {
                "provider_code": value.provider_code,
                "provider_subcode": value.provider_subcode,
                "trace_id": value.trace_id,
            },
        )
        raise _stop_for_error(value)
    delivery.lease_owner = None
    delivery.lease_expires_at = None


def run_due(session_factory, settings: Settings, *, worker_id: str, limit: int = 5) -> int:
    """Claim and advance due deliveries, one committed step each. Used by the publisher."""
    if not settings.meta_comment_automation_enabled:
        return 0
    with session_factory() as session:
        claimed = claim_due(
            session, worker_id=worker_id, limit=limit, lease_seconds=settings.link_lease_seconds
        )
        session.commit()
    for delivery_id in claimed:
        with session_factory() as session:
            try:
                run_step(session, settings, delivery_id, worker_id=worker_id)
            except Exception as exc:
                # The lease expires on its own; a recorded intent is then reconciled, not resent.
                session.rollback()
                log.error(
                    "link_delivery.step_failed", delivery_id=str(delivery_id), error=str(exc)[:300]
                )
    return len(claimed)


# ============================================================================ operator actions


@dataclass(frozen=True, slots=True)
class RetryEligibility:
    eligible: bool
    requires_confirmation: bool
    reason: str | None = None


def retry_eligibility(settings: Settings, delivery: PublicationLinkDelivery) -> RetryEligibility:
    if delivery.link_status != S.LINK_INCOMPLETE:
        return RetryEligibility(False, False, "Not waiting for an operator")
    if not automation.comment_automation_on(settings, delivery):
        return RetryEligibility(False, False, "Comment automation is switched off")
    if delivery.failure_code in NON_RETRYABLE_CODES:
        return RetryEligibility(False, False, "Automation cannot fix this; complete it manually")
    if delivery.exception_kind == K.RECONCILIATION_REQUIRED:
        return RetryEligibility(True, True, "Check the Reel first: a comment may already exist")
    return RetryEligibility(True, False)


def _locked(
    session: Session, organization_id: uuid.UUID, delivery_id: uuid.UUID
) -> PublicationLinkDelivery:
    delivery = _load(session, delivery_id)
    if delivery is None or delivery.organization_id != organization_id:
        raise LinkDeliveryNotFoundError("Link delivery not found")
    if delivery.lease_expires_at is not None and delivery.lease_expires_at > _now():
        raise LinkDeliveryBusyError("The publisher is working on this link right now")
    return delivery


def get(
    session: Session, organization_id: uuid.UUID, delivery_id: uuid.UUID
) -> PublicationLinkDelivery:
    delivery = session.get(PublicationLinkDelivery, delivery_id)
    if delivery is None or delivery.organization_id != organization_id:
        raise LinkDeliveryNotFoundError("Link delivery not found")
    return delivery


def for_job(session: Session, job_id: uuid.UUID) -> PublicationLinkDelivery | None:
    """The first link's delivery of a publication (see `all_for_job` for every link, R1.9)."""
    return session.scalar(
        select(PublicationLinkDelivery)
        .where(PublicationLinkDelivery.job_id == job_id)
        .order_by(PublicationLinkDelivery.position)
        .limit(1)
    )


def all_for_job(session: Session, job_id: uuid.UUID) -> list[PublicationLinkDelivery]:
    return list(
        session.scalars(
            select(PublicationLinkDelivery)
            .where(PublicationLinkDelivery.job_id == job_id)
            .order_by(PublicationLinkDelivery.position)
        )
    )


def work_queue(
    session: Session, organization_id: uuid.UUID, *, limit: int = 200
) -> list[PublicationLinkDelivery]:
    """Deliveries that need a person: open tasks, and automation stalled past its budget
    (for example because the publisher is down or the feature was switched off)."""
    now = _now()
    stmt = (
        select(PublicationLinkDelivery)
        .where(
            PublicationLinkDelivery.organization_id == organization_id,
            (PublicationLinkDelivery.link_status == S.LINK_INCOMPLETE)
            | (
                PublicationLinkDelivery.link_status.in_([S.PENDING, S.POSTING])
                & (PublicationLinkDelivery.automation_deadline_at < now)
            ),
        )
        .order_by(
            PublicationLinkDelivery.sla_due_at.asc().nulls_last(),
            PublicationLinkDelivery.reel_published_at,
        )
        .limit(limit)
    )
    return list(session.scalars(stmt))


def check(
    session: Session,
    settings: Settings,
    organization_id: uuid.UUID,
    delivery_id: uuid.UUID,
    *,
    identity: Any,
    provider: MetaProvider | None = None,
) -> PublicationLinkDelivery:
    """Read the comments now. Marks the link posted only if the Page's own comment is found;
    otherwise nothing changes. Sends nothing."""
    if not automation.for_organization_id(session, settings, organization_id).comment_automation:
        raise CommentAutomationDisabledError("Comment automation is switched off")
    delivery = _locked(session, organization_id, delivery_id)
    if delivery.link_status == S.POSTED:
        return delivery
    try:
        token = _page_token(session, settings, delivery)
        if not delivery.target_object_id:
            _resolve_target(settings, delivery)
        provider = provider or get_provider(settings)
        found = _look(settings, delivery, provider, token)
    except (_StopError, _LaterError) as exc:
        raise LinkDeliveryStateError(f"The provider could not be read: {exc.reason}") from exc
    _note(delivery, "last_operator_check", {"at": _now().isoformat(), "found": found is not None})
    if found is not None:
        _posted(
            session,
            delivery,
            verification=CommentVerification.API_READ_BACK,
            comment=found,
            pinning_supported=provider.supports_comment_pinning,
            identity=identity,
            note="found by an operator check",
        )
    else:
        _audit(session, delivery, "link_delivery.checked", {"found": False}, identity=identity)
    return delivery


def retry(
    session: Session,
    settings: Settings,
    organization_id: uuid.UUID,
    delivery_id: uuid.UUID,
    *,
    identity: Any,
    confirm_no_comment: bool = False,
) -> PublicationLinkDelivery:
    """Hand the delivery back to automation. It starts with a read, never with a send."""
    delivery = _locked(session, organization_id, delivery_id)
    eligibility = retry_eligibility(settings, delivery)
    if not eligibility.eligible:
        raise LinkDeliveryStateError(eligibility.reason or "This link cannot be retried")
    if eligibility.requires_confirmation and not confirm_no_comment:
        raise LinkDeliveryStateError(
            "Confirm that the Reel has no comment from the Page before retrying",
            details={"requires": "confirm_no_comment"},
        )
    now = _now()
    _append(
        delivery,
        "exceptions",
        {
            "kind": delivery.exception_kind.value if delivery.exception_kind else None,
            "code": delivery.failure_code,
            "opened_at": (
                delivery.exception_opened_at.isoformat() if delivery.exception_opened_at else None
            ),
            "retried_by": identity.label,
            "retried_at": now.isoformat(),
            "sends": delivery.send_count,
            "confirmed_no_comment": confirm_no_comment,
        },
    )
    delivery.link_status = S.PENDING
    delivery.request_status = R.NOT_SENT
    delivery.send_count = 0
    delivery.verify_count = 0
    delivery.retry_count = 0
    delivery.comment_id = None
    delivery.target_object_id = None  # re-resolved with the strategy configured now
    delivery.target_strategy = None
    delivery.exception_kind = None
    delivery.failure_code = None
    delivery.failure_reason = None
    delivery.exception_opened_at = None
    delivery.sla_due_at = None
    delivery.automation_deadline_at = now + timedelta(
        seconds=settings.link_automation_budget_seconds
    )
    delivery.next_action_at = now
    _audit(
        session,
        delivery,
        "link_delivery.retried",
        {"confirmed_no_comment": confirm_no_comment},
        identity=identity,
    )
    return delivery


def complete_manually(
    session: Session,
    organization_id: uuid.UUID,
    delivery_id: uuid.UUID,
    *,
    identity: Any,
    comment_url: str | None,
    note: str | None,
) -> PublicationLinkDelivery:
    """An operator posted the link by hand. Recorded as operator-reported, not API-verified."""
    delivery = _locked(session, organization_id, delivery_id)
    if delivery.link_status == S.POSTED:
        raise LinkDeliveryStateError("This link is already recorded as posted")
    if comment_url:
        delivery.comment_url = comment_url[:2048]
    _posted(
        session,
        delivery,
        verification=CommentVerification.OPERATOR_REPORTED,
        identity=identity,
        note=note,
    )
    return delivery


def confirm_pin(
    session: Session,
    organization_id: uuid.UUID,
    delivery_id: uuid.UUID,
    *,
    identity: Any,
) -> PublicationLinkDelivery:
    """An operator pinned the comment in Facebook. There is no API to do or to verify this."""
    delivery = _locked(session, organization_id, delivery_id)
    if delivery.link_status != S.POSTED or delivery.placement == LinkPlacement.CAPTION:
        raise LinkDeliveryStateError("Only a posted comment can be marked as pinned")
    delivery.pin_status = PinStatus.PINNED
    _note(
        delivery,
        "pin",
        {"by": identity.label, "at": _now().isoformat(), "evidence": "operator_reported"},
    )
    _audit(session, delivery, "link_delivery.pin_confirmed", identity=identity)
    return delivery


# ============================================================================ responses


def to_response(settings: Settings, delivery: PublicationLinkDelivery) -> LinkDeliveryResponse:
    now = _now()
    eligibility = retry_eligibility(settings, delivery)
    return LinkDeliveryResponse(
        id=delivery.id,
        job_id=delivery.job_id,
        social_account_id=delivery.social_account_id,
        is_mock=delivery.is_mock,
        page_name=delivery.page_name,
        reel_url=delivery.reel_url,
        reel_published_at=delivery.reel_published_at,
        product=delivery.product,
        affiliate_url=delivery.affiliate_url,
        expected_comment=delivery.expected_comment,
        placement=delivery.placement,
        pin_if_supported=delivery.pin_if_supported,
        link_status=delivery.link_status,
        request_status=delivery.request_status,
        verification=delivery.verification,
        pin_status=delivery.pin_status,
        caption_verified=delivery.caption_verified,
        target_strategy=delivery.target_strategy,
        target_object_id=delivery.target_object_id,
        comment_id=delivery.comment_id,
        comment_url=delivery.comment_url,
        send_count=delivery.send_count,
        posted_at=delivery.posted_at,
        verified_at=delivery.verified_at,
        failure_code=delivery.failure_code,
        failure_reason=delivery.failure_reason,
        exception_kind=delivery.exception_kind,
        exception_opened_at=delivery.exception_opened_at,
        sla_due_at=delivery.sla_due_at,
        sla_overdue=bool(
            delivery.link_status == S.LINK_INCOMPLETE
            and delivery.sla_due_at is not None
            and delivery.sla_due_at < now
        ),
        automation_deadline_at=delivery.automation_deadline_at,
        automation_stalled=bool(delivery.is_open and delivery.automation_deadline_at < now),
        retry_eligible=eligibility.eligible,
        retry_requires_confirmation=eligibility.requires_confirmation,
        retry_blocked_reason=None if eligibility.eligible else eligibility.reason,
        resolved_at=delivery.resolved_at,
        resolved_by_label=delivery.resolved_by_label,
        resolution_note=delivery.resolution_note,
    )


def queue_response(
    settings: Settings, deliveries: list[PublicationLinkDelivery], *, automation_enabled: bool
) -> LinkWorkQueue:
    return LinkWorkQueue(
        automation_enabled=automation_enabled,
        automation_budget_seconds=settings.link_automation_budget_seconds,
        sla_seconds=settings.link_task_sla_seconds,
        target_strategy=CommentTargetStrategy(settings.meta_comment_target_strategy),
        pinning_supported=False,
        items=[to_response(settings, d) for d in deliveries],
    )
