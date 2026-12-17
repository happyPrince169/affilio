import type { PublicationSummary } from "./publishing";

// Mirrors apps/api/src/affilio/modules/autopilot/schemas.py (R1.2, R1.3).

export interface PlanRequest {
  /** First day in the organization's time zone (YYYY-MM-DD); today when omitted. */
  day?: string;
  /** Days to plan from `day` (1-14); the organization's horizon when omitted. */
  days?: number;
  /** Compute and report the plan without creating anything. */
  dry_run?: boolean;
}

export interface PlannedPost {
  publication_id: string;
  media_asset_id: string;
  media_title: string;
  /** Null for a video posted without an affiliate link (R1.8). */
  product_id: string | null;
  product_name: string | null;
  social_account_id: string;
  page_name: string;
  scheduled_at: string;
  status: string;
  auto_approved: boolean;
}

export type SkipReason =
  | "no_product"
  | "multiple_products"
  | "product_inactive"
  | "no_affiliate_link"
  | "already_planned_today"
  | "already_on_every_page"
  | "target_page_unavailable"
  | "waiting_for_earlier_part"
  | "replaced_by_new_cut"
  | "no_page_capacity"
  | "blocked_by_page_rules"
  | "too_long"
  | "could_not_create";

export interface SkippedVideo {
  media_asset_id: string;
  media_title: string;
  reason: SkipReason;
  detail: string | null;
}

export interface PagePlanSummary {
  social_account_id: string;
  page_name: string;
  usable: boolean;
  reason: string | null;
  daily_limit: number;
  already_scheduled: number;
  free_slots: number;
  planned: number;
}

export interface PlanResponse {
  day: string;
  timezone: string;
  dry_run: boolean;
  planned: PlannedPost[];
  skipped: SkippedVideo[];
  pages: PagePlanSummary[];
  /** Posts whose time passed before they were approved, moved to the earliest free times. */
  moved: number;
  /** Waiting posts taken off the plan (skipped): the planned days had no time left for them. */
  dropped: number;
  /** Waiting posts whose caption AI writes again, because the Page's caption settings changed. */
  captions_refreshed: number;
}

export interface TodayCard {
  publication: PublicationSummary;
  caption: string | null;
  hashtags: string[];
  affiliate_url: string | null;
  product_id: string | null;
  product_name: string | null;
  /** Waiting for review: editable and approvable on Today. */
  pending: boolean;
  /** Every attached link, in order (one comment each). */
  links: TodayLink[];
  /** Can still be edited on Today (pending, or approved and not yet publishing). */
  editable: boolean;
  /** The day it was planned for (YYYY-MM-DD, organization time zone). */
  planned_for: string | null;
  caption_source: "template" | "pending_ai" | "ai" | "human" | null;
  /** `autopilot`: it filled the products from the Page's product categories; such a post
   * waits for a person on every Page. `human`: a person chose them. */
  products_chosen_by: "autopilot" | "human" | null;
  /** The Reel is (or was) published asking for Facebook's AI label. */
  ai_label: boolean;
  /** `page`: as the Page's setting says. `person`: changed on this post. */
  ai_label_from: "page" | "person";
}

export interface TodayLink {
  url: string;
  product_id: string | null;
  product_name: string | null;
}

/** Edit a post on Today; omitted fields stay. An approved post stays approved. */
export interface TodayEdit {
  version: number;
  caption?: string;
  /** Products whose affiliate links go with the post (max 5); [] = no link. */
  product_ids?: string[];
  scheduled_at?: string;
  /** Publish asking for Facebook's AI label (true) or not (false), whatever the Page says. */
  ai_generated?: boolean;
  approve?: boolean;
}

export interface TodayCounts {
  to_review: number;
  approved: number;
  published: number;
  skipped: number;
  problems: number;
  link_tasks: number;
}

export interface TodayPage {
  social_account_id: string;
  page_name: string;
  auto_approve: boolean;
  daily_post_limit: number;
  posting_window_start_hour: number;
  posting_window_end_hour: number;
  usable: boolean;
}

