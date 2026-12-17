"""Daily autopilot planner (R1.2).

For one organization and one local day it turns approved videos into publications:

1. Pages: Facebook Pages with autopilot on that are connected and allowed to publish.
2. Slots: per Page, `daily_post_limit` evenly spread over its posting window, never closer than
   the minimum gap to anything already scheduled on that Page, never in the past.
3. Candidates: approved finals linked to products with an affiliate URL that are not paused or
   archived. R1.9: a video showing several products carries every product's link (primary
   first, one comment each). Products with fewer posts come first, then newer videos.
4. Placement: channel routing ranks the Pages for each video (a BLOCK rule keeps a video off a
   Page). R1E, ADR 0030: a video is posted once on a platform, so a video that has a post on
   a Facebook Page is not planned again. A video made from a Reup source that was sent to a
   Page goes only there. The parts of a cut are a series: planned in order on one Page, each
   in that Page's next free slot, and while parts remain the Page takes no other video.
5. Each placement becomes a publication submitted for review, filed in the week's autopilot
   campaign, with the product's link attached and a caption from the Page's template. Pages set
   to fully automatic are approved and scheduled at once.
6. R1.8: the affiliate link is optional. Slots still free then go to approved videos without
   one (no product, or a product without a link), oldest first. No link, no link comment; the
   caption comes from the Page's template for videos without a link.

It never publishes: the engine does that later, and only on Pages with autopilot on. Running it
twice for the same day adds nothing new (slots and placements are re-read from the database).
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import structlog
from sqlalchemy.orm import Session

from affilio.api.deps import Identity
from affilio.core.audit import record_audit
from affilio.core.config import Settings
from affilio.core.enums import (
    CaptionSource,
    CategoryFacet,
    ExportTrigger,
    LinkPlacement,
    MembershipRole,
    PlannedBy,
    Platform,
    ProductsChosenBy,
    ProductStatus,
)
from affilio.core.errors import AppError
from affilio.modules.accounts import autopilot as page_rules
from affilio.modules.accounts import routing_engine
from affilio.modules.accounts import service as accounts_service
from affilio.modules.accounts.models import SocialAccount
from affilio.modules.content import service as content_service
from affilio.modules.identity.models import Organization
from affilio.modules.media import classification
from affilio.modules.media import exports as media_exports
from affilio.modules.media import service as media_service
from affilio.modules.media import usage as media_usage
from affilio.modules.media.models import MediaAsset
from affilio.modules.products import service as products_service
from affilio.modules.products.models import Product
from affilio.modules.publishing import service as publishing_service
from affilio.modules.publishing.link_delivery import MAX_LINK_COMMENTS
from affilio.modules.publishing.schemas import PublicationCreate, ScheduleRequest
from affilio.modules.studio import targets as studio_targets
from affilio.modules.taxonomy import service as taxonomy_service

log = structlog.get_logger("affilio.autopilot.planner")

ACTOR = "autopilot"
EXCLUDED_PRODUCT_STATUSES = frozenset({ProductStatus.PAUSED, ProductStatus.ARCHIVED})
PLACEHOLDER = re.compile(r"\{(\w+)\}")

DEFAULT_TEMPLATE_COMMENT = (
    "{product_name}\n"
    "Giá tham khảo: {price}đ\n"
    "Link sản phẩm ở bình luận đầu tiên 👇 (link tiếp thị liên kết)"
)
DEFAULT_TEMPLATE_CAPTION = (
    "{product_name}\nGiá tham khảo: {price}đ\nLink sản phẩm bên dưới 👇 (link tiếp thị liên kết)"
)
DEFAULT_TEMPLATE_NO_LINK = "{title}"
# Raise it when the built-in caption rules (autopilot.captions.SYSTEM_PROMPT) change, so that
# captions written under the old rules are written again the next time the plan is made.
CAPTION_RULES_VERSION = 4


def caption_settings_key(account: SocialAccount) -> str:
    """What a caption was written from: the Page's instructions for AI, its two templates,
    and the built-in rules. A waiting post whose caption carries another key is out of date."""
    raw = json.dumps(
        [
            CAPTION_RULES_VERSION,
            (account.caption_voice or "").strip(),
            (account.caption_template or "").strip(),
            (account.no_link_caption_template or "").strip(),
        ],
        ensure_ascii=False,
    )
    return hashlib.sha256(raw.encode()).hexdigest()[:32]


class AutopilotIdentity(Identity):
    """The planner acting inside one organization. Recorded as "autopilot" in audit trails."""

    @property
    def label(self) -> str:
        return ACTOR


def organization_zone(organization: Organization) -> ZoneInfo:
    """The organization's own time zone (Settings); UTC if it is somehow not a valid zone."""
    try:
        return ZoneInfo(organization.timezone or "UTC")
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("UTC")


