"use client";

import type { UsageContext } from "@affilio/shared-types";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { toast } from "sonner";

import { useAuth } from "@/components/auth/auth-provider";
import { CLASS_LABELS } from "@/components/reup/labels";
import { Choice } from "@/components/studio/shared";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Skeleton } from "@/components/ui/skeleton";
import { reupApi, reupQueries } from "@/lib/api/reup";
import { onUsagePrompt, type UsagePrompt } from "@/lib/usage-prompt";

const CONTEXTS: { value: UsageContext; label: string }[] = [
  { value: "organic_social", label: "Pages and social posts" },
  { value: "paid_ads", label: "Paid ads" },
  { value: "client_delivery", label: "Delivery to a client" },
  { value: "other", label: "Other" },
];
const ASKS = new Set(["third_party", "unknown"]);

/** Mounted once: answers every "confirm usage first" refusal in the app. */
export function UsageConfirmHost() {
  const [prompt, setPrompt] = useState<UsagePrompt | null>(null);
  useEffect(() => onUsagePrompt(setPrompt), []);
  return (
    <Dialog open={prompt !== null} onOpenChange={(open) => (open ? null : setPrompt(null))}>
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-lg">
        {prompt ? (
          <UsageConfirm
            key={prompt.finalId}
            finalId={prompt.finalId}
            onDone={() => {
              setPrompt(null);
              prompt.retry?.();
            }}
          />
        ) : null}
      </DialogContent>
    </Dialog>
  );
}

export function UsageConfirm({ finalId, onDone }: { finalId: string; onDone: () => void }) {
  const { can } = useAuth();
  const client = useQueryClient();
  const usage = useQuery(reupQueries.finalUsage(finalId));
  const [context, setContext] = useState<UsageContext>("organic_social");
  const [busy, setBusy] = useState(false);

  const submit = async () => {
    if (!usage.data) return;
    setBusy(true);
    try {
      await reupApi.confirm(finalId, {
        expected_fingerprint: usage.data.lineage_fingerprint,
        usage_context: context,
      });
      toast.success("Usage confirmed");
      await client.invalidateQueries();
      onDone();
    } catch (error) {
      toast.error((error as Error).message);
      void usage.refetch(); // the sources may have changed meanwhile
    } finally {
      setBusy(false);
    }
  };

  const data = usage.data;
  const asking = data?.sources.filter((s) => s.source_class && ASKS.has(s.source_class)) ?? [];
  return (
    <div className="space-y-4">
      <DialogHeader>
        <DialogTitle>Confirm source usage</DialogTitle>
        <DialogDescription>
          This video uses material from outside your own production. Confirm once; retries and other
          Pages do not ask again unless its sources change.
        </DialogDescription>
      </DialogHeader>
      {usage.isPending ? (
        <Skeleton className="h-24" />
      ) : usage.isError ? (
        <p className="text-sm text-destructive">{usage.error.message}</p>
      ) : data && data.blocked_code !== "usage_confirmation_required" ? (
        <>
          <p className="text-sm">
            {data.blocked_reason ?? "Nothing to confirm: this video can be used."}
          </p>
          <Button onClick={onDone}>{data.blocked_reason ? "Close" : "Continue"}</Button>
        </>
      ) : data ? (
        <>
          <ul className="space-y-1 text-sm">
            {asking.map((s) => (
              <li key={s.media_asset_id} className="flex items-center gap-2">
                <span className="truncate">{s.title}</span>
                <Badge variant="outline">{CLASS_LABELS[s.source_class ?? "unknown"]}</Badge>
              </li>
            ))}
          </ul>
          <p className="rounded-lg border bg-muted/40 p-3 text-sm">{data.statement}</p>
          {can("edit") ? (
            <div className="flex flex-wrap items-end gap-3">
              <Choice
                label="Used for"
                value={context}
                onChange={(v) => setContext(v as UsageContext)}
                options={CONTEXTS}
              />
              <Button disabled={busy} onClick={() => void submit()}>
                I confirm
              </Button>
            </div>
          ) : (
            <p className="text-sm text-muted-foreground">An editor has to confirm this.</p>
          )}
        </>
      ) : null}
    </div>
  );
}
