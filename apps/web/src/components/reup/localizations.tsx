"use client";

import type { StudioLocalization } from "@affilio/shared-types";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useEffect, useState } from "react";
import { toast } from "sonner";

import { useAuth } from "@/components/auth/auth-provider";
import { CutDialog, cutButtonLabel } from "@/components/reup/cut-dialog";
import {
  LOCALIZATION_STAGE_NAMES,
  LOCALIZATION_STATES,
  costLine,
  dollars,
  localizationLine,
  noticeKey,
  noticeText,
  usd,
} from "@/components/reup/labels";
import {
  LOCALIZATION_MODES,
  LOCALIZATION_SPEEDS,
  LocalizationOptions,
} from "@/components/reup/localization-options";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Skeleton } from "@/components/ui/skeleton";
import { API_V1_PREFIX } from "@/lib/api/client";
import { absoluteApiUrl } from "@/lib/api/media";
import { localizationApi, localizationQueries } from "@/lib/api/reup";
import { formatDuration } from "@/lib/format";
import { cn } from "@/lib/utils";

const TONES = {
  ok: "bg-emerald-100 text-emerald-900 dark:bg-emerald-950 dark:text-emerald-200",
  wait: "bg-muted text-muted-foreground",
  act: "bg-amber-100 text-amber-900 dark:bg-amber-950 dark:text-amber-200",
} as const;

const STAGES = Object.keys(LOCALIZATION_STAGE_NAMES) as (keyof typeof LOCALIZATION_STAGE_NAMES)[];

const SEEN_KEY = "affilio.localization-notices";

/** Notices this browser has not shown yet. Storage is a convenience: without it every notice
 * is simply shown again on the next visit, and the rows say the same thing anyway. */
function unseenNotices(rows: StudioLocalization[]): { key: string; text: string }[] {
  let seen: string[] = [];
  try {
    seen = JSON.parse(window.localStorage.getItem(SEEN_KEY) ?? "[]") as string[];
  } catch {
    seen = [];
  }
  const fresh = rows.flatMap((row) =>
    row.notices
      .map((notice) => ({
        key: noticeKey(row, notice.code),
        text: `${row.source_title}: ${noticeText(notice)}`,
      }))
      .filter((item) => !seen.includes(item.key)),
  );
  if (fresh.length) {
    try {
      const next = [...seen, ...fresh.map((item) => item.key)].slice(-500);
      window.localStorage.setItem(SEEN_KEY, JSON.stringify(next));
    } catch {
      // Not remembered: shown again next time.
    }
  }
  return fresh;
}

