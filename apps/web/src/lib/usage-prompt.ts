import { ApiError } from "@/lib/api/client";

/**
 * Publishing and export refuse a video made of third-party or unknown sources until someone
 * confirms their usage. Any action that meets that refusal opens one confirmation dialog
 * (mounted once in the dashboard layout) and, once confirmed, is tried again by itself.
 */
export interface UsagePrompt {
  finalId: string;
  retry?: () => unknown;
}

let listener: ((prompt: UsagePrompt) => void) | null = null;

export function onUsagePrompt(fn: (prompt: UsagePrompt) => void): () => void {
  listener = fn;
  return () => {
    if (listener === fn) listener = null;
  };
}

/** False when no dialog is mounted (outside the dashboard). */
export function askUsageConfirmation(prompt: UsagePrompt): boolean {
  if (!listener) return false;
  listener(prompt);
  return true;
}

export function usageFinalOf(error: unknown): string | null {
  if (!(error instanceof ApiError) || error.code !== "usage_confirmation_required") return null;
  const details = error.details as { media_asset_id?: unknown } | undefined;
  return typeof details?.media_asset_id === "string" ? details.media_asset_id : null;
}
