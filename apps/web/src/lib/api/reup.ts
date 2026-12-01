import type {
  ReupImport,
  ReupImportCreate,
  ReupImportState,
  ReupSource,
  ReupSummary,
  SourceClass,
  StudioPage,
} from "@affilio/shared-types";
import { queryOptions } from "@tanstack/react-query";

import { API_V1_PREFIX, apiFetch } from "@/lib/api/client";

const BASE = `${API_V1_PREFIX}/studio/reup`;
const HEADERS = { "Content-Type": "application/json" };

const get = <T>(path: string, params: Record<string, unknown>) => {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(params))
    if (value !== undefined && value !== null && value !== "" && value !== false)
      query.set(key, String(value));
  return apiFetch<T>(`${BASE}${path}?${query.toString()}`);
};
const send = <T>(method: "POST" | "PATCH", path: string, body: unknown = {}) =>
  apiFetch<T>(`${BASE}${path}`, { method, headers: HEADERS, body: JSON.stringify(body) });

export interface SourceQuery {
  workspace_id: string;
  q?: string;
  platform?: string;
  source_class?: string;
  status?: string;
  unclassified?: boolean;
  date_from?: string;
  date_to?: string;
  page?: number;
}

export const reupApi = {
  createImport: (body: ReupImportCreate) => send<ReupImport>("POST", "/imports", body),
  fetchImport: (id: string) => apiFetch<ReupImport>(`${BASE}/imports/${id}`),
  completeImport: (id: string) => send<ReupImport>("POST", `/imports/${id}/complete`),
  retry: (workspaceId: string) =>
    send<{ retried: number; skipped: number }>("POST", "/retry", { workspace_id: workspaceId }),
  classify: (ids: string[], source_class: SourceClass) =>
    send<{ changed: number; remaining: number }>("POST", "/sources/classify", {
      ids,
      source_class,
    }),
  classifyAll: async (workspaceId: string, source_class: SourceClass) => {
    let changed = 0;
    for (;;) {
      const result = await send<{ changed: number; remaining: number }>(
        "POST",
        "/sources/classify",
        { unclassified_in: workspaceId, source_class },
      );
      changed += result.changed;
      if (result.remaining === 0 || result.changed === 0) return { changed };
    }
  },
  update: (id: string, body: unknown) => send<ReupSource>("PATCH", `/sources/${id}`, body),
};

const key = (...parts: unknown[]) => ["reup", ...parts] as const;

export const reupQueries = {
  all: () => key(),
  summary: (workspace_id: string) =>
    queryOptions({
      queryKey: key("summary", workspace_id),
      queryFn: () => get<ReupSummary>("/summary", { workspace_id }),
      refetchInterval: (query) => {
        const s = query.state.data;
        return s && (s.uploading || s.processing || s.preparing) ? 3_000 : 30_000;
      },
    }),
  imports: (workspace_id: string, state: ReupImportState, batch_id?: string) =>
    queryOptions({
      queryKey: key("imports", workspace_id, state, batch_id),
      queryFn: () =>
        get<StudioPage<ReupImport>>("/imports", { workspace_id, state, batch_id, page_size: 100 }),
    }),
  sources: (params: SourceQuery) =>
    queryOptions({
      queryKey: key("sources", params),
      queryFn: () => get<StudioPage<ReupSource>>("/sources", { ...params }),
    }),
  platforms: (workspace_id: string) =>
    queryOptions({
      queryKey: key("platforms", workspace_id),
      queryFn: () => get<string[]>("/platforms", { workspace_id }),
    }),
};