/** Vietnamese versions of this workspace's videos: what is ready, what needs someone. */
export function Localizations(props: { workspaceId: string }) {
  const { can } = useAuth();
  const client = useQueryClient();
  const [attention, setAttention] = useState(false);
  const [open, setOpen] = useState<string | null>(null);
  const [again, setAgain] = useState<StudioLocalization | null>(null); // being reworked
  const [cutting, setCutting] = useState<StudioLocalization | null>(null); // being cut
  const list = useQuery(localizationQueries.list(props.workspaceId, attention));
  const refresh = () => client.invalidateQueries({ queryKey: ["reup", "localizations"] });
  const retry = useMutation({
    mutationFn: localizationApi.retry,
    onSuccess: () => {
      toast.success("Queued again. What was already made is used again.");
      void refresh();
    },
    onError: (error: Error) => toast.error(error.message),
  });
  const rework = useMutation({
    mutationFn: (v: {
      id: string;
      how: { mode: StudioLocalization["mode"]; speed: number; any_cost: boolean };
    }) => localizationApi.rework(v.id, v.how),
    onSuccess: () => {
      toast.success("Queued. A new video will await review; the earlier one is kept.");
      setAgain(null);
      void refresh();
    },
    onError: (error: Error) => toast.error(error.message),
  });
  const leaveOut = useMutation({
    mutationFn: (id: string) => localizationApi.approveUnspoken(id),
    onSuccess: () => {
      toast.success("Agreed. The video is finished without those lines' voice.");
      void refresh();
    },
    onError: (error: Error) => toast.error(error.message),
  });
  const approve = useMutation({
    mutationFn: (v: { id: string; anyCost: boolean }) =>
      localizationApi.approveCost(v.id, v.anyCost),
    onSuccess: () => {
      toast.success("Approved. It continues from where it stopped.");
      void refresh();
    },
    onError: (error: Error) => toast.error(error.message),
  });
  const cancel = useMutation({
    mutationFn: localizationApi.cancel,
    onSuccess: () => void refresh(),
    onError: (error: Error) => toast.error(error.message),
  });
  const rows = list.data ?? [];
  const noticed = rows.filter((r) => r.notices.length > 0).length;
  useEffect(() => {
    for (const item of unseenNotices(list.data ?? [])) {
      toast.warning(item.text, { duration: 15_000 });
    }
  }, [list.data]);
  const waiting = rows.filter((r) => r.state === "waiting" || r.state === "processing").length;
  const review = rows.filter((r) => r.state === "ready" || r.state === "needs_attention").length;

  return (
    <section className="space-y-3" aria-label="Vietnamese versions">
      <div className="flex flex-wrap items-center gap-3 text-sm">
        <span className="text-muted-foreground">
          {list.isSuccess
            ? `${review} to review · ${waiting} in progress`
            : "Vietnamese versions of your videos"}
        </span>
        <Button
          size="sm"
          variant={attention ? "default" : "outline"}
          aria-pressed={attention}
          onClick={() => setAttention(!attention)}
        >
          Only what needs me
        </Button>
      </div>
      {noticed > 0 ? (
        <p role="status" className={cn("rounded-xl px-3 py-2 text-sm", TONES.act)}>
          {noticed === 1 ? "1 video has" : `${noticed} videos have`} a notice: a cost waiting for
          approval, a cost over what one video is meant to, or a long video. Each says which below.
        </p>
      ) : null}
      {list.isPending ? (
        <Skeleton className="h-32 rounded-xl" aria-busy />
      ) : list.isError ? (
        <p className="text-sm text-destructive">{list.error.message}</p>
      ) : rows.length === 0 ? (
        <p className="py-8 text-center text-sm text-muted-foreground">
          {attention
            ? "Nothing needs you right now."
            : "No Vietnamese versions yet. With the switch on in Settings → Automation, every video sent from Douyin gets one by itself."}
        </p>
      ) : (
        <ul className="space-y-2">
          {rows.map((row) => (
            <Row
              key={row.id}
              row={row}
              canEdit={can("edit")}
              canRework={can("approve")}
              onRework={() => setAgain(row)}
              onCut={() => setCutting(row)}
              busy={retry.isPending || cancel.isPending || rework.isPending || approve.isPending}
              onApprove={(anyCost) => approve.mutate({ id: row.id, anyCost })}
              onLeaveOut={() => leaveOut.mutate(row.id)}
              onOpen={() => setOpen(row.id)}
              onRetry={() => retry.mutate(row.id)}
              onCancel={() => cancel.mutate(row.id)}
            />
          ))}
        </ul>
      )}
      <Dialog open={open !== null} onOpenChange={(next) => !next && setOpen(null)}>
        <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-lg">
          {open ? <Details id={open} /> : null}
        </DialogContent>
      </Dialog>
      {cutting ? (
        <CutDialog key={cutting.id} row={cutting} onClose={() => setCutting(null)} />
      ) : null}
      {again ? (
        <LocalizationOptions
          key={again.id}
          open
          title="Rework this video"
          description="It is made again the way you choose. What was already heard and written is used again, so it is quick. The video made before stays in the library until you reject it."
          confirm="Rework"
          initial={{
            mode: again.mode,
            speed: LOCALIZATION_SPEEDS.some((s) => s.value === again.speed) ? again.speed : 1,
            any_cost: again.any_cost,
          }}
          busy={rework.isPending}
          onClose={() => setAgain(null)}
          onConfirm={(how) => rework.mutate({ id: again.id, how })}
        />
      ) : null}
    </section>
  );
}

/** The second answer to "may it cost this much": yes, and do not ask again. The server still
 * stops a video at its own amount, so the button says how far "whatever" goes. */
export function anyCostLabel(row: StudioLocalization): string {
  const stop = row.notices.find((n) => n.code === "cost_approval")?.stop_micro_usd;
  return stop ? `Whatever it costs, up to ${dollars(stop)}` : "Whatever it costs";
}

