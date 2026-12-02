"use client";

import type { ReupProject } from "@affilio/shared-types";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { reupQueries } from "@/lib/api/reup";

export function projectLine(p: ReupProject): string {
  return [
    `${p.sources} source${p.sources === 1 ? "" : "s"}`,
    `${p.finals} finished`,
    p.attention ? `${p.attention} need attention` : "",
  ]
    .filter(Boolean)
    .join(" · ");
}

export function ProjectList(props: { workspaceId: string; onOpen: (id: string) => void }) {
  const [archived, setArchived] = useState(false);
  const list = useQuery(reupQueries.projects(props.workspaceId, archived));
  return (
    <section aria-label="Projects" className="space-y-3">
      <Button size="sm" variant="outline" onClick={() => setArchived(!archived)}>
        {archived ? "Show current projects" : "Show archived"}
      </Button>
      {list.isPending ? (
        <Skeleton className="h-32 rounded-xl" aria-busy />
      ) : list.isError ? (
        <p className="text-sm text-destructive">{list.error.message}</p>
      ) : list.data.length === 0 ? (
        <p className="py-8 text-center text-sm text-muted-foreground">
          {archived
            ? "Nothing archived."
            : "No projects yet. Select videos in the library and choose New project."}
        </p>
      ) : (
        <ul className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
          {list.data.map((p) => (
            <li key={p.id}>
              <button
                type="button"
                onClick={() => props.onOpen(p.id)}
                className="w-full rounded-xl border bg-card p-4 text-left text-sm outline-none hover:bg-muted/40 focus-visible:ring-2"
              >
                <p className="truncate font-medium">{p.name}</p>
                <p className="text-muted-foreground">
                  {p.status === "completed" ? "Done · " : ""}
                  {projectLine(p)}
                </p>
              </button>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
