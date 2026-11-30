"use client";

import type {
  PlanResponse,
  SkipReason,
  TodayBoard,
  TodayCard,
  TodayEdit,
} from "@affilio/shared-types";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCheck, ExternalLink, LoaderCircle, Sparkles, TriangleAlert, X } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { toast } from "sonner";

import { useAuth } from "@/components/auth/auth-provider";
import { NeedsAttention } from "@/components/autopilot/exceptions-view";
import {
  type PickedProduct,
  ProductLinksPicker,
} from "@/components/autopilot/product-links-picker";
import { PageHeader } from "@/components/layout/page-header";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { Textarea } from "@/components/ui/textarea";
import { approveAll, autopilotQueries, editPost, planDay } from "@/lib/api/autopilot";
import { runSimpleAction } from "@/lib/api/publishing";
import { toLocalInputValue, zonedInputToIso } from "@/lib/format";

export const SKIP_LABEL: Record<SkipReason, string> = {
  no_product: "no product picked on the video",
  multiple_products: "linked to more than one product",
  product_inactive: "product is paused or archived",
  no_affiliate_link: "product has no affiliate link",
  already_planned_today: "already planned today",
  already_on_every_page: "already posted on every autopilot Page",
  no_page_capacity: "no free time left on the Pages today",
  blocked_by_page_rules: "blocked by a Page's category rules",
  could_not_create: "could not be created",
};

const STATUS_LABEL: Record<string, string> = {
  draft: "Edited, waiting for approval",
  ready_for_review: "Waiting for approval",
  approved: "Approved",
  scheduled: "Scheduled",
  ready_to_publish: "Publishing soon",
  publishing: "Publishing",
  published: "Published",
  failed: "Failed",
  needs_reconciliation: "Needs a check",
  cancelled: "Skipped",
};

/** YYYY-MM-DD of `date` in a time zone, plus `offsetDays`. */
export function localDay(date: Date, timeZone: string, offsetDays = 0): string {
  const day = toLocalInputValue(date, timeZone).slice(0, 10);
  if (!offsetDays) return day;
  const shifted = new Date(`${day}T12:00:00Z`);
  shifted.setUTCDate(shifted.getUTCDate() + offsetDays);
  return shifted.toISOString().slice(0, 10);
}

export function formatTime(iso: string | null, timeZone: string): string {
  if (!iso) return "no time";
  return new Intl.DateTimeFormat("vi-VN", {
    timeZone,
    hour: "2-digit",
    minute: "2-digit",
  }).format(new Date(iso));
}

/** Skipped videos grouped by reason, largest group first. */
export function groupSkips(plan: PlanResponse): { reason: SkipReason; titles: string[] }[] {
  const groups = new Map<SkipReason, string[]>();
  for (const skip of plan.skipped) {
    groups.set(skip.reason, [...(groups.get(skip.reason) ?? []), skip.media_title]);
  }
  return [...groups.entries()]
    .map(([reason, titles]) => ({ reason, titles }))
    .sort((a, b) => b.titles.length - a.titles.length);
}

/** Products currently linked to the post, as the picker shows them. */
export function pickedFromCard(card: TodayCard): PickedProduct[] {
  const seen = new Set<string>();
  const picked: PickedProduct[] = [];
  for (const link of card.links) {
    if (!link.product_id || seen.has(link.product_id)) continue;
    seen.add(link.product_id);
    picked.push({ id: link.product_id, name: link.product_name ?? link.url });
  }
  return picked;
}