function Row(props: {
  row: StudioLocalization;
  canEdit: boolean;
  canRework: boolean;
  busy: boolean;
  onOpen: () => void;
  onRework: () => void;
  onCut: () => void;
  onApprove: (anyCost: boolean) => void;
  onLeaveOut: () => void;
  onRetry: () => void;
  onCancel: () => void;
}) {
  const { row } = props;
  const state = LOCALIZATION_STATES[row.state];
  const moving = row.state === "waiting" || row.state === "processing";
  const asking = row.state === "awaiting_approval"; // it needs a yes or a no
  // What it asks: lines that cannot be spoken, or (otherwise) its cost.
  const lines = row.notices.find((n) => n.code === "lines_approval")?.lines ?? null;
  const [noPicture, setNoPicture] = useState(false); // its preview is not made yet
  return (
    <li className="flex flex-wrap items-center gap-3 rounded-xl border bg-card p-3 text-sm">
      {noPicture ? (
        <div className="h-16 w-12 shrink-0 rounded-md bg-muted" aria-hidden />
      ) : (
        // eslint-disable-next-line @next/next/no-img-element -- an authenticated API image
        <img
          src={absoluteApiUrl(`${API_V1_PREFIX}/studio/assets/${row.source_id}/thumbnail`) ?? ""}
          alt=""
          loading="lazy"
          crossOrigin="use-credentials"
          onError={() => setNoPicture(true)}
          className="h-16 w-12 shrink-0 rounded-md bg-muted object-cover"
        />
      )}
      <div className="min-w-0 flex-1 basis-48">
        <p className="truncate font-medium">{row.source_title}</p>
        <p className="text-muted-foreground">{localizationLine(row)}</p>
        {row.notices.map((notice) => (
          <p key={notice.code} className="text-xs font-medium text-amber-700 dark:text-amber-300">
            {noticeText(notice)}
          </p>
        ))}
        {lines ? (
          <ul className="mt-1 space-y-1 text-xs">
            {lines.map((line) => (
              <li key={line.number} className="rounded-md bg-muted/60 px-2 py-1">
                <span className="font-medium">Line {line.number}</span>
                <span className="text-muted-foreground tabular-nums">
                  {" "}
                  · {((line.end_ms - line.start_ms) / 1000).toFixed(1)} s at{" "}
                  {formatDuration(line.start_ms / 1000)}
                </span>
                <span className="block">{line.text}</span>
                <span className="block text-muted-foreground">{line.source}</span>
              </li>
            ))}
          </ul>
        ) : null}
        {costLine(row) ? (
          <p className="text-xs text-muted-foreground tabular-nums">
            {costLine(row)}
            {row.any_cost && moving ? " · runs to the end without asking" : ""}
          </p>
        ) : row.any_cost && moving ? (
          <p className="text-xs text-muted-foreground">Runs to the end without asking</p>
        ) : null}
        {row.notes.length ? (
          <p className="text-xs text-muted-foreground">
            {row.notes.length} note{row.notes.length === 1 ? "" : "s"} for the reviewer
          </p>
        ) : null}
      </div>
      <span className={cn("rounded-full px-2 py-0.5 text-xs font-medium", TONES[state.tone])}>
        {state.label}
      </span>
      <div className="flex flex-wrap gap-2">
        {props.canEdit && (row.state === "failed" || row.state === "cancelled") ? (
          <Button size="sm" variant="outline" disabled={props.busy} onClick={props.onRetry}>
            Try again
          </Button>
        ) : null}
        {props.canEdit && asking && lines ? (
          <Button size="sm" disabled={props.busy} onClick={props.onLeaveOut}>
            Finish without {lines.length === 1 ? "this line's" : "these lines'"} voice
          </Button>
        ) : null}
        {props.canRework && asking && !lines ? (
          <>
            <Button size="sm" disabled={props.busy} onClick={() => props.onApprove(false)}>
              Approve about {dollars(row.cost_estimate_micro_usd)}
            </Button>
            <Button
              size="sm"
              variant="outline"
              disabled={props.busy}
              onClick={() => props.onApprove(true)}
            >
              {anyCostLabel(row)}
            </Button>
          </>
        ) : null}
        {props.canRework && row.cut ? (
          <Button
            size="sm"
            variant={row.cut.state === "proposed" ? "default" : "outline"}
            onClick={props.onCut}
          >
            {cutButtonLabel(row.cut)}
          </Button>
        ) : null}
        {props.canRework && !moving && !asking ? (
          <Button size="sm" variant="outline" disabled={props.busy} onClick={props.onRework}>
            Rework
          </Button>
        ) : null}
        {props.canEdit && (moving || asking) ? (
          <Button size="sm" variant="ghost" disabled={props.busy} onClick={props.onCancel}>
            Stop
          </Button>
        ) : null}
        <Button size="sm" variant={row.final_asset_id ? "outline" : "ghost"} onClick={props.onOpen}>
          {row.final_asset_id ? "Watch" : "Details"}
        </Button>
      </div>
    </li>
  );
}

