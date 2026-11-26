"use client";

import type { LinkDelivery, LinkExceptionKind, LinkWorkQueue } from "@affilio/shared-types";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Copy, ExternalLink, LoaderCircle, RefreshCw, Search, TriangleAlert } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { toast } from "sonner";

import { useAuth } from "@/components/auth/auth-provider";
import { DistributionTabs } from "@/components/distribution/distribution-tabs";
import { PageHeader } from "@/components/layout/page-header";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import {
  checkLinkDelivery,
  completeLinkDelivery,
  publishingQueries,
  retryLinkDelivery,
} from "@/lib/api/publishing";

export const EXCEPTION_LABEL: Record<LinkExceptionKind, string> = {
  link_incomplete: "Link not delivered",
  permission_failure: "Permission problem",
  unsupported_target: "Comment target not accepted",
  reconciliation_required: "Outcome uncertain",
};

const EXCEPTION_HINT: Record<LinkExceptionKind, string> = {
  link_incomplete: "Automation stopped. Post the comment yourself, or retry if the cause is fixed.",
  permission_failure:
    "The Page token cannot comment. Reconnect the Page with the comment permission, then retry.",
  unsupported_target:
    "Facebook did not accept a comment on this object id. Post it yourself; do not expect a retry to help until the target strategy is changed.",
  reconciliation_required:
    "A comment may already exist. Open the Reel and look before anything is sent again.",
};

/** Minutes until (positive) or since (negative) the proposed resolution deadline. */
export function minutesToDeadline(item: LinkDelivery, now: number): number | null {
  if (!item.sla_due_at) return null;
  return Math.round((new Date(item.sla_due_at).getTime() - now) / 60_000);
}

export function LinkTaskCard({ item, canEdit }: { item: LinkDelivery; canEdit: boolean }) {
  const queryClient = useQueryClient();
  const [commentUrl, setCommentUrl] = useState("");
  const [confirmedEmpty, setConfirmedEmpty] = useState(false);
  const refresh = () => queryClient.invalidateQueries({ queryKey: publishingQueries.all() });
  const fail = (title: string) => (error: Error) =>
    toast.error(title, { description: error.message });

  const check = useMutation({
    mutationFn: () => checkLinkDelivery(item.id),
    onSuccess: (result) => {
      if (result.link_status === "posted") toast.success("Found the Page's comment");
      else toast.message("No comment from the Page was found");
      void refresh();
    },
    onError: fail("Could not check with Facebook"),
  });
  const retry = useMutation({
    mutationFn: () => retryLinkDelivery(item.id, { confirm_no_comment: confirmedEmpty }),
    onSuccess: () => {
      toast.success("Handed back to automation");
      void refresh();
    },
    onError: fail("Could not retry"),
  });
  const complete = useMutation({
    mutationFn: () => completeLinkDelivery(item.id, { comment_url: commentUrl.trim() || null }),
    onSuccess: () => {
      toast.success("Recorded as posted by an operator");
      void refresh();
    },
    onError: fail("Could not record completion"),
  });

  const copy = async () => {
    if (!item.expected_comment) return;
    try {
      await navigator.clipboard.writeText(item.expected_comment);
      toast.success("Comment copied");
    } catch {
      toast.error("Could not copy; select the text instead");
    }
  };

  const kind = item.exception_kind;
  // eslint-disable-next-line react-hooks/purity -- a deadline is relative to the render time
  const minutes = minutesToDeadline(item, Date.now());
  const busy = check.isPending || retry.isPending || complete.isPending;

  return (
    <li className="space-y-3 rounded-xl border p-4" data-testid="link-task">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-medium">{item.page_name ?? "Unknown Page"}</span>
        {kind ? (
          <Badge variant={kind === "reconciliation_required" ? "destructive" : "secondary"}>
            {EXCEPTION_LABEL[kind]}
          </Badge>
        ) : (
          <Badge variant="secondary">Automation stalled</Badge>
        )}
        {item.is_mock ? <Badge variant="outline">Simulated</Badge> : null}
        {minutes !== null ? (
          <span
            className={
              item.sla_overdue
                ? "text-sm font-medium text-destructive"
                : "text-sm text-muted-foreground"
            }
          >
            {item.sla_overdue ? `Overdue by ${-minutes} min` : `Due in ${minutes} min`}
          </span>
        ) : null}
      </div>

      <dl className="grid gap-x-6 gap-y-1 text-sm sm:grid-cols-2">
        <div>
          <dt className="text-muted-foreground">Product</dt>
          <dd>{item.product?.name ?? "Not linked to a product"}</dd>
        </div>
        <div>
          <dt className="text-muted-foreground">Reel</dt>
          <dd>
            {item.reel_url?.startsWith("https://") ? (
              <a
                href={item.reel_url}
                target="_blank"
                rel="noreferrer"
                className="inline-flex items-center gap-1 underline"
              >
                Open Reel <ExternalLink className="size-3.5" />
              </a>
            ) : (
              <Link href={`/distribution/publications/${item.job_id}`} className="underline">
                Open publication
              </Link>
            )}
          </dd>
        </div>
        <div className="sm:col-span-2">
          <dt className="text-muted-foreground">Official affiliate link</dt>
          <dd className="break-all">{item.affiliate_url ?? "None attached to this publication"}</dd>
        </div>
        <div className="sm:col-span-2">
          <dt className="text-muted-foreground">Reason</dt>
          <dd>
            {item.failure_reason ?? "The comment was not confirmed within the automation budget."}
            {item.failure_code ? (
              <span className="ml-1 text-muted-foreground">({item.failure_code})</span>
            ) : null}
          </dd>
        </div>
      </dl>

      {kind ? <p className="text-sm text-muted-foreground">{EXCEPTION_HINT[kind]}</p> : null}

      {item.expected_comment ? (
        <div className="flex items-start gap-2 rounded-md bg-muted p-3">
          <pre className="flex-1 text-sm break-all whitespace-pre-wrap">
            {item.expected_comment}
          </pre>
          <Button variant="outline" size="sm" onClick={() => void copy()}>
            <Copy /> Copy comment
          </Button>
        </div>
      ) : null}

      {canEdit ? (
        <div className="space-y-2">
          <div className="flex flex-wrap items-center gap-2">
            <Button variant="outline" size="sm" disabled={busy} onClick={() => check.mutate()}>
              {check.isPending ? <LoaderCircle className="animate-spin" /> : <Search />} Check
              Facebook
            </Button>
            {item.retry_eligible ? (
              <>
                {item.retry_requires_confirmation ? (
                  <label className="flex items-center gap-2 text-sm">
                    <input
                      type="checkbox"
                      checked={confirmedEmpty}
                      onChange={(event) => setConfirmedEmpty(event.target.checked)}
                    />
                    I looked: the Reel has no comment from the Page
                  </label>
                ) : null}
                <Button
                  variant="outline"
                  size="sm"
                  disabled={busy || (item.retry_requires_confirmation && !confirmedEmpty)}
                  onClick={() => retry.mutate()}
                >
                  {retry.isPending ? <LoaderCircle className="animate-spin" /> : <RefreshCw />}{" "}
                  Retry automatically
                </Button>
              </>
            ) : (
              <span className="text-sm text-muted-foreground">
                {item.retry_blocked_reason ?? "Retry is not available"}
              </span>
            )}
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <Input
              className="max-w-md"
              placeholder="Comment URL (optional, https://…)"
              value={commentUrl}
              onChange={(event) => setCommentUrl(event.target.value)}
              aria-label="Comment URL"
            />
            <Button size="sm" disabled={busy} onClick={() => complete.mutate()}>
              {complete.isPending ? <LoaderCircle className="animate-spin" /> : null} I posted it
              manually
            </Button>
          </div>
        </div>
      ) : null}
    </li>
  );
}

