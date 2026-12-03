"use client";

import type { ReupSource, SourceClass } from "@affilio/shared-types";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { useAuth } from "@/components/auth/auth-provider";
import { CLASS_OPTIONS } from "@/components/reup/labels";
import { useReupChange } from "@/components/reup/use-reup-change";
import { Choice, Field } from "@/components/studio/shared";
import { Button } from "@/components/ui/button";
import { DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { absoluteApiUrl } from "@/lib/api/media";
import { reupApi, reupQueries } from "@/lib/api/reup";
import { formatDuration } from "@/lib/format";

const ASK_AI = "ai";
const ORIGIN = { import: "chosen at import", ai: "chosen by AI", operator: "chosen by a person" };

export function SourceDialog({ source }: { source: ReupSource }) {
  const { can } = useAuth();
  const [form, setForm] = useState({
    title: source.title,
    source_platform: source.source_platform,
    source_url: source.source_url ?? "",
    source_video_id: source.source_video_id ?? "",
    creator_name: source.creator_name ?? "",
  });
  const [sourceClass, setClass] = useState<SourceClass>(source.source_class);
  const categories = useQuery(reupQueries.categories());
  const filed = source.category?.id ?? "";
  const [category, setCategory] = useState(source.category_ai_state === "pending" ? ASK_AI : filed);
  const categoryChange =
    category === ASK_AI
      ? source.category_ai_state === "pending"
        ? {}
        : { category_ai: true }
      : category !== filed || source.category_ai_state === "pending"
        ? { category_id: category || null }
        : {};
  const save = useReupChange(
    () =>
      reupApi.update(source.id, {
        title: form.title,
        source_platform: form.source_platform || "manual",
        source_url: form.source_url || null,
        source_video_id: form.source_video_id || null,
        creator_name: form.creator_name || null,
        ...(sourceClass !== source.source_class ? { source_class: sourceClass } : {}),
        ...categoryChange,
      }),
    () => "Saved",
  );
  const fields = [
    ["title", "Title"],
    ["source_platform", "Platform"],
    ["source_url", "Link"],
    ["source_video_id", "Video ID"],
    ["creator_name", "Creator"],
  ] as const;
  return (
    <div className="min-w-0 space-y-4">
      <DialogHeader>
        <DialogTitle className="line-clamp-2 pr-8 text-left leading-snug break-words">
          {source.title}
        </DialogTitle>
      </DialogHeader>
      <video
        className="mx-auto max-h-[45dvh] w-full rounded-lg bg-black object-contain"
        src={absoluteApiUrl(source.preview_url) ?? undefined}
        poster={absoluteApiUrl(source.thumbnail_url) ?? undefined}
        controls
        playsInline
        preload="metadata"
      />
      <p className="text-sm break-words text-muted-foreground">
        {[
          source.width && source.height ? `${source.width}×${source.height}` : "",
          source.duration_seconds ? formatDuration(source.duration_seconds) : "",
          source.acquired_on ? `imported ${source.acquired_on}` : "",
          source.problem ?? "",
        ]
          .filter(Boolean)
          .join(" · ")}
      </p>
      <div className="grid gap-3 sm:grid-cols-2">
        <Choice
          label="From"
          value={sourceClass}
          disabled={!can("edit")}
          onChange={(v) => setClass(v as SourceClass)}
          options={CLASS_OPTIONS}
        />
        <div className="space-y-1">
          <Choice
            label="Category"
            empty="None"
            value={category}
            disabled={!can("edit")}
            onChange={setCategory}
            options={[
              ...(categories.data?.ai_available ? [{ value: ASK_AI, label: "Let AI choose" }] : []),
              ...(categories.data?.categories ?? []).map((c) => ({ value: c.id, label: c.name })),
              // A category archived since it was chosen stays visible for this video.
              ...(source.category &&
              !(categories.data?.categories ?? []).some((c) => c.id === source.category?.id)
                ? [{ value: source.category.id, label: source.category.name }]
                : []),
            ]}
          />
          <p className="text-xs text-muted-foreground">
            {source.category_ai_state === "pending"
              ? "AI is choosing; it appears here after a moment."
              : source.category_ai_state === "failed"
                ? "AI could not choose. Pick one, or ask again."
                : source.category && source.category_origin
                  ? `Category ${ORIGIN[source.category_origin]}.`
                  : ""}
          </p>
        </div>
        {fields.map(([name, label]) => (
          <Field key={name} label={label}>
            {(id) => (
              <Input
                id={id}
                value={form[name]}
                disabled={!can("edit")}
                onChange={(e) => setForm({ ...form, [name]: e.target.value })}
              />
            )}
          </Field>
        ))}
      </div>
      <SourceFacts source={source} />
      {can("edit") ? (
        // On a phone the button stays in reach while the fields scroll.
        <div className="sticky bottom-0 -mx-4 -mb-4 border-t bg-popover p-3 sm:static sm:m-0 sm:border-0 sm:p-0">
          <Button
            className="w-full sm:w-auto"
            disabled={save.isPending || !form.title.trim()}
            onClick={() => save.mutate(undefined)}
          >
            Save
          </Button>
        </div>
      ) : null}
    </div>
  );
}

const count = (value: number | null | undefined) =>
  value === null || value === undefined ? null : new Intl.NumberFormat("en").format(value);

/** The posting day as people on the platform saw it (China time), whatever the viewer's zone. */
function postedDay(iso: string): string {
  const at = new Date(iso);
  if (Number.isNaN(at.getTime())) return iso.slice(0, 10);
  return new Date(at.getTime() + 8 * 3600 * 1000).toISOString().slice(0, 10);
}

/** What the platform's page said when the video was imported. Shown only when something is known. */
function SourceFacts({ source }: { source: ReupSource }) {
  const d = source.details;
  if (!d) return null;
  const stats = [
    ["likes", d.stats?.likes],
    ["comments", d.stats?.comments],
    ["saves", d.stats?.favorites],
    ["shares", d.stats?.shares],
  ]
    .filter(([, value]) => value !== null && value !== undefined)
    .map(([label, value]) => `${count(value as number)} ${label}`);
  const rows: [string, string][] = [];
  if (d.posted_at) rows.push(["Posted", postedDay(d.posted_at)]);
  if (d.collection)
    rows.push([
      "Collection",
      `${d.collection.name}${d.collection.episode ? `, episode ${d.collection.episode}` : ""}${
        d.collection.total ? ` of ${d.collection.total}` : ""
      }`,
    ]);
  if (d.music_title)
    rows.push(["Sound", [d.music_title, d.music_author].filter(Boolean).join(" · ")]);
  if (stats.length) rows.push(["At import", stats.join(" · ")]);
  if (d.ai_generated) rows.push(["Declared", "AI-generated content (creator's statement)"]);
  if (!rows.length && !d.description && !d.hashtags?.length) return null;
  return (
    <section aria-label="From the platform" className="space-y-2 rounded-lg border p-3 text-sm">
      <h3 className="text-xs font-medium text-muted-foreground">From the platform, at import</h3>
      {d.description ? <p className="break-words whitespace-pre-line">{d.description}</p> : null}
      {d.hashtags?.length ? (
        <p className="break-words text-muted-foreground">
          {d.hashtags.map((tag) => `#${tag}`).join(" ")}
        </p>
      ) : null}
      {rows.length ? (
        <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-1">
          {rows.map(([label, value]) => (
            <div key={label} className="contents">
              <dt className="text-muted-foreground">{label}</dt>
              <dd className="break-words">{value}</dd>
            </div>
          ))}
        </dl>
      ) : null}
    </section>
  );
}
