import type {
  ReupFinalState,
  SourceClass,
  StudioLocalization,
  StudioLocalizationNotice,
  StudioLocalizationStage,
  StudioLocalizationState,
} from "@affilio/shared-types";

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

// ------------------------------------------------------ Vietnamese versions (S1.2)

type Tone = "ok" | "wait" | "act";

export const LOCALIZATION_STATES: Record<StudioLocalizationState, { label: string; tone: Tone }> = {
  waiting: { label: "Waiting", tone: "wait" },
  processing: { label: "Processing", tone: "wait" },
  awaiting_approval: { label: "Needs your approval", tone: "act" },
  ready: { label: "Ready for review", tone: "ok" },
  needs_attention: { label: "Needs attention", tone: "act" },
  failed: { label: "Failed", tone: "act" },
  cancelled: { label: "Cancelled", tone: "wait" },
};

/** The same states, short enough for a card in the library. */
export const LOCALIZATION_BADGES: Record<StudioLocalizationState, string> = {
  waiting: "VI · waiting",
  processing: "VI · in progress",
  awaiting_approval: "VI · needs a yes",
  ready: "VI · ready",
  needs_attention: "VI · check it",
  failed: "VI · failed",
  cancelled: "VI · cancelled",
};

/** A colour of its own for each state, so a library of cards can be read at a glance: filled,
 * and the same in the light and the dark theme. The words still say it for whoever cannot
 * tell the colours apart. */
export const LOCALIZATION_BADGE_TONES: Record<StudioLocalizationState, string> = {
  waiting: "border-transparent bg-slate-500 text-white",
  processing: "border-transparent bg-sky-600 text-white",
  awaiting_approval: "border-transparent bg-violet-600 text-white",
  ready: "border-transparent bg-emerald-600 text-white",
  needs_attention: "border-transparent bg-amber-400 text-black",
  failed: "border-transparent bg-red-600 text-white",
  cancelled: "border-dashed bg-transparent text-muted-foreground",
};

/** What is being done, in the operator's words. The technical stage stays in the details. */
export const LOCALIZATION_STEPS: Record<StudioLocalizationStage, string> = {
  queued: "Getting the sound",
  prepared: "Listening to what is said",
  transcribed: "Writing the Vietnamese",
  scripted: "Recording the voice",
  voiced: "Putting the voice on the video",
  mixed: "Preparing the render",
  requested: "Rendering the video",
};

export const LOCALIZATION_STAGE_NAMES: Record<StudioLocalizationStage, string> = {
  queued: "Queued",
  prepared: "Sound extracted",
  transcribed: "Speech recognised",
  scripted: "Vietnamese written",
  voiced: "Voice recorded",
  mixed: "Voice track made",
  requested: "Render requested",
};

const REASONS: Record<string, string> = {
  no_speech:
    "Nobody speaks in this video. It was reframed and Chinese text on it blurred; there is no Vietnamese voice.",
  no_audio: "This video has no sound. It was reframed and Chinese text on it blurred.",
  already_vietnamese: "The speech is already Vietnamese. It was only reframed.",
  voice_fallback:
    "Some lines could not be spoken in time. The original sound was kept and Vietnamese subtitles added.",
  script_failed: "No usable Vietnamese script could be written. It was only reframed.",
  over_budget: "The cost limit for one video was reached. It was only reframed.",
  speech_unclear: "The speech could not be understood well. Check the result closely.",
};

/** One sentence under the title: what happened, or what is happening now. */
export function localizationLine(row: StudioLocalization): string {
  if (row.state === "waiting")
    return row.waiting_for_tomorrow
      ? "Today's limit is reached. It continues tomorrow."
      : "Waiting for the Studio PC.";
  if (row.state === "processing") {
    const step = LOCALIZATION_STEPS[row.stage];
    return row.stage === "requested" && row.edit_progress !== null
      ? `${step} (${row.edit_progress}%)`
      : step;
  }
  if (row.state === "awaiting_approval")
    return row.notices.some((n) => n.code === "lines_approval")
      ? "Stopped to ask about lines that cannot be spoken. It is finished when someone agrees."
      : "Stopped before it costs more than one video should. It continues when someone approves.";
  if (row.state === "failed") return row.error ?? "It stopped with an error.";
  if (row.state === "cancelled") return "Cancelled. Nothing was made.";
  const why = row.reason ? REASONS[row.reason] : undefined;
  if (why) return why;
  if (row.mode === "subtitles") return "Vietnamese subtitles are in place, on the original sound.";
  if (row.mode === "dub") return "Vietnamese voice and subtitles are in place.";
  return "Vietnamese voice over the original sound, with subtitles.";
}

export const usd = (micro: number) => (micro ? `$${(micro / 1_000_000).toFixed(4)}` : "free");

/** One sentence for a notice on a Vietnamese version, in words a person can act on. */
/** Dollars and cents, for amounts a person decides on. */
export const dollars = (micro: number | null | undefined) =>
  `$${((micro ?? 0) / 1_000_000).toFixed(2)}`;

export function noticeText(notice: StudioLocalizationNotice): string {
  if (notice.code === "cost_approval") {
    const spent = notice.cost_micro_usd
      ? ` ${dollars(notice.cost_micro_usd)} is spent so far.`
      : " Nothing is spent yet.";
    return `Expected to cost about ${dollars(notice.estimate_micro_usd)}, more than the ${dollars(notice.limit_micro_usd)} one video is meant to cost.${spent} It is an estimate.`;
  }
  if (notice.code === "lines_approval") {
    const count = notice.lines?.length ?? 0;
    return `${count} line${count === 1 ? "" : "s"} cannot be spoken in the time ${count === 1 ? "it has" : "they have"}, whatever was tried. Every other line keeps its voice.`;
  }
  if (notice.code === "over_cost_limit") {
    return `Cost ${dollars(notice.cost_micro_usd)}, more than the ${dollars(notice.limit_micro_usd)} one video is meant to cost. It was finished all the same.`;
  }
  const minutes = Math.round((notice.duration_ms ?? 0) / 60000);
  return `A long video (${minutes} min, ${notice.phrases ?? 0} phrases): its script was written in ${notice.parts ?? 0} parts, so it took longer and cost more.`;
}

/** What a version has cost so far, said on every row: reworks add to the same amount. */
export function costLine(row: StudioLocalization): string | null {
  if (!row.cost_micro_usd) return null;
  const times = `${row.revision} time${row.revision === 1 ? "" : "s"}`;
  // A notice that it cost more than it should already names the amount: only what it adds.
  if (row.notices.some((notice) => notice.code === "over_cost_limit"))
    return row.revision > 0 ? `Made again ${times}; the cost is of all of them` : null;
  return `Cost ${dollars(row.cost_micro_usd)}${row.revision > 0 ? `, made again ${times}` : ""}`;
}

/** Which notice this is, for remembering that it was already shown. */
export function noticeKey(row: { id: string; revision: number }, code: string): string {
  return `${row.id}:${row.revision}:${code}`;
}
