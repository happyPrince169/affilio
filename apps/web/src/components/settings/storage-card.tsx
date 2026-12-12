"use client";

import type { StorageReport, StorageVolume } from "@affilio/shared-types";
import { useQuery } from "@tanstack/react-query";
import { cn } from "cn";

import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { mediaQueries } from "@/lib/api/media";
import { formatBytes } from "@/lib/format";

/** ADR 0025 decision 7. Shown only; nothing is refused on these numbers yet. */
const WARN_MONTHS = 3;
const CRITICAL_MONTHS = 1;

export type RunwayLevel = "ok" | "warning" | "critical" | "unknown";

export function runwayLevel(months: number | null): RunwayLevel {
  if (months === null) return "unknown";
  if (months < CRITICAL_MONTHS) return "critical";
  return months < WARN_MONTHS ? "warning" : "ok";
}

export function runwayText(volume: StorageVolume): string {
  if (volume.runway_months === null) return "Not filling at the moment";
  const months = volume.runway_months;
  return months >= 120 ? "More than 10 years left" : `About ${months} months left`;
}

/** Where the rate behind the runway comes from, in words a person can check. */
export function basisText(volume: StorageVolume, windowDays: number): string {
  if (volume.runway_basis === "measured") {
    return `Measured: the volume grew by ${formatBytes(volume.measured_growth_bytes)} per ${windowDays} days (from ${volume.history_days} days of samples).`;
  }
  const waiting =
    volume.history_days > 0 ? `${volume.history_days} days of samples so far` : "no samples yet";
  if (volume.runway_basis === "tracked") {
    return `Estimate: ${formatBytes(volume.tracked_intake_bytes)} indexed by AFFILIO in the last ${windowDays} days. Files written by anything else are not counted until a week of daily samples exists (${waiting}).`;
  }
  if (volume.measured_growth_bytes !== null) {
    return `Measured over ${volume.history_days} days: the used space did not grow.`;
  }
  return `Nothing was indexed in the last ${windowDays} days, and the measured rate needs a week of daily samples (${waiting}).`;
}

function VolumeRow({ volume, windowDays }: { volume: StorageVolume; windowDays: number }) {
  const used = volume.total_bytes - volume.free_bytes;
  const percent = volume.total_bytes > 0 ? Math.round((used / volume.total_bytes) * 100) : 0;
  const level = runwayLevel(volume.runway_months);
  return (
    <div className="space-y-2 rounded-md border p-3">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <p className="text-sm font-medium">{volume.root_keys.join(", ")}</p>
        <p
          className={cn(
            "text-sm font-medium",
            level === "critical" && "text-destructive",
            level === "warning" && "text-warning",
          )}
        >
          {runwayText(volume)}
        </p>
      </div>
      <div
        role="progressbar"
        aria-label={`Used space of ${volume.root_keys.join(", ")}`}
        aria-valuenow={percent}
        aria-valuemin={0}
        aria-valuemax={100}
        className="h-2 overflow-hidden rounded-full bg-muted"
      >
        <div
          className={cn(
            "h-full rounded-full bg-primary",
            level === "critical" && "bg-destructive",
            level === "warning" && "bg-warning",
          )}
          style={{ width: `${percent}%` }}
        />
      </div>
      <p className="text-xs text-muted-foreground">
        {formatBytes(volume.free_bytes)} free of {formatBytes(volume.total_bytes)} ({percent}% used)
      </p>
      <p className="text-xs text-muted-foreground">{basisText(volume, windowDays)}</p>
    </div>
  );
}

function Report({ report }: { report: StorageReport }) {
  const unmeasured = report.roots.filter((r) => r.configured && !r.measured);
  const tracked = report.roots.filter((r) => r.tracked_files > 0);
  return (
    <div className="space-y-5">
      {report.volumes.length === 0 ? (
        <Alert>
          <AlertTitle>No volume could be measured</AlertTitle>
          <AlertDescription>
            No media root is reachable from the server, so free space is not known.
          </AlertDescription>
        </Alert>
      ) : (
        <div className="space-y-3">
          {report.volumes.map((volume) => (
            <VolumeRow
              key={volume.root_keys.join("+")}
              volume={volume}
              windowDays={report.window_days}
            />
          ))}
        </div>
      )}
      {unmeasured.length > 0 ? (
        <p className="text-xs text-muted-foreground">
          Not measured (not reachable from the server): {unmeasured.map((r) => r.key).join(", ")}.
        </p>
      ) : null}

      {tracked.length > 0 ? (
        <div className="space-y-1.5">
          <p className="text-sm font-medium">Files AFFILIO has indexed</p>
          <table className="w-full text-sm">
            <thead className="text-left text-xs text-muted-foreground">
              <tr>
                <th className="py-1 font-normal">Root</th>
                <th className="py-1 text-right font-normal">Files</th>
                <th className="py-1 text-right font-normal">Size</th>
                <th className="py-1 text-right font-normal">Last {report.window_days} days</th>
              </tr>
            </thead>
            <tbody>
              {tracked.map((r) => (
                <tr key={r.key} className="border-t">
                  <td className="py-1">{r.name}</td>
                  <td className="py-1 text-right tabular-nums">{r.tracked_files}</td>
                  <td className="py-1 text-right tabular-nums">{formatBytes(r.tracked_bytes)}</td>
                  <td className="py-1 text-right tabular-nums">
                    {formatBytes(r.tracked_intake_bytes)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}

      <div className="space-y-1.5">
        <p className="text-sm font-medium">Days footage arrived</p>
        {report.intake_days.length === 0 ? (
          <p className="text-xs text-muted-foreground">No originals indexed in the last 90 days.</p>
        ) : (
          <ul className="space-y-1 text-sm">
            {report.intake_days.slice(0, 12).map((d) => (
              <li key={d.day} className="flex justify-between gap-3 border-t py-1">
                <span>{d.day}</span>
                <span className="text-muted-foreground tabular-nums">
                  {d.files} files · {formatBytes(d.added_bytes)}
                </span>
              </li>
            ))}
          </ul>
        )}
        <p className="text-xs text-muted-foreground">
          The day AFFILIO indexed the files (UTC), which may be later than the shoot.
        </p>
      </div>
    </div>
  );
}

export function StorageCard() {
  const query = useQuery(mediaQueries.storage());
  return (
    <Card>
      <CardHeader>
        <CardTitle>Storage</CardTitle>
        <CardDescription>
          Free space of the media volumes and how long it lasts at the current rate. Measured only:
          AFFILIO removes nothing and refuses nothing on these numbers.
        </CardDescription>
      </CardHeader>
      <CardContent>
        {query.isPending ? (
          <Skeleton className="h-32 w-full" />
        ) : query.isError ? (
          <Alert variant="destructive">
            <AlertTitle>Storage could not be read</AlertTitle>
            <AlertDescription>{query.error.message}</AlertDescription>
          </Alert>
        ) : (
          <Report report={query.data} />
        )}
      </CardContent>
    </Card>
  );
}
