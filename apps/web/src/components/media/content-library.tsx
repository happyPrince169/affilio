"use client";

import type {
  HandoffStatus,
  IngestSource,
  MediaAssetFilters,
  MediaAssetKind,
  MediaAssetStatus,
  MediaSortKey,
  MediaView,
} from "@affilio/shared-types";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { ListChecks, TriangleAlert } from "lucide-react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useCallback, useMemo, useState } from "react";

import { useAuth } from "@/components/auth/auth-provider";
import { PageHeader } from "@/components/layout/page-header";
import { BulkReviewBar, MAX_BULK_REVIEW } from "@/components/media/bulk-review-bar";
import { HandoffSummaryCard } from "@/components/media/handoff-summary-card";
import { MediaEmptyState } from "@/components/media/media-empty-state";
import { MediaFilters } from "@/components/media/media-filters";
import { MediaGrid, MediaGridSkeleton } from "@/components/media/media-grid";
import { MediaPagination } from "@/components/media/media-pagination";
import { ScanHistory } from "@/components/media/scan-history";
import { ScanStatusCard } from "@/components/media/scan-status-card";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { mediaQueries } from "@/lib/api/media";
import { reupQueries } from "@/lib/api/reup";
import { formatBytes, formatDuration } from "@/lib/format";

const PAGE_SIZE = 24;
const STATUSES: MediaAssetStatus[] = ["active", "missing", "unsupported"];
const SORTS: MediaSortKey[] = ["newest", "oldest", "title", "duration", "size", "last_seen"];

export function parseFilters(params: URLSearchParams): MediaAssetFilters {
  const status = params.get("status");
  const orientation = params.get("orientation");
  const sort = params.get("sort");
  const hasProxy = params.get("has_proxy");
  const kind = params.get("asset_kind");
  const handoff = params.get("handoff_status");
  const source = params.get("ingest_source");
  const view = params.get("view");
  return {
    view: view === "all" ? undefined : view === "published" ? "published" : "library",
    production_owner_id: params.get("production_owner_id") ?? undefined,
    product_category_id: params.get("product_category_id") ?? undefined,
    content_type_id: params.get("content_type_id") ?? undefined,
    ingest_source: source === "upload" || source === "scan" ? (source as IngestSource) : undefined,
    uploaded_by_user_id: params.get("uploaded_by_user_id") ?? undefined,
    q: params.get("q") ?? undefined,
    asset_kind: kind === "final" || kind === "footage" ? (kind as MediaAssetKind) : undefined,
    handoff_status:
      handoff === "pending_review" || handoff === "approved" || handoff === "rejected"
        ? (handoff as HandoffStatus)
        : undefined,
    status: STATUSES.includes(status as MediaAssetStatus)
      ? (status as MediaAssetStatus)
      : undefined,
    orientation:
      orientation === "vertical" || orientation === "horizontal" || orientation === "square"
        ? orientation
        : undefined,
    has_proxy: hasProxy === "true" ? true : hasProxy === "false" ? false : undefined,
    duplicates_only: params.get("duplicates_only") === "true" || undefined,
    category_id: params.get("category_id") ?? undefined,
    uncategorized: params.get("uncategorized") === "true" || undefined,
    production_period: params.get("production_period") ?? undefined,
    sort: SORTS.includes(sort as MediaSortKey) ? (sort as MediaSortKey) : "newest",
    page: Math.max(1, Number(params.get("page") ?? 1) || 1),
    page_size: PAGE_SIZE,
  };
}

export function serializeFilters(filters: MediaAssetFilters): string {
  const params = new URLSearchParams();
  if (filters.view === "published") params.set("view", "published");
  else if (filters.view === undefined) params.set("view", "all");
  if (filters.q) params.set("q", filters.q);
  if (filters.asset_kind) params.set("asset_kind", filters.asset_kind);
  if (filters.handoff_status) params.set("handoff_status", filters.handoff_status);
  if (filters.status) params.set("status", filters.status);
  if (filters.orientation) params.set("orientation", filters.orientation);
  if (filters.has_proxy !== undefined) params.set("has_proxy", String(filters.has_proxy));
  if (filters.duplicates_only) params.set("duplicates_only", "true");
  if (filters.category_id) params.set("category_id", filters.category_id);
  if (filters.uncategorized) params.set("uncategorized", "true");
  if (filters.production_period) params.set("production_period", filters.production_period);
  if (filters.production_owner_id) params.set("production_owner_id", filters.production_owner_id);
  if (filters.product_category_id) params.set("product_category_id", filters.product_category_id);
  if (filters.content_type_id) params.set("content_type_id", filters.content_type_id);
  if (filters.ingest_source) params.set("ingest_source", filters.ingest_source);
  if (filters.uploaded_by_user_id) params.set("uploaded_by_user_id", filters.uploaded_by_user_id);
  if (filters.sort && filters.sort !== "newest") params.set("sort", filters.sort);
  if (filters.page && filters.page > 1) params.set("page", String(filters.page));
  const query = params.toString();
  return query ? `?${query}` : "";
}

