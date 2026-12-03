"use client";

import type { ReupSource } from "@affilio/shared-types";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { CLASS_LABELS } from "@/components/reup/labels";
import type { FinalChoices } from "@/components/reup/use-final-upload";
import { Choice } from "@/components/studio/shared";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { uploadQueries } from "@/lib/api/uploads";
import { isVideoFile } from "@/lib/uploads/queue";

const REMEMBER = "affilio.reup.final-choices";

type Taxonomy = Pick<
  FinalChoices,
  "production_owner_category_id" | "product_category_id" | "content_type_id"
>;

function remembered(): Partial<Taxonomy> {
  try {
    return JSON.parse(window.localStorage.getItem(REMEMBER) ?? "{}") as Partial<Taxonomy>;
  } catch {
    return {};
  }
}

/** The finished video(s) of a project. Its sources are ticked already; untick what was not used. */
export function FinalUploadDialog(props: {
  sources: ReupSource[];
  onStart: (files: File[], choices: FinalChoices) => void;
}) {
  const options = useQuery(uploadQueries.options());
  const [files, setFiles] = useState<File[]>([]);
  const [picked, setPicked] = useState(() => new Set(props.sources.map((s) => s.id)));
  // The category most of the project's sources were filed under comes first (R1D); what was
  // chosen last time is used when the sources say nothing or disagree evenly.
  const [chosen, setChosen] = useState<Partial<Taxonomy>>(() => {
    const counts = new Map<string, number>();
    for (const source of props.sources)
      if (source.category)
        counts.set(source.category.id, (counts.get(source.category.id) ?? 0) + 1);
    // Only a clear leader is offered. A tie decides nothing: the editor chooses.
    const [top, next] = [...counts].sort((a, b) => b[1] - a[1]);
    const leader = top && (!next || top[1] > next[1]) ? top[0] : null;
    return leader ? { ...remembered(), product_category_id: leader } : remembered();
  });
  if (options.isPending) return <p className="text-sm text-muted-foreground">Loading…</p>;
  if (options.isError) return <p className="text-sm text-destructive">{options.error.message}</p>;
  const o = options.data;
  // A single option needs no decision; a remembered one only if it still exists.
  const pick = (list: { id: string }[], value: string | undefined) =>
    list.length === 1 ? list[0]!.id : list.some((x) => x.id === value) ? value! : "";
  const taxonomy: Taxonomy = {
    production_owner_category_id: pick(o.owners, chosen.production_owner_category_id),
    product_category_id: pick(o.product_categories, chosen.product_category_id),
    content_type_id: pick(o.content_types, chosen.content_type_id),
  };
  const missing = !o.facets_enabled || Object.values(taxonomy).some((v) => !v);
  const start = () => {
    try {
      window.localStorage.setItem(REMEMBER, JSON.stringify(taxonomy));
    } catch {
      // a convenience
    }
    props.onStart(files, { ...taxonomy, source_ids: [...picked] });
  };
  const choice = (label: string, list: { id: string; name: string }[], field: keyof Taxonomy) =>
    list.length > 1 ? (
      <Choice
        label={label}
        empty="Choose"
        value={taxonomy[field]}
        onChange={(v) => setChosen({ ...chosen, [field]: v })}
        options={list.map((x) => ({ value: x.id, label: x.name }))}
      />
    ) : null;
  return (
    <div className="space-y-4">
      <DialogHeader>
        <DialogTitle>Upload finished video</DialogTitle>
        <DialogDescription>The sources ticked below are recorded with the video.</DialogDescription>
      </DialogHeader>
      <div className="space-y-1">
        <Label htmlFor="final-files" className="text-xs text-muted-foreground">
          Video files
        </Label>
        <Input
          id="final-files"
          type="file"
          multiple
          accept={o.allowed_extensions.join(",")}
          onChange={(e) =>
            setFiles(
              Array.from(e.target.files ?? []).filter((f) =>
                isVideoFile(f.name, o.allowed_extensions),
              ),
            )
          }
        />
      </div>
      {!o.facets_enabled || o.owners.length === 0 ? (
        <p className="text-sm text-destructive">
          Uploading needs categories and a production owner for your account (Settings).
        </p>
      ) : (
        <div className="grid gap-3 sm:grid-cols-3">
          {choice("Production owner", o.owners, "production_owner_category_id")}
          {choice("Product category", o.product_categories, "product_category_id")}
          {choice("Content type", o.content_types, "content_type_id")}
        </div>
      )}
      <fieldset className="space-y-2">
        <legend className="text-xs text-muted-foreground">Made from</legend>
        <ul className="max-h-48 space-y-1 overflow-y-auto text-sm">
          {props.sources.map((s) => (
            <li key={s.id} className="flex items-center gap-2">
              <Checkbox
                aria-label={s.title}
                checked={picked.has(s.id)}
                onCheckedChange={(v) => {
                  const next = new Set(picked);
                  if (v === true) next.add(s.id);
                  else next.delete(s.id);
                  setPicked(next);
                }}
              />
              <span className="truncate">{s.title}</span>
              <Badge variant="outline">{CLASS_LABELS[s.source_class]}</Badge>
            </li>
          ))}
        </ul>
      </fieldset>
      <Button disabled={!files.length || missing || picked.size === 0} onClick={start}>
        Upload {files.length > 1 ? `${files.length} videos` : "video"}
      </Button>
    </div>
  );
}
