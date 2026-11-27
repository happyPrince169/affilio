"""Autopilot API payloads (R1.2)."""

from __future__ import annotations

import uuid
from datetime import date, datetime

from pydantic import BaseModel, ConfigDict


class PlanRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Local day in AUTOPILOT_TIMEZONE; today when omitted.
    day: date | None = None
    # Compute the plan and report it without creating anything.
    dry_run: bool = False


class PlannedPostResponse(BaseModel):
    publication_id: uuid.UUID
    media_asset_id: uuid.UUID
    media_title: str
    product_id: uuid.UUID
    product_name: str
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
