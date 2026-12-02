"use client";

import type { SourceClass } from "@affilio/shared-types";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { toast } from "sonner";

import { CLASS_LABELS } from "@/components/reup/labels";
import { Field } from "@/components/studio/shared";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { reupApi, reupQueries } from "@/lib/api/reup";

export interface Candidate {
  media_asset_id: string;
  title: string;
  source_class: SourceClass | null;
}

/** Which sources a final really uses. Removing one asks why; matched copies stay. */
export function LineageDialog(props: {
  finalId: string;
  candidates: Candidate[];
  onDone: () => void;
}) {
  const client = useQueryClient();
  const usage = useQuery(reupQueries.finalUsage(props.finalId));
  const [chosen, setChosen] = useState<Set<string> | null>(null);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  if (usage.isPending) return <Skeleton className="h-32" />;
  if (usage.isError) return <p className="text-sm text-destructive">{usage.error.message}</p>;

  const data = usage.data;
  const current = new Map(data.sources.map((s) => [s.media_asset_id, s]));
  const picked = chosen ?? new Set(current.keys());
  const rows: (Candidate & { locked: boolean })[] = [
    ...data.sources.map((s) => ({ ...s, locked: s.method === "content_match" })),
    ...props.candidates
      .filter((c) => !current.has(c.media_asset_id))
      .map((c) => ({ ...c, locked: false })),
  ];
  const removed = [...current.keys()].filter((id) => !picked.has(id));
  const changed = removed.length > 0 || [...picked].some((id) => !current.has(id));
  const toggle = (id: string, on: boolean) => {
    const next = new Set(picked);
    if (on) next.add(id);
    else next.delete(id);
    setChosen(next);
  };
  const save = async () => {
    setBusy(true);
    try {
      await reupApi.setLineage(props.finalId, {
        source_asset_ids: [...picked],
        expected_fingerprint: data.lineage_fingerprint,
        ...(removed.length ? { reason: reason.trim() } : {}),
      });
      toast.success("Sources corrected");
      await client.invalidateQueries({ queryKey: reupQueries.all() });
      props.onDone();
    } catch (error) {
      toast.error((error as Error).message);
      setChosen(null);
      void usage.refetch();
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="space-y-4">
      <DialogHeader>
        <DialogTitle>Sources of this video</DialogTitle>
        <DialogDescription>
          Change this only if the list is wrong. Changes are recorded, and a new confirmation is
          needed when it matters.
        </DialogDescription>
      </DialogHeader>
      <ul className="max-h-72 space-y-2 overflow-y-auto text-sm">
        {rows.map((row) => (
          <li key={row.media_asset_id} className="flex items-center gap-2">
            <Checkbox
              aria-label={row.title}
              checked={picked.has(row.media_asset_id)}
              disabled={row.locked}
              onCheckedChange={(v) => toggle(row.media_asset_id, v === true)}
            />
            <span className="truncate">{row.title}</span>
            <Badge variant="outline">{CLASS_LABELS[row.source_class ?? "unknown"]}</Badge>
            {row.locked ? (
              <span className="text-xs text-muted-foreground">same file, always kept</span>
            ) : null}
          </li>
        ))}
      </ul>
      {removed.length ? (
        <Field label="Why remove it?">
          {(id) => (
            <Input
              id={id}
              value={reason}
              maxLength={500}
              placeholder="e.g. not used in the final cut"
              onChange={(e) => setReason(e.target.value)}
            />
          )}
        </Field>
      ) : null}
      <Button
        disabled={busy || !changed || (removed.length > 0 && reason.trim().length < 3)}
        onClick={() => void save()}
      >
        Save
      </Button>
    </div>
  );
}
