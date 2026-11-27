"use client";

import type { ExceptionItem, ExceptionSeverity } from "@affilio/shared-types";
import { useQuery } from "@tanstack/react-query";
import { ArrowRight, CircleCheck, TriangleAlert } from "lucide-react";
import Link from "next/link";

import { useAuth } from "@/components/auth/auth-provider";
import { PageHeader } from "@/components/layout/page-header";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { autopilotQueries } from "@/lib/api/autopilot";

const SEVERITY_LABEL: Record<ExceptionSeverity, string> = {
  critical: "Urgent",
  warning: "Needs action",
  info: "Reminder",
};

const KIND_ACTION: Record<ExceptionItem["kind"], string> = {
  link: "Open link tasks",
  publication: "Open publication",
  approval: "Open Today",
  page: "Open Pages",
};

/** "12 min ago", "in 3 h", using minutes, hours or days. */
export function relative(iso: string | null, now: number): string | null {
  if (!iso) return null;
  const minutes = Math.round((new Date(iso).getTime() - now) / 60_000);
  const abs = Math.abs(minutes);
  const text =
    abs < 60
      ? `${abs} min`
      : abs < 48 * 60
        ? `${Math.round(abs / 60)} h`
        : `${Math.round(abs / 1440)} d`;
  return minutes < 0 ? `${text} ago` : `in ${text}`;
}

function Row({ item, timeZone, now }: { item: ExceptionItem; timeZone: string; now: number }) {
  const since = relative(item.since, now);
  const due = relative(item.due_at, now);
  return (
    <li
      className={`grid gap-2 rounded-xl border p-4 sm:grid-cols-[minmax(0,1fr)_auto] sm:items-center ${
        item.severity === "critical" ? "border-destructive/60" : ""
      }`}
      data-testid="exception"
    >
      <div className="min-w-0 space-y-1">
        <div className="flex flex-wrap items-center gap-2">
          <Badge
            variant={
              item.severity === "info"
                ? "outline"
                : item.severity === "critical"
                  ? "destructive"
                  : "secondary"
            }
          >
            {SEVERITY_LABEL[item.severity]}
          </Badge>
          <span className="font-medium">{item.title}</span>
          {item.page_name ? (
            <span className="text-sm text-muted-foreground">· {item.page_name}</span>
          ) : null}
        </div>
        <p className="text-sm text-muted-foreground">{item.detail}</p>
        <p className="font-mono text-xs text-muted-foreground" title={timeZone}>
          {since ? `since ${since}` : null}
          {due ? (
            <span className={item.overdue ? "ml-3 font-medium text-destructive" : "ml-3"}>
              {item.overdue ? `overdue, was due ${due}` : `due ${due}`}
            </span>
          ) : null}
        </p>
      </div>
      <Button asChild size="sm" variant="outline">
        <Link href={item.href}>
          {KIND_ACTION[item.kind]} <ArrowRight />
        </Link>
      </Button>
    </li>
  );
}

export function ExceptionsView() {
  const { timezone } = useAuth();
  const exceptions = useQuery(autopilotQueries.exceptions());
  const now = exceptions.dataUpdatedAt || 0;

  return (
    <div className="space-y-6">
      <PageHeader
        title="Exceptions"
        description="Everything that needs a person, most urgent first. Fix each item on the screen it links to."
      />
      {exceptions.isPending ? (
        <Skeleton className="h-64 rounded-xl" />
      ) : exceptions.isError ? (
        <Alert variant="destructive">
          <TriangleAlert />
          <AlertTitle>Could not load exceptions</AlertTitle>
          <AlertDescription>{exceptions.error.message}</AlertDescription>
        </Alert>
      ) : (
        <>
          {!exceptions.data.notifications_enabled ? (
            <p className="text-sm text-muted-foreground">
              AFFILIO does not send notifications yet. Check this page during the day.
            </p>
          ) : null}
          {exceptions.data.items.length === 0 ? (
            <div className="flex flex-col items-center gap-2 rounded-xl border border-dashed px-6 py-16 text-center text-sm text-muted-foreground">
              <CircleCheck className="size-6 text-success" />
              Nothing needs attention.
            </div>
          ) : (
            <>
              <div className="flex flex-wrap gap-2 text-sm">
                <Badge variant="destructive">{exceptions.data.counts.critical} urgent</Badge>
                <Badge variant="secondary">{exceptions.data.counts.warning} need action</Badge>
                <Badge variant="outline">{exceptions.data.counts.info} reminders</Badge>
              </div>
              <ul className="space-y-3">
                {exceptions.data.items.map((item) => (
                  <Row
                    key={`${item.kind}:${item.ref_id}`}
                    item={item}
                    timeZone={timezone}
                    now={now}
                  />
                ))}
              </ul>
            </>
          )}
        </>
      )}
    </div>
  );
}
