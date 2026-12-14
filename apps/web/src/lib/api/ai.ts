import type { AiJobChoiceUpdate, AiJobName, AiJobs } from "@affilio/shared-types";
import { queryOptions } from "@tanstack/react-query";

import { API_V1_PREFIX, apiFetch } from "@/lib/api/client";

const AI = `${API_V1_PREFIX}/ai`;

export const fetchAiJobs = () => apiFetch<AiJobs>(`${AI}/jobs`);

export const updateAiJob = (job: AiJobName, body: AiJobChoiceUpdate) =>
  apiFetch<AiJobs>(`${AI}/jobs/${job}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });

export const aiQueries = {
  all: () => ["ai"] as const,
  jobs: () =>
    queryOptions({
      queryKey: [...aiQueries.all(), "jobs"] as const,
      queryFn: fetchAiJobs,
      staleTime: 60_000,
    }),
};
