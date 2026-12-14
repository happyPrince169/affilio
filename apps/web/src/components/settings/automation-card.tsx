"use client";

import type { AutomationSwitches, AutomationSwitchesUpdate } from "@affilio/shared-types";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { TriangleAlert } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";

import { useAuth } from "@/components/auth/auth-provider";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { autopilotQueries, updateSwitches } from "@/lib/api/autopilot";

const HOURS = Array.from({ length: 24 }, (_, h) => h);
const HORIZONS = [1, 2, 3, 5, 7, 10, 14];
const SERVER_OFF =
  "Turned off on the server. The operator must allow it in the NAS settings before this switch has any effect.";

const money = (micro: number) => `$${(micro / 1_000_000).toFixed(2)}`;

/** What a switch does right now: the Settings value capped by the server. */
export function switchState(checked: boolean, allowed: boolean): string {
  if (!checked) return "Off";
  return allowed ? "On" : "On, blocked by server";
}

export function AutomationCard() {
  const { can, user } = useAuth();
  const queryClient = useQueryClient();
  const query = useQuery(autopilotQueries.switches());
  const [confirmLive, setConfirmLive] = useState(false);
  const mutation = useMutation({
    mutationFn: (body: AutomationSwitchesUpdate) => updateSwitches(body),
    onSuccess: (data) => {
      queryClient.setQueryData(autopilotQueries.switches().queryKey, data);
      void queryClient.invalidateQueries({ queryKey: autopilotQueries.all() });
      toast.success("Automation updated");
    },
    onError: (error) => toast.error("Could not update automation", { description: error.message }),
  });

  if (query.isPending) return <Skeleton className="h-64 rounded-xl" aria-busy />;
  if (query.isError)
    return (
      <Alert variant="destructive">
        <TriangleAlert />
        <AlertTitle>Could not load automation settings</AlertTitle>
        <AlertDescription>{query.error.message}</AlertDescription>
      </Alert>
    );
  const s: AutomationSwitches = query.data;
  const admin = can("approve");
  const busy = mutation.isPending;
  const set = (body: AutomationSwitchesUpdate) => mutation.mutate(body);

  return (
    <Card>
      <CardHeader>
        <CardTitle>Automation</CardTitle>
        <CardDescription>
          What AFFILIO does on its own. Only Pages with autopilot on (Pages → Autopilot) are
          affected. Every change is recorded.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-5 sm:max-w-xl">
        <SwitchRow
          id="sw-live"
          label="Live publishing"
          text="Approved posts are published to Facebook at their time. Off: they wait."
          checked={s.live_publishing}
          allowed={s.live_publishing_allowed}
          disabled={!admin || busy}
          onChange={(on) => (on ? setConfirmLive(true) : set({ live_publishing: false }))}
        />
        <SwitchRow
          id="sw-comments"
          label="Link in the first comment"
          text="After a Reel is published, its Page posts the product link as the first comment."
          checked={s.comment_automation}
          allowed={s.comment_automation_allowed}
          disabled={!admin || busy}
          onChange={(on) => set({ comment_automation: on })}
        />
        <div className="space-y-2">
          <SwitchRow
            id="sw-daily"
            label="Plan every day"
            text="Plans the day's posts automatically. They still wait for your approval on Today, unless a Page is set to fully automatic."
            checked={s.daily_plan}
            allowed
            disabled={!admin || busy}
            onChange={(on) => set({ daily_plan: on })}
          />
          <div className="flex items-center gap-2 pl-7 text-sm">
            <Label htmlFor="sw-hour" className="font-normal text-muted-foreground">
              Plan at
            </Label>
            <Select
              value={String(s.daily_plan_hour)}
              onValueChange={(v) => set({ daily_plan_hour: Number(v) })}
              disabled={!admin || busy}
            >
              <SelectTrigger id="sw-hour" className="w-24" size="sm">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {HOURS.map((h) => (
                  <SelectItem key={h} value={String(h)}>
                    {String(h).padStart(2, "0")}:00
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
            <span className="text-muted-foreground">{user.organization.timezone}</span>
          </div>
        </div>
        <div className="flex items-center gap-2 text-sm">
          <Label htmlFor="sw-horizon">Plan ahead</Label>
          <Select
            value={String(s.plan_horizon_days)}
            onValueChange={(v) => set({ plan_horizon_days: Number(v) })}
            disabled={!admin || busy}
          >
            <SelectTrigger id="sw-horizon" className="w-28" size="sm">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {HORIZONS.map((d) => (
                <SelectItem key={d} value={String(d)}>
                  {d} day{d === 1 ? "" : "s"}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          <span className="text-muted-foreground">
            each plan fills the free slots of these days
          </span>
        </div>
        <SwitchRow
          id="sw-ai"
          label="AI captions"
          text="Claude writes each planned post's caption in the Page's voice (Pages → Autopilot → Page voice). Captions you edit are never overwritten."
          checked={s.ai_captions}
          allowed={s.ai_captions_available}
          disabled={!admin || busy}
          onChange={(on) => set({ ai_captions: on })}
        />
        <SwitchRow
          id="sw-localize"
          label="Vietnamese versions of Reup videos"
          text="Every video sent from Douyin gets a Vietnamese voice and subtitles by itself and waits for your review. Nothing is posted. It uses the Studio PC and the AI budget."
          checked={s.auto_localization}
          allowed={s.auto_localization_allowed}
          disabled={!admin || busy}
          onChange={(on) => set({ auto_localization: on })}
        />
        <div className="ml-7">
          <SwitchRow
            id="sw-localize-any-cost"
            label="…and finish them whatever they cost"
            text={`Off: a video expected to cost more than ${money(s.localization_cost_limit_micro_usd)} stops and asks you first.${
              s.localization_cost_stop_micro_usd
                ? ` On or off, none goes past ${money(s.localization_cost_stop_micro_usd)}.`
                : ""
            }`}
            checked={s.auto_localization_any_cost}
            allowed={s.auto_localization_allowed}
            disabled={!admin || busy || !s.auto_localization}
            onChange={(on) => set({ auto_localization_any_cost: on })}
          />
        </div>
        {!admin ? (
          <p className="text-xs text-muted-foreground">Only admins can change these settings.</p>
        ) : null}
      </CardContent>
      <AlertDialog open={confirmLive} onOpenChange={setConfirmLive}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Turn on live publishing?</AlertDialogTitle>
            <AlertDialogDescription>
              Approved posts on Pages with autopilot on will be published to Facebook at their time,
              publicly. A post whose time has already passed goes out within a minute.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Keep it off</AlertDialogCancel>
            <AlertDialogAction onClick={() => set({ live_publishing: true })}>
              Turn on
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </Card>
  );
}

function SwitchRow(props: {
  id: string;
  label: string;
  text: string;
  checked: boolean;
  allowed: boolean;
  disabled: boolean;
  onChange: (on: boolean) => void;
}) {
  return (
    <div className="flex items-start gap-3">
      <Checkbox
        id={props.id}
        className="mt-0.5"
        checked={props.checked}
        disabled={props.disabled}
        onCheckedChange={(v) => props.onChange(v === true)}
      />
      <div className="space-y-0.5">
        <Label htmlFor={props.id}>
          {props.label}
          <span className="ml-2 text-xs font-normal text-muted-foreground">
            {switchState(props.checked, props.allowed)}
          </span>
        </Label>
        <p className="text-sm text-muted-foreground">{props.text}</p>
        {!props.allowed ? (
          <p className="text-xs text-amber-700 dark:text-amber-400">{SERVER_OFF}</p>
        ) : null}
      </div>
    </div>
  );
}
