import type { UploadStatus } from "./domain";

/** AFFILIO Studio (F0). Mirrors apps/api/src/affilio/modules/studio/schemas.py. */

export type WorkspaceType = "internal" | "client";
export type StudioProductionMode = "montage" | "dialogue" | "mixed";
export type StudioProjectStatus = "planned" | "active" | "completed" | "archived";
export type StudioSourceType = "real" | "ai_generated" | "imported";
export type StudioMediaType = "video" | "image" | "audio";
export const STUDIO_PROCESSING_STATUSES = [
  "queued",
  "processing",
  "needs_review",
  "ready",
  "failed",
] as const;
export type StudioProcessingStatus = (typeof STUDIO_PROCESSING_STATUSES)[number];
export type StudioProxyState = "unknown" | "missing" | "matched" | "mismatch";
export type StudioIdentification = "unidentified" | "qr" | "manual" | "not_required";
export const STUDIO_RIGHTS_SUBJECTS = [
  "footage",
  "actor",
  "music",
  "font",
  "logo",
  "other",
] as const;
export type StudioRightsSubject = (typeof STUDIO_RIGHTS_SUBJECTS)[number];
export const STUDIO_USAGE_SCOPES = [
  "internal",
  "organic_social",
  "paid_ads",
  "website",
  "client_delivery",
  "any",
] as const;
export type StudioUsageScope = (typeof STUDIO_USAGE_SCOPES)[number];

export interface StudioBrandKit {
  logo_reference: string | null;
  fonts: { name: string; reference: string | null; license_note: string | null }[];
  colors: { name: string; hex: string }[];
  caption_style: {
    font: string | null;
    size: number | null;
    color: string | null;
    background: string | null;
    position: "top" | "middle" | "bottom" | null;
    notes: string | null;
  };
}

export interface StudioWorkspace {
  id: string;
  name: string;
  type: WorkspaceType;
  source_prefix: string | null;
  brand_kit: StudioBrandKit;
}

export interface StudioProject {
  id: string;
  workspace_id: string;
  name: string;
  production_mode: StudioProductionMode;
  status: StudioProjectStatus;
  notes: string | null;
}

export interface StudioLookItem {
  product_id: string | null;
  product_name: string | null;
  sku_label: string | null;
}

export interface StudioLook {
  id: string;
  shoot_id: string;
  name: string;
  notes: string | null;
  items: StudioLookItem[];
}

export interface StudioShoot {
  id: string;
  workspace_id: string;
  project_id: string;
  name: string;
  shoot_date: string | null;
  notes: string | null;
  meta: Record<string, unknown>;
  looks: StudioLook[];
}

export interface StudioProvenance {
  tool?: string | null;
  provider?: string | null;
  model?: string | null;
  version?: string | null;
  prompt?: string | null;
  parameters?: Record<string, unknown> | null;
  rights?: string | null;
  disclosure?: string | null;
}

export interface StudioFootageItem {
  media_asset_id: string;
  title: string;
  relative_path: string;
  duration_seconds: number | null;
  file_size: number;
}

export interface StudioEnrolRequest {
  workspace_id: string;
  project_id?: string | null;
  shoot_id?: string | null;
  source_type?: StudioSourceType;
  asset_ids?: string[];
  relative_paths?: string[];
  slate_not_required?: boolean;
  provenance?: StudioProvenance | null;
  retention_date?: string | null;
}

export interface StudioEnrolResult {
  reference: string;
  ok: boolean;
  asset_id: string | null;
  queued: boolean;
  error: string | null;
}

export interface StudioJob {
  status: "queued" | "running" | "succeeded" | "failed";
  stage: "queued" | "fingerprinted" | "analyzed" | "working_copy" | "shots" | "done";
  attempt: number;
  max_attempts: number;
  error_code: string | null;
  error: string | null;
  stats: Record<string, unknown>;
  started_at: string | null;
  finished_at: string | null;
}

export interface StudioAsset {
  id: string;
  media_asset_id: string;
  workspace_id: string;
  project_id: string | null;
  shoot_id: string | null;
  title: string;
  relative_path: string | null;
  proxy_path: string | null;
  working_path: string | null;
  source_type: StudioSourceType;
  media_type: StudioMediaType;
  processing_status: StudioProcessingStatus;
  processing_error: string | null;
  identification: StudioIdentification;
  review_notes: string[];
  proxy_state: StudioProxyState;
  content_hash: string | null;
  fingerprint: string | null;
  file_size: number | null;
  working_size: number | null;
  width: number | null;
  height: number | null;
  duration_seconds: number | null;
  video_codec: string | null;
  audio_codec: string | null;
  fps_num: number | null;
  fps_den: number | null;
  frame_count: number | null;
  variable_frame_rate: boolean;
  recorded_at: string | null;
  recorded_at_source: string | null;
  provenance: StudioProvenance | null;
  retention_date: string | null;
  notes: string | null;
  reused: boolean;
  preview_url: string | null;
  thumbnail_url: string | null;
  job: StudioJob | null;
  created_at: string;
}

