import type {
  StudioAsset,
  StudioBaseline,
  StudioEnrolFolderResult,
  StudioEnrolRequest,
  StudioEnrolResult,
  StudioFootageItem,
  StudioLook,
  StudioMetrics,
  StudioPage,
  StudioProject,
  StudioRights,
  StudioShoot,
  StudioShot,
  StudioTake,
  StudioWorkerSlot,
  StudioWorkspace,
} from "@affilio/shared-types";
import { queryOptions } from "@tanstack/react-query";

import { API_V1_PREFIX, apiFetch } from "@/lib/api/client";

const BASE = `${API_V1_PREFIX}/studio`;
const HEADERS = { "Content-Type": "application/json" };
type Params = Record<string, string | number | boolean | null | undefined>;

const get = <T>(path: string, params: Params = {}) => {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(params))
    if (value !== undefined && value !== null && value !== "" && value !== false)
      query.set(key, String(value));
  const text = query.toString();
  return apiFetch<T>(`${BASE}${path}${text ? `?${text}` : ""}`);
};
const send = <T>(method: "POST" | "PATCH", path: string, body: unknown = {}) =>
  apiFetch<T>(`${BASE}${path}`, { method, headers: HEADERS, body: JSON.stringify(body) });
const remove = (path: string) => apiFetch<void>(`${BASE}${path}`, { method: "DELETE" });

export interface ShotQuery {
  workspace_id: string;
  project_id?: string;
  shoot_id?: string;
  look_id?: string;
  take_id?: string;
  studio_asset_id?: string;
  status?: string;
  q?: string;
  include_slates?: boolean;
  page?: number;
}

export const slateUrl = (shootId: string, lookId?: string) =>
  `${BASE}/shoots/${shootId}/slate.svg${lookId ? `?look_id=${lookId}` : ""}`;

export const studioApi = {
  createWorkspace: (body: unknown) => send<StudioWorkspace>("POST", "/workspaces", body),
  updateWorkspace: (id: string, body: unknown) =>
    send<StudioWorkspace>("PATCH", `/workspaces/${id}`, body),
  createProject: (body: unknown) => send<StudioProject>("POST", "/projects", body),
  createShoot: (body: unknown) => send<StudioShoot>("POST", "/shoots", body),
  createLook: (body: unknown) => send<StudioLook>("POST", "/looks", body),
  enrol: (body: StudioEnrolRequest) => send<StudioEnrolResult[]>("POST", "/assets/enrol", body),
  enrolFolder: (body: unknown) =>
    send<StudioEnrolFolderResult>("POST", "/assets/enrol-folder", body),
  retry: (id: string) => send<StudioAsset>("POST", `/assets/${id}/retry`),
  identify: (id: string, body: unknown) =>
    send<StudioAsset>("POST", `/assets/${id}/identify`, body),
  updateAsset: (id: string, body: unknown) => send<StudioAsset>("PATCH", `/assets/${id}`, body),
  updateTake: (id: string, body: unknown) => send<StudioTake>("PATCH", `/takes/${id}`, body),
  deleteTake: (id: string) => remove(`/takes/${id}`),
  updateShot: (id: string, body: unknown) => send<StudioShot>("PATCH", `/shots/${id}`, body),
  splitShot: (id: string, body: unknown) => send<StudioShot[]>("POST", `/shots/${id}/split`, body),
  deleteShot: (id: string, version: number) => remove(`/shots/${id}?version=${version}`),
  createRights: (body: unknown) => send<StudioRights>("POST", "/rights", body),
  updateRights: (id: string, body: unknown) => send<StudioRights>("PATCH", `/rights/${id}`, body),
  createReuse: (body: unknown) => send<unknown>("POST", "/reuse", body),
  updateWorker: (machine: string, body: unknown) =>
    send<StudioWorkerSlot[]>("PATCH", `/workers/${encodeURIComponent(machine)}`, body),
  createBaseline: (body: unknown) => send<StudioBaseline>("POST", "/baselines", body),
};

const key = (...parts: unknown[]) => ["studio", ...parts] as const;

export const studioQueries = {
  all: () => key(),
  status: () =>
    queryOptions({
      queryKey: key("status"),
      queryFn: () => get<{ configured: boolean }>("/status"),
      staleTime: 60_000,
    }),
  workspaces: () =>
    queryOptions({
      queryKey: key("workspaces"),
      queryFn: () => get<StudioWorkspace[]>("/workspaces"),
      staleTime: 30_000,
    }),
  projects: (workspace_id: string) =>
    queryOptions({
      queryKey: key("projects", workspace_id),
      queryFn: () => get<StudioProject[]>("/projects", { workspace_id }),
    }),
  shoots: (workspace_id: string) =>
    queryOptions({
      queryKey: key("shoots", workspace_id),
      queryFn: () => get<StudioShoot[]>("/shoots", { workspace_id }),
    }),
  footage: (workspace_id: string, q: string) =>
    queryOptions({
      queryKey: key("footage", workspace_id, q),
      queryFn: () => get<StudioFootageItem[]>("/footage", { workspace_id, q }),
    }),
  assets: (params: { workspace_id: string; status?: string; page?: number; page_size?: number }) =>
    queryOptions({
      queryKey: key("assets", params),
      queryFn: () => get<StudioPage<StudioAsset>>("/assets", params),
      refetchInterval: (query) =>
        query.state.data?.items.some(
          (a) => a.processing_status === "queued" || a.processing_status === "processing",
        )
          ? 4_000
          : false,
    }),
  takes: (params: { workspace_id: string; studio_asset_id?: string; shoot_id?: string }) =>
    queryOptions({
      queryKey: key("takes", params),
      queryFn: () => get<StudioTake[]>("/takes", params),
    }),
  shots: (params: ShotQuery) =>
    queryOptions({
      queryKey: key("shots", params),
      queryFn: () => get<StudioPage<StudioShot>>("/shots", { ...params }),
    }),
  rights: (workspace_id: string) =>
    queryOptions({
      queryKey: key("rights", workspace_id),
      queryFn: () => get<StudioRights[]>("/rights", { workspace_id }),
    }),
  metrics: (workspace_id: string) =>
    queryOptions({
      queryKey: key("metrics", workspace_id),
      queryFn: () => get<StudioMetrics>("/metrics", { workspace_id }),
      refetchInterval: 30_000,
    }),
  workers: () =>
    queryOptions({
      queryKey: key("workers"),
      queryFn: () => get<StudioWorkerSlot[]>("/workers"),
      refetchInterval: 15_000,
    }),
  baselines: (workspace_id: string) =>
    queryOptions({
      queryKey: key("baselines", workspace_id),
      queryFn: () => get<StudioBaseline[]>("/baselines", { workspace_id }),
    }),
};