export interface TodayBoard {
  day: string;
  /** The board covers `days` days from `day` (the plan horizon by default). */
  days: number;
  timezone: string;
  daily_plan_enabled: boolean;
  plan_hour: number;
  live_publishing_enabled: boolean;
  comment_automation_enabled: boolean;
  /** Claude writes captions (switch on and a key on the server). */
  ai_captions_enabled: boolean;
  counts: TodayCounts;
  pages: TodayPage[];
  cards: TodayCard[];
}

export interface ApproveItem {
  id: string;
  version: number;
}

export interface ApproveResult {
  id: string;
  ok: boolean;
  status: string | null;
  scheduled_at: string | null;
  error: string | null;
}

export interface MoveRequest {
  version: number;
  scheduled_at: string;
}

// ---- Exceptions (R1.4)

export type ExceptionKind = "link" | "publication" | "approval" | "page";
export type ExceptionSeverity = "critical" | "warning" | "info";

export interface ExceptionItem {
  kind: ExceptionKind;
  severity: ExceptionSeverity;
  title: string;
  detail: string;
  page_name: string | null;
  since: string | null;
  due_at: string | null;
  overdue: boolean;
  /** Where to fix it in the app. */
  href: string;
  ref_id: string;
}

export interface ExceptionList {
  items: ExceptionItem[];
  counts: { critical: number; warning: number; info: number };
  /** No message leaves AFFILIO yet (R2): the list has to be watched. */
  notifications_enabled: boolean;
}

// ---- Settings → Automation (R1.7)

/** Organization switches. `*_allowed` is the server cap: false = turned off on the server. */
export interface AutomationSwitches {
  live_publishing: boolean;
  live_publishing_allowed: boolean;
  comment_automation: boolean;
  comment_automation_allowed: boolean;
  daily_plan: boolean;
  /** 0-23, in the organization's time zone. */
  daily_plan_hour: number;
  /** How many days each plan covers (1-14). */
  plan_horizon_days: number;
  /** Claude writes the captions of planned posts. */
  ai_captions: boolean;
  /** False when the server has no Anthropic API key. */
  ai_captions_available: boolean;
  /** Reup sources are localized into Vietnamese as soon as they are imported (S1.2). */
  auto_localization: boolean;
  /** False while the server cap STUDIO_AUTO_LOCALIZATION_ENABLED is off. */
  auto_localization_allowed: boolean;
  /** Such a video is not stopped to ask about its cost (ADR 0026). */
  auto_localization_any_cost: boolean;
  /** Past this a person is asked first. */
  localization_cost_limit_micro_usd: number;
  /** Past this nothing is paid for on one video; null: the server sets no stop. */
  localization_cost_stop_micro_usd: number | null;
}

export interface AutomationSwitchesUpdate {
  live_publishing?: boolean;
  comment_automation?: boolean;
  daily_plan?: boolean;
  daily_plan_hour?: number;
  plan_horizon_days?: number;
  ai_captions?: boolean;
  auto_localization?: boolean;
  auto_localization_any_cost?: boolean;
}

// ---- Product steps (R2.1)

export type ProductStepName =
  "needs_video" | "waiting_sample" | "video_not_approved" | "ready" | "published";

export interface ProductStep {
  product_id: string;
  step: ProductStepName;
  /** The affiliate link is optional (R1.8): without it, posts have no link comment. */
  has_link: boolean;
  videos: number;
  approved_videos: number;
  published_posts: number;
}

export interface ProductStepList {
  items: ProductStep[];
}

/** AI-suggested Page voice and caption templates (nothing saved until Save). */
export interface PageStyleSuggestion {
  voice: string;
  caption_template: string;
  no_link_template: string;
}

/** POST /autopilot/products/remove: what was deleted, and what was kept because it is used. */
export interface ProductRemoval {
  deleted: string[];
  kept: { product_id: string; name: string; reason: "on_posts" | "purchased" | "in_production" }[];
  not_found: string[];
}
