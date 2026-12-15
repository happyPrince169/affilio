"use client";

import type { HandoffBulkResult, MediaAssetSummary } from "@affilio/shared-types";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCheck, LoaderCircle, X } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";

import { canSelectForReview } from "@/components/media/media-card";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { mediaQueries, reviewHandoffBulk } from "@/lib/api/media";
import { reupApi, reupQueries } from "@/lib/api/reup";

export const MAX_BULK_REVIEW = 200;
const NO_PAGE = "none";

/** Ids of the finals on this page still waiting for review. */
export function pendingOnPage(assets: MediaAssetSummary[]): string[] {
  return assets
    .filter((a) => canSelectForReview(a) && a.handoff_status === "pending_review")
    .map((a) => a.id);
}

/** "3 approved", or "3 approved, 1 not: <first error>". */
export function summarizeResults(results: HandoffBulkResult[], verb: string): string {
  const ok = results.filter((r) => r.ok).length;
  const failed = results.filter((r) => !r.ok);
  if (!failed.length) return `${ok} ${verb}`;
  return `${ok} ${verb}, ${failed.length} not: ${failed[0]?.error ?? "error"}`;
}

type Decision = "approved" | "rejected";

export function BulkReviewBar({
  assets,
  selected,
  onSelect,
  onClose,
}: {
  assets: MediaAssetSummary[];
  selected: Set<string>;
  onSelect: (ids: Set<string>) => void;
  onClose: () => void;
}) {
  const queryClient = useQueryClient();
  const [decision, setDecision] = useState<Decision | null>(null);
  const [note, setNote] = useState("");
  const count = selected.size;
  const pending = pendingOnPage(assets);

  const review = useMutation({
    mutationFn: (status: Decision) =>
      reviewHandoffBulk({ asset_ids: [...selected], status, note: note.trim() }),
    onSuccess: (results, status) => {
      const text = summarizeResults(results, status === "approved" ? "approved" : "rejected");
      if (results.every((r) => r.ok)) toast.success(text);
      else toast.warning(text);
      setDecision(null);
      onSelect(new Set(results.filter((r) => !r.ok).map((r) => r.asset_id)));
      void queryClient.invalidateQueries({ queryKey: mediaQueries.all() });
    },
    onError: (error) => toast.error("Could not review", { description: error.message }),
  });

  // R1E: the Page the chosen videos will be posted on, once.
  const pages = useQuery(reupQueries.pages());
  const send = useMutation({
    mutationFn: (page: string | null) => reupApi.targetVideos([...selected], page),
    onSuccess: (result) => {
      toast.success(`${result.changed} video${result.changed === 1 ? "" : "s"} changed`);
      void queryClient.invalidateQueries({ queryKey: reupQueries.all() });
    },
    onError: (error) => toast.error("Could not set the Page", { description: error.message }),
  });

  const open = (next: Decision) => {
    setNote(next === "approved" ? "Approved in bulk" : "");
    setDecision(next);
  };

  return (
    <>
      <div className="sticky top-16 z-10 flex flex-wrap items-center gap-2 rounded-xl border bg-background/95 p-3 shadow-sm backdrop-blur">
        <span className="text-sm font-medium">{count} selected</span>
        <Button
          size="sm"
          variant="outline"
          onClick={() => onSelect(new Set([...selected, ...pending].slice(0, MAX_BULK_REVIEW)))}
          disabled={pending.length === 0}
        >
          Select all waiting on this page ({pending.length})
        </Button>
        {count ? (
          <Button size="sm" variant="ghost" onClick={() => onSelect(new Set())}>
            Clear
          </Button>
        ) : null}
        {(pages.data?.pages ?? []).length ? (
          <label className="flex items-center gap-2 text-sm">
            Post on
            <select
              className="h-8 rounded-md border bg-background px-2 text-sm outline-none focus-visible:ring-2 disabled:opacity-60"
              aria-label={`Post ${count} selected on`}
              value=""
              disabled={count === 0 || send.isPending}
              onChange={(e) =>
                e.target.value && send.mutate(e.target.value === NO_PAGE ? null : e.target.value)
              }
            >
              <option value="">Choose a Page</option>
              {(pages.data?.pages ?? []).map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
              <option value={NO_PAGE}>No Page of its own</option>
            </select>
          </label>
        ) : null}
        <div className="ml-auto flex flex-wrap gap-2">
          <Button size="sm" onClick={() => open("approved")} disabled={count === 0}>
            <CheckCheck /> Approve ({count})
          </Button>
          <Button
            size="sm"
            variant="outline"
            onClick={() => open("rejected")}
            disabled={count === 0}
          >
            Reject ({count})
          </Button>
          <Button size="sm" variant="ghost" onClick={onClose} aria-label="Stop selecting">
            <X /> Done
          </Button>
        </div>
      </div>

      <Dialog open={decision !== null} onOpenChange={(v) => (v ? null : setDecision(null))}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>
              {decision === "approved" ? "Approve" : "Reject"} {count} video
              {count === 1 ? "" : "s"}?
            </DialogTitle>
            <DialogDescription>
              {decision === "approved"
                ? "Approved videos can be planned and posted by autopilot."
                : "Rejected videos are never posted. The editor sees your note."}
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-1.5">
            <Label htmlFor="bulk-note">Note (required, shown to the editor)</Label>
            <Textarea
              id="bulk-note"
              rows={3}
              value={note}
              onChange={(e) => setNote(e.target.value)}
            />
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setDecision(null)}>
              Cancel
            </Button>
            <Button
              onClick={() => decision && review.mutate(decision)}
              disabled={review.isPending || !note.trim()}
            >
              {review.isPending ? <LoaderCircle className="animate-spin" /> : null}
              {decision === "approved" ? "Approve" : "Reject"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}
