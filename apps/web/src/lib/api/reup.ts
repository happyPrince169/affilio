import type {
  DouyinLink,
  ReupDashboard,
  ReupFinalCreate,
  ReupFinalUsage,
  ReupProject,
  ReupProjectDetail,
  StudioProjectStatus,
  UploadSession,
  UsageContext,
  ReupCategoryOptions,
  ReupPageOptions,
  VideoTarget,
  ReupImport,
  ReupImportCreate,
  ReupImportState,
  ReupSource,
  ReupSummary,
  StudioCostSummary,
  StudioCutPlan,
  SourceClass,
  StudioLocalization,
  StudioLocalizationRework,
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
const send = <T>(method: "POST" | "PATCH" | "PUT", path: string, body: unknown = {}) =>
  apiFetch<T>(`${BASE}${path}`, { method, headers: HEADERS, body: JSON.stringify(body) });

export interface SourceQuery {
  workspace_id: string;
  q?: string;
  platform?: string;
  source_class?: string;
  status?: string;
  unclassified?: boolean;
  category_id?: string;
  uncategorized?: boolean;
  target_account_id?: string;
  untargeted?: boolean;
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
  /** R1E: send sources to a Page; `null` sends them to none. */
  target: (ids: string[], account_id: string | null) =>
    send<{ changed: number }>("POST", "/sources/target", { ids, account_id }),
  /** R1E: send finished videos to a Page; `null` gives them back to their source's. */
  targetVideos: (ids: string[], account_id: string | null) =>
    apiFetch<{ changed: number }>(`${API_V1_PREFIX}/studio/videos/target`, {
      method: "POST",
      headers: HEADERS,
      body: JSON.stringify({ ids, account_id }),
    }),
  /** R1E: ask AI to choose a Page for those that have none. */
  targetByAi: (ids: string[]) => send<{ changed: number }>("POST", "/sources/target/ai", { ids }),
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
  checkDouyin: (workspace_id: string, text: string) =>
    send<DouyinLink[]>("POST", "/douyin/check", { workspace_id, text }),
  createProject: (workspace_id: string, source_ids: string[], name?: string) =>
    send<ReupProjectDetail>("POST", "/projects", { workspace_id, source_ids, name }),
  updateProject: (id: string, body: { name?: string; status?: StudioProjectStatus }) =>
    send<ReupProjectDetail>("PATCH", `/projects/${id}`, body),
  changeSources: (id: string, change: { add?: string[]; remove?: string[] }) =>
    send<ReupProjectDetail>("POST", `/projects/${id}/sources`, change),
  startFinal: (projectId: string, body: ReupFinalCreate) =>
    send<UploadSession>("POST", `/projects/${projectId}/finals`, body),
  setLineage: (
    finalId: string,
    body: { source_asset_ids: string[]; expected_fingerprint: string; reason?: string },
  ) => send<ReupFinalUsage>("PUT", `/finals/${finalId}/sources`, body),
  confirm: (finalId: string, body: { expected_fingerprint: string; usage_context: UsageContext }) =>
    send<ReupFinalUsage>("POST", `/finals/${finalId}/confirmation`, {
      ...body,
      accept_statement: true,
    }),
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
  dashboard: (workspace_id: string) =>
    queryOptions({
      queryKey: key("dashboard", workspace_id),
      queryFn: () => get<ReupDashboard>("/dashboard", { workspace_id }),
      refetchInterval: 15_000,
    }),
  projects: (workspace_id: string, archived = false) =>
    queryOptions({
      queryKey: key("projects", workspace_id, archived),
      queryFn: () => get<ReupProject[]>("/projects", { workspace_id, archived }),
    }),
  project: (id: string) =>
    queryOptions({
      queryKey: key("project", id),
      queryFn: () => apiFetch<ReupProjectDetail>(`${BASE}/projects/${id}`),
      refetchInterval: (query) =>
        query.state.data?.final_items.some(
          (f) => f.state === "uploading" || f.state === "processing",
        )
          ? 3_000
          : false,
    }),
  finalUsage: (finalId: string) =>
    queryOptions({
      queryKey: key("final", finalId),
      queryFn: () => apiFetch<ReupFinalUsage>(`${BASE}/finals/${finalId}`),
      staleTime: 0,
    }),
  categories: () =>
    queryOptions({
      queryKey: key("categories"),
      queryFn: () => apiFetch<ReupCategoryOptions>(`${BASE}/categories`),
      staleTime: 60_000,
    }),
  /** The Page of each of these finished videos; a video without one is absent. */
  videoTargets: (ids: string[]) =>
    queryOptions({
      queryKey: key("video-targets", ids),
      queryFn: async () => {
        const query = new URLSearchParams(ids.map((id) => ["ids", id]));
        const found = await apiFetch<{ items: VideoTarget[] }>(
          `${API_V1_PREFIX}/studio/videos/targets?${query.toString()}`,
        );
        return new Map(found.items.map((item) => [item.media_asset_id, item]));
      },
      enabled: ids.length > 0,
      staleTime: 30_000,
    }),
  pages: () =>
    queryOptions({
      queryKey: key("pages"),
      queryFn: () => apiFetch<ReupPageOptions>(`${BASE}/pages`),
      staleTime: 60_000,
    }),
  platforms: (workspace_id: string) =>
    queryOptions({
      queryKey: key("platforms", workspace_id),
      queryFn: () => get<string[]>("/platforms", { workspace_id }),
    }),
};

// ------------------------------------------------------ Vietnamese versions (S1.2)

const LOCALIZATIONS = `${API_V1_PREFIX}/studio/localizations`;
const BUSY = new Set(["waiting", "processing"]);

export const localizationApi = {
  request: (source_ids: string[], how: StudioLocalizationRework = {}) =>
    apiFetch<StudioLocalization[]>(LOCALIZATIONS, {
      method: "POST",
      headers: HEADERS,
      body: JSON.stringify({ source_ids, ...how }),
    }),
  rework: (id: string, how: StudioLocalizationRework) =>
    apiFetch<StudioLocalization>(`${LOCALIZATIONS}/${id}/rework`, {
      method: "POST",
      headers: HEADERS,
      body: JSON.stringify(how),
    }),
  /** Agree that the lines the video asked about are left unspoken; it is then finished. */
  approveUnspoken: (id: string) =>
    apiFetch<StudioLocalization>(`${LOCALIZATIONS}/${id}/approve-unspoken`, {
      method: "POST",
      headers: HEADERS,
      body: "{}",
    }),
  /** `anyCost`: whatever it comes to, up to the server's stop, not the estimate. */
  approveCost: (id: string, anyCost = false) =>
    apiFetch<StudioLocalization>(`${LOCALIZATIONS}/${id}/approve-cost`, {
      method: "POST",
      headers: HEADERS,
      body: JSON.stringify({ any_cost: anyCost }),
    }),
  cancel: (id: string) =>
    apiFetch<StudioLocalization>(`${LOCALIZATIONS}/${id}/cancel`, { method: "POST" }),
  retry: (id: string) =>
    apiFetch<StudioLocalization>(`${LOCALIZATIONS}/${id}/retry`, { method: "POST" }),
};

const CUTS = `${API_V1_PREFIX}/studio/cuts`;

/** A long version cut into parts (C1): ask, look, change, confirm. */
export const cutApi = {
  /** `again`: a new cut of a version whose cut is done; the earlier parts stay. */
  ask: (localizationId: string, auto: boolean, again = false) =>
    apiFetch<StudioCutPlan>(`${LOCALIZATIONS}/${localizationId}/cut`, {
      method: "POST",
      headers: HEADERS,
      body: JSON.stringify({ auto, again }),
    }),
  change: (id: string, parts: { first_line: number; title: string }[]) =>
    apiFetch<StudioCutPlan>(`${CUTS}/${id}/parts`, {
      method: "PUT",
      headers: HEADERS,
      body: JSON.stringify({ parts }),
    }),
  confirm: (id: string) => apiFetch<StudioCutPlan>(`${CUTS}/${id}/confirm`, { method: "POST" }),
  cancel: (id: string) => apiFetch<StudioCutPlan>(`${CUTS}/${id}/cancel`, { method: "POST" }),
  retry: (id: string) => apiFetch<StudioCutPlan>(`${CUTS}/${id}/retry`, { method: "POST" }),
};

export const cutQueries = {
  one: (id: string) =>
    queryOptions({
      queryKey: ["reup", "cut", id] as const,
      queryFn: () => apiFetch<StudioCutPlan>(`${CUTS}/${id}`),
      staleTime: 0,
      // While the writer reads or the parts render, the plan keeps itself up to date.
      refetchInterval: (query) =>
        query.state.data?.state === "asked" || query.state.data?.state === "cutting"
          ? 4_000
          : false,
    }),
};

export const localizationQueries = {
  costs: () =>
    queryOptions({
      queryKey: ["reup", "localizations", "costs"] as const,
      queryFn: () => apiFetch<StudioCostSummary>(`${API_V1_PREFIX}/studio/costs`),
      staleTime: 30_000,
    }),
  list: (workspace_id: string, attention_only = false) =>
    queryOptions({
      queryKey: ["reup", "localizations", workspace_id, attention_only] as const,
      queryFn: () => {
        const query = new URLSearchParams({ workspace_id });
        if (attention_only) query.set("attention_only", "true");
        return apiFetch<StudioLocalization[]>(`${LOCALIZATIONS}?${query.toString()}`);
      },
      // While something is moving the list keeps itself up to date: a version being made,
      // or a cut being proposed or rendered (the version itself is "ready" then).
      refetchInterval: (query) =>
        query.state.data?.some(
          (row) =>
            BUSY.has(row.state) || row.cut?.state === "asked" || row.cut?.state === "cutting",
        )
          ? 4_000
          : 30_000,
      // Coming back to the tab (a phone that slept) shows what is true now, not what was
      // true when it was left: a proposal that arrived meanwhile read "Finding where to cut…".
      refetchOnWindowFocus: true,
    }),
  one: (id: string) =>
    queryOptions({
      queryKey: ["reup", "localization", id] as const,
      queryFn: () => apiFetch<StudioLocalization>(`${LOCALIZATIONS}/${id}`),
      staleTime: 0,
    }),
};
