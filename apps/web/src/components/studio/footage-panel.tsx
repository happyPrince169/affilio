"use client";

import type { StudioAsset, StudioWorkspace } from "@affilio/shared-types";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { toast } from "sonner";

import { useAuth } from "@/components/auth/auth-provider";
import { Choice, Field, StatusBadge, useStudioChange } from "@/components/studio/shared";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { studioApi, studioQueries } from "@/lib/api/studio";
import { formatBytes, formatDuration } from "@/lib/format";

export function FootagePanel({ workspace }: { workspace: StudioWorkspace }) {
  const { can } = useAuth();
  const [page, setPage] = useState(1);
  const assets = useQuery(studioQueries.assets({ workspace_id: workspace.id, page }));
  const pages = assets.data ? Math.ceil(assets.data.total / assets.data.page_size) : 1;
  return (
    <div className="space-y-4">
      {can("edit") ? <AddFootage workspace={workspace} /> : null}
      <ul className="space-y-2">
        {(assets.data?.items ?? []).map((asset) => (
          <li key={asset.id}>
            <AssetRow asset={asset} workspaceId={workspace.id} />
          </li>
        ))}
      </ul>
      {assets.data?.total === 0 ? (
        <p className="text-sm text-muted-foreground">No footage in this workspace yet.</p>
      ) : null}
      {pages > 1 ? (
        <div className="flex items-center gap-2 text-sm">
          <Button
            size="sm"
            variant="outline"
            disabled={page <= 1}
            onClick={() => setPage(page - 1)}
          >
            Previous
          </Button>
          Page {page} of {pages}
          <Button
            size="sm"
            variant="outline"
            disabled={page >= pages}
            onClick={() => setPage(page + 1)}
          >
            Next
          </Button>
        </div>
      ) : null}
    </div>
  );
}

