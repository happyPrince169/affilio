"use client";

import type { ReupSource, SourceClass } from "@affilio/shared-types";
import { useState } from "react";

import { useAuth } from "@/components/auth/auth-provider";
import { CLASS_OPTIONS } from "@/components/reup/labels";
import { useReupChange } from "@/components/reup/use-reup-change";
import { Choice, Field } from "@/components/studio/shared";
import { Button } from "@/components/ui/button";
import { DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { absoluteApiUrl } from "@/lib/api/media";
import { reupApi } from "@/lib/api/reup";
import { formatDuration } from "@/lib/format";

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
  const save = useReupChange(
    () =>
      reupApi.update(source.id, {
        title: form.title,
        source_platform: form.source_platform || "manual",
        source_url: form.source_url || null,
        source_video_id: form.source_video_id || null,
        creator_name: form.creator_name || null,
        ...(sourceClass !== source.source_class ? { source_class: sourceClass } : {}),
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
