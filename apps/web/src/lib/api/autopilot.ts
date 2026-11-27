import type {
  ApproveItem,
  ApproveResult,
  MoveRequest,
  PlanRequest,
  PlanResponse,
  TodayBoard,
  TodayCard,
} from "@affilio/shared-types";
import { queryOptions } from "@tanstack/react-query";

import { API_V1_PREFIX, apiFetch } from "@/lib/api/client";

const BASE = `${API_V1_PREFIX}/autopilot`;
const JSON_HEADERS = { "Content-Type": "application/json" };
const send = <T>(path: string, body: unknown) =>
  apiFetch<T>(path, { method: "POST", headers: JSON_HEADERS, body: JSON.stringify(body) });

export const fetchToday = (day?: string) =>
  apiFetch<TodayBoard>(`${BASE}/today${day ? `?day=${encodeURIComponent(day)}` : ""}`);
export const planDay = (body: PlanRequest) => send<PlanResponse>(`${BASE}/plan`, body);
export const approveAll = (items: ApproveItem[]) =>
  send<ApproveResult[]>(`${BASE}/today/approve`, { items });
export const movePost = (id: string, body: MoveRequest) =>
  send<TodayCard>(`${BASE}/today/${encodeURIComponent(id)}/time`, body);

export const autopilotQueries = {
  all: () => ["autopilot"] as const,
  today: (day?: string) =>
    queryOptions({
      queryKey: [...autopilotQueries.all(), "today", day ?? "today"] as const,
      queryFn: () => fetchToday(day),
      staleTime: 5_000,
      refetchInterval: 30_000,
    }),
};
