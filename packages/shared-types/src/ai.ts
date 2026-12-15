/** AI jobs and the model that does each (AI1, ADR 0029). Mirrors apps/api/src/affilio/modules/ai/schemas.py. */

export const AI_JOBS = [
  "caption",
  "source_category",
  "page_choice",
  "script",
  "screen_text",
  "cut",
] as const;
export type AiJobName = (typeof AI_JOBS)[number];

export interface AiChoice {
  /** `provider:model`. */
  key: string;
  provider: string;
  model: string;
  /** USD per million tokens, as the provider lists them. */
  input_usd_per_million: number;
  output_usd_per_million: number;
  images: boolean;
}

export interface AiJob {
  job: AiJobName;
  /** The choice that answers now; null when the server has no key at all. */
  current: AiChoice | null;
  is_default: boolean;
  default_key: string | null;
  /** Chosen earlier and no longer listed by the server: the default answers instead. */
  unavailable_key: string | null;
  choices: AiChoice[];
  /** False while this job's model cannot be changed here; `fixed_reason` says why. */
  switchable: boolean;
  fixed_reason: string | null;
}

export interface AiJobs {
  jobs: AiJob[];
}

export interface AiJobChoiceUpdate {
  /** A key from the job's `choices`, or null for the server's default. */
  choice: string | null;
}