export interface StudioTake {
  id: string;
  studio_asset_id: string;
  shoot_id: string;
  look_id: string | null;
  take_order: number;
  order_source: "timestamp" | "sequence" | "manual";
  in_frame: number;
  out_frame: number;
  source_start_seconds: number;
  source_end_seconds: number;
  recorded_at: string | null;
  identification: StudioIdentification;
  notes: string | null;
}

export interface StudioShot {
  id: string;
  studio_asset_id: string;
  media_asset_id: string;
  take_id: string | null;
  take_order: number | null;
  look_id: string | null;
  look_name: string | null;
  source_title: string;
  source_path: string | null;
  processing_status: StudioProcessingStatus;
  in_frame: number;
  out_frame: number;
  source_in_frame: number;
  source_out_frame: number;
  in_seconds: number;
  out_seconds: number;
  fps_num: number;
  fps_den: number;
  origin: "auto" | "manual";
  is_slate: boolean;
  label: string | null;
  notes: string | null;
  meta: Record<string, unknown>;
  version: number;
  reused: boolean;
  preview_url: string;
  thumbnail_url: string | null;
}

export interface StudioPage<T> {
  items: T[];
  total: number;
  page: number;
  page_size: number;
}

export interface StudioRights {
  id: string;
  workspace_id: string;
  media_asset_id: string | null;
  subject_type: StudioRightsSubject;
  subject_label: string;
  usage_scope: StudioUsageScope[];
  permissions: Record<string, unknown>;
  allowed_workspace_ids: string[];
  starts_at: string | null;
  expires_at: string | null;
  restrictions: string | null;
  retention_date: string | null;
  revoked_at: string | null;
}

export interface StudioReuseDecision {
  allowed: boolean;
  reason: string;
  rights_id: string | null;
}

export interface StudioBaseline {
  id: string;
  workspace_id: string;
  project_id: string | null;
  title: string;
  video_type: "montage" | "dialogue";
  manual_editing_minutes: number;
  final_duration_seconds: number;
  source_clip_count: number;
  revisions: number;
  production_cost: string | null;
  currency: string | null;
  recorded_on: string;
  notes: string | null;
}

export interface StudioEnrolFolderResult {
  added: number;
  refused: StudioEnrolResult[];
  remaining: boolean;
}

export interface StudioSpread {
  average: number | null;
  median: number | null;
  p95: number | null;
  maximum: number | null;
}

/** Measured figures only; nothing here is a forecast. */
export interface StudioMetrics {
  since: string;
  queued: number;
  running: number;
  oldest_queued_seconds: number | null;
  max_running: number;
  succeeded: number;
  failed: number;
  retried: number;
  media_seconds: number;
  source_bytes: number;
  working_bytes: number;
  wait_seconds: StudioSpread;
  run_seconds: StudioSpread;
  work_per_media_second: StudioSpread;
  transfer_in_seconds: StudioSpread;
  publish_seconds: StudioSpread;
  cpu_seconds: StudioSpread;
  peak_rss_mb: StudioSpread;
  disk_read_mb: StudioSpread;
  disk_write_mb: StudioSpread;
  failures: { code: string; count: number }[];
  hosts: { host: string; runs: number; media_seconds: number; run_seconds: number }[];
  storage: {
    original_bytes: number;
    working_bytes: number;
    files: number;
    free_bytes: number | null;
  };
}

export interface StudioWorkerSlot {
  machine_id: string;
  slot: number;
  hostname: string;
  version: string;
  enabled: boolean;
  max_running: number | null;
  limits: Record<string, unknown>;
  capabilities: Record<string, unknown>;
  resources: Record<string, unknown>;
  state: string;
  started_at: string;
  last_seen_at: string;
  stopped_at: string | null;
}

// ------------------------------------------------------------------- Reup (R0A-1)

export const SOURCE_CLASSES = [
  "owned",
  "seller_provided",
  "client_provided",
  "third_party",
  "unknown",
] as const;
export type SourceClass = (typeof SOURCE_CLASSES)[number];
export type UsageContext = "organic_social" | "paid_ads" | "client_delivery" | "other";

