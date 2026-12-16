"use client";

import type { StudioCutPart, StudioCutPlan, StudioLocalization } from "@affilio/shared-types";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { toast } from "sonner";

import { dollars } from "@/components/reup/labels";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { cutApi, cutQueries } from "@/lib/api/reup";
import { cn } from "@/lib/utils";

/** "1:05", for a length a person compares with a minute and a half. */
export function clock(ms: number): string {
  const seconds = Math.round(ms / 1000);
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
}

/** What the button on a version says about cutting it. */
export function cutButtonLabel(cut: NonNullable<StudioLocalization["cut"]>): string {
  const parts = `${cut.parts} part${cut.parts === 1 ? "" : "s"}`;
  if (cut.state === "asked") return "Finding where to cut…";
  if (cut.state === "proposed") return `Review ${parts}`;
  if (cut.state === "cutting") return `Cutting ${parts}…`;
  if (cut.state === "done") return `${parts} made`;
  if (cut.state === "failed") return "Some parts failed";
  return "Cut into parts";
}

const PART_STATUS: Record<string, string> = {
  queued: "Waiting",
  running: "Being made",
  succeeded: "Made",
  failed: "Failed",
  cancelled: "Stopped",
};

type Draft = { first_line: number; title: string }[];

const draftOf = (plan: StudioCutPlan): Draft =>
  plan.parts.map((part) => ({ first_line: part.first_line, title: part.title }));

/** Ask for a long version to be cut, look at the parts proposed, change them, confirm. */
export function CutDialog(props: { row: StudioLocalization; onClose: () => void }) {
  const { row } = props;
  const cut = row.cut;
  const started = Boolean(cut?.plan_id) && cut?.state !== "cancelled";
  const [planId, setPlanId] = useState<string | null>(started ? (cut?.plan_id ?? null) : null);
  const [auto, setAuto] = useState(false);
  const [again, setAgain] = useState(false); // a new cut of a version already cut
  const client = useQueryClient();
  const refresh = () => client.invalidateQueries({ queryKey: ["reup"] });
  const ask = useMutation({
    mutationFn: () => cutApi.ask(row.id, auto, again),
    onSuccess: (plan) => {
      setPlanId(plan.id);
      void refresh();
    },
    onError: (error: Error) => toast.error(error.message),
  });
  return (
    <Dialog open onOpenChange={(next) => !next && props.onClose()}>
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-xl">
        <DialogHeader>
          <DialogTitle>Cut into parts</DialogTitle>
          <DialogDescription className="truncate">{row.source_title}</DialogDescription>
        </DialogHeader>
        {planId ? (
          <Plan
            planId={planId}
            onClose={props.onClose}
            onAgain={() => {
              setAgain(true);
              setPlanId(null);
            }}
          />
        ) : (
          <>
            <p className="text-sm text-muted-foreground">
              AFFILIO reads the script and proposes where to cut: one part for each episode or
              story, never in the middle of a sentence. You see the parts before anything is made.
              Reading costs about {dollars(cut?.estimate_micro_usd)}; the voice is not made again.
            </p>
            {again ? (
              <p className="text-sm text-amber-700 dark:text-amber-300">
                This is a new cut. The parts made before stay as videos: the ones already posted
                stay posted, the others are no longer planned. Reject the ones you do not want to
                keep.
              </p>
            ) : null}
            <label
              className={cn(
                "flex cursor-pointer items-start gap-3 rounded-lg border p-3 text-sm",
                auto ? "border-primary bg-primary/5" : "",
              )}
            >
              <input
                type="checkbox"
                className="mt-1"
                checked={auto}
                onChange={(event) => setAuto(event.target.checked)}
              />
              <span>
                <span className="block font-medium">Cut without asking me</span>
                <span className="block text-muted-foreground">
                  {auto
                    ? "The parts are made as proposed. Each still waits for your review; none is posted by itself."
                    : "Not ticked: you look at the parts first, and can join or split them."}
                </span>
              </span>
            </label>
            <DialogFooter>
              <Button variant="ghost" onClick={props.onClose}>
                Cancel
              </Button>
              <Button disabled={ask.isPending} onClick={() => ask.mutate()}>
                Propose parts
              </Button>
            </DialogFooter>
          </>
        )}
      </DialogContent>
    </Dialog>
  );
}

