"use client";

import type { StudioRights, StudioWorkspace } from "@affilio/shared-types";
import { STUDIO_RIGHTS_SUBJECTS, STUDIO_USAGE_SCOPES } from "@affilio/shared-types";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { useAuth } from "@/components/auth/auth-provider";
import { Choice, Field, useStudioChange } from "@/components/studio/shared";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { studioApi, studioQueries } from "@/lib/api/studio";
import { formatBytes } from "@/lib/format";

const list = (text: string) =>
  text
    .split(",")
    .map((x) => x.trim())
    .filter(Boolean);

/** What the rights say today, in words. */
export function rightsState(rights: StudioRights, now: Date): string {
  if (rights.revoked_at) return "Revoked";
  if (rights.expires_at && new Date(rights.expires_at) <= now) return "Expired";
  if (rights.starts_at && new Date(rights.starts_at) > now) return "Not started";
  return "Valid";
}

export function ManagePanel(props: { workspace: StudioWorkspace; workspaces: StudioWorkspace[] }) {
  return (
    <div className="space-y-4">
      <MetricsCard workspaceId={props.workspace.id} />
      <WorkersCard />
      <RightsCard {...props} />
      <BrandCard workspace={props.workspace} />
      <BaselineCard workspaceId={props.workspace.id} />
    </div>
  );
}

function WorkersCard() {
  const { can } = useAuth();
  const query = useQuery({ ...studioQueries.workers(), enabled: can("approve") });
  const change = useStudioChange(
    (v: { machine: string; enabled: boolean }) =>
      studioApi.updateWorker(v.machine, { enabled: v.enabled }),
    "Worker updated",
  );
  if (!query.data?.length) return null;
  const machines = [...new Set(query.data.map((w) => w.machine_id))];
  return (
    <Card>
      <CardHeader>
        <CardTitle>Worker machines</CardTitle>
        <CardDescription>
          A new dedicated machine starts work only after it was allowed here. Pausing lets its
          current file finish.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-2 text-sm">
        {machines.map((machine) => {
          const slots = query.data.filter((w) => w.machine_id === machine);
          const enabled = slots.every((w) => w.enabled);
          return (
            <div key={machine} className="flex flex-wrap items-center gap-2">
              <span className="font-medium">{machine}</span>
              <span className="text-muted-foreground">
                {slots
                  .map((w) => `slot ${w.slot}: ${w.stopped_at ? "stopped" : w.state}`)
                  .join(", ")}{" "}
                · last seen {slots[0]?.last_seen_at.slice(0, 19).replace("T", " ")}
              </span>
              <Button
                size="sm"
                variant="outline"
                className="ml-auto"
                disabled={change.isPending}
                onClick={() => change.mutate({ machine, enabled: !enabled })}
              >
                {enabled ? "Pause" : "Allow"}
              </Button>
            </div>
          );
        })}
      </CardContent>
    </Card>
  );
}

const seconds = (value: number | null) => (value === null ? "–" : `${value.toFixed(1)}s`);

function MetricsCard({ workspaceId }: { workspaceId: string }) {
  const { can } = useAuth();
  const query = useQuery({ ...studioQueries.metrics(workspaceId), enabled: can("approve") });
  if (!query.data) return null;
  const m = query.data;
  const rows = [
    ["Waiting / running", `${m.queued} / ${m.running} (limit ${m.max_running})`],
    ["Done / retried / failed", `${m.succeeded} / ${m.retried} / ${m.failed}`],
    [
      "Waiting time",
      `median ${seconds(m.wait_seconds.median)}, 95% ${seconds(m.wait_seconds.p95)}`,
    ],
    [
      "Processing time",
      `median ${seconds(m.run_seconds.median)}, 95% ${seconds(m.run_seconds.p95)}`,
    ],
    [
      "Transfer in / publish",
      `${seconds(m.transfer_in_seconds.median)} / ${seconds(m.publish_seconds.median)}`,
    ],
    [
      "CPU per file / peak memory",
      `${seconds(m.cpu_seconds.median)} / ${m.peak_rss_mb.maximum === null ? "–" : `${Math.round(m.peak_rss_mb.maximum)} MB`}`,
    ],
    ["Work per second of footage", seconds(m.work_per_media_second.average)],
    ["Footage processed", seconds(m.media_seconds)],
    [
      "Storage",
      `originals ${formatBytes(m.storage.original_bytes)}, copies ${formatBytes(m.storage.working_bytes)}, free ${m.storage.free_bytes === null ? "–" : formatBytes(m.storage.free_bytes)}`,
    ],
    ["Failures", m.failures.map((f) => `${f.code} × ${f.count}`).join(", ") || "none"],
  ];
  return (
    <Card>
      <CardHeader>
        <CardTitle>Processing, last 30 days</CardTitle>
        <CardDescription>Measured on finished jobs of this workspace.</CardDescription>
      </CardHeader>
      <CardContent>
        <dl className="grid gap-2 text-sm sm:grid-cols-2">
          {rows.map(([label, value]) => (
            <div key={label}>
              <dt className="text-xs text-muted-foreground">{label}</dt>
              <dd>{value}</dd>
            </div>
          ))}
        </dl>
      </CardContent>
    </Card>
  );
}

