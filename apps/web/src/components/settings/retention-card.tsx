"use client";

import type {
  CandidateClass,
  HeldReason,
  RetentionCandidate,
  RetentionCandidatesPage,
} from "@affilio/shared-types";
import { useQuery } from "@tanstack/react-query";
import { cn } from "cn";
import { Download } from "lucide-react";
import { useState } from "react";

import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { candidatesExportUrl, retentionQueries } from "@/lib/api/retention";
import { formatBytes } from "@/lib/format";

/** What each class is, and what its window counts from. */
export const CLASS_COPY: Record<CandidateClass, { label: string; since: string }> = {
  original_published: {
    label: "Originals of published videos",
    since: "after the last publication",
  },
  original_unused: {
    label: "Originals no video on record was made from",
    since: "after the shoot, or after AFFILIO first indexed them",
  },
  source_used: { label: "Reup sources of approved videos", since: "after the last approval" },
  source_unused: {
    label: "Reup sources nothing was made from",
    since: "after AFFILIO first indexed them",
  },
};

export const HELD_COPY: Record<HeldReason, string> = {
  removal_requested: "Removal already asked for",
  client_footage: "Client footage: no rule yet",
  work_in_progress: "Studio is still working on them",
  project_open: "Their Studio project is not completed",
  job_open: "Their production job is not finished",
  final_in_review: "A video made from them awaits review",
  final_not_published: "A video made from them is not published yet",
  final_never_published:
    "A video made from them was approved long ago and never published: decide what becomes of it",
  not_due: "Not old enough yet",
};

export function fileCount(count: number): string {
  return count === 1 ? "1 file" : `${count} files`;
}

export function dayOf(value: string): string {
  return value.slice(0, 10);
}

function ClassRows({
  report,
  selected,
  onSelect,
}: {
  report: RetentionCandidatesPage;
  selected: CandidateClass | null;
  onSelect: (kind: CandidateClass | null) => void;
}) {
  return (
    <ul className="space-y-1">
      {report.summary.by_class.map((row) => {
        const copy = CLASS_COPY[row.kind];
        const active = selected === row.kind;
        return (
          <li key={row.kind}>
            <button
              type="button"
              aria-pressed={active}
              onClick={() => onSelect(active ? null : row.kind)}
              className={cn(
                "flex w-full flex-wrap items-baseline justify-between gap-x-3 rounded-md border px-3 py-2 text-left text-sm",
                active && "border-primary bg-muted",
              )}
            >
              <span>
                <span className="font-medium">{copy.label}</span>
                <span className="block text-xs text-muted-foreground">
                  {row.window_days} days {copy.since}
                </span>
              </span>
              <span className="text-muted-foreground tabular-nums">
                {fileCount(row.files)} · {formatBytes(row.size_bytes)}
              </span>
            </button>
          </li>
        );
      })}
    </ul>
  );
}

function CandidateTable({ items }: { items: RetentionCandidate[] }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-sm">
        <thead className="text-left text-xs text-muted-foreground">
          <tr>
            <th className="py-1 font-normal">File</th>
            <th className="py-1 font-normal">Counted from</th>
            <th className="py-1 font-normal">Due since</th>
            <th className="py-1 text-right font-normal">Size</th>
          </tr>
        </thead>
        <tbody>
          {items.map((item) => (
            <tr key={item.variant_id} className="border-t align-top">
              <td className="py-1 pr-3">
                <span className="block">{item.title}</span>
                <span className="block font-mono text-xs break-all text-muted-foreground">
                  {item.root_key}/{item.relative_path}
                </span>
              </td>
              <td className="py-1 pr-3 tabular-nums">{dayOf(item.reference_at)}</td>
              <td className="py-1 pr-3 tabular-nums">{dayOf(item.due_at)}</td>
              <td className="py-1 text-right tabular-nums">{formatBytes(item.size_bytes)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function RetentionCard() {
  const [kind, setKind] = useState<CandidateClass | null>(null);
  const [page, setPage] = useState(1);
  const query = useQuery(retentionQueries.candidates({ kind, page }));
  const report = query.data;

  return (
    <Card>
      <CardHeader>
        <CardTitle>Due to leave the NAS</CardTitle>
        <CardDescription>
          Files past their time on the NAS, to archive or delete. A list only: AFFILIO removes
          nothing here, and a finished video is never on it.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-5">
        {query.isPending ? (
          <Skeleton className="h-40 w-full" />
        ) : query.isError || !report ? (
          <Alert variant="destructive">
            <AlertTitle>The list could not be read</AlertTitle>
            <AlertDescription>{query.error?.message}</AlertDescription>
          </Alert>
        ) : (
          <>
            <p className="text-sm">
              <span className="font-medium">
                {fileCount(report.summary.files)} · {formatBytes(report.summary.size_bytes)}
              </span>{" "}
              <span className="text-muted-foreground">are due in all.</span>
            </p>
            <ClassRows
              report={report}
              selected={kind}
              onSelect={(next) => {
                setKind(next);
                setPage(1);
              }}
            />

            {report.summary.held.length > 0 ? (
              <div className="space-y-1.5">
                <p className="text-sm font-medium">Kept back</p>
                <ul className="space-y-1 text-sm">
                  {report.summary.held.map((row) => (
                    <li key={row.reason} className="flex justify-between gap-3 border-t py-1">
                      <span>{HELD_COPY[row.reason]}</span>
                      <span className="text-muted-foreground tabular-nums">
                        {fileCount(row.files)} · {formatBytes(row.size_bytes)}
                      </span>
                    </li>
                  ))}
                </ul>
              </div>
            ) : null}

            <p className="text-xs text-muted-foreground">
              AFFILIO knows a video was made from a file only when that was recorded: Studio
              renders, Reup sources named at upload, and production jobs that list both their
              footage and their finals. Footage edited outside AFFILIO and listed in no job counts
              as used in nothing, so check that class before acting on it.
            </p>

            {report.total === 0 ? (
              <p className="text-sm text-muted-foreground">
                {kind ? "Nothing is due in this class." : "Nothing is due."}
              </p>
            ) : (
              <div className="space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <p className="text-sm font-medium">
                    {kind ? CLASS_COPY[kind].label : "All classes"}: {fileCount(report.total)},
                    longest overdue first
                  </p>
                  <Button asChild variant="outline" size="sm">
                    <a href={candidatesExportUrl(kind)} download>
                      <Download /> Download the list
                    </a>
                  </Button>
                </div>
                <CandidateTable items={report.items} />
                {report.total_pages > 1 ? (
                  <div className="flex items-center justify-end gap-2 text-sm">
                    <Button
                      variant="outline"
                      size="sm"
                      disabled={page <= 1}
                      onClick={() => setPage(page - 1)}
                    >
                      Previous
                    </Button>
                    <span className="text-muted-foreground tabular-nums">
                      Page {report.page} of {report.total_pages}
                    </span>
                    <Button
                      variant="outline"
                      size="sm"
                      disabled={page >= report.total_pages}
                      onClick={() => setPage(page + 1)}
                    >
                      Next
                    </Button>
                  </div>
                ) : null}
              </div>
            )}
          </>
        )}
      </CardContent>
    </Card>
  );
}