function Plan(props: { planId: string; onClose: () => void; onAgain: () => void }) {
  const client = useQueryClient();
  const query = useQuery(cutQueries.one(props.planId));
  const settled = (plan: StudioCutPlan) => {
    client.setQueryData(cutQueries.one(plan.id).queryKey, plan);
    void client.invalidateQueries({ queryKey: ["reup", "localizations"] });
  };
  const onError = (error: Error) => toast.error(error.message);
  const change = useMutation({
    mutationFn: (draft: Draft) => cutApi.change(props.planId, draft),
    onSuccess: settled,
    onError,
  });
  const confirm = useMutation({
    mutationFn: () => cutApi.confirm(props.planId),
    onSuccess: (plan) => {
      toast.success(`Cutting ${plan.parts.length} parts. Each will wait for your review.`);
      settled(plan);
    },
    onError,
  });
  const cancel = useMutation({
    mutationFn: () => cutApi.cancel(props.planId),
    onSuccess: settled,
    onError,
  });
  const retry = useMutation({
    mutationFn: () => cutApi.retry(props.planId),
    onSuccess: settled,
    onError,
  });
  const [splitting, setSplitting] = useState<number | null>(null); // the part being split
  if (query.isPending) return <Skeleton className="h-40 rounded-xl" aria-busy />;
  if (query.isError) return <p className="text-sm text-destructive">{query.error.message}</p>;
  const plan = query.data;
  const busy = change.isPending || confirm.isPending || cancel.isPending || retry.isPending;

  if (plan.state === "asked")
    return (
      <>
        <p className="text-sm text-muted-foreground" role="status">
          Reading the script to find where the episodes end. This takes a minute or two; you can
          close this and come back.
        </p>
        <DialogFooter>
          <Button variant="ghost" disabled={busy} onClick={() => cancel.mutate()}>
            Stop
          </Button>
          <Button variant="outline" onClick={props.onClose}>
            Close
          </Button>
        </DialogFooter>
      </>
    );

  if (plan.state === "cancelled")
    return (
      <>
        <p className="text-sm text-muted-foreground">
          This cut was stopped. Parts already made are kept; the rest were not made.
        </p>
        <PartList plan={plan} />
        <DialogFooter>
          <Button variant="outline" onClick={props.onAgain}>
            Cut again
          </Button>
          <Button onClick={props.onClose}>Close</Button>
        </DialogFooter>
      </>
    );

  const editable = plan.state === "proposed";
  const draft = draftOf(plan);
  const long = plan.parts.filter((part) => part.over_reel).length;
  return (
    <>
      {plan.note ? <p className="text-sm text-amber-700 dark:text-amber-300">{plan.note}</p> : null}
      {plan.error ? <p className="text-sm text-destructive">{plan.error}</p> : null}
      <p className="text-sm text-muted-foreground">
        {editable
          ? `${plan.parts.length} parts proposed. Join two, or split one at another line, then cut.`
          : plan.state === "cutting"
            ? "The parts are being made. Each will wait for your review."
            : plan.state === "done"
              ? "All parts are made and wait for your review."
              : "Some parts were not made."}
        {long > 0
          ? ` ${long} ${long === 1 ? "is" : "are"} longer than ${clock(plan.reel_ms)}: made and downloadable, not posted as a Reel by AFFILIO.`
          : ""}
      </p>
      <PartList
        plan={plan}
        editable={editable && !busy}
        splitting={splitting}
        onSplitting={setSplitting}
        onChange={(next) => {
          setSplitting(null);
          change.mutate(next);
        }}
        draft={draft}
      />
      <DialogFooter>
        {editable ? (
          <>
            <Button variant="ghost" disabled={busy} onClick={() => cancel.mutate()}>
              Do not cut
            </Button>
            <Button disabled={busy || plan.parts.length < 2} onClick={() => confirm.mutate()}>
              Cut into {plan.parts.length} parts
            </Button>
          </>
        ) : (
          <>
            {plan.state === "cutting" ? (
              <Button variant="ghost" disabled={busy} onClick={() => cancel.mutate()}>
                Stop
              </Button>
            ) : null}
            {plan.state === "failed" ? (
              <Button variant="outline" disabled={busy} onClick={() => retry.mutate()}>
                Try the failed parts again
              </Button>
            ) : null}
            {plan.state === "done" || plan.state === "failed" || plan.state === "cancelled" ? (
              <Button variant="outline" disabled={busy} onClick={props.onAgain}>
                Cut again
              </Button>
            ) : null}
            <Button onClick={props.onClose}>Close</Button>
          </>
        )}
      </DialogFooter>
    </>
  );
}