def system_identity(organization: Organization) -> Identity:
    return AutopilotIdentity(kind="service", organization=organization, role=MembershipRole.ADMIN)


# ============================================================================ results


@dataclass(slots=True)
class PlannedPost:
    publication_id: uuid.UUID
    media_asset_id: uuid.UUID
    media_title: str
    product_id: uuid.UUID | None
    product_name: str | None
    social_account_id: uuid.UUID
    page_name: str
    scheduled_at: datetime
    status: str
    auto_approved: bool


@dataclass(slots=True)
class SkippedVideo:
    media_asset_id: uuid.UUID
    media_title: str
    reason: str
    detail: str | None = None


@dataclass(slots=True)
class PageSummary:
    social_account_id: uuid.UUID
    page_name: str
    usable: bool
    reason: str | None
    daily_limit: int
    already_scheduled: int
    free_slots: int
    planned: int = 0


@dataclass(slots=True)
class PlanResult:
    day: date
    timezone: str
    dry_run: bool
    planned: list[PlannedPost] = field(default_factory=list)
    skipped: list[SkippedVideo] = field(default_factory=list)
    pages: list[PageSummary] = field(default_factory=list)
    # Posts whose time passed before they were approved, moved to the earliest free times.
    moved: int = 0
    # Waiting posts whose caption AI writes again: the Page's caption settings changed since.
    captions_refreshed: int = 0
    # Waiting posts taken off the plan because the days being planned had no time left for them.
    dropped: int = 0


# ============================================================================ helpers


def local_day_bounds(day: date, tz: ZoneInfo, start_hour: int, end_hour: int):
    start = datetime.combine(day, time(start_hour), tzinfo=tz)
    end = datetime.combine(day, time(0), tzinfo=tz) + timedelta(hours=end_hour)
    return start, end


def slot_times(
    *,
    day: date,
    tz: ZoneInfo,
    account: SocialAccount,
    taken: list[datetime],
    min_gap: timedelta,
    not_before: datetime,
) -> list[datetime]:
    """Free posting times for a Page on a day, earliest first, at most `daily_post_limit`."""
    start, end = local_day_bounds(
        day, tz, account.posting_window_start_hour, account.posting_window_end_hour
    )
    limit = account.daily_post_limit
    spacing = max(min_gap, (end - start) / limit)
    candidates = [start + spacing * i for i in range(limit)]
    free: list[datetime] = []
    for when in candidates:
        if when < not_before or when >= end:
            continue
        if any(abs(when - other) < min_gap for other in [*taken, *free]):
            continue
        free.append(when)
    room = max(limit - len(taken), 0)
    return free[:room]


def _slug_tag(text: str) -> str:
    ascii_text = (
        unicodedata.normalize("NFKD", text.replace("đ", "d").replace("Đ", "D"))
        .encode("ascii", "ignore")
        .decode()
    )
    return re.sub(r"[^a-z0-9]", "", ascii_text.lower())


def hashtags_for(product: Product) -> list[str]:
    tags = ["shopee"]
    if product.category:
        slug = _slug_tag(product.category)
        if slug and slug not in tags:
            tags.append(slug)
    return tags


def format_price(value: Decimal | None) -> str:
    if value is None:
        return ""
    return f"{int(value):,}".replace(",", ".")


def render_caption(template: str, values: dict[str, str]) -> str:
    """Fill placeholders; a line whose placeholders all came out empty is dropped."""
    lines: list[str] = []
    for line in template.splitlines():
        names = PLACEHOLDER.findall(line)
        if names and not any(values.get(name) for name in names):
            continue
        lines.append(PLACEHOLDER.sub(lambda m: values.get(m.group(1), ""), line).rstrip())
    text = "\n".join(lines).strip()
    return re.sub(r"\n{3,}", "\n\n", text)


