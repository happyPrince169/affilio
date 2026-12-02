"use client";

import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { useAuth } from "@/components/auth/auth-provider";
import { LineageDialog } from "@/components/reup/lineage-dialog";
import { projectLine } from "@/components/reup/project-list";
import { FinalBadge } from "@/components/reup/project-view";
import { useReupChange } from "@/components/reup/use-reup-change";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { Skeleton } from "@/components/ui/skeleton";
import { reupApi, reupQueries } from "@/lib/api/reup";
import { askUsageConfirmation } from "@/lib/usage-prompt";

/** Only what someone has to act on. */
export function Overview(props: {
  workspaceId: string;
  onLibrary: (unclassified: boolean) => void;
  onProject: (id: string) => void;
}) {
  const { can } = useAuth();
  const board = useQuery(reupQueries.dashboard(props.workspaceId));
  const [fixing, setFixing] = useState<string | null>(null);
  const retry = useReupChange(
    () => reupApi.retry(props.workspaceId),
    (r) => (r.retried ? `Trying ${r.retried} again` : undefined),
  );
  if (board.isPending) return <Skeleton className="h-48 rounded-xl" aria-busy />;
  if (board.isError) return <p className="text-sm text-destructive">{board.error.message}</p>;
  const b = board.data;
  const failures = [
    b.failed_imports ? `${b.failed_imports} import${b.failed_imports === 1 ? "" : "s"} failed` : "",
    b.failed_sources
      ? `${b.failed_sources} source preview${b.failed_sources === 1 ? "" : "s"} failed`
      : "",
    b.failed_uploads
      ? `${b.failed_uploads} finished video upload${b.failed_uploads === 1 ? "" : "s"} failed`
      : "",
  ].filter(Boolean);
  return (
    <div className="grid gap-4 md:grid-cols-2">
      <Card>
        <CardHeader>
          <CardTitle className="text-base">Sources ready to use</CardTitle>
        </CardHeader>
        <CardContent className="space-y-2 text-sm">
          <p className="text-3xl font-semibold">{b.sources_ready}</p>
          {b.sources_unclassified ? (
            <Button size="sm" variant="outline" onClick={() => props.onLibrary(true)}>
              Classify {b.sources_unclassified}
            </Button>
          ) : (
            <Button size="sm" variant="ghost" onClick={() => props.onLibrary(false)}>
              Open library
            </Button>
          )}
        </CardContent>
      </Card>
      <Card>
        <CardHeader>
          <CardTitle className="text-base">Projects in progress</CardTitle>
        </CardHeader>
        <CardContent className="text-sm">
          {b.projects.length === 0 ? (
            <p className="text-muted-foreground">None.</p>
          ) : (
            <ul className="space-y-1">
              {b.projects.map((p) => (
                <li key={p.id}>
                  <button
                    type="button"
                    className="w-full truncate text-left hover:underline"
                    onClick={() => props.onProject(p.id)}
                  >
                    <span className="font-medium">{p.name}</span>{" "}
                    <span className="text-muted-foreground">{projectLine(p)}</span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </CardContent>
      </Card>
      <Card>
        <CardHeader>
          <CardTitle className="text-base">Finished videos needing attention</CardTitle>
        </CardHeader>
        <CardContent className="text-sm">
          {b.attention.length === 0 ? (
            <p className="text-muted-foreground">Nothing to do.</p>
          ) : (
            <ul className="space-y-2">
              {b.attention.map((f) => (
                <li key={f.final_id} className="flex flex-wrap items-center gap-2">
                  <span className="min-w-0 flex-1 truncate">{f.title}</span>
                  <FinalBadge state={f.state} />
                  {can("edit") ? (
                    f.state === "needs_confirmation" ? (
                      <Button
                        size="sm"
                        onClick={() => askUsageConfirmation({ finalId: f.final_id })}
                      >
                        Confirm
                      </Button>
                    ) : (
                      <Button size="sm" variant="outline" onClick={() => setFixing(f.final_id)}>
                        Fix sources
                      </Button>
                    )
                  ) : null}
                </li>
              ))}
              {b.attention_total > b.attention.length ? (
                <li className="text-muted-foreground">
                  and {b.attention_total - b.attention.length} more
                </li>
              ) : null}
            </ul>
          )}
        </CardContent>
      </Card>
      <Card>
        <CardHeader>
          <CardTitle className="text-base">Processing problems</CardTitle>
        </CardHeader>
        <CardContent className="space-y-2 text-sm">
          {failures.length === 0 ? (
            <p className="text-muted-foreground">Nothing failed.</p>
          ) : (
            <>
              <ul>
                {failures.map((f) => (
                  <li key={f}>{f}</li>
                ))}
              </ul>
              {can("edit") && b.retryable_imports ? (
                <Button
                  size="sm"
                  disabled={retry.isPending}
                  onClick={() => retry.mutate(undefined)}
                >
                  Retry {b.retryable_imports}
                </Button>
              ) : null}
            </>
          )}
        </CardContent>
      </Card>
      <Dialog open={fixing !== null} onOpenChange={(v) => (v ? null : setFixing(null))}>
        <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-lg">
          {fixing ? (
            <LineageDialog
              key={fixing}
              finalId={fixing}
              candidates={[]}
              onDone={() => setFixing(null)}
            />
          ) : null}
        </DialogContent>
      </Dialog>
    </div>
  );
}
