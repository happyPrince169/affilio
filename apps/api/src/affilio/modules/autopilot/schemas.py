"""Autopilot API payloads (R1.2)."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from affilio.modules.publishing.schemas import PublicationSummary


class PlanRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # First day in the organization's time zone; today when omitted.
    day: date | None = None
    # How many days to plan from `day`; the organization's horizon (Settings) when omitted.
    days: int | None = Field(default=None, ge=1, le=14)
    # Compute the plan and report it without creating anything.
    dry_run: bool = False


class PlannedPostResponse(BaseModel):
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


class SkippedVideoResponse(BaseModel):
    media_asset_id: uuid.UUID
    media_title: str
    # no_product | multiple_products | product_inactive | no_affiliate_link |
    # already_planned_today | already_on_every_page | no_page_capacity |
    # blocked_by_page_rules | could_not_create
    reason: str
    detail: str | None = None


class PageSummaryResponse(BaseModel):
    social_account_id: uuid.UUID
    page_name: str
    usable: bool
    reason: str | None
    daily_limit: int
    already_scheduled: int
    free_slots: int
    planned: int


class PlanResponse(BaseModel):
    day: date
    timezone: str
    dry_run: bool
    planned: list[PlannedPostResponse]
    skipped: list[SkippedVideoResponse]
    pages: list[PageSummaryResponse]
    # Posts whose time passed before they were approved, moved to the earliest free times.
    moved: int = 0
    # Waiting posts taken off the plan: the planned days had no time left for them.
    dropped: int = 0
    # Waiting posts whose caption AI writes again: the Page's caption settings changed since.
    captions_refreshed: int = 0


# ---------------------------------------------------------------------------- Today (R1.3)


class TodayLink(BaseModel):
    url: str
    product_id: uuid.UUID | None
    product_name: str | None


class TodayEdit(BaseModel):
    """Edit a post on Today. Omitted fields stay as they are. An approved post stays approved:
    it is re-approved and rescheduled in the same step."""

    model_config = ConfigDict(extra="forbid")

    version: int = Field(ge=1)
    caption: str | None = Field(default=None, max_length=10_000)
    # Products whose affiliate links go with the post (one comment each); [] = no link.
    product_ids: list[uuid.UUID] | None = Field(default=None, max_length=5)
    scheduled_at: AwareDatetime | None = None
    # Publish with Facebook's AI label asked for (true) or not (false), whatever the Page says.
    ai_generated: bool | None = None
    # Approve (and schedule) after saving.
    approve: bool = False


class TodayCard(BaseModel):
    publication: PublicationSummary
    caption: str | None
    hashtags: list[str]
    affiliate_url: str | None
    product_id: uuid.UUID | None
    product_name: str | None
    # Waiting for review (draft or ready for review): editable and approvable.
    pending: bool
    # Every attached link, in order (one comment each), with its product when known.
    links: list[TodayLink] = Field(default_factory=list)
    # Can still be edited on Today (pending, or approved and not yet publishing).
    editable: bool = False
    # The day it was planned for, in the organization's time zone.
    planned_for: date | None = None
    # template | pending_ai (AI caption on its way) | ai | human
    caption_source: str | None = None
    # autopilot: it filled the products from the Page's product categories, and the post
    # waits for a person whatever the Page's setting. human: a person chose them.
    products_chosen_by: str | None = None
    # Whether the Reel is (or was) published with Facebook's AI label asked for, and who
    # said so: page (the Page's setting) or person (changed on this post).
    ai_label: bool = False
    ai_label_from: str = "page"


class TodayCounts(BaseModel):
    to_review: int
    approved: int
    published: int
    skipped: int
    problems: int
    link_tasks: int


class TodayPage(BaseModel):
    social_account_id: uuid.UUID
    page_name: str
    auto_approve: bool
    daily_post_limit: int
    posting_window_start_hour: int
    posting_window_end_hour: int
    usable: bool


class TodayBoard(BaseModel):
    day: date
    # R1.11: the board covers `days` days from `day` (the plan horizon by default).
    days: int = 1
    timezone: str
    daily_plan_enabled: bool
    plan_hour: int
    live_publishing_enabled: bool
    comment_automation_enabled: bool
    # R1.11: Claude writes captions (switch on and a key on the server).
    ai_captions_enabled: bool = False
    counts: TodayCounts
    pages: list[TodayPage]
    cards: list[TodayCard]


class ApproveItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    version: int = Field(ge=1)


class ApproveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[ApproveItem] = Field(min_length=1, max_length=200)


class ApproveResult(BaseModel):
    id: uuid.UUID
    ok: bool
    status: str | None = None
    scheduled_at: datetime | None = None
    error: str | None = None


class MoveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int = Field(ge=1)
    scheduled_at: AwareDatetime


# ---------------------------------------------------------------------------- Exceptions (R1.4)


class ExceptionItem(BaseModel):
    # link | publication | approval | page
    kind: str
    # critical | warning | info
    severity: str
    title: str
    detail: str
    page_name: str | None
    since: datetime | None
    due_at: datetime | None
    overdue: bool = False
    # Where to fix it in the app.
    href: str
    ref_id: uuid.UUID


class ExceptionCounts(BaseModel):
    critical: int
    warning: int
    info: int


class ExceptionList(BaseModel):
    items: list[ExceptionItem]
    counts: ExceptionCounts
    # No message is sent outside AFFILIO yet (R2); this screen has to be watched.
    notifications_enabled: bool


class AutomationSwitches(BaseModel):
    """Settings → Automation (R1.7). `*_allowed` is the server cap: when false the switch has no
    effect until the operator raises the cap on the server."""

    live_publishing: bool
    live_publishing_allowed: bool
    comment_automation: bool
    comment_automation_allowed: bool
    daily_plan: bool
    daily_plan_hour: int
    # R1.11
    plan_horizon_days: int = 3
    ai_captions: bool = False
    # False when the server has no Anthropic API key: AI captions cannot run.
    ai_captions_available: bool = False
    # S1.2 (ADR 0021): a Reup source is localized into Vietnamese when its import completes.
    # `allowed` is the server cap STUDIO_AUTO_LOCALIZATION_ENABLED.
    auto_localization: bool = False
    auto_localization_allowed: bool = False
    # ADR 0026: such a video is not stopped to ask about its cost. The two amounts are the
    # server's: past the first a person is asked, past the second nothing is paid for.
    auto_localization_any_cost: bool = False
    localization_cost_limit_micro_usd: int = 0
    localization_cost_stop_micro_usd: int | None = None


class AutomationSwitchesUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    live_publishing: bool | None = None
    comment_automation: bool | None = None
    daily_plan: bool | None = None
    daily_plan_hour: int | None = Field(default=None, ge=0, le=23)
    plan_horizon_days: int | None = Field(default=None, ge=1, le=14)
    ai_captions: bool | None = None
    auto_localization: bool | None = None
    auto_localization_any_cost: bool | None = None


class ProductStep(BaseModel):
    """R2.1: needs_video | waiting_sample | video_not_approved | ready | published."""

    product_id: uuid.UUID
    step: str
    # R1.8: optional; without it posts go out without a link comment.
    has_link: bool
    videos: int
    approved_videos: int
    published_posts: int


class ProductStepList(BaseModel):
    items: list[ProductStep]


class ProductRemovalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ids: list[uuid.UUID] = Field(min_length=1, max_length=200)


class ProductKept(BaseModel):
    """A product that was not deleted, and why: something still uses it."""

    product_id: uuid.UUID
    name: str
    reason: Literal["on_posts", "purchased", "in_production"]


class ProductRemoval(BaseModel):
    deleted: list[uuid.UUID]
    kept: list[ProductKept]
    not_found: list[uuid.UUID] = Field(default_factory=list)


class VideoDeletionCheck(BaseModel):
    """Whether a video can be deleted, and why not (Videos > Delete)."""

    asset_id: uuid.UUID
    title: str
    allowed: bool
    reason: str | None = None


class VideoDeletionRequested(BaseModel):
    asset_id: uuid.UUID
    deletion_requested_at: datetime


class PageStyleSuggestion(BaseModel):
    """AI-suggested Page voice and caption templates; not saved until the person saves."""

    voice: str
    caption_template: str
    no_link_template: str


class CaptionRewriteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ids: list[uuid.UUID] = Field(min_length=1, max_length=200)
    # What to change ("shorter", "do not mention the product"). Without it: a new caption.
    instruction: str | None = Field(default=None, max_length=500)


class CaptionRewriteResult(BaseModel):
    marked: int