/** What the platform's page said about a video when it was imported (R1D). Never refreshed. */
export interface ReupSourceDetails {
  description?: string | null;
  hashtags?: string[];
  posted_at?: string | null;
  collection?: { name: string; episode?: number | null; total?: number | null } | null;
  music_title?: string | null;
  music_author?: string | null;
  ai_generated?: boolean | null;
  stats?: {
    likes?: number | null;
    comments?: number | null;
    favorites?: number | null;
    shares?: number | null;
  } | null;
  read_from?: "page_data" | "screen" | null;
}

export interface ReupCategory {
  id: string;
  name: string;
}

/** The product categories a source can be filed under, and whether AI can choose one. */
export interface ReupCategoryOptions {
  categories: ReupCategory[];
  ai_available: boolean;
}

/** A Page a source can be sent to (R1E): its id and its name. */
export interface ReupPage {
  id: string;
  name: string;
}

export interface ReupPageOptions {
  pages: ReupPage[];
  ai_available: boolean;
}

/** The Page a finished video is for (R1E), and where that was said: on the video itself
 * or on the Reup source it was made from. */
export interface VideoTarget {
  media_asset_id: string;
  target: ReupPage;
  origin: "video" | "source";
}

export interface ReupSource {
  /** Where its Vietnamese version stands (S1.2); null or absent when none was asked for. */
  localization_state?: StudioLocalizationState | null;
  id: string;
  media_asset_id: string;
  workspace_id: string;
  title: string;
  source_class: SourceClass;
  classification_origin: "import" | "operator" | null;
  classified_at: string | null;
  source_platform: string;
  source_url: string | null;
  source_video_id: string | null;
  creator_id: string | null;
  creator_name: string | null;
  acquired_on: string | null;
  import_batch: string | null;
  content_hash: string | null;
  processing_status: StudioProcessingStatus;
  problem: string | null;
  duration_seconds: number | null;
  width: number | null;
  height: number | null;
  created_at: string;
  thumbnail_url: string | null;
  preview_url: string;
  category: ReupCategory | null;
  category_origin: "import" | "ai" | "operator" | null;
  category_ai_state: "pending" | "failed" | null;
  /** R1E: the Page this video will be posted on, once; null while none is chosen. */
  target?: ReupPage | null;
  target_origin?: "import" | "ai" | "operator" | null;
  target_ai_state?: "pending" | "failed" | null;
  details: ReupSourceDetails | null;
}

export interface ReupImportItem {
  source_class?: SourceClass;
  source_platform?: string;
  source_url?: string | null;
  source_video_id?: string | null;
  creator_id?: string | null;
  creator_name?: string | null;
  acquired_on?: string | null;
  /** Either a product category, or `category_ai` to let AI choose; never both. */
  category_id?: string | null;
  category_ai?: boolean;
  details?: ReupSourceDetails | null;
}

export interface ReupImportCreate {
  workspace_id: string;
  filename: string;
  size: number;
  batch_id: string;
  sha256?: string | null;
  item?: ReupImportItem;
}

export type ReupImportState = "uploading" | "processing" | "imported" | "duplicate" | "failed";

export interface ReupImport {
  id: string;
  status: UploadStatus;
  chunk_bytes: number;
  committed_offset: number;
  expected_size: number;
  original_filename: string;
  batch_id: string | null;
  state: ReupImportState;
  message: string | null;
  can_retry: boolean;
  source_id: string | null;
  created_at: string;
}

export interface ReupSummary {
  can_import: boolean;
  max_file_bytes: number;
  allowed_extensions: string[];
  uploading: number;
  processing: number;
  imported: number;
  duplicate: number;
  failed: number;
  retryable: number;
  preparing: number;
  unclassified: number;
  sources: number;
}

/** `statement` is what the operator confirms; it is not proof of permission. */
export interface ReupFinalUsage {
  media_asset_id: string;
  lineage_fingerprint: string;
  sources: {
    media_asset_id: string;
    title: string;
    source_class: SourceClass | null;
    method: "declared" | "content_match" | "render";
  }[];
  confirmation_required: boolean;
  confirmation: {
    id: string;
    lineage_fingerprint: string;
    usage_context: UsageContext;
    note: string | null;
    confirmed_by_user_id: string;
    confirmed_at: string;
  } | null;
  blocked_code: string | null;
  blocked_reason: string | null;
  statement: string;
}

// ----------------------------------------------------------------- Reup projects (R0C)