def caption_for(account: SocialAccount, product: Product, title: str = "") -> tuple[str, list[str]]:
    """(caption, hashtags). With `{hashtags}` in the template they go inline, not appended.
    `title` is the video's own title, for `{title}`."""
    tags = hashtags_for(product)
    template = account.caption_template or (
        DEFAULT_TEMPLATE_CAPTION
        if account.link_placement == LinkPlacement.CAPTION
        else DEFAULT_TEMPLATE_COMMENT
    )
    values = {
        "product_name": (product.name or "").strip(),
        "price": format_price(product.observed_price),
        "category": (product.category or "").strip(),
        "hashtags": " ".join(f"#{t}" for t in tags),
        "title": title.strip(),
    }
    inline = "hashtags" in page_rules.template_placeholders(template)
    return render_caption(template, values), ([] if inline else tags)


def no_link_caption_for(account: SocialAccount, title: str) -> tuple[str, list[str]]:
    """(caption, hashtags) for a video posted without an affiliate link (R1.8)."""
    template = account.no_link_caption_template or DEFAULT_TEMPLATE_NO_LINK
    values = {"title": title.strip()}
    return render_caption(template, values), []


def video_title(asset: MediaAsset, products: list[Product]) -> str:
    """What a no-link post is about: its one product's name, else the video's title."""
    if len(products) == 1 and (products[0].name or "").strip():
        return products[0].name.strip()
    return (asset.title or "").strip()


def _ensure_export(
    session: Session, settings: Settings, organization: Organization, asset: MediaAsset
) -> None:
    """Queue the publish-ready export of a planned video that Facebook would not take as it is
    (for example HEVC 10-bit or 4K), so it is ready before its time. Never blocks planning."""
    state, _detail = media_exports.readiness_from_db(asset, settings)
    if state not in ("needs_export", "export_stale"):
        return
    try:
        with session.begin_nested():
            media_exports.enqueue_export(
                session,
                organization.id,
                asset.id,
                trigger=ExportTrigger.PUBLISH,
                requested_by=ACTOR,
            )
    except AppError:
        pass  # already queued or not eligible: the engine reports it at publish time


def ai_captions_on(settings: Settings, organization: Organization) -> bool:
    """Claude writes captions when the organization turned it on and the server has a key."""
    return bool(organization.ai_captions_enabled) and settings.anthropic_api_key is not None


def plan_days(
    session: Session,
    settings: Settings,
    organization: Organization,
    *,
    start: date | None = None,
    days: int | None = None,
    now: datetime | None = None,
    dry_run: bool = False,
) -> PlanResult:
    """Plan `days` days from `start` (default: today and the organization's horizon). Each day
    fills only its free slots, so running it again adds nothing twice (R1.11)."""
    tz = organization_zone(organization)
    now = now or datetime.now(tz)
    start = start or now.astimezone(tz).date()
    days = max(1, min(days or organization.plan_horizon_days or 1, 14))
    merged = PlanResult(day=start, timezone=tz.key, dry_run=dry_run)
    merged.moved, merged.dropped = _move_late(
        session,
        settings,
        organization,
        days=[start + timedelta(days=offset) for offset in range(days)],
        tz=tz,
        now=now,
        dry_run=dry_run,
    )
    merged.captions_refreshed = _refresh_captions(session, settings, organization, dry_run=dry_run)
    skipped: dict[uuid.UUID, SkippedVideo] = {}
    for offset in range(days):
        result = plan_day(
            session,
            settings,
            organization,
            day=start + timedelta(days=offset),
            now=now,
            dry_run=dry_run,
        )
        merged.planned.extend(result.planned)
        merged.pages.extend(result.pages)
        for skip in result.skipped:
            skipped[skip.media_asset_id] = skip  # the last day's reason
    placed = {p.media_asset_id for p in merged.planned}
    merged.skipped = [s for asset_id, s in skipped.items() if asset_id not in placed]
    return merged


