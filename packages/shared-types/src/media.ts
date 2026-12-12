import type {
  CategoryAssignmentSource,
  CategoryFacet,
  CategoryStatus,
  CategorySuggestionStatus,
  IngestSource,
  OwnerMappingStatus,
  UploadStatus,
} from "./domain";

/**
 * Media library contracts (M1). Mirrors `apps/api/src/affilio/modules/media/schemas.py`.
 */

export const MEDIA_ROOT_KINDS = [
  "original",
  "proxy",
  "final",
  "upload",
  "thumbnail",
  "export",
  "working",
  "source",
] as const;
export type MediaRootKind = (typeof MEDIA_ROOT_KINDS)[number];

export const MEDIA_ASSET_STATUSES = ["active", "missing", "unsupported"] as const;
export type MediaAssetStatus = (typeof MEDIA_ASSET_STATUSES)[number];

export const MEDIA_VARIANT_KINDS = [
  "original",
  "proxy",
  "final",
  "thumbnail",
  "export",
  "working",
] as const;
export type MediaVariantKind = (typeof MEDIA_VARIANT_KINDS)[number];

export type MediaVariantStatus = "present" | "missing";
export const MEDIA_ASSET_KINDS = ["footage", "final"] as const; // Studio imports are never listed
export type MediaAssetKind = (typeof MEDIA_ASSET_KINDS)[number];
export const HANDOFF_STATUSES = ["pending_review", "approved", "rejected"] as const;
export type HandoffStatus = (typeof HANDOFF_STATUSES)[number];
export type ThumbnailStatus = "pending" | "ready" | "failed" | "skipped";
export type ScanJobStatus = "queued" | "running" | "succeeded" | "failed" | "cancelled";
export type ScanTrigger = "manual" | "cli" | "scheduled";
export type Orientation = "vertical" | "horizontal" | "square";
export const MEDIA_SORT_KEYS = [
  "newest",
  "oldest",
  "title",
  "duration",
  "size",
  "last_seen",
] as const;
export type MediaSortKey = (typeof MEDIA_SORT_KEYS)[number];

export interface MediaRootStatus {
  id: string;
  key: string;
  kind: MediaRootKind;
  access: "read_only" | "read_write";
  name: string;
  configured: boolean;
  exists: boolean;
  readable: boolean;
  writable: boolean;
  scan_enabled: boolean;
  last_scan_at: string | null;
}

/** Free space, intake and runway of the media volumes (L1, ADR 0025). Bytes, never paths. */
export interface StorageRootUsage {
  key: string;
  name: string;
  configured: boolean;
  /** The server could read the size of this root's volume. */
  measured: boolean;
  tracked_files: number;
  tracked_bytes: number;
  /** Indexed in the window and still present. */
  tracked_intake_bytes: number;
}

export interface StorageVolume {
  root_keys: string[];
  total_bytes: number;
  free_bytes: number;
  /** Growth of the used space scaled to the window; null until a week of samples exists. */
  measured_growth_bytes: number | null;
  history_days: number;
  tracked_intake_bytes: number;
  /** null: the volume is not filling at the moment. */
  runway_months: number | null;
  runway_basis: "measured" | "tracked" | null;
}

export interface StorageIntakeDay {
  day: string;
  files: number;
  added_bytes: number;
}

export interface StorageReport {
  measured_at: string;
  window_days: number;
  volumes: StorageVolume[];
  roots: StorageRootUsage[];
  /** Originals, newest first; the day AFFILIO indexed them. */
  intake_days: StorageIntakeDay[];
}

export interface MediaVariant {
  id: string;
  kind: MediaVariantKind;
  status: MediaVariantStatus;
  root_key: string;
  relative_path: string;
  file_name: string;
  extension: string;
  file_size: number;
  modified_at: string;
  content_hash: string | null;
  duration_seconds: number | null;
  width: number | null;
  height: number | null;
  frame_rate: number | null;
  video_codec: string | null;
  audio_codec: string | null;
  pixel_format: string | null;
  bit_depth: number | null;
  bit_rate: number | null;
  container_format: string | null;
  rotation: number | null;
  probed_at: string | null;
  probe_error: string | null;
  last_seen_at: string;
  missing_since: string | null;
  /** Provenance of derived files (exports); null for scanned files. */
  derived_from_variant_id: string | null;
  recipe_key: string | null;
}

