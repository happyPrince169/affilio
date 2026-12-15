import type { MediaAssetSummary, VideoTarget } from "@affilio/shared-types";
import { Check, Copy, Layers, UploadCloud } from "lucide-react";
import Link from "next/link";

import { HandoffBadge } from "@/components/media/handoff-badge";
import { AssetStatusBadge } from "@/components/media/media-badges";
import { MediaThumbnail } from "@/components/media/media-thumbnail";
import { CategoryBadgeList } from "@/components/taxonomy/category-badges";
import { Badge } from "@/components/ui/badge";
import { cn } from "cn";
import { codecLabel, formatBytes, formatDuration, formatResolution } from "@/lib/format";

/** Finals can be picked for a bulk review; footage has no review. */
export function canSelectForReview(asset: MediaAssetSummary): boolean {
  return asset.asset_kind === "final" && asset.status === "active";
}

interface MediaCardProps {
  asset: MediaAssetSummary;
  /** Selection mode: a tap toggles the card instead of opening it. */
  selectable?: boolean;
  selected?: boolean;
  onToggle?: () => void;
  /** R1E: the Page this video will be posted on, when one is chosen. */
  target?: VideoTarget;
}

export function MediaCard({
  asset,
  selectable = false,
  selected = false,
  onToggle,
  target,
}: MediaCardProps) {
  const picking = selectable && canSelectForReview(asset);
  return (
    <Link
      href={`/content/${asset.id}`}
      onClick={(event) => {
        if (!selectable) return;
        event.preventDefault();
        if (picking) onToggle?.();
      }}
      aria-pressed={picking ? selected : undefined}
      className={cn(
        "group flex flex-col overflow-hidden rounded-xl border bg-card text-card-foreground shadow-xs transition-colors outline-none hover:border-brand/50 focus-visible:ring-2 focus-visible:ring-ring",
        selected && "border-brand ring-2 ring-brand",
        selectable && !picking && "opacity-50",
      )}
    >
      <div className="relative">
        <MediaThumbnail asset={asset} className="aspect-[4/5] w-full" />
        {asset.duration_seconds ? (
          <span className="absolute right-2 bottom-2 rounded-md bg-black/70 px-1.5 py-0.5 font-mono text-[11px] text-white">
            {formatDuration(asset.duration_seconds)}
          </span>
        ) : null}
        {asset.status !== "active" ? (
          <span className="absolute top-2 left-2">
            <AssetStatusBadge status={asset.status} />
          </span>
        ) : asset.asset_kind === "final" && asset.handoff_status ? (
          <span className="absolute top-2 left-2">
            <HandoffBadge status={asset.handoff_status} className="bg-background/90" />
          </span>
        ) : null}
        {picking ? (
          <span
            className={cn(
              "absolute bottom-2 left-2 flex size-6 items-center justify-center rounded-md border-2 border-white bg-black/40 text-white",
              selected && "border-brand bg-brand",
            )}
            aria-hidden
          >
            {selected ? <Check className="size-4" /> : null}
          </span>
        ) : null}
        {asset.duplicate_of_id ? (
          <span
            title="Duplicate of another asset"
            className="absolute top-2 right-2 rounded-md bg-black/70 p-1 text-white"
          >
            <Copy className="size-3.5" />
          </span>
        ) : null}
      </div>
      <div className="space-y-2 p-3">
        <p className="truncate text-sm font-medium" title={asset.file_name ?? asset.title}>
          {asset.title}
        </p>
        {asset.asset_kind === "final" ? (
          <CategoryBadgeList categories={asset.categories} max={2} />
        ) : null}
        {target ? (
          <Badge
            variant="secondary"
            className="max-w-full truncate text-[11px]"
            title={
              target.origin === "source"
                ? "From the video it was made from"
                : "Chosen on this video"
            }
          >
            → {target.target.name}
          </Badge>
        ) : null}
        <div className="flex flex-wrap items-center gap-1.5 text-[11px] text-muted-foreground">
          <span className="font-mono">{formatResolution(asset.width, asset.height)}</span>
          {asset.orientation ? <span className="capitalize">· {asset.orientation}</span> : null}
          {asset.video_codec ? <span>· {codecLabel(asset.video_codec)}</span> : null}
          {asset.bit_depth && asset.bit_depth > 8 ? <span>· {asset.bit_depth}-bit</span> : null}
        </div>
        <div className="flex items-center justify-between gap-2">
          <span className="font-mono text-[11px] text-muted-foreground">
            {formatBytes(asset.file_size)}
          </span>
          <span className="flex items-center gap-1">
            {asset.ingest_source === "upload" ? (
              <Badge
                variant="outline"
                className="gap-1 text-[10px]"
                title="Uploaded through AFFILIO"
              >
                <UploadCloud className="size-3" /> Uploaded
              </Badge>
            ) : null}
            {asset.has_proxy ? (
              <Badge variant="secondary" className="gap-1 text-[10px]">
                <Layers className="size-3" /> Proxy
              </Badge>
            ) : null}
          </span>
        </div>
      </div>
    </Link>
  );
}
