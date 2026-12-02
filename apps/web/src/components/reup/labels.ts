import type { ReupFinalState, SourceClass } from "@affilio/shared-types";

export const CLASS_LABELS: Record<SourceClass, string> = {
  unknown: "Not sure yet",
  owned: "Our own",
  seller_provided: "From a seller",
  client_provided: "From the client",
  third_party: "Third party",
};

export const CLASS_OPTIONS = (Object.keys(CLASS_LABELS) as SourceClass[]).map((value) => ({
  value,
  label: CLASS_LABELS[value],
}));

/** "Not sure yet" is not an answer to "what are these?". */
export const ANSWERS = CLASS_OPTIONS.filter((o) => o.value !== "unknown");

export const FINAL_STATES: Record<ReupFinalState, { label: string; tone: "ok" | "wait" | "act" }> =
  {
    uploading: { label: "Uploading", tone: "wait" },
    processing: { label: "Processing", tone: "wait" },
    failed: { label: "Failed", tone: "act" },
    duplicate: { label: "Already uploaded", tone: "wait" },
    needs_confirmation: { label: "Needs confirmation", tone: "act" },
    needs_correction: { label: "Sources need fixing", tone: "act" },
    restricted: { label: "Not publishable", tone: "wait" },
    in_review: { label: "In review", tone: "wait" },
    rejected: { label: "Rejected", tone: "act" },
    ready: { label: "Approved", tone: "ok" },
    published: { label: "Published", tone: "ok" },
  };