def _move_late(
    session: Session,
    settings: Settings,
    organization: Organization,
    *,
    days: list[date],
    tz: ZoneInfo,
    now: datetime,
    dry_run: bool,
) -> tuple[int, int]:
    """Posts whose time passed before a person approved them go first (owner, 2026-12-17).

    On each Page they take the earliest times still free in the days being planned, in the
    order they had, and the Page's other waiting posts follow in theirs, so the parts of a
    series stay in order. Approved posts keep their times. The posts left without a time at
    the end of the line are taken off the plan (skipped): their videos are planned again when
    there is room. Returns (posts that got another time, posts taken off); for a dry run,
    what would be."""
    org_id = organization.id
    min_gap = timedelta(minutes=settings.publication_min_gap_minutes)
    not_before = now + timedelta(minutes=settings.autopilot_lead_minutes)
    accounts = [
        a
        for a in accounts_service.list_accounts_with_routing(session, org_id)
        if a.autopilot_enabled and _usable(a) is None
    ]
    waiting = publishing_service.waiting_autopilot_jobs(session, org_id, [a.id for a in accounts])
    identity = system_identity(organization)
    moved = dropped = 0
    for account in accounts:
        mine = [j for j in waiting if j.social_account_id == account.id]
        late = [j for j in mine if j.scheduled_at < not_before]
        if not late:
            continue
        ahead = [j for j in mine if j.scheduled_at >= not_before]
        queue = [*late, *ahead]
        moving = {j.id for j in queue}
        times = [j.scheduled_at for j in ahead]  # they stay in use, handed out again in order
        for day in days:
            day_start = datetime.combine(day, time(0), tzinfo=tz)
            day_end = day_start + timedelta(days=1)
            others = publishing_service.jobs_for_planning(
                session, org_id, [account.id], start=day_start, end=day_end
            )
            taken = [j.scheduled_at for j in others if j.id not in moving]
            taken += [t for t in times if day_start <= t < day_end]
            times += slot_times(
                day=day,
                tz=tz,
                account=account,
                taken=taken,
                min_gap=min_gap,
                not_before=not_before,
            )
        times.sort()
        for job, when in zip(queue, times, strict=False):
            if job.scheduled_at == when:
                continue
            moved += 1
            if not dry_run:
                publishing_service.move_waiting_job(
                    session, job, when=when, day=when.astimezone(tz).date(), identity=identity
                )
        for job in queue[len(times) :]:
            dropped += 1
            if not dry_run:
                publishing_service.cancel(
                    session,
                    org_id,
                    job.id,
                    version=job.version,
                    note="no time left in the planned days after late posts went first",
                    identity=identity,
                )
    if (moved or dropped) and not dry_run:
        session.flush()
    return moved, dropped


def _refresh_captions(
    session: Session, settings: Settings, organization: Organization, *, dry_run: bool
) -> int:
    """Each time the plan is made, a waiting post whose caption was written from other
    caption settings than the Page has now is given back to AI (owner, 2026-12-17). A caption
    a person wrote or edited is theirs and stays. Without AI captions nothing is rewritten.
    Returns how many posts were marked (for a dry run: how many would be)."""
    if not ai_captions_on(settings, organization):
        return 0
    accounts = {
        a.id: a
        for a in accounts_service.list_accounts_with_routing(session, organization.id)
        if a.autopilot_enabled
    }
    keys = {account_id: caption_settings_key(a) for account_id, a in accounts.items()}
    marked = 0
    for job in publishing_service.waiting_autopilot_jobs(session, organization.id, list(accounts)):
        if job.caption_source not in (CaptionSource.AI, CaptionSource.TEMPLATE):
            continue  # a person's caption, or one AI is already writing
        if job.caption_settings_key == keys[job.social_account_id]:
            continue
        marked += 1
        if not dry_run:
            job.caption_source = CaptionSource.PENDING_AI
            job.caption_attempts = 0
            job.caption_instruction = None
    if marked and not dry_run:
        session.flush()
    return marked


def week_campaign_name(day: date) -> str:
    year, week, _ = day.isocalendar()
    return f"Autopilot {year}-W{week:02d}"


# ============================================================================ the plan