function PartList(props: {
  plan: StudioCutPlan;
  editable?: boolean;
  draft?: Draft;
  splitting?: number | null;
  onSplitting?: (part: number | null) => void;
  onChange?: (draft: Draft) => void;
}) {
  const { plan, editable = false, draft = [] } = props;
  const join = (part: StudioCutPart) =>
    props.onChange?.(draft.filter((item) => item.first_line !== part.first_line));
  const splitAt = (line: number) =>
    props.onChange?.(
      [...draft, { first_line: line, title: "" }].sort((a, b) => a.first_line - b.first_line),
    );
  const rename = (part: StudioCutPart, title: string) =>
    props.onChange?.(
      draft.map((item) => (item.first_line === part.first_line ? { ...item, title } : item)),
    );
  return (
    <ol className="space-y-2">
      {plan.parts.map((part) => (
        <li key={part.first_line} className="rounded-lg border p-3 text-sm">
          <div className="flex flex-wrap items-center gap-2">
            <span className="w-6 shrink-0 text-muted-foreground tabular-nums">{part.number}</span>
            {editable ? (
              <Input
                key={`${part.first_line}:${part.title}`}
                aria-label={`Title of part ${part.number}`}
                defaultValue={part.title}
                className="h-8 min-w-0 flex-1"
                onBlur={(event) => {
                  const title = event.target.value.trim();
                  if (title && title !== part.title) rename(part, title);
                }}
              />
            ) : (
              <span className="min-w-0 flex-1 truncate font-medium">{part.title}</span>
            )}
            <span
              className={cn(
                "shrink-0 rounded-full px-2 py-0.5 text-xs font-medium tabular-nums",
                part.over_reel
                  ? "bg-amber-100 text-amber-900 dark:bg-amber-950 dark:text-amber-200"
                  : "bg-muted text-muted-foreground",
              )}
              title={part.over_reel ? "Longer than AFFILIO posts as a Reel" : undefined}
            >
              {clock(part.duration_ms)}
            </span>
            {part.recap_ms ? (
              <span
                className="shrink-0 text-xs text-muted-foreground tabular-nums"
                title="It opens by saying again the end of the part before"
              >
                +{(part.recap_ms / 1000).toFixed(1)} s repeated
              </span>
            ) : null}
            {part.edit_status ? (
              <span className="shrink-0 text-xs text-muted-foreground">
                {PART_STATUS[part.edit_status] ?? part.edit_status}
                {part.edit_status === "running" && part.edit_progress !== null
                  ? ` (${part.edit_progress}%)`
                  : ""}
              </span>
            ) : null}
          </div>
          {part.first_text ? (
            <p className="mt-1 pl-8 text-xs text-muted-foreground">
              <span className="line-clamp-1">“{part.first_text}”</span>
              {part.lines > 1 ? <span className="line-clamp-1">… “{part.last_text}”</span> : null}
            </p>
          ) : null}
          {editable ? (
            <div className="mt-2 flex flex-wrap gap-2 pl-8">
              {part.number > 1 ? (
                <Button size="sm" variant="outline" onClick={() => join(part)}>
                  Join with part {part.number - 1}
                </Button>
              ) : null}
              {part.lines > 1 ? (
                <Button
                  size="sm"
                  variant="outline"
                  aria-expanded={props.splitting === part.number}
                  onClick={() =>
                    props.onSplitting?.(props.splitting === part.number ? null : part.number)
                  }
                >
                  Split
                </Button>
              ) : null}
            </div>
          ) : null}
          {editable && props.splitting === part.number ? (
            <div className="mt-2 pl-8">
              <p className="mb-1 text-xs text-muted-foreground">
                Choose the line the second half begins with:
              </p>
              <ul className="max-h-48 space-y-1 overflow-y-auto">
                {plan.lines
                  .filter((line) => line.number > part.first_line && line.number <= part.last_line)
                  .map((line) => (
                    <li key={line.number}>
                      <button
                        type="button"
                        className="flex w-full gap-2 rounded-md px-2 py-1 text-left text-xs hover:bg-muted"
                        onClick={() => splitAt(line.number)}
                      >
                        <span className="shrink-0 text-muted-foreground tabular-nums">
                          {clock(line.start_ms)}
                        </span>
                        <span>{line.text}</span>
                      </button>
                    </li>
                  ))}
              </ul>
            </div>
          ) : null}
        </li>
      ))}
    </ol>
  );
}