function RightsCard(props: { workspace: StudioWorkspace; workspaces: StudioWorkspace[] }) {
  const { can } = useAuth();
  const { workspace } = props;
  const rights = useQuery(studioQueries.rights(workspace.id));
  const assets = useQuery(studioQueries.assets({ workspace_id: workspace.id, page_size: 100 }));
  const [subject, setSubject] = useState("footage");
  const [label, setLabel] = useState("");
  const [asset, setAsset] = useState("");
  const [scope, setScope] = useState("organic_social");
  const [allowed, setAllowed] = useState("");
  const [expires, setExpires] = useState("");
  const [restrictions, setRestrictions] = useState("");
  const create = useStudioChange(
    () =>
      studioApi.createRights({
        workspace_id: workspace.id,
        media_asset_id: asset || null,
        subject_type: subject,
        subject_label: label,
        usage_scope: [scope],
        allowed_workspace_ids: allowed ? [allowed] : [],
        expires_at: expires ? `${expires}T23:59:59Z` : null,
        restrictions: restrictions || null,
      }),
    "Rights recorded",
    () => setLabel(""),
  );
  const revoke = useStudioChange(
    (r: StudioRights) => studioApi.updateRights(r.id, { revoked: !r.revoked_at }),
    "Rights updated",
  );
  const now = new Date();
  const own = (assets.data?.items ?? []).filter((a) => !a.reused);
  return (
    <Card>
      <CardHeader>
        <CardTitle>Rights</CardTitle>
        <CardDescription>
          Footage, actors, music and other permissions. Another workspace can use an asset only
          while footage rights naming it are valid. Nothing is deleted when rights end.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-3 text-sm">
        {(rights.data ?? []).map((r) => (
          <div key={r.id} className="flex flex-wrap items-center gap-2">
            <Badge variant="outline">{r.subject_type}</Badge>
            <span className="font-medium">{r.subject_label}</span>
            <span className="text-muted-foreground">
              {r.usage_scope.join(", ")}
              {r.allowed_workspace_ids.length
                ? ` · for ${r.allowed_workspace_ids
                    .map((id) => props.workspaces.find((w) => w.id === id)?.name ?? "?")
                    .join(", ")}`
                : ""}
              {r.expires_at ? ` · until ${r.expires_at.slice(0, 10)}` : ""}
              {r.restrictions ? ` · ${r.restrictions}` : ""}
            </span>
            <Badge variant={rightsState(r, now) === "Valid" ? "secondary" : "destructive"}>
              {rightsState(r, now)}
            </Badge>
            {can("approve") ? (
              <Button
                size="sm"
                variant="outline"
                className="ml-auto"
                onClick={() => revoke.mutate(r)}
              >
                {r.revoked_at ? "Restore" : "Revoke"}
              </Button>
            ) : null}
          </div>
        ))}
        {can("approve") ? (
          <div className="grid gap-3 border-t pt-3 sm:grid-cols-4 sm:items-end">
            <Choice
              label="For"
              value={subject}
              onChange={setSubject}
              options={STUDIO_RIGHTS_SUBJECTS.map((v) => ({ value: v, label: v }))}
            />
            <Field label="Name">
              {(id) => <Input id={id} value={label} onChange={(e) => setLabel(e.target.value)} />}
            </Field>
            <Choice
              label="Asset (optional)"
              empty="None"
              value={asset}
              onChange={setAsset}
              options={own.map((a) => ({
                value: a.media_asset_id,
                label: a.relative_path ?? a.title,
              }))}
            />
            <Choice
              label="Use"
              value={scope}
              onChange={setScope}
              options={STUDIO_USAGE_SCOPES.map((v) => ({ value: v, label: v.replace("_", " ") }))}
            />
            <Choice
              label="Lend to workspace"
              empty="None"
              value={allowed}
              onChange={setAllowed}
              options={props.workspaces
                .filter((w) => w.id !== workspace.id)
                .map((w) => ({ value: w.id, label: w.name }))}
            />
            <Field label="Until (optional)">
              {(id) => (
                <Input
                  id={id}
                  type="date"
                  value={expires}
                  onChange={(e) => setExpires(e.target.value)}
                />
              )}
            </Field>
            <Field label="Restrictions">
              {(id) => (
                <Input
                  id={id}
                  value={restrictions}
                  onChange={(e) => setRestrictions(e.target.value)}
                />
              )}
            </Field>
            <Button
              disabled={!label.trim() || create.isPending}
              onClick={() => create.mutate(undefined)}
            >
              Record rights
            </Button>
          </div>
        ) : null}
        {can("edit") && props.workspaces.length > 1 ? <ReuseForm {...props} /> : null}
      </CardContent>
    </Card>
  );
}

