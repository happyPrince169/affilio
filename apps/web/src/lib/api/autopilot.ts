import type {
  ApproveItem,
  ApproveResult,
  AutomationSwitches,
  AutomationSwitchesUpdate,
  ExceptionList,
  MoveRequest,
  PlanRequest,
  PageStyleSuggestion,
  PlanResponse,
  ProductRemoval,
  ProductStepList,
  TodayBoard,
  TodayCard,
  TodayEdit,
} from "@affilio/shared-types";
import { queryOptions } from "@tanstack/react-query";

import { API_V1_PREFIX, apiFetch } from "@/lib/api/client";

const BASE = `${API_V1_PREFIX}/autopilot`;
const JSON_HEADERS = { "Content-Type": "application/json" };
const send = <T>(path: string, body: unknown) =>
  apiFetch<T>(path, { method: "POST", headers: JSON_HEADERS, body: JSON.stringify(body) });

export const fetchToday = (day?: string, days?: number) => {
  const params = new URLSearchParams();
  if (day) params.set("day", day);
  if (days) params.set("days", String(days));
  const query = params.toString();
  return apiFetch<TodayBoard>(`${BASE}/today${query ? `?${query}` : ""}`);
};
export const planDay = (body: PlanRequest) => send<PlanResponse>(`${BASE}/plan`, body);
export const approveAll = (items: ApproveItem[]) =>
  send<ApproveResult[]>(`${BASE}/today/approve`, { items });
export const movePost = (id: string, body: MoveRequest) =>
  send<TodayCard>(`${BASE}/today/${encodeURIComponent(id)}/time`, body);

export const editPost = (id: string, body: TodayEdit) =>
  send<TodayCard>(`${BASE}/today/${encodeURIComponent(id)}/edit`, body);

/** `instruction`: what to change ("shorter"); without it AI writes a new caption. */
export const rewriteCaptions = (ids: string[], instruction?: string) =>
  send<{ marked: number }>(`${BASE}/today/captions/rewrite`, {
    ids,
    ...(instruction?.trim() ? { instruction: instruction.trim() } : {}),
  });
export const suggestPageStyle = (accountId: string) =>
  send<PageStyleSuggestion>(`${BASE}/pages/${encodeURIComponent(accountId)}/style-suggestion`, {});

export const fetchExceptions = () => apiFetch<ExceptionList>(`${BASE}/exceptions`);

export const fetchProductSteps = () => apiFetch<ProductStepList>(`${BASE}/product-steps`);
export const fetchSwitches = () => apiFetch<AutomationSwitches>(`${BASE}/switches`);
export const updateSwitches = (body: AutomationSwitchesUpdate) =>
  apiFetch<AutomationSwitches>(`${BASE}/switches`, {
    method: "PUT",
    headers: JSON_HEADERS,
    body: JSON.stringify(body),
  });

/** Delete the products nothing uses; the answer names the ones kept and why. */
export const removeProducts = (ids: string[]) =>
  apiFetch<ProductRemoval>(`${API_V1_PREFIX}/autopilot/products/remove`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ids }),
  });

export const autopilotQueries = {
  all: () => ["autopilot"] as const,
  exceptions: () =>
    queryOptions({
      queryKey: [...autopilotQueries.all(), "exceptions"] as const,
      queryFn: fetchExceptions,
      staleTime: 5_000,
      refetchInterval: 30_000,
    }),
  productSteps: () =>
    queryOptions({
      queryKey: [...autopilotQueries.all(), "product-steps"] as const,
      queryFn: fetchProductSteps,
      staleTime: 30_000,
    }),
  switches: () =>
    queryOptions({
      queryKey: [...autopilotQueries.all(), "switches"] as const,
      queryFn: fetchSwitches,
      staleTime: 5_000,
    }),
  today: (day?: string, days?: number) =>
    queryOptions({
      queryKey: [...autopilotQueries.all(), "today", day ?? "today", days ?? 0] as const,
      queryFn: () => fetchToday(day, days),
      staleTime: 5_000,
      refetchInterval: 30_000,
    }),
};
