"use client";

import type { StudioCostDay, StudioCostSummary } from "@affilio/shared-types";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { dollars, LOCALIZATION_STATES } from "@/components/reup/labels";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { localizationQueries } from "@/lib/api/reup";
import { cn } from "@/lib/utils";

/** "12 Dec", in the organization's own days: the server already cut them. */
export function dayLabel(day: string): string {
  const [year, month, date] = day.split("-").map(Number);
  return new Date(Date.UTC(year ?? 1970, (month ?? 1) - 1, date ?? 1)).toLocaleDateString("en-GB", {
    day: "numeric",
    month: "short",
    timeZone: "UTC",
  });
}

export function videoCount(count: number): string {
  return count === 1 ? "1 video" : `${count} videos`;
}

/** This month against the last one, in words; nothing when there is nothing to compare. */
export function againstLastMonth(summary: StudioCostSummary): string {
  const before = summary.previous_month_micro_usd;
  if (!before) return "Nothing last month";
  return `${dollars(before)} in all of last month`;
}

function Tile(props: { label: string; value: string; note: string }) {
  return (
    <div className="rounded-lg border p-4">
      <p className="text-xs text-muted-foreground">{props.label}</p>
      <p className="mt-1 text-2xl font-semibold tabular-nums">{props.value}</p>
      <p className="mt-1 text-xs text-muted-foreground">{props.note}</p>
    </div>
  );
}

/** One thin bar a day. The line under it reads the day under the pointer (or the keyboard),
 * and today when nothing is pointed at, so no number has to be guessed from a height. */