function ReuseForm(props: { workspace: StudioWorkspace; workspaces: StudioWorkspace[] }) {
  const others = props.workspaces.filter((w) => w.id !== props.workspace.id);
  const [from, setFrom] = useState("");
  const [asset, setAsset] = useState("");
  const [project, setProject] = useState("");
  const [usage, setUsage] = useState("organic_social");
  const projects = useQuery(studioQueries.projects(props.workspace.id));
  const assets = useQuery({
    ...studioQueries.assets({ workspace_id: from, page_size: 100 }),
    enabled: Boolean(from),
  });
  const reuse = useStudioChange(
    () => studioApi.createReuse({ project_id: project, media_asset_id: asset, usage }),
    "Asset lent to the project",
  );
  return (
    <div className="grid gap-3 border-t pt-3 sm:grid-cols-5 sm:items-end">
      <Choice
        label="Reuse from"
        empty="Choose"
        value={from}
        onChange={(v) => {
          setFrom(v);
          setAsset("");
        }}
        options={others.map((w) => ({ value: w.id, label: w.name }))}
      />
      <Choice
        label="Asset"
        empty="Choose"
        value={asset}
        onChange={setAsset}
        options={(from ? (assets.data?.items ?? []) : [])
          .filter((a) => !a.reused)
          .map((a) => ({ value: a.media_asset_id, label: a.relative_path ?? a.title }))}
      />
      <Choice
        label="In project"
        empty="Choose"
        value={project}
        onChange={setProject}
        options={(projects.data ?? []).map((p) => ({ value: p.id, label: p.name }))}
      />
      <Choice
        label="Use"
        value={usage}
        onChange={setUsage}
        options={STUDIO_USAGE_SCOPES.map((v) => ({ value: v, label: v.replace("_", " ") }))}
      />
      <Button
        variant="outline"
        disabled={!asset || !project || reuse.isPending}
        onClick={() => reuse.mutate(undefined)}
      >
        Check rights and reuse
      </Button>
    </div>
  );
}