/** Everything a curious operator may ask about one video; nobody has to open it. */
function Details(props: { id: string }) {
  const one = useQuery(localizationQueries.one(props.id));
  if (one.isPending) return <Skeleton className="h-40 rounded-xl" aria-busy />;
  if (one.isError) return <p className="text-sm text-destructive">{one.error.message}</p>;
  const row = one.data;
  const reached = STAGES.indexOf(row.stage);
  const stats = row.stats as Record<string, number | string | null | undefined>;
  const facts: [string, string][] = [["Sound", LOCALIZATION_MODES[row.mode].name]];
  if (row.speed !== 1) facts.push(["Speed", `${row.speed}× the source`]);
  if (row.revision)
    facts.push(["Made again", `${row.revision} time${row.revision === 1 ? "" : "s"}`]);
  if (stats.language) facts.push(["Language heard", String(stats.language)]);
  if (stats.lines) facts.push(["Lines spoken", String(stats.lines)]);
  if (stats.voice) facts.push(["Voice", String(stats.voice)]);
  if (stats.sped_up)
    facts.push([
      "Lines sped up",
      `${stats.sped_up} (fastest ${Number(stats.fastest).toFixed(2)}×)`,
    ]);
  if (stats.shortened) facts.push(["Lines rewritten shorter", String(stats.shortened)]);
  facts.push(["AI cost", usd(row.cost_micro_usd)]);
  return (
    <>
      <DialogHeader>
        <DialogTitle className="truncate">{row.source_title}</DialogTitle>
        <DialogDescription>{localizationLine(row)}</DialogDescription>
      </DialogHeader>
      {row.final_asset_id ? (
        <div className="space-y-2">
          <video
            className="mx-auto max-h-[55dvh] rounded-lg bg-black"
            src={
              absoluteApiUrl(`${API_V1_PREFIX}/media/assets/${row.final_asset_id}/stream`) ??
              undefined
            }
            controls
            playsInline
            preload="metadata"
            crossOrigin="use-credentials"
            aria-label="The Vietnamese version"
          />
          <Button size="sm" asChild className="w-full">
            <Link href={`/content/${row.final_asset_id}`}>Review video: approve or reject</Link>
          </Button>
        </div>
      ) : null}
      <ol className="space-y-1 text-sm">
        {STAGES.slice(1).map((stage, index) => (
          <li key={stage} className={cn(index < reached ? "" : "text-muted-foreground")}>
            {index < reached ? "✓" : "·"} {LOCALIZATION_STAGE_NAMES[stage]}
          </li>
        ))}
      </ol>
      {row.notices.length ? (
        <ul className={cn("space-y-1 rounded-lg px-3 py-2 text-sm", TONES.act)}>
          {row.notices.map((notice) => (
            <li key={notice.code}>{noticeText(notice)}</li>
          ))}
        </ul>
      ) : null}
      {row.notes.length ? (
        <div className="space-y-1 text-sm">
          <p className="font-medium">Notes for the reviewer</p>
          <ul className="list-disc space-y-1 pl-5 text-muted-foreground">
            {row.notes.map((note) => (
              <li key={note}>{note}</li>
            ))}
          </ul>
        </div>
      ) : null}
      <dl className="grid grid-cols-2 gap-x-4 gap-y-1 text-sm">
        {facts.map(([name, value]) => (
          <div key={name} className="contents">
            <dt className="text-muted-foreground">{name}</dt>
            <dd>{value}</dd>
          </div>
        ))}
      </dl>
      {row.calls.some((call) => call.status !== "succeeded") ? (
        <p className="text-sm text-amber-700 dark:text-amber-300">
          {row.calls.filter((call) => call.status === "started").length
            ? "A request to an AI service never came back; it may have been charged."
            : "A request to an AI service failed."}
        </p>
      ) : null}
      {row.error ? <p className="text-sm text-destructive">{row.error}</p> : null}
    </>
  );
}
