import type { CandidateClass, RetentionCandidatesPage } from "@affilio/shared-types";
import { keepPreviousData, queryOptions } from "@tanstack/react-query";

import { API_V1_PREFIX, apiFetch } from "@/lib/api/client";

const RETENTION = `${API_V1_PREFIX}/retention`;

export interface CandidateParams {
  kind: CandidateClass | null;
  page: number;
}

function search(kind: CandidateClass | null, extra: Record<string, string> = {}): string {
  const params = new URLSearchParams(extra);
  if (kind) params.set("kind", kind);
  const text = params.toString();
  return text ? `?${text}` : "";
}

export function fetchCandidates({ kind, page }: CandidateParams): Promise<RetentionCandidatesPage> {
  return apiFetch<RetentionCandidatesPage>(
    `${RETENTION}/candidates${search(kind, { page: String(page), page_size: "25" })}`,
  );
}

/** The whole list as text (`root<TAB>relative path`), for the tool that uploads or removes. */
export function candidatesExportUrl(kind: CandidateClass | null): string {
  return `${RETENTION}/candidates/export${search(kind)}`;
}

export const retentionQueries = {
  all: () => ["retention"] as const,
  candidates: (params: CandidateParams) =>
    queryOptions({
      queryKey: [...retentionQueries.all(), "candidates", params] as const,
      queryFn: () => fetchCandidates(params),
      staleTime: 60_000,
      placeholderData: keepPreviousData,
    }),
};