function AddFootage({ workspace }: { workspace: StudioWorkspace }) {
  const [open, setOpen] = useState(false);
  const [q, setQ] = useState("");
  const [picked, setPicked] = useState<string[]>([]);
  const [paths, setPaths] = useState("");
  const [folder, setFolder] = useState("");
  const [project, setProject] = useState("");
  const [source, setSource] = useState("real");
  const [noSlate, setNoSlate] = useState(false);
  const [provenance, setProvenance] = useState({ tool: "", model: "", prompt: "", disclosure: "" });
  const footage = useQuery({ ...studioQueries.footage(workspace.id, q), enabled: open });
  const projects = useQuery(studioQueries.projects(workspace.id));
  const enrol = useStudioChange(
    () =>
      studioApi.enrol({
        workspace_id: workspace.id,
        project_id: project || null,
        source_type: source as "real" | "ai_generated" | "imported",
        asset_ids: picked,
        relative_paths: paths
          .split("\n")
          .map((p) => p.trim())
          .filter(Boolean),
        slate_not_required: noSlate,
        provenance:
          source === "real"
            ? null
            : Object.fromEntries(Object.entries(provenance).filter(([, v]) => v.trim())),
      }),
    undefined,
    (results) => {
      const refused = results.filter((r) => !r.ok);
      if (results.length > refused.length)
        toast.success(`${results.length - refused.length} file(s) added`);
      for (const r of refused) toast.error(`${r.reference}: ${r.error}`);
      setPicked([]);
      setPaths("");
    },
  );
  const enrolFolder = useStudioChange(
    async () => {
      let added = 0;
      const refused: string[] = [];
      for (;;) {
        const batch = await studioApi.enrolFolder({
          workspace_id: workspace.id,
          folder,
          project_id: project || null,
          source_type: source,
          slate_not_required: noSlate,
        });
        added += batch.added;
        refused.push(...batch.refused.map((r) => r.error ?? "refused"));
        if (!batch.remaining) return { added, refused };
      }
    },
    undefined,
    ({ added, refused }) => {
      toast.success(`${added} file(s) added`);
      if (refused.length) toast.error(`${refused.length} refused: ${refused[0]}`);
    },
  );
  if (!open)
    return (
      <Button variant="outline" onClick={() => setOpen(true)}>
        Add footage
      </Button>
    );
  const items = footage.data ?? [];
  return (
    <Card>
      <CardHeader>
        <CardTitle>Add footage</CardTitle>
        <CardDescription>
          Originals are only read. A working copy and the shots are made in the background.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="grid gap-3 sm:grid-cols-3">
          <Choice
            label="Project (optional)"
            empty="None"
            value={project}
            onChange={setProject}
            options={(projects.data ?? []).map((p) => ({ value: p.id, label: p.name }))}
          />
          <Choice
            label="Kind"
            value={source}
            onChange={setSource}
            options={[
              { value: "real", label: "Real footage" },
              { value: "ai_generated", label: "AI-generated" },
              { value: "imported", label: "Imported" },
            ]}
          />
          <div className="flex items-end gap-2 pb-2">
            <Checkbox
              id="no-slate"
              checked={noSlate}
              onCheckedChange={(v) => setNoSlate(v === true)}
            />
            <Label htmlFor="no-slate">No slate in these clips</Label>
          </div>
        </div>
        {source !== "real" ? (
          <div className="grid gap-3 sm:grid-cols-2">
            {(
              [
                ["tool", "Tool or provider"],
                ["model", "Model and version"],
                ["prompt", "Prompt"],
                ["disclosure", "Rights and disclosure"],
              ] as const
            ).map(([name, label]) => (
              <Field key={name} label={`${label} (optional)`}>
                {(id) => (
                  <Input
                    id={id}
                    value={provenance[name]}
                    onChange={(e) => setProvenance({ ...provenance, [name]: e.target.value })}
                  />
                )}
              </Field>
            ))}
          </div>
        ) : null}
        <Field label="Find indexed footage">
          {(id) => (
            <Input
              id={id}
              value={q}
              placeholder="Folder or file name"
              onChange={(e) => setQ(e.target.value)}
            />
          )}
        </Field>
        <ul className="max-h-64 divide-y overflow-y-auto rounded-lg border text-sm">
          {items.map((item) => (
            <li key={item.media_asset_id} className="flex items-center gap-2 px-3 py-2">
              <Checkbox
                id={item.media_asset_id}
                checked={picked.includes(item.media_asset_id)}
                onCheckedChange={(v) =>
                  setPicked(
                    v === true
                      ? [...picked, item.media_asset_id]
                      : picked.filter((x) => x !== item.media_asset_id),
                  )
                }
              />
              <Label htmlFor={item.media_asset_id} className="min-w-0 flex-1 font-normal">
                <span className="truncate">{item.relative_path}</span>
              </Label>
              <span className="text-xs text-muted-foreground">
                {item.duration_seconds ? formatDuration(item.duration_seconds) : ""}{" "}
                {formatBytes(item.file_size)}
              </span>
            </li>
          ))}
          {footage.isSuccess && items.length === 0 ? (
            <li className="px-3 py-2 text-muted-foreground">Nothing to add.</li>
          ) : null}
        </ul>
        <div className="flex flex-wrap items-end gap-2">
          <Field label="Or a whole folder of indexed footage">
            {(id) => (
              <Input
                id={id}
                value={folder}
                placeholder="290826/2"
                onChange={(e) => setFolder(e.target.value)}
              />
            )}
          </Field>
          <Button
            variant="outline"
            disabled={!folder.trim() || enrolFolder.isPending}
            onClick={() => enrolFolder.mutate(undefined)}
          >
            Add folder
          </Button>
        </div>
        <Field label="Or paths inside the originals folder, one per line (video, image, audio)">
          {(id) => (
            <Textarea id={id} rows={2} value={paths} onChange={(e) => setPaths(e.target.value)} />
          )}
        </Field>
        <div className="flex gap-2">
          <Button
            disabled={enrol.isPending || (!picked.length && !paths.trim())}
            onClick={() => enrol.mutate(undefined)}
          >
            Add {picked.length || ""}
          </Button>
          <Button variant="outline" onClick={() => setOpen(false)}>
            Close
          </Button>
        </div>
      </CardContent>
    </Card>
  );
}

function AssetRow({ asset, workspaceId }: { asset: StudioAsset; workspaceId: string }) {
  const { can } = useAuth();
  const [open, setOpen] = useState(false);
  const retry = useStudioChange(() => studioApi.retry(asset.id), "Queued again");
  const editable = can("edit") && !asset.reused;
  return (
    <Card className="gap-2 py-3">
      <CardContent className="space-y-2 px-4 text-sm">
        <div className="flex flex-wrap items-center gap-2">
          <span className="min-w-0 flex-1 truncate font-medium">
            {asset.relative_path ?? asset.title}
          </span>
          <StatusBadge status={asset.processing_status} />
          <Button size="sm" variant="outline" onClick={() => setOpen(!open)}>
            {open ? "Less" : "Details"}
          </Button>
          {editable && asset.processing_status === "failed" ? (
            <Button size="sm" disabled={retry.isPending} onClick={() => retry.mutate(undefined)}>
              Try again
            </Button>
          ) : null}
        </div>
        {asset.processing_error ? (
          <p className="text-xs text-destructive">{asset.processing_error}</p>
        ) : null}
        {asset.review_notes.map((note) => (
          <p key={note} className="text-xs text-amber-700 dark:text-amber-400">
            {note}
          </p>
        ))}
        {open ? (
          <div className="space-y-3">
            <dl className="grid grid-cols-2 gap-1 text-xs text-muted-foreground sm:grid-cols-4">
              <div>
                {asset.width}×{asset.height} · {asset.video_codec ?? asset.audio_codec}
              </div>
              <div>
                {asset.fps_num && asset.fps_den
                  ? `${(asset.fps_num / asset.fps_den).toFixed(2)} fps${asset.variable_frame_rate ? " (from variable)" : ""}`
                  : asset.media_type}
              </div>
              <div>
                Original {formatBytes(asset.file_size ?? 0)} · copy{" "}
                {formatBytes(asset.working_size ?? 0)}
              </div>
              <div>Proxy: {asset.proxy_state}</div>
              <div>
                Recorded {asset.recorded_at?.slice(0, 19).replace("T", " ") ?? "unknown"}{" "}
                {asset.recorded_at_source === "file_time" ? "(file time)" : ""}
              </div>
              <div>Stage: {asset.job?.stage}</div>
              <div className="col-span-2 truncate">SHA-256 {asset.content_hash}</div>
            </dl>
            {asset.media_type === "video" && editable ? (
              <Takes asset={asset} workspaceId={workspaceId} />
            ) : null}
          </div>
        ) : null}
      </CardContent>
    </Card>
  );
}

