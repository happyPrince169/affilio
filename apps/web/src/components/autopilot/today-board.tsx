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
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { Textarea } from "@/components/ui/textarea";
import {
  approveAll,
  autopilotQueries,
  editPost,
  planDay,
  rewriteCaptions,
} from "@/lib/api/autopilot";
import { runSimpleAction } from "@/lib/api/publishing";
import { toLocalInputValue, zonedInputToIso } from "@/lib/format";

export const SKIP_LABEL: Record<SkipReason, string> = {
  no_product: "no product picked on the video",
  multiple_products: "linked to more than one product",
  product_inactive: "product is paused or archived",
  no_affiliate_link: "product has no affiliate link",
  already_planned_today: "already planned today",
  already_on_every_page: "already posted on every autopilot Page",
  target_page_unavailable: "the Page it was sent to cannot take posts now",
  waiting_for_earlier_part: "waiting for an earlier part of the same video",
  replaced_by_new_cut: "from a cut that was made again; the new parts are posted instead",
  no_page_capacity: "no free time left on the Pages today",
  blocked_by_page_rules: "blocked by a Page's category rules",
  too_long: "longer than the longest video AFFILIO posts",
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
  selected = false,
  onToggle,
  aiEnabled = false,
}: {
  card: TodayCard;
  timeZone: string;
  canEdit: boolean;
  canApprove: boolean;
  selected?: boolean;
  onToggle?: () => void;
  aiEnabled?: boolean;
}) {
  const queryClient = useQueryClient();
  const pub = card.publication;
  const initialProducts = pickedFromCard(card);
  const [caption, setCaption] = useState(card.caption ?? "");
  const [products, setProducts] = useState<PickedProduct[]>(initialProducts);
  const [aiLabel, setAiLabel] = useState(card.ai_label);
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
  const aiLabelChanged = aiLabel !== card.ai_label;
  const dirty = captionChanged || productsChanged || timeChanged || aiLabelChanged;

  const save = useMutation({
    mutationFn: (approve: boolean) => {
      const body: TodayEdit = { version: pub.version, approve };
      if (captionChanged) body.caption = caption;
      if (productsChanged) body.product_ids = products.map((p) => p.id);
      if (aiLabelChanged) body.ai_generated = aiLabel;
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
  const retry = useMutation({
    mutationFn: () =>
      runSimpleAction(pub.id, "retry", { version: pub.version, note: "retried on Today" }),
    onSuccess: () => {
      toast.success("Retrying: it goes out as soon as the video is ready");
      void refresh();
    },
    onError: fail("Could not retry"),
  });
  // A post being published can be stopped while nothing was asked to be made visible (it
  // waits for its export, uploads, or is processed). It becomes failed: retry it or skip it.
  const stop = useMutation({
    mutationFn: () =>
      runSimpleAction(pub.id, "stop", { version: pub.version, note: "stopped on Today" }),
    onSuccess: () => {
      toast.success("Stopped. Retry it later, or skip it.");
      void refresh();
    },
    onError: fail("Could not stop"),
  });
  const stoppable =
    pub.status === "publishing" && pub.upload?.publish_request_status === "not_sent";
  const [asking, setAsking] = useState(false); // the box for what AI should change
  const [instruction, setInstruction] = useState("");
  const rewrite = useMutation({
    mutationFn: () => rewriteCaptions([pub.id], instruction),
    onSuccess: () => {
      toast.success("AI is writing a new caption");
      setAsking(false);
      setInstruction("");
      void refresh();
    },
    onError: fail("Could not ask AI"),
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
          {card.pending && canApprove && onToggle ? (
            <Checkbox
              checked={selected}
              onCheckedChange={() => onToggle()}
              aria-label={`Select ${pub.media_title}`}
            />
          ) : null}
          <span className="font-mono text-sm tabular-nums">
            {formatTime(pub.scheduled_at, timeZone)}
          </span>
          <span className="font-medium">{pub.account_display_name}</span>
          <Badge variant={problem ? "destructive" : card.pending ? "secondary" : "outline"}>
            {STATUS_LABEL[pub.status] ?? pub.status}
          </Badge>
          {pub.media_readiness === "too_long" ? (
            <Badge variant="destructive" title={pub.media_readiness_detail ?? undefined}>
              too long to post
            </Badge>
          ) : pub.media_readiness === "needs_export" || pub.media_readiness === "not_final" ? (
            <Badge variant="destructive">video not publish-ready</Badge>
          ) : null}
          <span className="truncate text-sm text-muted-foreground">· {pub.media_title}</span>
          {card.products_chosen_by === "autopilot" && card.pending ? (
            <Badge
              variant="outline"
              title="Autopilot added products from this Page's product categories. Check them, change them if you like, then approve."
            >
              products chosen by Autopilot
            </Badge>
          ) : null}
          {card.ai_label && !card.editable ? (
            <Badge variant="outline" title="Published asking Facebook for its AI label.">
              AI label
            </Badge>
          ) : null}
          {card.caption_source === "pending_ai" ? (
            <Badge variant="outline" className="gap-1">
              <Sparkles className="size-3" /> AI writing caption…
            </Badge>
          ) : card.caption_source === "ai" ? (
            <Badge variant="outline" className="gap-1">
              <Sparkles className="size-3" /> AI caption
            </Badge>
          ) : null}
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
            <label className="flex items-center gap-2 text-sm">
              <Checkbox
                checked={aiLabel}
                onCheckedChange={(checked) => setAiLabel(checked === true)}
                disabled={busy}
              />
              Made with AI: ask Facebook for its AI label
              <span className="text-xs text-muted-foreground">
                {aiLabelChanged
                  ? "· changed for this post only"
                  : card.ai_label_from === "person"
                    ? "· set on this post"
                    : "· from the Page's setting"}
              </span>
            </label>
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
              {aiEnabled && card.pending && card.caption_source !== "pending_ai" ? (
                <Button
                  size="sm"
                  variant="ghost"
                  disabled={busy || rewrite.isPending}
                  onClick={() => setAsking(!asking)}
                >
                  <Sparkles /> AI rewrite
                </Button>
              ) : null}
              <Button size="sm" variant="ghost" disabled={busy} onClick={() => skip.mutate()}>
                <X /> Skip
              </Button>
            </div>
            {asking ? (
              <form
                className="space-y-2 rounded-lg border p-3"
                onSubmit={(e) => {
                  e.preventDefault();
                  rewrite.mutate();
                }}
              >
                <Textarea
                  autoFocus
                  rows={2}
                  maxLength={500}
                  aria-label="What should AI change in the caption"
                  placeholder="Muốn AI sửa gì? Ví dụ: ngắn hơn, bỏ emoji, nhắc tên phim ở dòng đầu. Để trống: viết lại từ đầu."
                  value={instruction}
                  onChange={(e) => setInstruction(e.target.value)}
                />
                <div className="flex flex-wrap items-center gap-2">
                  <Button size="sm" type="submit" disabled={busy || rewrite.isPending}>
                    {rewrite.isPending ? <LoaderCircle className="animate-spin" /> : <Sparkles />}
                    {instruction.trim() ? "Rewrite like this" : "Write a new one"}
                  </Button>
                  <Button size="sm" type="button" variant="ghost" onClick={() => setAsking(false)}>
                    Cancel
                  </Button>
                  {dirty ? (
                    <span className="text-xs text-muted-foreground">
                      Your unsaved edits to the caption are replaced.
                    </span>
                  ) : null}
                </div>
              </form>
            ) : null}
          </div>
        ) : (
          <>
            <p className="text-sm whitespace-pre-wrap text-muted-foreground">{card.caption}</p>
            {pub.status === "failed" && canApprove ? (
              <div className="flex flex-wrap items-center gap-2">
                <Button size="sm" disabled={retry.isPending} onClick={() => retry.mutate()}>
                  {retry.isPending ? <LoaderCircle className="animate-spin" /> : null} Retry
                </Button>
                <Button
                  size="sm"
                  variant="ghost"
                  disabled={skip.isPending}
                  onClick={() => skip.mutate()}
                >
                  <X /> Skip
                </Button>
                <span className="text-xs text-muted-foreground">
                  Retry tries again with the same caption and links.
                </span>
              </div>
            ) : null}
            {stoppable && canEdit ? (
              <div className="flex flex-wrap items-center gap-2">
                <Button
                  size="sm"
                  variant="outline"
                  disabled={stop.isPending}
                  onClick={() => stop.mutate()}
                >
                  {stop.isPending ? <LoaderCircle className="animate-spin" /> : <X />} Stop
                </Button>
                <span className="text-xs text-muted-foreground">
                  Nothing was published yet. Stopping makes it a failed post you can retry or
                  skip.
                </span>
              </div>
            ) : null}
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
  if (!board.ai_captions_enabled)
    notes.push({
      title: "AI captions are off",
      text: "Captions come from each Page's template. Turn on Settings → Automation → AI captions (the server needs an Anthropic API key), then use “AI captions” here to rewrite the waiting posts.",
    });
  const converting = board.cards.filter(
    (c) =>
      c.pending &&
      (c.publication.media_readiness === "needs_export" ||
        c.publication.media_readiness === "export_stale"),
  ).length;
  if (converting)
    notes.push({
      title: `${converting} video${converting === 1 ? "" : "s"} still need converting for Facebook`,
      text: "AFFILIO queued them for the exporter (HEVC 10-bit or 4K files become 1080p H.264). They are ready once the badge disappears; the exporter must be running on the NAS.",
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
        {plan.moved
          ? ` ${plan.moved} post${plan.moved === 1 ? "" : "s"} whose time had passed without approval moved to the earliest free times.`
          : ""}
        {plan.dropped
          ? ` ${plan.dropped} waiting post${plan.dropped === 1 ? "" : "s"} no longer fit in the planned days and ${plan.dropped === 1 ? "was" : "were"} taken off the plan; ${plan.dropped === 1 ? "its video is" : "their videos are"} planned again when there is room.`
          : ""}
        {plan.captions_refreshed
          ? ` AI is writing ${plan.captions_refreshed} caption${plan.captions_refreshed === 1 ? "" : "s"} again: the Page's caption settings changed since ${plan.captions_refreshed === 1 ? "it was" : "they were"} written.`
          : ""}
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

/** Cards grouped by planned day, in day order. */
export function groupByDay(
  cards: TodayCard[],
  newestFirst = false,
): { day: string; cards: TodayCard[] }[] {
  const groups = new Map<string, TodayCard[]>();
  for (const card of cards) {
    const day = card.planned_for ?? "—";
    groups.set(day, [...(groups.get(day) ?? []), card]);
  }
  return [...groups.entries()]
    .sort(([x], [y]) => (newestFirst ? y.localeCompare(x) : x.localeCompare(y)))
    .map(([day, items]) => ({ day, cards: items }));
}

export type TodayTab = "upcoming" | "published" | "skipped";

const timeOf = (c: TodayCard) =>
  c.publication.scheduled_at ? new Date(c.publication.scheduled_at).getTime() : Infinity;

/** Cards of one tab: upcoming soonest first; published and skipped newest first. */
export function cardsForTab(cards: TodayCard[], tab: TodayTab): TodayCard[] {
  if (tab === "published")
    return cards
      .filter((c) => c.publication.status === "published")
      .sort((a, b) => timeOf(b) - timeOf(a));
  if (tab === "skipped")
    return cards
      .filter((c) => c.publication.status === "cancelled")
      .sort((a, b) => timeOf(b) - timeOf(a));
  return cards
    .filter((c) => c.publication.status !== "published" && c.publication.status !== "cancelled")
    .sort((a, b) => timeOf(a) - timeOf(b));
}

const toItems = (cards: TodayCard[]) =>
  cards.map((c) => ({ id: c.publication.id, version: c.publication.version }));

/** "Sat 30/11" in the organization's time zone, from a YYYY-MM-DD day. */
export function dayLabel(day: string): string {
  const [y, m, d] = day.split("-").map(Number);
  if (!y || !m || !d) return day;
  const date = new Date(Date.UTC(y, m - 1, d, 12));
  const weekday = date.toLocaleDateString("en-GB", { weekday: "short", timeZone: "UTC" });
  return `${weekday} ${String(d).padStart(2, "0")}/${String(m).padStart(2, "0")}`;
}

export function TodayView() {
  const { can, timezone } = useAuth();
  const tz = timezone || "UTC";
  const queryClient = useQueryClient();
  const today = localDay(new Date(), tz, 0);
  const [tab, setTab] = useState<TodayTab>("upcoming");
  const board = useQuery(autopilotQueries.today(today));
  // Published and skipped look back a week, newest first.
  const history = useQuery({
    ...autopilotQueries.today(localDay(new Date(), tz, -7), 8),
    enabled: tab !== "upcoming",
  });
  const [lastPlan, setLastPlan] = useState<PlanResponse | null>(null);
  const [pageFilter, setPageFilter] = useState<string | null>(null);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const refresh = () => queryClient.invalidateQueries({ queryKey: autopilotQueries.all() });

  const plan = useMutation({
    mutationFn: () => planDay({}),
    onSuccess: (result) => {
      setLastPlan(result);
      toast.success(`Planned ${result.planned.length} post(s)`);
      void refresh();
    },
    onError: (error) => toast.error("Could not plan", { description: error.message }),
  });
  // One request for several posts: the ticked ones, or every post waiting when none is ticked.
  const [askingAll, setAskingAll] = useState(false);
  const [instructionAll, setInstructionAll] = useState("");
  const rewriteAll = useMutation({
    mutationFn: (cards: TodayCard[]) =>
      rewriteCaptions(
        cards.map((c) => c.publication.id),
        instructionAll,
      ),
    onSuccess: (result) => {
      toast.success(`AI is writing ${result.marked} caption${result.marked === 1 ? "" : "s"}`);
      setAskingAll(false);
      setInstructionAll("");
      void refresh();
    },
    onError: (error) => toast.error("Could not ask AI", { description: error.message }),
  });
  const approve = useMutation({
    mutationFn: (cards: TodayCard[]) => approveAll(toItems(cards)),
    onSuccess: (results) => {
      const ok = results.filter((r) => r.ok).length;
      const failed = results.filter((r) => !r.ok);
      if (failed.length)
        toast.warning(`${ok} approved, ${failed.length} not approved`, {
          description: failed[0]?.error ?? undefined,
        });
      else toast.success(`${ok} post${ok === 1 ? "" : "s"} approved and scheduled`);
      setSelected(new Set());
      void refresh();
    },
    onError: (error) => toast.error("Could not approve", { description: error.message }),
  });

  const source = tab === "upcoming" ? board.data : history.data;
  const allCards = cardsForTab(source?.cards ?? [], tab);
  const cards = pageFilter
    ? allCards.filter((c) => c.publication.social_account_id === pageFilter)
    : allCards;
  const pending = cards.filter((c) => c.pending);
  const picked = pending.filter((c) => selected.has(c.publication.id));
  const canApprove = can("approve");
  const toggle = (id: string) =>
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  const days = board.data?.days ?? 1;
  const pageNames = new Map(
    allCards.map((c) => [c.publication.social_account_id, c.publication.account_display_name]),
  );

  return (
    <div className="space-y-6">
      <PageHeader
        title="Today"
        description={`What needs you first, then the plan for the next ${days} day${
          days === 1 ? "" : "s"
        }: check the posts and approve them in one go.`}
        actions={
          canApprove ? (
            <div className="flex flex-wrap gap-2">
              <Button variant="outline" onClick={() => plan.mutate()} disabled={plan.isPending}>
                {plan.isPending ? <LoaderCircle className="animate-spin" /> : <Sparkles />} Plan now
              </Button>
              {board.data?.ai_captions_enabled && pending.length ? (
                <Button
                  variant="outline"
                  onClick={() => setAskingAll(!askingAll)}
                  disabled={rewriteAll.isPending}
                >
                  <Sparkles /> AI captions ({picked.length || pending.length})
                </Button>
              ) : null}
              {picked.length ? (
                <Button
                  variant="outline"
                  onClick={() => approve.mutate(picked)}
                  disabled={approve.isPending}
                >
                  <CheckCheck /> Approve selected ({picked.length})
                </Button>
              ) : null}
              <Button
                onClick={() => approve.mutate(pending)}
                disabled={approve.isPending || pending.length === 0}
              >
                {approve.isPending ? <LoaderCircle className="animate-spin" /> : <CheckCheck />}{" "}
                Approve all{pageFilter ? " on this Page" : ""} ({pending.length})
              </Button>
            </div>
          ) : null
        }
      />
      {askingAll && pending.length ? (
        <form
          className="space-y-2 rounded-xl border p-4"
          onSubmit={(e) => {
            e.preventDefault();
            rewriteAll.mutate(picked.length ? picked : pending);
          }}
        >
          <p className="text-sm font-medium">
            {picked.length
              ? `AI rewrites the captions of the ${picked.length} ticked post${picked.length === 1 ? "" : "s"}`
              : `AI rewrites the captions of all ${pending.length} post${pending.length === 1 ? "" : "s"} waiting for approval`}
          </p>
          <Textarea
            autoFocus
            rows={2}
            maxLength={500}
            aria-label="What should AI change in these captions"
            placeholder="Muốn AI sửa gì cho các bài này? Ví dụ: ngắn hơn, bỏ emoji, không nhắc sản phẩm. Để trống: viết lại từ đầu."
            value={instructionAll}
            onChange={(e) => setInstructionAll(e.target.value)}
          />
          <div className="flex flex-wrap items-center gap-2">
            <Button size="sm" type="submit" disabled={rewriteAll.isPending}>
              {rewriteAll.isPending ? <LoaderCircle className="animate-spin" /> : <Sparkles />}
              {instructionAll.trim() ? "Rewrite like this" : "Write new ones"}
            </Button>
            <Button size="sm" type="button" variant="ghost" onClick={() => setAskingAll(false)}>
              Cancel
            </Button>
            <span className="text-xs text-muted-foreground">
              {picked.length
                ? "Each caption is changed from what it says now."
                : "Tick posts below to change only those."}
            </span>
          </div>
        </form>
      ) : null}
      <NeedsAttention />
      {board.isPending ? (
        <Skeleton className="h-64 rounded-xl" />
      ) : board.isError ? (
        <Alert variant="destructive">
          <TriangleAlert />
          <AlertTitle>Could not load the plan</AlertTitle>
          <AlertDescription>{board.error.message}</AlertDescription>
        </Alert>
      ) : (
        <>
          <div className="flex flex-wrap items-center gap-2 text-sm">
            <span className="font-mono text-muted-foreground">
              {dayLabel(board.data.day)} + {days - 1} day{days === 2 ? "" : "s"} · {tz}
            </span>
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
          <div className="flex flex-wrap gap-2" role="tablist" aria-label="Posts">
            {(
              [
                ["upcoming", `Upcoming (${cardsForTab(board.data.cards, "upcoming").length})`],
                ["published", "Published"],
                ["skipped", "Skipped"],
              ] as const
            ).map(([value, label]) => (
              <Button
                key={value}
                size="sm"
                role="tab"
                aria-selected={tab === value}
                variant={tab === value ? "default" : "outline"}
                onClick={() => {
                  setTab(value);
                  setSelected(new Set());
                }}
              >
                {label}
              </Button>
            ))}
          </div>
          {pageNames.size > 1 ? (
            <div className="flex flex-wrap gap-2" role="group" aria-label="Filter by Page">
              <Button
                size="sm"
                variant={pageFilter === null ? "default" : "outline"}
                onClick={() => setPageFilter(null)}
              >
                All Pages
              </Button>
              {[...pageNames.entries()].map(([id, name]) => (
                <Button
                  key={id}
                  size="sm"
                  variant={pageFilter === id ? "default" : "outline"}
                  onClick={() => setPageFilter(id)}
                >
                  {name}
                </Button>
              ))}
            </div>
          ) : null}
          <Notices board={board.data} />
          {lastPlan ? <PlanSummary plan={lastPlan} /> : null}
          {tab !== "upcoming" && history.isPending ? (
            <Skeleton className="h-64 rounded-xl" />
          ) : cards.length === 0 ? (
            <p className="rounded-xl border border-dashed px-6 py-16 text-center text-sm text-muted-foreground">
              {tab === "published"
                ? "Nothing published in the last 7 days."
                : tab === "skipped"
                  ? "Nothing skipped in the last 7 days."
                  : "Nothing planned yet. "}
              {tab === "upcoming"
                ? canApprove
                  ? "Press Plan now to plan the coming days."
                  : "An admin can plan them."
                : null}
            </p>
          ) : (
            groupByDay(cards, tab !== "upcoming").map((group) => {
              const dayPending = group.cards.filter((c) => c.pending);
              return (
                <section key={group.day} className="space-y-3">
                  <div className="flex flex-wrap items-center gap-2">
                    <h2 className="text-base font-semibold">{dayLabel(group.day)}</h2>
                    <span className="text-sm text-muted-foreground">
                      {group.cards.length} post{group.cards.length === 1 ? "" : "s"}
                    </span>
                    {canApprove && dayPending.length ? (
                      <Button
                        size="sm"
                        variant="outline"
                        className="ml-auto"
                        onClick={() => approve.mutate(dayPending)}
                        disabled={approve.isPending}
                      >
                        <CheckCheck /> Approve this day ({dayPending.length})
                      </Button>
                    ) : null}
                  </div>
                  <ul className="space-y-3">
                    {group.cards.map((card) => (
                      <PostCard
                        key={`${card.publication.id}:${card.publication.version}`}
                        card={card}
                        timeZone={tz}
                        canEdit={can("edit")}
                        canApprove={canApprove}
                        selected={selected.has(card.publication.id)}
                        onToggle={() => toggle(card.publication.id)}
                        aiEnabled={board.data.ai_captions_enabled}
                      />
                    ))}
                  </ul>
                </section>
              );
            })
          )}
        </>
      )}
    </div>
  );
}