def plan_day(
    session: Session,
    settings: Settings,
    organization: Organization,
    *,
    day: date | None = None,
    now: datetime | None = None,
    dry_run: bool = False,
) -> PlanResult:
    tz = organization_zone(organization)
    now = now or datetime.now(tz)
    day = day or now.astimezone(tz).date()
    result = PlanResult(day=day, timezone=tz.key, dry_run=dry_run)
    savepoint = session.begin_nested()
    try:
        _plan(session, settings, organization, result, tz=tz, now=now)
    except Exception:
        savepoint.rollback()
        raise
    if dry_run:
        savepoint.rollback()
        # Ids of rows that were rolled back mean nothing to a caller.
        for post in result.planned:
            post.publication_id = uuid.UUID(int=0)
    else:
        savepoint.commit()
        record_audit(
            session,
            organization_id=organization.id,
            identity=None,
            action="autopilot.planned",
            entity_type="organization",
            entity_id=organization.id,
            data={
                "day": day.isoformat(),
                "planned": len(result.planned),
                "skipped": len(result.skipped),
                "auto_approved": sum(1 for p in result.planned if p.auto_approved),
            },
        )
    log.info(
        "autopilot.plan",
        organization=str(organization.id),
        day=day.isoformat(),
        planned=len(result.planned),
        skipped=len(result.skipped),
        dry_run=dry_run,
    )
    return result


def _usable(account: SocialAccount) -> str | None:
    if account.platform != Platform.FACEBOOK:
        return "not_facebook"
    if not account.is_connected:
        return "not_connected"
    if not account.can_publish:
        return f"permission_{account.permission_status}"
    return None


