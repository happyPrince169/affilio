"use client";

import type { ReupSummary } from "@affilio/shared-types";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { CircleCheck, LoaderCircle, TriangleAlert } from "lucide-react";
import { useEffect, useRef } from "react";

import { useAuth } from "@/components/auth/auth-provider";
import { type LocalItem, progressOf, WAITING } from "@/components/reup/use-source-import";
import { useReupChange } from "@/components/reup/use-reup-change";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { reupApi, reupQueries } from "@/lib/api/reup";

/** What happens to the videos on their way in. Silent when there is nothing to say. */
export function ImportPanel(props: {
  workspaceId: string;
  summary: ReupSummary | undefined;
  items: LocalItem[];
  onRetryLocal: () => void;
}) {
  const { can } = useAuth();
  const { workspaceId, summary, items } = props;
  const progress = progressOf(items);
  const batch = items.at(-1)?.batchId;
  const failed = useQuery({
    ...reupQueries.imports(workspaceId, "failed"),
    enabled: Boolean(summary?.failed),
  });
  const duplicates = useQuery({
    ...reupQueries.imports(workspaceId, "duplicate", batch),
    enabled: Boolean(batch && summary?.duplicate),
  });
  const retry = useReupChange(
    () => reupApi.retry(workspaceId),
    (r) => (r.retried ? `Trying ${r.retried} again` : undefined),
  );

  // Show new videos in the library as they arrive, without anyone reloading.
  const client = useQueryClient();
  const seen = useRef<string>("");
  const mark = summary
    ? [
        summary.sources,
        summary.imported,
        summary.duplicate,
        summary.failed,
        summary.preparing,
      ].join()
    : "";
  useEffect(() => {
    if (seen.current && mark !== seen.current) {
      void client.invalidateQueries({ queryKey: ["reup", "sources"] });
      void client.invalidateQueries({ queryKey: ["reup", "imports"] });
    }
    seen.current = mark;
  }, [mark, client]);

  const localFailed = items.filter((i) => i.state === "failed");
  const serverFailed = failed.data?.items ?? [];
  const retryable = (summary?.retryable ?? 0) + localFailed.length;
  const twins = duplicates.data?.total ?? 0;
  const busy = progress.active || Boolean(summary?.processing);
  const anything =
    busy || items.length > 0 || Boolean(summary?.failed) || Boolean(summary?.preparing);
  if (!anything) return null;
  return (
    <Card className="py-4" aria-live="polite">
      <CardContent className="space-y-3 text-sm">
        {items.length ? (
          <div className="space-y-1">
            <div className="flex items-center gap-2">
              {progress.active ? (
                <LoaderCircle className="size-4 animate-spin" />
              ) : (
                <CircleCheck className="size-4" />
              )}
              {progress.active
                ? `Uploading ${progress.sent} of ${progress.total}`
                : `${progress.sent} of ${progress.total} uploaded`}
            </div>
            <div
              role="progressbar"
              aria-label="Upload"
              aria-valuenow={progress.percent}
              aria-valuemin={0}
              aria-valuemax={100}
              className="h-2 overflow-hidden rounded-full bg-muted"
            >
              <div className="h-full bg-primary" style={{ width: `${progress.percent}%` }} />
            </div>
            {progress.active ? (
              <p className="text-xs text-muted-foreground">
                Keep this page open until it is done.
                {items.some((i) => i.state === "sending" && i.error === WAITING)
                  ? ` ${WAITING}.`
                  : ""}
              </p>
            ) : null}
          </div>
        ) : null}
        <p className="text-muted-foreground">
          {[
            summary?.processing ? `${summary.processing} being checked` : "",
            summary?.preparing ? `${summary.preparing} previews being prepared` : "",
            twins ? `${twins} already here, not added again` : "",
            !busy && !summary?.failed && !localFailed.length && items.length
              ? "Everything is in the library"
              : "",
          ]
            .filter(Boolean)
            .join(" · ")}
        </p>
        {summary?.failed || localFailed.length ? (
          <div className="space-y-2">
            <div className="flex flex-wrap items-center gap-2">
              <TriangleAlert className="size-4 text-destructive" />
              <span>{(summary?.failed ?? 0) + localFailed.length} could not be imported</span>
              {can("edit") && retryable ? (
                <Button
                  size="sm"
                  disabled={retry.isPending}
                  onClick={() => {
                    props.onRetryLocal();
                    if (summary?.retryable) retry.mutate(undefined);
                  }}
                >
                  Retry {retryable} failed
                </Button>
              ) : null}
            </div>
            <ul className="max-h-40 space-y-1 overflow-y-auto text-xs">
              {localFailed.map((i) => (
                <li key={i.key}>
                  <span className="font-medium">{i.file.name}</span>: {i.error}
                </li>
              ))}
              {serverFailed.map((i) => (
                <li key={i.id}>
                  <span className="font-medium">{i.original_filename}</span>: {i.message}
                </li>
              ))}
            </ul>
          </div>
        ) : null}
      </CardContent>
    </Card>
  );
}