export type ReupFinalState =
  | "uploading"
  | "processing"
  | "failed"
  | "duplicate"
  | "needs_confirmation"
  | "needs_correction"
  | "restricted"
  | "in_review"
  | "rejected"
  | "ready"
  | "published";

export interface ReupProjectFinal {
  final_id: string | null;
  title: string;
  state: ReupFinalState;
  message: string | null;
  created_at: string;
}

export interface ReupProject {
  id: string;
  workspace_id: string;
  name: string;
  status: StudioProjectStatus;
  created_at: string;
  sources: number;
  finals: number;
  attention: number;
  ready: number;
}

export interface ReupProjectDetail extends ReupProject {
  source_items: ReupSource[];
  final_items: ReupProjectFinal[];
}

export interface ReupAttention {
  final_id: string;
  title: string;
  state: ReupFinalState;
  message: string;
}

export interface ReupDashboard {
  sources_ready: number;
  sources_unclassified: number;
  projects: ReupProject[];
  attention: ReupAttention[];
  attention_total: number;
  failed_imports: number;
  retryable_imports: number;
  failed_sources: number;
  failed_uploads: number;
}

/** POST /studio/reup/projects/{id}/finals. `source_ids` left out: the project's sources. */
export interface ReupFinalCreate {
  filename: string;
  size: number;
  production_owner_category_id: string;
  product_category_id: string;
  content_type_id: string;
  batch_id?: string;
  source_ids?: string[];
}

// ------------------------------------------------------------------- Douyin links (R1)

export type DouyinLinkState =
  "new" | "in_library" | "repeated" | "invalid" | "unsupported" | "unresolved";

/** POST /studio/reup/douyin/check: one pasted link. */
export interface DouyinLink {
  text: string;
  state: DouyinLinkState;
  video_id: string | null;
  url: string | null;
  message: string | null;
}

// ---------------------------------------------------------------------- edits (S1.1)

export type StudioEditStatus = "queued" | "running" | "succeeded" | "failed" | "cancelled";
export type StudioEditStage = "queued" | "planned" | "rendered" | "checked" | "registered";

/** POST /studio/edits. `recipe` and `subtitles` are validated by the API (ADR 0020). */
export interface StudioEditCreate {
  source_id: string;
  recipe: Record<string, unknown>;
  subtitles?: Record<string, unknown> | null;
  request_key?: string | null;
}

export interface StudioEdit {
  id: string;
  workspace_id: string;
  source_id: string;
  recipe_id: string;
  has_subtitles: boolean;
  origin: "manual" | "auto";
  request_key: string;
  status: StudioEditStatus;
  stage: StudioEditStage;
  progress: number;
  cancel_requested: boolean;
  attempt: number;
  max_attempts: number;
  error_code: string | null;
  error: string | null;
  final_asset_id: string | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
}

// --------------------------------------------------------------- localization (S1.2)

export type StudioLocalizationState =
  | "waiting"
  | "processing"
  /** Stopped before paying more than one video is meant to cost: approve or cancel. */
  | "awaiting_approval"
  | "ready"
  | "needs_attention"
  | "failed"
  | "cancelled";
export type StudioLocalizationStage =
  "queued" | "prepared" | "transcribed" | "scripted" | "voiced" | "mixed" | "requested";

/** voiceover: Vietnamese voice over the quieter original; dub: Vietnamese voice alone;
 *  subtitles: the original sound with Vietnamese subtitles. */
export type StudioLocalizationMode = "voiceover" | "dub" | "subtitles";

export interface StudioLocalizationCall {
  stage: string;
  provider: string;
  model: string;
  status: "started" | "succeeded" | "failed";
  cost_micro_usd: number;
}

/** One line of a Vietnamese version, as a person is asked about it. */
export interface StudioLocalizationLine {
  number: number;
  /** The Vietnamese line. */
  text: string;
  /** What was said in the video. */
  source: string;
  start_ms: number;
  end_ms: number;
}

/** Something to tell a person about a version that may well have turned out fine. */
export interface StudioLocalizationNotice {
  code: "cost_approval" | "over_cost_limit" | "long_video" | "lines_approval";
  /** lines_approval: the lines that cannot be spoken; a person agrees to leave them out. */
  lines?: StudioLocalizationLine[] | null;
  cost_micro_usd?: number | null;
  /** cost_approval: what the whole video is expected to cost. */
  estimate_micro_usd?: number | null;
  /** cost_approval: the most "whatever it costs" can mean; null: the server sets no stop. */
  stop_micro_usd?: number | null;
  limit_micro_usd?: number | null;
  parts?: number | null;
  phrases?: number | null;
  duration_ms?: number | null;
}