def _plan(
    session: Session,
    settings: Settings,
    organization: Organization,
    result: PlanResult,
    *,
    tz: ZoneInfo,
    now: datetime,
) -> None:
    org_id = organization.id
    min_gap = timedelta(minutes=settings.publication_min_gap_minutes)
    not_before = now + timedelta(minutes=settings.autopilot_lead_minutes)

    # ---- Pages and their free slots
    accounts = [
        a
        for a in accounts_service.list_accounts_with_routing(session, org_id)
        if a.autopilot_enabled
    ]
    day_start = datetime.combine(result.day, time(0), tzinfo=tz)
    existing = publishing_service.jobs_for_planning(
        session,
        org_id,
        [a.id for a in accounts],
        start=day_start,
        end=day_start + timedelta(days=1),
    )
    pages: list[SocialAccount] = []
    free: dict[uuid.UUID, list[datetime]] = {}
    for account in accounts:
        taken = [j.scheduled_at for j in existing if j.social_account_id == account.id]
        reason = _usable(account)
        slots = (
            []
            if reason
            else slot_times(
                day=result.day,
                tz=tz,
                account=account,
                taken=[t for t in taken if t is not None],
                min_gap=min_gap,
                not_before=not_before,
            )
        )
        result.pages.append(
            PageSummary(
                social_account_id=account.id,
                page_name=account.display_name,
                usable=reason is None,
                reason=reason,
                daily_limit=account.daily_post_limit,
                already_scheduled=len(taken),
                free_slots=len(slots),
            )
        )
        if reason is None and slots:
            pages.append(account)
            free[account.id] = slots
    summary = {p.social_account_id: p for p in result.pages}

    # ---- Candidate videos
    assets = media_service.list_approved_finals(session, org_id)
    linked = products_service.products_by_media(session, org_id, [a.id for a in assets])
    placed = publishing_service.placements(session, org_id)
    on_page = {(asset_id, page_id) for asset_id, page_id, _ in placed}
    today_assets = {
        asset_id
        for asset_id, _, when in placed
        if when is not None and when.astimezone(tz).date() == result.day
    }
    posts_per_asset: dict[uuid.UUID, int] = {}
    for asset_id, _, _ in placed:
        posts_per_asset[asset_id] = posts_per_asset.get(asset_id, 0) + 1
    # R1E: posted once on the platform; the Page a Reup video is for; the series it is in.
    posted = publishing_service.posted_on(session, org_id, Platform.FACEBOOK)
    placed_page = {asset_id: page_id for asset_id, page_id, _ in placed}
    reup = studio_targets.plans_for(session, org_id, [a.id for a in assets])

    candidates: list[tuple[MediaAsset, list[Product]]] = []
    no_link: list[MediaAsset] = []  # R1.8: the link is optional
    blocked = media_usage.problems(session, [a.id for a in assets])
    for asset in assets:
        obstacle = blocked[asset.id]
        if obstacle is not None:
            result.skipped.append(SkippedVideo(asset.id, asset.title, obstacle.code))
            continue
        if asset.id in posted:
            continue  # posted once: nothing more to plan, and nothing to say about it
        state, detail = media_exports.readiness_from_db(asset, settings)
        if state == "too_long":
            result.skipped.append(SkippedVideo(asset.id, asset.title, "too_long", detail))
            continue
        products = linked.get(asset.id, [])
        if not products:
            if asset.id in today_assets:
                result.skipped.append(SkippedVideo(asset.id, asset.title, "already_planned_today"))
            else:
                no_link.append(asset)
            continue
        active = [p for p in products if p.status not in EXCLUDED_PRODUCT_STATUSES]
        if not active:
            result.skipped.append(
                SkippedVideo(asset.id, asset.title, "product_inactive", products[0].status.value)
            )
            continue
        if asset.id in today_assets:
            result.skipped.append(SkippedVideo(asset.id, asset.title, "already_planned_today"))
            continue
        with_link = [p for p in active if (p.affiliate_url or "").strip()]
        if not with_link:
            no_link.append(asset)
            continue
        candidates.append((asset, with_link))

    product_posts: dict[uuid.UUID, int] = {}
    for asset, items in candidates:
        lead = items[0].id
        product_posts[lead] = product_posts.get(lead, 0) + posts_per_asset.get(asset.id, 0)
    # Fewer posts for the (primary) product first, then newer videos (assets come newest first).
    candidates.sort(key=lambda pair: product_posts.get(pair[1][0].id, 0))

    if not pages:
        for asset, _ in candidates:
            result.skipped.append(SkippedVideo(asset.id, asset.title, "no_page_capacity"))
        for asset in no_link:
            result.skipped.append(SkippedVideo(asset.id, asset.title, "no_page_capacity"))
        return

    # ---- Placement
    identity = system_identity(organization)
    tree = taxonomy_service.load_tree(session, org_id)
    campaign = None

    def ranked_for(asset: MediaAsset, among: list[SocialAccount]):
        klass = classification.classification_of(asset)
        return routing_engine.rank(
            among,
            primary_id=klass.primary.category_id if klass.primary else None,
            secondary_ids=[a.category_id for a in klass.secondary],
            tree=tree,
            content_type_ids=classification.facet_ids(asset, CategoryFacet.CONTENT_TYPE),
        )

    # ---- Products of a post (owner, 2026-12-16): a Page says how many, and of which
    # product categories. The video's own products come first; the rest are the products of
    # the Page's categories it has shown least.
    stock = products_service.postable_products(session, org_id)
    shown = publishing_service.product_posts_by_page(session, org_id)
    scope = accounts_service.product_category_scope(session, org_id, pages)

    def products_for(page: SocialAccount, own: list[Product]) -> tuple[list[Product], bool]:
        """(the post's products, whether Autopilot added any of them)."""
        limit = page.products_per_post
        if limit <= 0:
            return own[:MAX_LINK_COMMENTS], False  # as before: only the video's own
        own = own[:limit]
        covered = scope.get(page.id)
        taken = {p.id for p in own}
        pool = [
            p for p in stock if p.id not in taken and (covered is None or p.category_id in covered)
        ]
        # Least shown on this Page first; among equals the newest (the order they came in).
        pool.sort(key=lambda p: shown.get((page.id, p.id), 0))
        extra = pool[: limit - len(own)]
        return [*own, *extra], bool(extra)

    def put(asset: MediaAsset, items: list[Product] | None, page: SocialAccount) -> bool:
        """Plan `asset` in the next free slot of `page`. `items` are its products with a link,
        or None for a post without one."""
        nonlocal campaign
        products, added = products_for(page, items or [])
        when = free[page.id].pop(0)
        if campaign is None:
            campaign = publishing_service.get_or_create_campaign(
                session, org_id, week_campaign_name(result.day), identity=identity
            )
        try:
            link_ids = [
                content_service.ensure_product_link(session, org_id, item, actor=ACTOR).id
                for item in products  # one comment each (R1.9)
            ]
            post = _create(
                session,
                settings,
                identity,
                organization,
                campaign_id=campaign.id,
                asset=asset,
                # The caption is about the video's own product. Products Autopilot added are
                # shown beside the video, so its caption stays the video's.
                product=items[0] if items else None,
                page=page,
                link_ids=link_ids,
                when=when,
                day=result.day,
                title=None if items else video_title(asset, linked.get(asset.id, [])),
                products_added=added,
            )
        except AppError as exc:
            free[page.id].insert(0, when)
            result.skipped.append(
                SkippedVideo(asset.id, asset.title, "could_not_create", exc.message[:200])
            )
            return False
        for item in products:
            shown[(page.id, item.id)] = shown.get((page.id, item.id), 0) + 1
        on_page.add((asset.id, page.id))
        placed_page[asset.id] = page.id
        posted.add(asset.id)
        summary[page.id].planned += 1
        result.planned.append(post)
        return True

    def place(asset: MediaAsset, items: list[Product] | None) -> SocialAccount | None:
        """Plan `asset` on the Page it is for, or on the best Page the routing rules allow."""
        open_pages = [p for p in pages if free.get(p.id)]
        info = reup.get(asset.id)
        if info is not None and info.target_account_id is not None:
            target = summary.get(info.target_account_id)
            if target is None or not target.usable:
                result.skipped.append(
                    SkippedVideo(
                        asset.id,
                        asset.title,
                        "target_page_unavailable",
                        target.reason if target is not None else "autopilot_off",
                    )
                )
                return None
            open_pages = [p for p in open_pages if p.id == info.target_account_id]
        if not open_pages:
            result.skipped.append(SkippedVideo(asset.id, asset.title, "no_page_capacity"))
            return None
        ranked = ranked_for(asset, open_pages)
        choice = next((r for r in ranked if r.eligible), None)
        if choice is None:
            result.skipped.append(
                SkippedVideo(
                    asset.id, asset.title, "blocked_by_page_rules", ranked[0].blocking_reason
                )
            )
            return None
        page = next(p for p in open_pages if p.id == choice.account_id)
        return page if put(asset, items, page) else None

    # ---- R1E: series first. The parts of a cut go out in order on one Page, and while parts
    # remain that Page takes nothing else, so nothing lands between two parts.
    plannable: dict[uuid.UUID, tuple[MediaAsset, list[Product] | None]] = {
        **{asset.id: (asset, items) for asset, items in candidates},
        **{asset.id: (asset, None) for asset in no_link},
    }
    series_seen: dict[uuid.UUID, studio_targets.Series] = {}
    for info in reup.values():
        if info.series is not None:
            series_seen.setdefault(info.series.plan_id, info.series)
    in_series: set[uuid.UUID] = set()

    def started(series: studio_targets.Series) -> bool:
        return any(part.final_asset_id in posted for part in series.parts)

    by_page = {p.id: p for p in pages}
    # A series already under way goes before one that has not begun.
    for series in sorted(series_seen.values(), key=lambda sr: (not started(sr), str(sr.plan_id))):
        if series.replaced:
            # The version was cut again: what was not posted of the earlier cut stays unposted.
            for part in series.parts:
                if part.final_asset_id is None:
                    continue
                in_series.add(part.final_asset_id)
                if part.final_asset_id in plannable:
                    asset = plannable[part.final_asset_id][0]
                    result.skipped.append(
                        SkippedVideo(asset.id, asset.title, "replaced_by_new_cut")
                    )
            continue
        total = len(series.parts)
        page_id = next(
            (
                placed_page[part.final_asset_id]
                for part in reversed(series.parts)
                if part.final_asset_id in placed_page
            ),
            None,
        )
        waiting: str | None = None  # why the series stopped before its end
        for number, part in enumerate(series.parts, start=1):
            if part.final_asset_id is not None:
                in_series.add(part.final_asset_id)
            if part.dropped or part.final_asset_id in posted:
                continue
            if waiting is not None:
                if part.final_asset_id in plannable:
                    asset = plannable[part.final_asset_id][0]
                    result.skipped.append(
                        SkippedVideo(asset.id, asset.title, "waiting_for_earlier_part", waiting)
                    )
                continue
            if part.final_asset_id not in plannable:
                waiting = f"part {number} of {total} is not approved yet"
                continue
            asset, items = plannable[part.final_asset_id]
            if page_id is None:
                page = place(asset, items)  # the first part chooses the Page of the series
                if page is None:
                    waiting = f"part {number} of {total} could not be planned"
                    continue
                page_id = page.id
                continue
            page = by_page.get(page_id)
            if page is None or not free.get(page_id):
                waiting = f"part {number} of {total} is waiting for a free slot"
                result.skipped.append(SkippedVideo(asset.id, asset.title, "no_page_capacity"))
                continue
            if not put(asset, items, page):
                waiting = f"part {number} of {total} could not be planned"
        if waiting is not None and page_id is not None and started(series):
            free[page_id] = []  # held for the rest of the series

    if not any(free.values()):
        for asset, _ in candidates:
            if asset.id not in in_series:
                result.skipped.append(SkippedVideo(asset.id, asset.title, "no_page_capacity"))
        for asset in no_link:
            if asset.id not in in_series:
                result.skipped.append(SkippedVideo(asset.id, asset.title, "no_page_capacity"))
        return

    for asset, items in candidates:
        if asset.id not in in_series:
            place(asset, items)

    # ---- R1.8: free slots left go to videos without a link (the link is optional).
    # Fewest posts first, then oldest (the backlog goes out in order).
    no_link.sort(key=lambda a: (posts_per_asset.get(a.id, 0), a.created_at))
    for asset in no_link:
        if asset.id not in in_series:
            place(asset, None)