export type ExportJobStatus =
  "queued" | "running" | "ready" | "skipped" | "blocked" | "failed" | "cancelled";
export type ExportTrigger = "manual" | "cli" | "approval" | "publish";

export interface ExportJob {
  id: string;
  media_asset_id: string;
  status: ExportJobStatus;
  trigger: ExportTrigger;
  recipe_key: string;
  attempt: number;
  max_attempts: number;
  requested_by: string | null;
  error_code: string | null;
  error: string | null;
  stats: Record<string, unknown>;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  heartbeat_at: string | null;
}

export type AssetExportState =
  | "not_needed"
  | "not_generated"
  | "queued"
  | "processing"
  | "ready"
  | "failed"
  | "blocked"
  | "stale";

/** Publish-ready export state of a final (E2). */
export interface AssetExportStatus {
  state: AssetExportState;
  detail: string | null;
  job: ExportJob | null;
  export: MediaVariant | null;
  can_export: boolean;
}

export interface AssetCategory {
  category_id: string;
  slug: string;
  name: string;
  path: string;
  is_primary: boolean;
  assignment_source: CategoryAssignmentSource;
  facet: CategoryFacet | null;
}

export interface MediaAssetSummary {
  id: string;
  title: string;
  /** How the file entered the library and who delivered it (uploads). */
  ingest_source: IngestSource;
  uploaded_by_user_id: string | null;
  revision_of_asset_id: string | null;
  /** Storage root of the main file: `finals` (legacy, read-only) or `uploads` (AFFILIO). */
  root_key: string | null;
  /** Same-origin streaming preview, when a playable file is present. */
  preview_url: string | null;
  /** Folder of the main file relative to its root ("" = root). */
  folder_path: string | null;
  categories: AssetCategory[];
  classification_changed_at: string | null;
  /** "YYYY-MM" (UTC) of the first ingestion; never changed by rescans or moves. */
  production_period: string | null;
  status: MediaAssetStatus;
  asset_kind: MediaAssetKind;
  handoff_status: HandoffStatus | null;
  orientation: Orientation | null;
  duration_seconds: number | null;
  width: number | null;
  height: number | null;
  frame_rate: number | null;
  video_codec: string | null;
  audio_codec: string | null;
  pixel_format: string | null;
  bit_depth: number | null;
  bit_rate: number | null;
  container_format: string | null;
  file_size: number | null;
  relative_path: string | null;
  file_name: string | null;
  has_proxy: boolean;
  /** Publications of this video that are published. */
  published_count: number;
  thumbnail_status: ThumbnailStatus;
  thumbnail_url: string | null;
  duplicate_of_id: string | null;
  first_seen_at: string;
  last_seen_at: string;
  missing_since: string | null;
  created_at: string;
  updated_at: string;
}

export interface MediaAssetDetail extends MediaAssetSummary {
  handoff_note: string | null;
  handoff_reviewed_at: string | null;
  handoff_reviewed_by: string | null;
  probe_error: string | null;
  thumbnail_error: string | null;
  thumbnail_attempts: number;
  rotation: number | null;
  variants: MediaVariant[];
  duplicates: string[];
  /** Finals only (E2). */
  export: AssetExportStatus | null;
}

export interface PaginatedAssets {
  items: MediaAssetSummary[];
  page: number;
  page_size: number;
  total: number;
  total_pages: number;
}

export interface MediaStats {
  total: number;
  footage: number;
  finals: number;
  finals_pending_review: number;
  finals_approved: number;
  finals_rejected: number;
  active: number;
  missing: number;
  unsupported: number;
  duplicates: number;
  with_proxy: number;
  thumbnails_pending: number;
  thumbnails_ready: number;
  thumbnails_failed: number;
  total_bytes: number;
  total_duration_seconds: number;
}

export interface ScanErrorEntry {
  kind: string;
  path: string;
  message: string;
}

export interface ScanJob {
  id: string;
  root_key: string;
  status: ScanJobStatus;
  trigger: ScanTrigger;
  attempt: number;
  max_attempts: number;
  full_rescan: boolean;
  requested_by: string | null;
  next_attempt_at: string | null;
  started_at: string | null;
  finished_at: string | null;
  heartbeat_at: string | null;
  created_at: string;
  stats: Record<string, number>;
  errors: ScanErrorEntry[];
  error: string | null;
}

