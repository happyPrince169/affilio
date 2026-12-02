"use client";

import type { ReupProjectFinal, StudioProjectStatus } from "@affilio/shared-types";
import { useQuery } from "@tanstack/react-query";
import { ArrowLeft, Upload } from "lucide-react";
import { useState } from "react";

import { useAuth } from "@/components/auth/auth-provider";
import { FinalUploadDialog } from "@/components/reup/final-upload-dialog";
import { FINAL_STATES } from "@/components/reup/labels";
import { LineageDialog } from "@/components/reup/lineage-dialog";
import { SourceCard } from "@/components/reup/source-library";
import { useFinalUpload } from "@/components/reup/use-final-upload";
import { useReupChange } from "@/components/reup/use-reup-change";
import { progressOf } from "@/components/reup/use-transfers";
import { Choice } from "@/components/studio/shared";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { reupApi, reupQueries } from "@/lib/api/reup";
import { askUsageConfirmation } from "@/lib/usage-prompt";

const STATUSES: { value: StudioProjectStatus; label: string }[] = [
  { value: "active", label: "In progress" },
  { value: "completed", label: "Done" },
  { value: "archived", label: "Archived" },
];

export function FinalBadge({ state }: { state: ReupProjectFinal["state"] }) {
  const { label, tone } = FINAL_STATES[state];
  return (
    <Badge variant={tone === "act" ? "destructive" : tone === "ok" ? "secondary" : "outline"}>
      {label}
    </Badge>
  );
}