export function ContentLibrary() {
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const filters = useMemo(() => parseFilters(searchParams), [searchParams]);

  const setFilters = useCallback(
    (next: MediaAssetFilters) => {
      router.replace(`${pathname}${serializeFilters(next)}`, { scroll: false });
    },
    [router, pathname],
  );

  const assets = useQuery({ ...mediaQueries.assets(filters), placeholderData: keepPreviousData });
  const { can } = useAuth();
  // R1E: the Page each finished video on this page is for.
  const targets = useQuery(
    reupQueries.videoTargets(
      (assets.data?.items ?? []).filter((a) => a.asset_kind === "final").map((a) => a.id),
    ),
  );
  const [selecting, setSelecting] = useState(false);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const toggle = (id: string) =>
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else if (next.size < MAX_BULK_REVIEW) next.add(id);
      return next;
    });
  const stats = useQuery(mediaQueries.stats());
  const scanStatus = useQuery(mediaQueries.scanStatus());

  const hasFilters =
    Boolean(filters.q) ||
    Boolean(filters.status) ||
    Boolean(filters.orientation) ||
    filters.has_proxy !== undefined ||
    Boolean(filters.duplicates_only) ||
    Boolean(filters.asset_kind) ||
    Boolean(filters.handoff_status) ||
    Boolean(filters.category_id) ||
    Boolean(filters.uncategorized) ||
    Boolean(filters.production_period) ||
    Boolean(filters.production_owner_id) ||
    Boolean(filters.product_category_id) ||
    Boolean(filters.content_type_id) ||
    Boolean(filters.ingest_source) ||
    Boolean(filters.uploaded_by_user_id);

  return (
    <div className="space-y-6">
      <PageHeader
        title="Videos"
        description="Finished videos and footage. Open a video to pick the product it shows; autopilot posts approved videos with a product."
        actions={
          stats.data ? (
            <div className="flex flex-wrap items-center gap-2">
              <Badge variant="secondary" className="font-mono">
                {stats.data.total} assets
              </Badge>
              <Badge variant="outline" className="font-mono">
                {formatBytes(stats.data.total_bytes)}
              </Badge>
              <Badge variant="outline" className="font-mono">
                {formatDuration(stats.data.total_duration_seconds)}
              </Badge>
              {stats.data.thumbnails_pending > 0 ? (
                <Badge variant="outline" className="font-mono text-brand">
                  {stats.data.thumbnails_pending} thumbnails pending
                </Badge>
              ) : null}
            </div>
          ) : null
        }
      />

      <ScanStatusCard />
      <HandoffSummaryCard />

      <Tabs
        value={filters.view ?? "all"}
        onValueChange={(value) =>
          setFilters({
            ...filters,
            view: value === "all" ? undefined : (value as MediaView),
            page: 1,
          })
        }
      >
        <TabsList>
          <TabsTrigger value="library" title="Not posted yet; rejected videos hidden">
            Library
          </TabsTrigger>
          <TabsTrigger value="published" title="Videos with at least one published post">
            Published
          </TabsTrigger>
          <TabsTrigger value="all">All</TabsTrigger>
        </TabsList>
      </Tabs>

      <div className="flex flex-wrap items-center gap-3">
        <Tabs
          value={filters.asset_kind ?? "all"}
          onValueChange={(value) =>
            setFilters({
              ...filters,
              asset_kind: value === "all" ? undefined : (value as MediaAssetKind),
              handoff_status: value === "final" ? filters.handoff_status : undefined,
              page: 1,
            })
          }
        >
          <TabsList>
            <TabsTrigger value="all">All</TabsTrigger>
            <TabsTrigger value="footage">Footage</TabsTrigger>
            <TabsTrigger value="final">Finals</TabsTrigger>
          </TabsList>
        </Tabs>
        {filters.asset_kind === "final" ? (
          <Tabs
            value={filters.handoff_status ?? "any"}
            onValueChange={(value) =>
              setFilters({
                ...filters,
                handoff_status: value === "any" ? undefined : (value as HandoffStatus),
                page: 1,
              })
            }
          >
            <TabsList>
              <TabsTrigger value="any">Any review state</TabsTrigger>
              <TabsTrigger value="pending_review">Pending</TabsTrigger>
              <TabsTrigger value="approved">Approved</TabsTrigger>
              <TabsTrigger value="rejected">Rejected</TabsTrigger>
            </TabsList>
          </Tabs>
        ) : null}
      </div>

      <MediaFilters filters={filters} onChange={setFilters} disabled={assets.isPending} />

      {can("approve") && !selecting ? (
        <div>
          <Button variant="outline" size="sm" onClick={() => setSelecting(true)}>
            <ListChecks /> Select videos
          </Button>
        </div>
      ) : null}
      {selecting && assets.data ? (
        <BulkReviewBar
          assets={assets.data.items}
          selected={selected}
          onSelect={setSelected}
          onClose={() => {
            setSelecting(false);
            setSelected(new Set());
          }}
        />
      ) : null}

      {assets.isPending ? (
        <MediaGridSkeleton />
      ) : assets.isError ? (
        <Alert variant="destructive">
          <TriangleAlert />
          <AlertTitle>Could not load the media library</AlertTitle>
          <AlertDescription>
            <p>{assets.error.message}</p>
            <Button
              variant="outline"
              size="sm"
              className="mt-2"
              onClick={() => void assets.refetch()}
            >
              Retry
            </Button>
          </AlertDescription>
        </Alert>
      ) : assets.data.items.length === 0 ? (
        <MediaEmptyState
          scanStatus={scanStatus.data}
          hasFilters={hasFilters}
          onClearFilters={() =>
            setFilters({ view: filters.view, sort: filters.sort, page: 1, page_size: PAGE_SIZE })
          }
        />
      ) : (
        <div className={assets.isFetching ? "opacity-70 transition-opacity" : undefined}>
          <MediaGrid
            assets={assets.data.items}
            selection={selecting ? { selected, onToggle: toggle } : undefined}
            targets={targets.data}
          />
          <div className="mt-4">
            <MediaPagination
              page={assets.data.page}
              totalPages={assets.data.total_pages}
              total={assets.data.total}
              pageSize={assets.data.page_size}
              onPageChange={(page) => setFilters({ ...filters, page })}
            />
          </div>
        </div>
      )}

      <ScanHistory />
    </div>
  );
}
