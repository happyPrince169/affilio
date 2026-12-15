import type { MediaAssetSummary, VideoTarget } from "@affilio/shared-types";

import { MediaCard } from "@/components/media/media-card";
import { Skeleton } from "@/components/ui/skeleton";

interface MediaGridProps {
  assets: MediaAssetSummary[];
  /** Bulk review: when set, cards are picked instead of opened. */
  selection?: { selected: Set<string>; onToggle: (id: string) => void };
  /** R1E: the Page each video is for, by video id. */
  targets?: Map<string, VideoTarget>;
}

export function MediaGrid({ assets, selection, targets }: MediaGridProps) {
  return (
    <div className="grid grid-cols-2 gap-4 sm:grid-cols-3 lg:grid-cols-4 2xl:grid-cols-6">
      {assets.map((asset) => (
        <MediaCard
          key={asset.id}
          asset={asset}
          target={targets?.get(asset.id)}
          selectable={selection !== undefined}
          selected={selection?.selected.has(asset.id) ?? false}
          onToggle={() => selection?.onToggle(asset.id)}
        />
      ))}
    </div>
  );
}

export function MediaGridSkeleton({ count = 12 }: { count?: number }) {
  return (
    <div
      className="grid grid-cols-2 gap-4 sm:grid-cols-3 lg:grid-cols-4 2xl:grid-cols-6"
      aria-busy
      aria-label="Loading media"
    >
      {Array.from({ length: count }).map((_, index) => (
        <div key={index} className="overflow-hidden rounded-xl border">
          <Skeleton className="aspect-[4/5] w-full rounded-none" />
          <div className="space-y-2 p-3">
            <Skeleton className="h-4 w-3/4" />
            <Skeleton className="h-3 w-1/2" />
          </div>
        </div>
      ))}
    </div>
  );
}