/** Scan state of one scannable root (originals, finals). */
export interface RootScanState {
  root_key: string;
  current: ScanJob | null;
  last_completed: ScanJob | null;
}

export interface ScanStatus {
  /** Organization-wide view (any root); `by_root` carries the same per scannable root. */
  current: ScanJob | null;
  last_completed: ScanJob | null;
  by_root: RootScanState[];
  roots: MediaRootStatus[];
  worker_hint: string;
}

export interface CreateScanRequest {
  root_key?: string;
  full_rescan?: boolean;
}

export interface HandoffDecision {
  status: HandoffStatus;
  note?: string | null;
}

/** Several finals reviewed at once with one note (max 200); each succeeds or fails alone. */
export interface HandoffBulkDecision {
  asset_ids: string[];
  status: HandoffStatus;
  note: string;
}

export interface HandoffBulkResult {
  asset_id: string;
  ok: boolean;
  status: HandoffStatus | null;
  error: string | null;
}

export interface MediaAssetFilters {
  q?: string;
  status?: MediaAssetStatus;
  asset_kind?: MediaAssetKind;
  handoff_status?: HandoffStatus;
  orientation?: Orientation;
  has_proxy?: boolean;
  video_codec?: string;
  duplicates_only?: boolean;
  category_id?: string;
  uncategorized?: boolean;
  production_period?: string;
  /** Facet filters: a value under the matching facet root. */
  production_owner_id?: string;
  product_category_id?: string;
  content_type_id?: string;
  ingest_source?: IngestSource;
  uploaded_by_user_id?: string;
  /** Videos tabs: "library" hides published videos and (unless asked) rejected ones;
   * "published" shows only videos with a published post; omitted = everything. */
  view?: MediaView;
  sort?: MediaSortKey;
  page?: number;
  page_size?: number;
}

// ---------------------------------------------------------------- classification (M3A.1)

export interface AssetCategoriesUpdate {
  primary_category_id: string | null;
  secondary_category_ids: string[];
}

/** PUT /media/assets/{id}/facets: metadata-only reclassification (the file never moves). */
export interface AssetFacetsUpdate {
  production_owner_category_id?: string | null;
  product_category_id?: string | null;
  content_type_id?: string | null;
}

// ---------------------------------------------------------------- facet suggestions

export interface CategorySuggestion {
  id: string;
  facet: CategoryFacet;
  name: string;
  normalized_name: string;
  root_key: string;
  relative_folder_path: string;
  example_relative_path: string | null;
  status: CategorySuggestionStatus;
  seen_count: number;
  first_seen_at: string;
  last_seen_at: string;
  decided_at: string | null;
  decided_by: string | null;
  note: string | null;
  category_id: string | null;
  category_name: string | null;
}

export interface SuggestionApprove {
  name?: string | null;
  slug?: string | null;
}

export interface SuggestionReject {
  note?: string | null;
}

export interface SuggestionDecision {
  suggestion: CategorySuggestion;
  category_id: string | null;
  reclassified_assets: number;
}

export interface FolderRule {
  id: string;
  media_root_id: string;
  root_key: string;
  relative_folder_path: string;
  category_id: string;
  category_name: string;
  category_path: string;
  include_subfolders: boolean;
  priority: number;
  is_active: boolean;
  created_at: string;
  updated_at: string;
}

export interface FolderRuleCreate {
  media_root_id: string;
  relative_folder_path: string;
  category_id: string;
  include_subfolders?: boolean;
  priority?: number;
  is_active?: boolean;
}

export interface FolderRuleUpdate {
  relative_folder_path?: string;
  category_id?: string;
  include_subfolders?: boolean;
  priority?: number;
  is_active?: boolean;
}

export interface FolderPreview {
  relative_folder_path: string;
  rule: FolderRule | null;
  category_id: string;
  category_name: string;
  fallback: boolean;
  candidates: FolderRule[];
}

export interface FolderReportEntry {
  media_root_id: string;
  root_key: string;
  folder: string;
  file_count: number;
  rule: FolderRule | null;
  mapped: boolean;
}