function Takes({ asset, workspaceId }: { asset: StudioAsset; workspaceId: string }) {
  const takes = useQuery(
    studioQueries.takes({ workspace_id: workspaceId, studio_asset_id: asset.id }),
  );
  const shoots = useQuery(studioQueries.shoots(workspaceId));
  const [shoot, setShoot] = useState(asset.shoot_id ?? "");
  const [look, setLook] = useState("");
  const all = shoots.data ?? [];
  const identify = useStudioChange(
    (mode: "manual" | "not_required") =>
      studioApi.identify(asset.id, {
        mode,
        shoot_id: mode === "manual" ? shoot : null,
        look_id: mode === "manual" ? look || null : null,
      }),
    "Saved",
  );
  const change = useStudioChange(
    (v: { id: string; body: unknown }) => studioApi.updateTake(v.id, v.body),
    "Take saved",
  );
  const reviewed = useStudioChange(
    () => studioApi.updateAsset(asset.id, { reviewed: true }),
    "Marked as checked",
  );
  if (!asset.frame_count) return null;
  const lookOptions = (id: string) =>
    (all.find((x) => x.id === id)?.looks ?? []).map((l) => ({ value: l.id, label: l.name }));
  return (
    <div className="space-y-2">
      {(takes.data ?? []).map((take) => (
        <div key={take.id} className="flex flex-wrap items-end gap-3">
          <span className="pb-2 text-xs">
            Frames {take.in_frame}–{take.out_frame} ·{" "}
            {take.identification === "qr" ? "from slate" : "by hand"}
            {take.order_source === "sequence" ? " · order from file names" : ""}
          </span>
          <Choice
            label="Shoot"
            value={take.shoot_id}
            onChange={(v) => change.mutate({ id: take.id, body: { shoot_id: v, look_id: null } })}
            options={all.map((x) => ({ value: x.id, label: x.name }))}
          />
          <Choice
            label="Look"
            empty="None"
            value={take.look_id ?? ""}
            onChange={(v) => change.mutate({ id: take.id, body: { look_id: v || null } })}
            options={lookOptions(take.shoot_id)}
          />
          <Field label="Take number">
            {(id) => (
              <Input
                id={id}
                key={take.take_order}
                className="w-24"
                type="number"
                min={1}
                defaultValue={take.take_order}
                onBlur={(e) => {
                  const value = Number(e.target.value);
                  if (value > 0 && value !== take.take_order)
                    change.mutate({ id: take.id, body: { take_order: value } });
                }}
              />
            )}
          </Field>
        </div>
      ))}
      {takes.data?.length === 0 ? (
        <div className="flex flex-wrap items-end gap-3">
          <Choice
            label="Shoot"
            empty="Choose"
            value={shoot}
            onChange={(v) => {
              setShoot(v);
              setLook("");
            }}
            options={all.map((x) => ({ value: x.id, label: x.name }))}
          />
          <Choice
            label="Look (optional)"
            empty="None"
            value={look}
            onChange={setLook}
            options={lookOptions(shoot)}
          />
          <Button
            size="sm"
            disabled={!shoot || identify.isPending}
            onClick={() => identify.mutate("manual")}
          >
            Assign whole clip
          </Button>
          {asset.identification === "unidentified" ? (
            <Button
              size="sm"
              variant="outline"
              disabled={identify.isPending}
              onClick={() => identify.mutate("not_required")}
            >
              No slate needed
            </Button>
          ) : null}
        </div>
      ) : null}
      {asset.review_notes.length && asset.identification !== "unidentified" ? (
        <Button size="sm" variant="outline" onClick={() => reviewed.mutate(undefined)}>
          Checked, all fine
        </Button>
      ) : null}
    </div>
  );
}