export function ProjectView({ projectId, onBack }: { projectId: string; onBack: () => void }) {
  const { can } = useAuth();
  const project = useQuery(reupQueries.project(projectId));
  const uploads = useFinalUpload();
  const [uploading, setUploading] = useState(false);
  const [fixing, setFixing] = useState<string | null>(null);
  const [picked, setPicked] = useState<string[]>([]);
  const [name, setName] = useState<string | null>(null);
  const update = useReupChange(
    (body: { name?: string; status?: StudioProjectStatus }) =>
      reupApi.updateProject(projectId, body),
    () => "Saved",
  );
  const remove = useReupChange(
    (ids: string[]) => reupApi.changeSources(projectId, { remove: ids }),
    (r) => `${r.sources} source${r.sources === 1 ? "" : "s"} left`,
    () => setPicked([]),
  );

  if (project.isPending) return <Skeleton className="h-64 rounded-xl" aria-busy />;
  if (project.isError) return <p className="text-sm text-destructive">{project.error.message}</p>;
  const p = project.data;
  const editable = can("edit") && p.status !== "archived";
  const mine = uploads.items.filter((i) => i.projectId === projectId);
  const progress = progressOf(mine);
  const failed = mine.filter((i) => i.state === "failed");
  const candidates = p.source_items.map((s) => ({
    media_asset_id: s.media_asset_id,
    title: s.title,
    source_class: s.source_class,
  }));

  return (
    <section aria-label="Project" className="space-y-4">
      <div className="flex flex-wrap items-end gap-3">
        <Button variant="ghost" size="sm" onClick={onBack}>
          <ArrowLeft /> Projects
        </Button>
        {can("edit") ? (
          <Input
            aria-label="Project name"
            className="max-w-xs font-medium"
            value={name ?? p.name}
            onChange={(e) => setName(e.target.value)}
            onBlur={() => {
              if (name && name.trim() && name.trim() !== p.name)
                update.mutate({ name: name.trim() });
              setName(null);
            }}
          />
        ) : (
          <h2 className="pb-2 font-medium">{p.name}</h2>
        )}
        <Choice
          label="Status"
          value={p.status}
          disabled={!can("edit")}
          onChange={(v) => update.mutate({ status: v as StudioProjectStatus })}
          options={STATUSES}
        />
        {editable ? (
          <Button onClick={() => setUploading(true)} disabled={!p.sources}>
            <Upload /> Upload finished video
          </Button>
        ) : null}
      </div>
      <p className="text-sm text-muted-foreground">
        {p.sources} sources · {p.finals} finished videos · {p.ready} approved
        {p.attention ? ` · ${p.attention} need attention` : ""}
      </p>
      {mine.length ? (
        <div className="space-y-1 text-sm" aria-live="polite">
          <div
            role="progressbar"
            aria-label="Upload"
            aria-valuenow={progress.percent}
            aria-valuemin={0}
            aria-valuemax={100}
            className="h-2 overflow-hidden rounded-full bg-muted"
          >
            <div className="h-full bg-primary" style={{ width: `${progress.percent}%` }} />
          </div>
          <p className="text-muted-foreground">
            {progress.active
              ? `Uploading ${progress.sent} of ${progress.total}. Keep this page open.`
              : `${progress.sent} of ${progress.total} uploaded`}
          </p>
          {failed.length ? (
            <div className="flex flex-wrap items-center gap-2">
              {failed.map((i) => (
                <span key={i.key} className="text-destructive">
                  {i.file.name}: {i.error}
                </span>
              ))}
              <Button size="sm" onClick={uploads.retry}>
                Retry {failed.length} failed
              </Button>
            </div>
          ) : null}
        </div>
      ) : null}
      {p.final_items.length ? (
        <ul className="divide-y rounded-xl border text-sm">
          {p.final_items.map((f, index) => (
            <li
              key={`${f.final_id ?? "u"}-${index}`}
              className="flex flex-wrap items-center gap-2 p-3"
            >
              <span className="min-w-0 flex-1 truncate font-medium">{f.title}</span>
              <FinalBadge state={f.state} />
              {f.message && f.state !== "needs_confirmation" ? (
                <span className="w-full text-xs text-muted-foreground sm:w-auto">{f.message}</span>
              ) : null}
              {can("edit") && f.final_id && f.state === "needs_confirmation" ? (
                <Button size="sm" onClick={() => askUsageConfirmation({ finalId: f.final_id! })}>
                  Confirm usage
                </Button>
              ) : null}
              {can("edit") && f.final_id && f.state !== "duplicate" ? (
                <Button size="sm" variant="outline" onClick={() => setFixing(f.final_id)}>
                  Sources
                </Button>
              ) : null}
            </li>
          ))}
        </ul>
      ) : null}
      <div className="flex flex-wrap items-center gap-3 text-sm">
        <h3 className="font-medium">Sources</h3>
        {editable && picked.length ? (
          <Button
            size="sm"
            variant="outline"
            disabled={remove.isPending}
            onClick={() => remove.mutate(picked)}
          >
            Remove {picked.length} from project
          </Button>
        ) : null}
      </div>
      {p.source_items.length === 0 ? (
        <p className="text-sm text-muted-foreground">
          No sources yet. Select videos in the library and add them to this project.
        </p>
      ) : (
        <ul className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-5 xl:grid-cols-6">
          {p.source_items.map((item) => (
            <li key={item.id}>
              <SourceCard
                item={item}
                selectable={editable}
                selected={picked.includes(item.id)}
                onSelect={(on) =>
                  setPicked(on ? [...picked, item.id] : picked.filter((x) => x !== item.id))
                }
                onOpen={() => undefined}
              />
            </li>
          ))}
        </ul>
      )}
      <Dialog open={uploading} onOpenChange={setUploading}>
        <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-lg">
          {uploading ? (
            <FinalUploadDialog
              sources={p.source_items}
              onStart={(files, choices) => {
                uploads.add(files, projectId, choices);
                setUploading(false);
              }}
            />
          ) : null}
        </DialogContent>
      </Dialog>
      <Dialog open={fixing !== null} onOpenChange={(v) => (v ? null : setFixing(null))}>
        <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-lg">
          {fixing ? (
            <LineageDialog
              key={fixing}
              finalId={fixing}
              candidates={candidates}
              onDone={() => setFixing(null)}
            />
          ) : null}
        </DialogContent>
      </Dialog>
    </section>
  );
}