/** GET /studio/localizations. `calls` is filled on the single-item route only. */
export interface StudioLocalization {
  id: string;
  workspace_id: string;
  source_id: string;
  source_title: string;
  source_seconds: number | null;
  state: StudioLocalizationState;
  stage: StudioLocalizationStage;
  /** no_speech, no_audio, already_vietnamese, voice_fallback, script_failed, over_budget */
  reason: string | null;
  mode: StudioLocalizationMode;
  /** Output speed against the source's, 0.75 to 1.5. */
  speed: number;
  /** How often it was made again (POST …/rework). */
  revision: number;
  notes: string[];
  /** It cost more than one video is meant to, or it was long. Never a failure by itself. */
  notices: StudioLocalizationNotice[];
  waiting_for_tomorrow: boolean;
  attempt: number;
  error_code: string | null;
  error: string | null;
  stats: Record<string, unknown>;
  cost_micro_usd: number;
  /** What the worker expected the whole video to cost, once it knew its length. */
  cost_estimate_micro_usd: number | null;
  /** The most a person allowed this version to cost; null: the limit of one video. */
  cost_approved_micro_usd: number | null;
  /** Finished whatever it costs, up to the server's stop: never stopped to ask. */
  any_cost: boolean;
  edit_id: string | null;
  edit_progress: number | null;
  final_asset_id: string | null;
  created_at: string;
  finished_at: string | null;
  calls: StudioLocalizationCall[];
  /** Set on a finished version longer than a Reel: it can be cut into parts. */
  cut: StudioCutSummary | null;
}

export interface StudioLocalizationCreate {
  source_ids: string[];
  mode?: StudioLocalizationMode;
  speed?: number;
}

/** POST /studio/localizations/{id}/rework: a finished one, made again this way. */
export interface StudioLocalizationRework {
  mode?: StudioLocalizationMode;
  speed?: number;
  /** Finish it whatever it costs, without stopping to ask; the server's stop holds. */
  any_cost?: boolean;
}

/** A long version cut into parts (C1, ADR 0027). */
export type StudioCutState = "asked" | "proposed" | "cutting" | "done" | "failed" | "cancelled";

/** On a version that can be cut: what asking costs, and where its plan stands. */
export interface StudioCutSummary {
  estimate_micro_usd: number;
  plan_id: string | null;
  state: StudioCutState | null;
  parts: number;
  auto: boolean;
}

export interface StudioCutPart {
  number: number;
  start_ms: number;
  end_ms: number;
  duration_ms: number;
  /** Longer than AFFILIO posts as a Reel. */
  over_reel: boolean;
  /** Of `duration_ms`: the end of the part before, said again at the start of this one. */
  recap_ms?: number;
  first_line: number;
  last_line: number;
  lines: number;
  title: string;
  first_text: string | null;
  last_text: string | null;
  edit_id: string | null;
  edit_status: string | null;
  edit_progress: number | null;
  final_asset_id: string | null;
}

export interface StudioCutPlan {
  id: string;
  localization_id: string;
  revision: number;
  state: StudioCutState;
  auto: boolean;
  /** writer | equal | person */
  origin: string | null;
  note: string | null;
  error: string | null;
  line_count: number;
  reel_ms: number;
  cost_micro_usd: number;
  parts: StudioCutPart[];
  /** Every line with its number and time: what a part is split at. */
  lines: { number: number; start_ms: number; text: string }[];
  created_at: string;
  proposed_at: string | null;
  confirmed_at: string | null;
  finished_at: string | null;
}

/** GET /studio/costs: AFFILIO's own record at list prices, Vietnamese versions only. */
export interface StudioCostDay {
  day: string;
  cost_micro_usd: number;
  videos: number;
}

export interface StudioCostVideo {
  localization_id: string;
  title: string;
  month_micro_usd: number;
  /** Over all its revisions, whenever they were made. */
  total_micro_usd: number;
  revision: number;
  state: StudioLocalizationState;
}

export interface StudioCostSummary {
  timezone: string;
  today: string;
  today_micro_usd: number;
  month_micro_usd: number;
  previous_month_micro_usd: number;
  month_videos: number;
  month_average_micro_usd: number | null;
  awaiting_approval: number;
  limit_micro_usd: number;
  stop_micro_usd: number | null;
  /** The last 30 days, oldest first, days without cost included. */
  days: StudioCostDay[];
  top: StudioCostVideo[];
}