function BrandCard({ workspace }: { workspace: StudioWorkspace }) {
  const { can } = useAuth();
  const kit = workspace.brand_kit;
  const [logo, setLogo] = useState(kit.logo_reference ?? "");
  const [fonts, setFonts] = useState(kit.fonts.map((f) => f.name).join(", "));
  const [colors, setColors] = useState(kit.colors.map((c) => c.hex).join(", "));
  const [captionFont, setCaptionFont] = useState(kit.caption_style.font ?? "");
  const [captionColor, setCaptionColor] = useState(kit.caption_style.color ?? "");
  const [captionNotes, setCaptionNotes] = useState(kit.caption_style.notes ?? "");
  const save = useStudioChange(
    () =>
      studioApi.updateWorkspace(workspace.id, {
        brand_kit: {
          ...kit,
          logo_reference: logo || null,
          fonts: list(fonts).map((name) => kit.fonts.find((f) => f.name === name) ?? { name }),
          colors: list(colors).map(
            (hex) => kit.colors.find((c) => c.hex === hex) ?? { name: "", hex },
          ),
          caption_style: {
            ...kit.caption_style,
            font: captionFont || null,
            color: captionColor || null,
            notes: captionNotes || null,
          },
        },
      }),
    "Brand kit saved",
  );
  const fields = [
    ["Logo reference", logo, setLogo],
    ["Fonts, separated by commas", fonts, setFonts],
    ["Colors (#RRGGBB), separated by commas", colors, setColors],
    ["Caption font", captionFont, setCaptionFont],
    ["Caption color (#RRGGBB)", captionColor, setCaptionColor],
    ["Caption style notes", captionNotes, setCaptionNotes],
  ] as const;
  return (
    <Card>
      <CardHeader>
        <CardTitle>Brand kit</CardTitle>
      </CardHeader>
      <CardContent className="grid gap-3 sm:grid-cols-3">
        {fields.map(([label, value, set]) => (
          <Field key={label} label={label}>
            {(id) => (
              <Input
                id={id}
                value={value}
                disabled={!can("approve")}
                onChange={(e) => set(e.target.value)}
              />
            )}
          </Field>
        ))}
        {can("approve") ? (
          <Button
            className="justify-self-start"
            disabled={save.isPending}
            onClick={() => save.mutate(undefined)}
          >
            Save brand kit
          </Button>
        ) : null}
      </CardContent>
    </Card>
  );
}

function BaselineCard({ workspaceId }: { workspaceId: string }) {
  const { can } = useAuth();
  const rows = useQuery(studioQueries.baselines(workspaceId));
  const blank = { title: "", minutes: "", duration: "", clips: "", revisions: "0", cost: "" };
  const [form, setForm] = useState(blank);
  const [type, setType] = useState("montage");
  const create = useStudioChange(
    () =>
      studioApi.createBaseline({
        workspace_id: workspaceId,
        title: form.title,
        video_type: type,
        manual_editing_minutes: Number(form.minutes),
        final_duration_seconds: Number(form.duration),
        source_clip_count: Number(form.clips),
        revisions: Number(form.revisions),
        production_cost: form.cost || null,
        currency: form.cost ? "VND" : null,
        recorded_on: new Date().toISOString().slice(0, 10),
      }),
    "Baseline recorded",
    () => setForm(blank),
  );
  const fields = [
    ["title", "Video", "text"],
    ["minutes", "Editing minutes", "number"],
    ["duration", "Final seconds", "number"],
    ["clips", "Source clips", "number"],
    ["revisions", "Revisions", "number"],
    ["cost", "Cost (VND, optional)", "number"],
  ] as const;
  return (
    <Card>
      <CardHeader>
        <CardTitle>Baseline</CardTitle>
        <CardDescription>
          What a video costs to make by hand today, to compare later automation with.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-3 text-sm">
        {(rows.data ?? []).map((r) => (
          <p key={r.id}>
            <span className="font-medium">{r.title}</span>{" "}
            <span className="text-muted-foreground">
              {r.video_type} · {r.manual_editing_minutes} min editing · {r.final_duration_seconds}s
              final · {r.source_clip_count} clips · {r.revisions} revisions
              {r.production_cost ? ` · ${r.production_cost} ${r.currency}` : ""} · {r.recorded_on}
            </span>
          </p>
        ))}
        {can("edit") ? (
          <div className="grid gap-3 sm:grid-cols-4 sm:items-end">
            <Choice
              label="Type"
              value={type}
              onChange={setType}
              options={["montage", "dialogue"].map((v) => ({ value: v, label: v }))}
            />
            {fields.map(([name, label, kind]) => (
              <Field key={name} label={label}>
                {(id) => (
                  <Input
                    id={id}
                    type={kind}
                    min={0}
                    value={form[name]}
                    onChange={(e) => setForm({ ...form, [name]: e.target.value })}
                  />
                )}
              </Field>
            ))}
            <Button
              disabled={
                !form.title.trim() ||
                !form.minutes ||
                !Number(form.duration) ||
                !form.clips ||
                create.isPending
              }
              onClick={() => create.mutate(undefined)}
            >
              Record
            </Button>
          </div>
        ) : null}
      </CardContent>
    </Card>
  );
}
