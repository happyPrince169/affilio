/** Storage lifecycle (L1, ADR 0025). Mirrors apps/api/src/affilio/modules/retention/schemas.py. */

export const CANDIDATE_CLASSES = [
  "original_published",
  "original_unused",
  "source_used",
  "source_unused",
] as const;
export type CandidateClass = (typeof CANDIDATE_CLASSES)[number];

export type HeldReason =
  | "removal_requested"
  | "client_footage"
  | "work_in_progress"
  | "project_open"
  | "job_open"
  | "final_in_review"
  | "final_not_published"
  | "final_never_published"
  | "not_due";

export interface RetentionCandidate {
  variant_id: string;
  asset_id: string;
  title: string;
  root_key: string;
  /** Relative to its root; never an absolute path. */
  relative_path: string;
  size_bytes: number;
  kind: CandidateClass;
  /** What the window counts from. */
  reference_at: string;
  due_at: string;
}

export interface RetentionClassTotal {
  kind: CandidateClass;
  window_days: number;
  files: number;
  size_bytes: number;
}

export interface RetentionHeldTotal {
  reason: HeldReason;
  files: number;
  size_bytes: number;
}

export interface RetentionCandidatesPage {
  generated_at: string;
  summary: {
    files: number;
    size_bytes: number;
    /** Every class, also the empty ones. */
    by_class: RetentionClassTotal[];
    /** Only the reasons that occur. */
    held: RetentionHeldTotal[];
  };
  items: RetentionCandidate[];
  page: number;
  page_size: number;
  total: number;
  total_pages: number;
}