function PostCard({
  card,
  timeZone,
  canEdit,
  canApprove,
}: {
  card: TodayCard;
  timeZone: string;
  canEdit: boolean;
  canApprove: boolean;
}) {
  const queryClient = useQueryClient();
  const pub = card.publication;
  const initialProducts = pickedFromCard(card);
  const [caption, setCaption] = useState(card.caption ?? "");
  const [products, setProducts] = useState<PickedProduct[]>(initialProducts);
  const [time, setTime] = useState(() =>
    pub.scheduled_at ? toLocalInputValue(pub.scheduled_at, timeZone) : "",
  );
  const refresh = () => queryClient.invalidateQueries({ queryKey: autopilotQueries.all() });
  const fail = (title: string) => (error: Error) =>
    toast.error(title, { description: error.message });

  const captionChanged = caption.trim() !== (card.caption ?? "").trim();
  const productsChanged =
    products.map((p) => p.id).join() !== initialProducts.map((p) => p.id).join();
  const timeChanged =
    pub.scheduled_at !== null && time !== toLocalInputValue(pub.scheduled_at, timeZone);
  const dirty = captionChanged || productsChanged || timeChanged;

  const save = useMutation({
    mutationFn: (approve: boolean) => {
      const body: TodayEdit = { version: pub.version, approve };
      if (captionChanged) body.caption = caption;
      if (productsChanged) body.product_ids = products.map((p) => p.id);
      if (timeChanged) {
        const iso = zonedInputToIso(time, timeZone);
        if (!iso) throw new Error("Pick a date and time");
        body.scheduled_at = iso;
      }
      return editPost(pub.id, body);
    },
    onSuccess: (saved, approve) => {
      toast.success(
        approve ? `Approved for ${formatTime(saved.publication.scheduled_at, timeZone)}` : "Saved",
      );
      void refresh();
    },
    onError: fail("Could not save"),
  });
  const skip = useMutation({
    mutationFn: () =>
      runSimpleAction(pub.id, "cancel", { version: pub.version, note: "skipped on Today" }),
    onSuccess: () => {
      toast.success("Skipped");
      void refresh();
    },
    onError: fail("Could not skip"),
  });

  // Pending posts: editors edit, admins approve. Approved posts: admins only (they stay
  // approved: saving re-approves and keeps the time unless it was changed).
  const editable = card.editable && (card.pending ? canEdit : canApprove);
  const busy = save.isPending || skip.isPending;
  const problem = pub.status === "failed" || pub.status === "needs_reconciliation";

  return (
    <li
      className={`grid gap-4 rounded-xl border p-4 sm:grid-cols-[112px_minmax(0,1fr)] ${
        pub.status === "cancelled" ? "opacity-60" : ""
      }`}
      data-testid="today-card"
    >
      <div className="aspect-[9/16] w-28 overflow-hidden rounded-lg bg-muted">
        {pub.thumbnail_url ? (
          // eslint-disable-next-line @next/next/no-img-element -- authenticated API thumbnail
          <img src={pub.thumbnail_url} alt="" className="size-full object-cover" />
        ) : null}
      </div>
      <div className="min-w-0 space-y-3">
        <div className="flex flex-wrap items-center gap-2">
          <span className="font-mono text-sm tabular-nums">
            {formatTime(pub.scheduled_at, timeZone)}
          </span>
          <span className="font-medium">{pub.account_display_name}</span>
          <Badge variant={problem ? "destructive" : card.pending ? "secondary" : "outline"}>
            {STATUS_LABEL[pub.status] ?? pub.status}
          </Badge>
          {pub.media_readiness === "needs_export" || pub.media_readiness === "not_final" ? (
            <Badge variant="destructive">video not publish-ready</Badge>
          ) : null}
          <span className="truncate text-sm text-muted-foreground">· {pub.media_title}</span>
        </div>
        {editable ? (
          <div className="space-y-3">
            <Textarea
              rows={4}
              value={caption}
              onChange={(e) => setCaption(e.target.value)}
              aria-label={`Caption for ${pub.media_title}`}
              disabled={busy}
            />
            <div className="space-y-1">
              <p className="text-xs font-medium text-muted-foreground">
                Affiliate links (one comment each)
              </p>
              <ProductLinksPicker value={products} onChange={setProducts} disabled={busy} />
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <Input
                type="datetime-local"
                className="w-auto"
                value={time}
                onChange={(e) => setTime(e.target.value)}
                aria-label={`Time for ${pub.media_title}`}
                disabled={busy}
              />
              {dirty ? (
                <Button
                  size="sm"
                  variant={card.pending ? "outline" : "default"}
                  disabled={busy}
                  onClick={() => save.mutate(false)}
                >
                  {save.isPending ? <LoaderCircle className="animate-spin" /> : null}
                  {card.pending ? "Save" : "Save (stays approved)"}
                </Button>
              ) : null}
              {card.pending && canApprove ? (
                <Button size="sm" disabled={busy} onClick={() => save.mutate(true)}>
                  <CheckCheck /> {dirty ? "Save & approve" : "Approve"}
                </Button>
              ) : null}
              <Button size="sm" variant="ghost" disabled={busy} onClick={() => skip.mutate()}>
                <X /> Skip
              </Button>
            </div>
          </div>
        ) : (
          <>
            <p className="text-sm whitespace-pre-wrap text-muted-foreground">{card.caption}</p>
            {card.links.length ? (
              <ul className="space-y-0.5 text-sm">
                {card.links.map((link, i) => (
                  <li key={`${link.url}-${i}`} className="truncate">
                    {i + 1}. {link.product_name ?? "Link"}:{" "}
                    <a href={link.url} target="_blank" rel="noreferrer" className="underline">
                      {link.url}
                    </a>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="text-xs text-muted-foreground">No affiliate link.</p>
            )}
          </>
        )}
        {card.hashtags.length ? (
          <p className="text-xs text-muted-foreground">
            {card.hashtags.map((t) => `#${t}`).join(" ")}
          </p>
        ) : null}
        <Link
          href={`/distribution/publications/${pub.id}`}
          className="inline-flex items-center gap-1 text-xs underline"
        >
          Open publication <ExternalLink className="size-3" />
        </Link>
      </div>
    </li>
  );
}

function Notices({ board }: { board: TodayBoard }) {
  const notes: { title: string; text: string }[] = [];
  if (!board.pages.length)
    notes.push({
      title: "No Page has autopilot on",
      text: "Switch autopilot on for a Page under Accounts. Only those Pages receive planned posts.",
    });
  if (!board.live_publishing_enabled)
    notes.push({
      title: "Live publishing is off",
      text: "Approved posts stay scheduled but are not sent to Facebook. Turn it on under Settings → Automation.",
    });
  else if (!board.comment_automation_enabled)
    notes.push({
      title: "Link comments are off",
      text: "Reels are published without the product link in the first comment. Turn it on under Settings → Automation.",
    });
  if (!board.daily_plan_enabled)
    notes.push({
      title: "Daily planning is off",
      text: `Posts are planned only when someone presses Plan now. Turn it on under Settings → Automation to plan at ${board.plan_hour}:00 every day.`,
    });
  if (!notes.length) return null;
  return (
    <div className="grid gap-3">
      {notes.map((n) => (
        <Alert key={n.title}>
          <TriangleAlert />
          <AlertTitle>{n.title}</AlertTitle>
          <AlertDescription>{n.text}</AlertDescription>
        </Alert>
      ))}
    </div>
  );
}

function PlanSummary({ plan }: { plan: PlanResponse }) {
  const groups = groupSkips(plan);
  return (
    <div className="space-y-2 rounded-xl border p-4 text-sm" data-testid="plan-summary">
      <p className="font-medium">
        Planned {plan.planned.length} post{plan.planned.length === 1 ? "" : "s"}
        {groups.length
          ? `, ${plan.skipped.length} video${plan.skipped.length === 1 ? "" : "s"} not used`
          : ""}
        .
      </p>
      {groups.length ? (
        <ul className="space-y-1 text-muted-foreground">
          {groups.map((g) => (
            <li key={g.reason}>
              {g.titles.length} · {SKIP_LABEL[g.reason] ?? g.reason}
              {g.titles.length <= 3 ? `: ${g.titles.join(", ")}` : ""}
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}

export function TodayView() {
  const { can, timezone } = useAuth();
  const tz = timezone || "UTC";
  const queryClient = useQueryClient();
  const [offset, setOffset] = useState(0);
  const day = localDay(new Date(), tz, offset);
  const board = useQuery(autopilotQueries.today(day));
  const [lastPlan, setLastPlan] = useState<PlanResponse | null>(null);
  const refresh = () => queryClient.invalidateQueries({ queryKey: autopilotQueries.all() });

  const plan = useMutation({
    mutationFn: () => planDay({ day }),
    onSuccess: (result) => {
      setLastPlan(result);
      toast.success(`Planned ${result.planned.length} post(s)`);
      void refresh();
    },
    onError: (error) => toast.error("Could not plan", { description: error.message }),
  });
  const pending = (board.data?.cards ?? []).filter((c) => c.pending);
  const approve = useMutation({
    mutationFn: () =>
      approveAll(pending.map((c) => ({ id: c.publication.id, version: c.publication.version }))),
    onSuccess: (results) => {
      const ok = results.filter((r) => r.ok).length;
      const failed = results.filter((r) => !r.ok);
      if (failed.length)
        toast.warning(`${ok} approved, ${failed.length} not approved`, {
          description: failed[0]?.error ?? undefined,
        });
      else toast.success(`${ok} post${ok === 1 ? "" : "s"} approved and scheduled`);
      void refresh();
    },
    onError: (error) => toast.error("Could not approve", { description: error.message }),
  });

  return (
    <div className="space-y-6">
      <PageHeader
        title="Today"
        description="What needs you first, then the day's planned posts: check them and approve them all at once."
        actions={
          can("approve") ? (
            <div className="flex flex-wrap gap-2">
              <Button variant="outline" onClick={() => plan.mutate()} disabled={plan.isPending}>
                {plan.isPending ? <LoaderCircle className="animate-spin" /> : <Sparkles />} Plan now
              </Button>
              <Button
                onClick={() => approve.mutate()}
                disabled={approve.isPending || pending.length === 0}
              >
                {approve.isPending ? <LoaderCircle className="animate-spin" /> : <CheckCheck />}{" "}
                Approve all ({pending.length})
              </Button>
            </div>
          ) : null
        }
      />
      <NeedsAttention />
      <div className="flex flex-wrap items-center gap-2">
        {[
          { label: "Today", value: 0 },
          { label: "Tomorrow", value: 1 },
        ].map((option) => (
          <Button
            key={option.value}
            size="sm"
            variant={offset === option.value ? "default" : "outline"}
            onClick={() => {
              setOffset(option.value);
              setLastPlan(null);
            }}
          >
            {option.label}
          </Button>
        ))}
        <span className="font-mono text-sm text-muted-foreground">
          {day} · {tz}
        </span>
      </div>
      {board.isPending ? (
        <Skeleton className="h-64 rounded-xl" />
      ) : board.isError ? (
        <Alert variant="destructive">
          <TriangleAlert />
          <AlertTitle>Could not load Today</AlertTitle>
          <AlertDescription>{board.error.message}</AlertDescription>
        </Alert>
      ) : (
        <>
          <div className="flex flex-wrap gap-2 text-sm">
            <Badge variant="secondary">{board.data.counts.to_review} to approve</Badge>
            <Badge variant="outline">{board.data.counts.approved} approved</Badge>
            <Badge variant="outline">{board.data.counts.published} published</Badge>
            <Badge variant="outline">{board.data.counts.skipped} skipped</Badge>
            {board.data.counts.problems + board.data.counts.link_tasks > 0 ? (
              <Link href="#attention">
                <Badge variant="destructive">
                  {board.data.counts.problems + board.data.counts.link_tasks} need attention
                </Badge>
              </Link>
            ) : null}
          </div>
          <Notices board={board.data} />
          {lastPlan ? <PlanSummary plan={lastPlan} /> : null}
          {board.data.cards.length === 0 ? (
            <p className="rounded-xl border border-dashed px-6 py-16 text-center text-sm text-muted-foreground">
              Nothing planned for {day}.{" "}
              {can("approve") ? "Press Plan now to plan it." : "An admin can plan it."}
            </p>
          ) : (
            <ul className="space-y-3">
              {board.data.cards.map((card) => (
                <PostCard
                  key={`${card.publication.id}:${card.publication.version}`}
                  card={card}
                  timeZone={tz}
                  canEdit={can("edit")}
                  canApprove={can("approve")}
                />
              ))}
            </ul>
          )}
        </>
      )}
    </div>
  );
}