export interface CategoryCount {
  category_id: string;
  primary_count: number;
}

// ---------------------------------------------------------------- owner mappings (upload track U2)

export interface OwnerMappingCreate {
  user_id: string;
  production_owner_category_id: string;
}

/** The production owner a mapping points at; `status` flags archived owners. */
export interface OwnerCategoryRef {
  id: string;
  slug: string;
  name: string;
  status: CategoryStatus;
}

export interface OwnerMapping {
  id: string;
  user_id: string;
  user_email: string;
  user_display_name: string | null;
  production_owner: OwnerCategoryRef;
  status: OwnerMappingStatus;
  created_at: string;
  updated_at: string;
  revoked_at: string | null;
  created_by_user_id: string | null;
  revoked_by_user_id: string | null;
}

// ---------------------------------------------------------------- editor uploads (upload track U4)
// Contract: docs/architecture/editor-uploads.md section 2. Mirrors media/schemas.py.

export interface UploadCreate {
  filename: string;
  size: number;
  production_owner_category_id: string;
  product_category_id: string;
  content_type_id: string;
  batch_id?: string | null;
  replaces_asset_id?: string | null;
  client_sha256?: string | null;
  /** Admin only: the editor the work is attributed to. */
  submitted_for_user_id?: string | null;
  /** Reup only: sources this video was made from, as the uploader confirmed them. */
  source_asset_ids?: string[];
}

export interface UploadTaxonomyRef {
  id: string;
  slug: string;
  name: string;
}

export interface UploadReview {
  handoff_status: HandoffStatus;
  handoff_note: string | null;
  handoff_reviewed_at: string | null;
  handoff_reviewed_by: string | null;
}

export interface UploadSession {
  id: string;
  status: UploadStatus;
  original_filename: string;
  expected_size: number;
  chunk_bytes: number;
  /** Server-authoritative: resume from here after any interruption. */
  committed_offset: number;
  production_owner: UploadTaxonomyRef;
  production_owner_name: string;
  product_category: UploadTaxonomyRef;
  content_type: UploadTaxonomyRef;
  batch_id: string | null;
  replaces_asset_id: string | null;
  uploaded_by_user_id: string;
  submitted_for_user_id: string | null;
  media_asset_id: string | null;
  /** Only for `duplicate` and only for admins; editors always get null (duplicate privacy). */
  duplicate_of_asset_id: string | null;
  failure_code: string | null;
  failure_detail: string | null;
  finalize_attempts: number;
  review: UploadReview | null;
  /** Resume identity: hash the local file over [last_chunk_offset, committed_offset) and compare. */
  last_chunk_offset: number | null;
  last_chunk_sha256: string | null;
  asset_title: string | null;
  thumbnail_url: string | null;
  created_at: string;
  updated_at: string;
  uploaded_at: string | null;
  completed_at: string | null;
  expires_at: string;
}

/** PATCH /media/uploads/{id}/chunk with headers Upload-Offset, Content-Length, X-Upload-Chunk-Sha256. */
export interface UploadChunkResponse {
  id: string;
  status: UploadStatus;
  committed_offset: number;
  expected_size: number;
  replayed: boolean;
}

export interface UploadLimits {
  chunk_bytes: number;
  max_file_bytes: number;
  max_active_sessions_per_user: number;
  session_ttl_hours: number;
  default_concurrency: number;
}

export interface UploadOptions {
  facets_enabled: boolean;
  can_submit_for_others: boolean;
  owners: UploadTaxonomyRef[];
  product_categories: UploadTaxonomyRef[];
  content_types: UploadTaxonomyRef[];
  allowed_extensions: string[];
  limits: UploadLimits;
}

/** GET /media/uploads/{id}/manifest: digests of the committed chunks (resume identity, U7). */
export interface UploadManifest {
  id: string;
  status: UploadStatus;
  chunk_bytes: number;
  expected_size: number;
  committed_offset: number;
  digests: string[];
}

export type MediaView = "library" | "published";

/** Whether a video can be deleted (only uploads never used in a publication). */
export interface VideoDeletionCheck {
  asset_id: string;
  title: string;
  allowed: boolean;
  reason: string | null;
}
