"use client";

import type { StudioProcessingStatus } from "@affilio/shared-types";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { type ReactNode, useId } from "react";
import { toast } from "sonner";

import { Badge } from "@/components/ui/badge";
import { Label } from "@/components/ui/label";
import { studioQueries } from "@/lib/api/studio";

export const STATUS_LABELS: Record<StudioProcessingStatus, string> = {
  queued: "Waiting",
  processing: "Processing",
  needs_review: "Needs review",
  ready: "Ready",
  failed: "Failed",
};

export function StatusBadge({ status }: { status: StudioProcessingStatus }) {
  const variant =
    status === "failed" ? "destructive" : status === "ready" ? "secondary" : "outline";
  return <Badge variant={variant}>{STATUS_LABELS[status]}</Badge>;
}

/** Frames ⇄ `m:ss.ff` (frames within the second), exact for every frame rate. */
export function timecode(frame: number, fpsNum: number, fpsDen: number): string {
  const seconds = Math.floor((frame * fpsDen) / fpsNum);
  const first = Math.ceil((seconds * fpsNum) / fpsDen);
  const minutes = Math.floor(seconds / 60);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${minutes}:${pad(seconds % 60)}.${pad(frame - first)}`;
}

/** Frame shown at a player position: a hair of tolerance for floating-point seconds. */
export function frameAt(seconds: number, fpsNum: number, fpsDen: number): number {
  return Math.max(0, Math.floor((seconds * fpsNum) / fpsDen + 0.001));
}

/** A player position safely inside a frame, so the browser shows exactly that frame. */
export function secondsInside(frame: number, fpsNum: number, fpsDen: number): number {
  return ((frame + 0.5) * fpsDen) / fpsNum;
}

export function Choice(props: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  options: readonly { value: string; label: string }[];
  empty?: string;
  disabled?: boolean;
}) {
  const id = useId();
  return (
    <div className="space-y-1">
      <Label htmlFor={id} className="text-xs text-muted-foreground">
        {props.label}
      </Label>
      <select
        id={id}
        className="h-9 w-full min-w-32 rounded-md border bg-background px-2 text-sm outline-none focus-visible:ring-2"
        value={props.value}
        disabled={props.disabled}
        onChange={(e) => props.onChange(e.target.value)}
      >
        {props.empty !== undefined ? <option value="">{props.empty}</option> : null}
        {props.options.map((o) => (
          <option key={o.value} value={o.value}>
            {o.label}
          </option>
        ))}
      </select>
    </div>
  );
}

export function Field({ label, children }: { label: string; children: (id: string) => ReactNode }) {
  const id = useId();
  return (
    <div className="space-y-1">
      <Label htmlFor={id} className="text-xs text-muted-foreground">
        {label}
      </Label>
      {children(id)}
    </div>
  );
}

/** A Studio change: refreshes every Studio list and reports errors. */
export function useStudioChange<T, R>(
  run: (value: T) => Promise<R>,
  done?: string,
  after?: (result: R) => void,
) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: run,
    onSuccess: (result) => {
      void client.invalidateQueries({ queryKey: studioQueries.all() });
      if (done) toast.success(done);
      after?.(result);
    },
    onError: (error) => toast.error(error.message),
  });
}
