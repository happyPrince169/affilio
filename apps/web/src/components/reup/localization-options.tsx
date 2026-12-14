"use client";

import type { StudioLocalizationMode } from "@affilio/shared-types";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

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
import { autopilotQueries } from "@/lib/api/autopilot";
import { cn } from "@/lib/utils";

export const LOCALIZATION_MODES: Record<StudioLocalizationMode, { name: string; hint: string }> = {
  voiceover: {
    name: "Vietnamese voice over the original",
    hint: "The original sound stays, quieter, with the Vietnamese voice on top.",
  },
  dub: {
    name: "Vietnamese voice only",
    hint: "The original sound is removed, music included.",
  },
  subtitles: {
    name: "Subtitles only",
    hint: "The original sound as it is, with Vietnamese subtitles.",
  },
};

export const LOCALIZATION_SPEEDS = [
  { value: 0.9, name: "Slower" },
  { value: 1, name: "Same as the source" },
  { value: 1.1, name: "A little faster" },
  { value: 1.25, name: "Faster" },
] as const;

export interface LocalizationChoice {
  mode: StudioLocalizationMode;
  speed: number;
  /** Finish it whatever it costs, without stopping to ask. */
  any_cost: boolean;
}

/** How a Vietnamese version is made: asked before the first one and before making one again. */
export function LocalizationOptions(props: {
  open: boolean;
  title: string;
  description: string;
  confirm: string;
  initial?: Partial<LocalizationChoice>;
  busy?: boolean;
  onClose: () => void;
  onConfirm: (choice: LocalizationChoice) => void;
}) {
  const [mode, setMode] = useState<StudioLocalizationMode>(props.initial?.mode ?? "voiceover");
  const [speed, setSpeed] = useState<number>(props.initial?.speed ?? 1);
  const [anyCost, setAnyCost] = useState<boolean>(props.initial?.any_cost ?? false);
  const amounts = useQuery(autopilotQueries.switches()).data;
  const limit = amounts ? dollars(amounts.localization_cost_limit_micro_usd) : null;
  const stop = amounts?.localization_cost_stop_micro_usd
    ? dollars(amounts.localization_cost_stop_micro_usd)
    : null;
  return (
    <Dialog open={props.open} onOpenChange={(next) => !next && props.onClose()}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>{props.title}</DialogTitle>
          <DialogDescription>{props.description}</DialogDescription>
        </DialogHeader>
        <fieldset className="space-y-2">
          <legend className="mb-1 text-sm font-medium">Sound</legend>
          {(Object.keys(LOCALIZATION_MODES) as StudioLocalizationMode[]).map((key) => (
            <label
              key={key}
              className={cn(
                "flex cursor-pointer items-start gap-3 rounded-lg border p-3 text-sm",
                mode === key ? "border-primary bg-primary/5" : "",
              )}
            >
              <input
                type="radio"
                name="localization-mode"
                className="mt-1"
                checked={mode === key}
                onChange={() => setMode(key)}
              />
              <span>
                <span className="block font-medium">{LOCALIZATION_MODES[key].name}</span>
                <span className="block text-muted-foreground">{LOCALIZATION_MODES[key].hint}</span>
              </span>
            </label>
          ))}
        </fieldset>
        <fieldset>
          <legend className="mb-2 text-sm font-medium">Speed of the video</legend>
          <div className="flex flex-wrap gap-2">
            {LOCALIZATION_SPEEDS.map((item) => (
              <Button
                key={item.value}
                type="button"
                size="sm"
                variant={speed === item.value ? "default" : "outline"}
                aria-pressed={speed === item.value}
                onClick={() => setSpeed(item.value)}
              >
                {item.name}
                {item.value === 1 ? "" : ` (${item.value}×)`}
              </Button>
            ))}
          </div>
        </fieldset>
        <fieldset>
          <legend className="mb-2 text-sm font-medium">Cost</legend>
          <label
            className={cn(
              "flex cursor-pointer items-start gap-3 rounded-lg border p-3 text-sm",
              anyCost ? "border-primary bg-primary/5" : "",
            )}
          >
            <input
              type="checkbox"
              className="mt-1"
              checked={anyCost}
              onChange={(event) => setAnyCost(event.target.checked)}
            />
            <span>
              <span className="block font-medium">Finish it whatever it costs</span>
              <span className="block text-muted-foreground">
                {anyCost
                  ? `It will not stop to ask.${stop ? ` It never goes past ${stop}.` : ""}`
                  : `Not ticked: a video expected to cost more than ${limit ?? "the limit"} stops and asks you first.`}
              </span>
            </span>
          </label>
        </fieldset>
        <DialogFooter>
          <Button variant="ghost" onClick={props.onClose}>
            Cancel
          </Button>
          <Button
            disabled={props.busy}
            onClick={() => props.onConfirm({ mode, speed, any_cost: anyCost })}
          >
            {props.confirm}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