def _create(
    session: Session,
    settings: Settings,
    identity: Identity,
    organization: Organization,
    *,
    campaign_id: uuid.UUID,
    asset: MediaAsset,
    product: Product | None,
    page: SocialAccount,
    link_ids: list[uuid.UUID],
    when: datetime,
    day: date,
    title: str | None = None,
    products_added: bool = False,
) -> PlannedPost:
    if product is not None:
        caption, tags = caption_for(page, product, asset.title or "")
        title = product.name or asset.title
    else:
        title = title or asset.title
        caption, tags = no_link_caption_for(page, title)
    data = PublicationCreate(
        campaign_id=campaign_id,
        media_asset_id=asset.id,
        social_account_id=page.id,
        title=(title or asset.title)[:255],
        caption=caption,
        hashtags=tags,
        link_ids=link_ids,
        scheduled_at=when,
        idempotency_key=f"autopilot:{day.isoformat()}:{page.id}:{asset.id}",
    )
    # A savepoint per post, so one failure leaves the others intact.
    with session.begin_nested():
        job, _created = publishing_service.create_job(
            session, organization.id, data, identity=identity
        )
        job.planned_by = PlannedBy.AUTOPILOT
        job.planned_for = day
        ai = ai_captions_on(settings, organization)
        job.caption_source = CaptionSource.PENDING_AI if ai else CaptionSource.TEMPLATE
        job.caption_settings_key = caption_settings_key(page)
        if products_added:
            job.products_chosen_by = ProductsChosenBy.AUTOPILOT
        session.flush()  # submit() re-reads the row with a lock; persist these first
        job = publishing_service.submit(
            session, organization.id, job.id, version=job.version, note=None, identity=identity
        )
        # With AI captions, a fully automatic Page is approved once the caption is written
        # (autopilot.captions), never with the placeholder caption.
        # Products Autopilot chose are looked at by a person first, on every Page (PM1,
        # decided 2): the post waits on Today.
        auto = page.auto_approve and not ai and not products_added
        if auto:
            job = publishing_service.approve(
                session,
                organization.id,
                job.id,
                version=job.version,
                note="fully automatic Page",
                identity=identity,
            )
            job = publishing_service.schedule(
                session,
                organization.id,
                job.id,
                ScheduleRequest(version=job.version, scheduled_at=when),
                identity=identity,
                min_gap=timedelta(minutes=settings.publication_min_gap_minutes),
            )
    _ensure_export(session, settings, organization, asset)
    return PlannedPost(
        publication_id=job.id,
        media_asset_id=asset.id,
        media_title=asset.title,
        product_id=product.id if product is not None else None,
        product_name=product.name if product is not None else None,
        social_account_id=page.id,
        page_name=page.display_name,
        scheduled_at=when,
        status=job.status.value,
        auto_approved=auto,
    )


def as_dict(result: PlanResult) -> dict[str, Any]:
    return {
        "day": result.day,
        "timezone": result.timezone,
        "dry_run": result.dry_run,
        "planned": [vars_(p) for p in result.planned],
        "skipped": [vars_(s) for s in result.skipped],
        "pages": [vars_(p) for p in result.pages],
        "moved": result.moved,
        "dropped": result.dropped,
        "captions_refreshed": result.captions_refreshed,
    }


def vars_(obj: Any) -> dict[str, Any]:
    return {name: getattr(obj, name) for name in obj.__slots__}


__all__ = ["PlanResult", "as_dict", "plan_day"]
