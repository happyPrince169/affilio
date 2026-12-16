"use client";

import type { ExceptionItem, ExceptionSeverity } from "@affilio/shared-types";
import { useQuery } from "@tanstack/react-query";
import { ArrowRight, Bell, CircleCheck, TriangleAlert } from "lucide-react";
import Link from "next/link";
import { useState } from "react";

import { useAuth, useOptionalAuth } from "@/components/auth/auth-provider";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Sheet, SheetContent, SheetHeader, SheetTitle, SheetTrigger } from "@/components/ui/sheet";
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

function Row({
  item,
  timeZone,
  now,
  onOpen,
}: {
  item: ExceptionItem;
  timeZone: string;
  now: number;
  onOpen?: () => void;
}) {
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
        <Link href={item.href} onClick={onOpen}>
          {KIND_ACTION[item.kind]} <ArrowRight />
        </Link>
      </Button>
    </li>
  );
}

/** "Needs attention" at the top of Today (R2.1; was the Exceptions screen). */
export function NeedsAttention() {
  const { timezone } = useAuth();
  const exceptions = useQuery(autopilotQueries.exceptions());
  const now = exceptions.dataUpdatedAt || 0;

  if (exceptions.isPending) return <Skeleton className="h-16 rounded-xl" />;
  if (exceptions.isError)
    return (
      <Alert variant="destructive">
        <TriangleAlert />
        <AlertTitle>Could not load what needs attention</AlertTitle>
        <AlertDescription>{exceptions.error.message}</AlertDescription>
      </Alert>
    );
  const { counts } = exceptions.data;
  // Reminders live under the bell in the top bar (owner, 2026-12-16): here only what is
  // urgent or needs action, so the day's plan is not pushed off the screen.
  const items = exceptions.data.items.filter((item) => item.severity !== "info");
  if (items.length === 0 && counts.info > 0)
    return (
      <p className="flex items-center gap-2 text-sm text-muted-foreground" id="attention">
        <CircleCheck className="size-4 text-success" /> Nothing urgent. {counts.info} reminder
        {counts.info === 1 ? " is" : "s are"} under the bell at the top.
      </p>
    );
  if (items.length === 0)
    return (
      <p className="flex items-center gap-2 text-sm text-muted-foreground" id="attention">
        <CircleCheck className="size-4 text-success" /> Nothing needs attention.
      </p>
    );
  return (
    <section className="space-y-3" id="attention" aria-labelledby="attention-title">
      <div className="flex flex-wrap items-center gap-2">
        <h2 id="attention-title" className="text-base font-semibold">
          Needs attention
        </h2>
        {counts.critical ? <Badge variant="destructive">{counts.critical} urgent</Badge> : null}
        {counts.warning ? <Badge variant="secondary">{counts.warning} need action</Badge> : null}
        {counts.info ? (
          <span className="text-xs text-muted-foreground">
            + {counts.info} reminder{counts.info === 1 ? "" : "s"} under the bell
          </span>
        ) : null}
      </div>
      <ul className="space-y-3">
        {items.map((item) => (
          <Row key={`${item.kind}:${item.ref_id}`} item={item} timeZone={timezone} now={now} />
        ))}
      </ul>
    </section>
  );
}

const SEEN_KEY = "affilio.bell.seen";
const keyOf = (item: ExceptionItem) => `${item.kind}:${item.ref_id}`;

function readSeen(): string[] {
  try {
    const raw = typeof window === "undefined" ? null : window.localStorage.getItem(SEEN_KEY);
    const list: unknown = raw ? JSON.parse(raw) : [];
    return Array.isArray(list) ? list.filter((x): x is string => typeof x === "string") : [];
  } catch {
    return []; // no storage, or something else wrote there: nothing counts as seen
  }
}

/** How many the bell still counts: everything urgent or needing action, and the reminders
 * not looked at yet on this device. A reminder stays in the list until it is dealt with. */
export function unseenCount(items: ExceptionItem[], seen: readonly string[]): number {
  const known = new Set(seen);
  return items.filter((item) => item.severity !== "info" || !known.has(keyOf(item))).length;
}

/** The bell in the top bar: everything that needs attention, reminders included, in a panel
 * that opens from the right. The number is how many there are; red when one is urgent. */
export function NotificationBell() {
  // The top bar is also drawn on pages outside the sign-in guard (not found): no bell there.
  const auth = useOptionalAuth();
  const [open, setOpen] = useState(false);
  const [seen, setSeen] = useState<string[]>(readSeen);
  const exceptions = useQuery({ ...autopilotQueries.exceptions(), enabled: auth !== null });
  const items = exceptions.data?.items ?? [];
  const counts = exceptions.data?.counts;
  const total = unseenCount(items, seen);
  const change = (next: boolean) => {
    setOpen(next);
    if (!next) return;
    // Opening the bell is looking at the reminders: they stop being counted on this device.
    // Only the ones that still exist are kept, so the list never grows.
    const now = items.filter((item) => item.severity === "info").map(keyOf);
    setSeen(now);
    try {
      window.localStorage.setItem(SEEN_KEY, JSON.stringify(now));
    } catch {
      // Not remembered; they are counted again after a reload.
    }
  };
  const urgent = Boolean(counts?.critical);
  const now = exceptions.dataUpdatedAt || 0;
  if (auth === null) return null;
  const timezone = auth.timezone;
  return (
    <Sheet open={open} onOpenChange={change}>
      <SheetTrigger asChild>
        <Button
          variant="ghost"
          size="icon"
          className="relative"
          aria-label={total ? `Notifications: ${total} new` : "Notifications"}
        >
          <Bell />
          {total ? (
            <span
              className={`absolute -top-0.5 -right-0.5 flex h-4 min-w-4 items-center justify-center rounded-full px-1 font-mono text-[10px] leading-none ${
                urgent
                  ? "bg-destructive text-white"
                  : counts?.warning
                    ? "bg-brand text-brand-foreground"
                    : "bg-muted text-foreground"
              }`}
              data-testid="bell-count"
            >
              {total > 99 ? "99+" : total}
            </span>
          ) : null}
        </Button>
      </SheetTrigger>
      <SheetContent
        side="right"
        className="gap-0 data-[side=right]:w-full data-[side=right]:sm:max-w-md"
      >
        <SheetHeader>
          <SheetTitle>Notifications</SheetTitle>
          <p className="text-xs text-muted-foreground">
            {items.length === 0
              ? "Nothing needs attention."
              : [
                  counts?.critical ? `${counts.critical} urgent` : null,
                  counts?.warning ? `${counts.warning} need action` : null,
                  counts?.info ? `${counts.info} reminders` : null,
                ]
                  .filter(Boolean)
                  .join(" · ")}
          </p>
        </SheetHeader>
        <ul className="min-h-0 flex-1 space-y-3 overflow-y-auto px-4 pb-6">
          {items.map((item) => (
            <Row
              key={`${item.kind}:${item.ref_id}`}
              item={item}
              timeZone={timezone}
              now={now}
              onOpen={() => setOpen(false)}
            />
          ))}
        </ul>
      </SheetContent>
    </Sheet>
  );
}
