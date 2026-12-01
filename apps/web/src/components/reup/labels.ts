import type { SourceClass } from "@affilio/shared-types";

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
