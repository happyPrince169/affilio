"use client";

import type { AiChoice, AiJob, AiJobName } from "@affilio/shared-types";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";

import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { aiQueries, updateAiJob } from "@/lib/api/ai";

/** What each job is, in the words of the person who uses it. */
export const AI_JOB_LABELS: Record<AiJobName, { name: string; what: string }> = {
  caption: { name: "Captions", what: "Writes the caption and hashtags of a planned post." },
  source_category: {
    name: "Category of a Reup source",
    what: "Picks a product category for an imported video.",
  },
  page_choice: {
    name: "Page of a Reup source",
    what: "Picks the Page an imported video will be posted on.",
  },
  script: {
    name: "Vietnamese script",
    what: "Writes the Vietnamese lines of a localized video.",
  },
  screen_text: {
    name: "Text on screen",
    what: "Tells subtitles from other text burned into a video.",
  },
  cut: { name: "Cuts of a long video", what: "Proposes where to cut a long version into parts." },
};

const FIXED_REASONS: Record<string, string> = {
  worker_prices:
    "Stays on the server's model for now: the Studio PC counts its cost, and cannot yet be told another model's prices.",
};

const DEFAULT = "";

/** "claude-haiku-5-5 · $0.10 in / $0.50 out per million tokens" */
export function choiceLabel(choice: AiChoice): string {
  const price = (usd: number) => `$${usd.toFixed(2)}`;
  return `${choice.model} · ${price(choice.input_usd_per_million)} in / ${price(choice.output_usd_per_million)} out`;
}

function JobRow({ job }: { job: AiJob }) {
  const client = useQueryClient();
  const label = AI_JOB_LABELS[job.job];
  const mutation = useMutation({
    mutationFn: (choice: string | null) => updateAiJob(job.job, { choice }),
    onSuccess: (data) => {
      client.setQueryData(aiQueries.jobs().queryKey, data);
      toast.success(`${label.name}: model changed`, {
        description: "It applies from the next request.",
      });
    },
    onError: (error) => toast.error("Could not change the model", { description: error.message }),
  });
  const id = `ai-job-${job.job}`;
  const fallback = job.choices.find((c) => c.key === job.default_key);
  return (
    <div className="grid gap-2 border-t py-4 first:border-t-0 first:pt-0 sm:grid-cols-[1fr_minmax(0,27rem)] sm:items-start sm:gap-6">
      <div>
        <label htmlFor={id} className="text-sm font-medium">
          {label.name}
        </label>
        <p className="text-sm text-muted-foreground">{label.what}</p>
      </div>
      <div className="space-y-1.5">
        {job.current === null ? (
          <p className="text-sm text-muted-foreground">AI is not set up on this server.</p>
        ) : (
          <select
            id={id}
            className="h-9 w-full rounded-md border bg-background px-2 text-sm outline-none focus-visible:ring-2 disabled:opacity-60"
            value={job.is_default ? DEFAULT : job.current.key}
            disabled={!job.switchable || mutation.isPending}
            onChange={(e) => mutation.mutate(e.target.value === DEFAULT ? null : e.target.value)}
          >
            <option value={DEFAULT}>
              Server default{fallback ? ` (${choiceLabel(fallback)})` : ""}
            </option>
            {job.choices
              .filter((c) => c.key !== job.default_key)
              .map((c) => (
                <option key={c.key} value={c.key}>
                  {choiceLabel(c)}
                </option>
              ))}
          </select>
        )}
        {!job.switchable && job.fixed_reason ? (
          <p className="text-xs text-muted-foreground">
            {FIXED_REASONS[job.fixed_reason] ?? "Cannot be changed here yet."}
          </p>
        ) : null}
        {job.unavailable_key ? (
          <p className="text-xs text-amber-700 dark:text-amber-400">
            {job.unavailable_key} was chosen and is no longer offered by the server: the default
            answers instead.
          </p>
        ) : null}
      </div>
    </div>
  );
}

/** Which model does each AI job. One line a job, one select: nothing else to learn. */
export function AiModelsCard() {
  const query = useQuery(aiQueries.jobs());
  return (
    <Card>
      <CardHeader>
        <CardTitle>AI models</CardTitle>
        <CardDescription>
          Which model does each job. The server lists what may be used, with its prices in US
          dollars per million tokens; a change applies from the next request.
        </CardDescription>
      </CardHeader>
      <CardContent>
        {query.isPending ? (
          <Skeleton className="h-48 w-full" />
        ) : query.isError ? (
          <Alert variant="destructive">
            <AlertTitle>The models could not be read</AlertTitle>
            <AlertDescription>{query.error.message}</AlertDescription>
          </Alert>
        ) : (
          <div>
            {query.data.jobs.map((job) => (
              <JobRow key={job.job} job={job} />
            ))}
            <p className="border-t pt-4 text-xs text-muted-foreground">
              A cheaper model that gets a job wrong costs more in the end: the work is asked for
              again. After a change, read the next few results before leaving it.
            </p>
          </div>
        )}
      </CardContent>
    </Card>
  );
}