function DayBars({ days }: { days: StudioCostDay[] }) {
  const [pointed, setPointed] = useState<number | null>(null);
  const top = Math.max(...days.map((d) => d.cost_micro_usd), 0);
  const shown = days[pointed ?? days.length - 1];
  if (!shown) return null;
  return (
    <div className="space-y-2">
      <div className="flex items-baseline justify-between gap-3 text-sm">
        <p className="font-medium">Last {days.length} days</p>
        <p className="text-muted-foreground tabular-nums" aria-live="polite">
          {dayLabel(shown.day)} · {dollars(shown.cost_micro_usd)} · {videoCount(shown.videos)}
        </p>
      </div>
      <div
        className="flex h-28 items-end gap-0.5 border-b"
        role="img"
        aria-label={`Cost a day over the last ${days.length} days; the dearest day cost ${dollars(top)}`}
        onMouseLeave={() => setPointed(null)}
      >
        {days.map((d, index) => (
          <div
            key={d.day}
            tabIndex={0}
            title={`${dayLabel(d.day)}: ${dollars(d.cost_micro_usd)}, ${videoCount(d.videos)}`}
            className="group flex h-full flex-1 cursor-default items-end outline-none"
            onMouseEnter={() => setPointed(index)}
            onFocus={() => setPointed(index)}
            onBlur={() => setPointed(null)}
          >
            <div
              className={cn(
                "w-full rounded-t-[4px] bg-primary/70 group-hover:bg-primary group-focus-visible:bg-primary",
                pointed === index && "bg-primary",
                d.cost_micro_usd === 0 && "bg-muted",
              )}
              style={{
                height:
                  d.cost_micro_usd === 0 || top === 0
                    ? "2px"
                    : `${Math.max(4, (d.cost_micro_usd / top) * 100)}%`,
              }}
            />
          </div>
        ))}
      </div>
      <div className="flex justify-between text-xs text-muted-foreground">
        <span>{dayLabel(days[0]?.day ?? shown.day)}</span>
        <span>Today</span>
      </div>
      <table className="sr-only">
        <caption>Cost a day</caption>
        <thead>
          <tr>
            <th>Day</th>
            <th>Cost</th>
            <th>Videos</th>
          </tr>
        </thead>
        <tbody>
          {days.map((d) => (
            <tr key={d.day}>
              <td>{d.day}</td>
              <td>{dollars(d.cost_micro_usd)}</td>
              <td>{d.videos}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function Summary({ summary }: { summary: StudioCostSummary }) {
  return (
    <div className="space-y-6">
      {summary.awaiting_approval > 0 ? (
        <Alert>
          <AlertTitle>
            {videoCount(summary.awaiting_approval)} waiting for a yes on{" "}
            {summary.awaiting_approval === 1 ? "its" : "their"} cost
          </AlertTitle>
          <AlertDescription>
            Nothing more is paid for until someone approves, under Reup → Vietnamese.
          </AlertDescription>
        </Alert>
      ) : null}
      <div className="grid gap-3 sm:grid-cols-3">
        <Tile
          label="Today"
          value={dollars(summary.today_micro_usd)}
          note={dayLabel(summary.today)}
        />
        <Tile
          label="This month"
          value={dollars(summary.month_micro_usd)}
          note={againstLastMonth(summary)}
        />
        <Tile
          label="A video, on average"
          value={
            summary.month_average_micro_usd === null
              ? "–"
              : dollars(summary.month_average_micro_usd)
          }
          note={
            summary.month_videos
              ? `${videoCount(summary.month_videos)} this month`
              : "No video paid for this month"
          }
        />
      </div>

      <DayBars days={summary.days} />

      <div className="space-y-2">
        <p className="text-sm font-medium">Dearest videos this month</p>
        {summary.top.length === 0 ? (
          <p className="text-sm text-muted-foreground">Nothing was paid for this month.</p>
        ) : (
          <table className="w-full table-fixed text-sm">
            <thead className="text-left text-xs text-muted-foreground">
              <tr>
                <th className="w-1/2 py-1 font-normal">Video</th>
                <th className="py-1 font-normal">Now</th>
                <th className="py-1 text-right font-normal">This month</th>
                <th className="py-1 text-right font-normal">In all</th>
              </tr>
            </thead>
            <tbody>
              {summary.top.map((video) => (
                <tr key={video.localization_id} className="border-t align-top">
                  <td className="py-1.5 pr-3">
                    <span className="block truncate">{video.title}</span>
                    {video.revision > 0 ? (
                      <span className="block text-xs text-muted-foreground">
                        made again {video.revision} time{video.revision === 1 ? "" : "s"}
                      </span>
                    ) : null}
                  </td>
                  <td className="truncate py-1.5 pr-3 text-muted-foreground">
                    {LOCALIZATION_STATES[video.state].label}
                  </td>
                  <td className="py-1.5 text-right tabular-nums">
                    {dollars(video.month_micro_usd)}
                  </td>
                  <td className="py-1.5 text-right text-muted-foreground tabular-nums">
                    {dollars(video.total_micro_usd)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      <p className="text-xs text-muted-foreground">
        A video expected to cost more than {dollars(summary.limit_micro_usd)} stops and asks first
        {summary.stop_micro_usd ? `; none goes past ${dollars(summary.stop_micro_usd)}.` : "."}{" "}
        These are AFFILIO&apos;s own figures at list prices for Vietnamese versions only, in{" "}
        {summary.timezone} days: the provider&apos;s invoice is what is owed.
      </p>
    </div>
  );
}

/** What Vietnamese versions have cost: three numbers, thirty days, the dearest videos. */
export function CostsCard() {
  const query = useQuery(localizationQueries.costs());
  return (
    <Card>
      <CardHeader>
        <CardTitle>AI costs</CardTitle>
        <CardDescription>
          What making Vietnamese versions has cost, reworks included.
        </CardDescription>
      </CardHeader>
      <CardContent>
        {query.isPending ? (
          <Skeleton className="h-48 w-full" />
        ) : query.isError ? (
          <Alert variant="destructive">
            <AlertTitle>The costs could not be read</AlertTitle>
            <AlertDescription>{query.error.message}</AlertDescription>
          </Alert>
        ) : (
          <Summary summary={query.data} />
        )}
      </CardContent>
    </Card>
  );
}