export function LinkQueueNotice({ queue }: { queue: LinkWorkQueue }) {
  const budget = Math.round(queue.automation_budget_seconds / 60);
  const sla = Math.round(queue.sla_seconds / 60);
  return (
    <div className="space-y-3">
      {queue.automation_enabled ? null : (
        <Alert>
          <TriangleAlert />
          <AlertTitle>Comment automation is switched off</AlertTitle>
          <AlertDescription>
            No affiliate comment is posted or tracked for new Reels. Links published through the API
            are not delivered at all until this is enabled.
          </AlertDescription>
        </Alert>
      )}
      <p className="text-sm text-muted-foreground">
        Automation has {budget} minutes after a Reel is published; an open task should be resolved
        within {sla} minutes. AFFILIO sends no notification: this page has to be watched. Pinning a
        comment has no official API and is done in Facebook by hand.
      </p>
    </div>
  );
}

export function LinkTasks() {
  const { can } = useAuth();
  const queue = useQuery(publishingQueries.linkQueue());

  return (
    <div className="space-y-6">
      <PageHeader
        title="Link tasks"
        description="Reels that were published but whose affiliate link is not confirmed as delivered. A published Reel is not a delivered link."
      />
      <DistributionTabs />
      {queue.isPending ? (
        <Skeleton className="h-64 rounded-xl" />
      ) : queue.isError ? (
        <Alert variant="destructive">
          <TriangleAlert />
          <AlertTitle>Could not load link tasks</AlertTitle>
          <AlertDescription>{queue.error.message}</AlertDescription>
        </Alert>
      ) : (
        <>
          <LinkQueueNotice queue={queue.data} />
          {queue.data.items.length === 0 ? (
            <p className="rounded-xl border border-dashed px-6 py-16 text-center text-sm text-muted-foreground">
              No link needs attention.
            </p>
          ) : (
            <ul className="space-y-3">
              {queue.data.items.map((item) => (
                <LinkTaskCard key={item.id} item={item} canEdit={can("edit")} />
              ))}
            </ul>
          )}
        </>
      )}
    </div>
  );
}
