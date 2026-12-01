"use client";

import type { SourceClass, UploadSession } from "@affilio/shared-types";
import { useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useRef, useState } from "react";

import { reupApi, reupQueries } from "@/lib/api/reup";
import { uploadChunk } from "@/lib/api/uploads";
import { isVideoFile } from "@/lib/uploads/queue";
import { ItemRunner, type RunnerApi } from "@/lib/uploads/runner";

/** One file on its way from this browser. Once it is sent, the server takes over. */
export interface LocalItem {
  key: number;
  file: File;
  workspaceId: string;
  sourceClass: SourceClass;
  batchId: string;
  state: "waiting" | "sending" | "sent" | "failed";
  offset: number;
  uploadId: string | null;
  error: string | null;
}

export const PARALLEL = 3;
export const WAITING = "Waiting for room on the server";

/** Items that may start now. */
export function nextToStart(items: LocalItem[], parallel = PARALLEL): LocalItem[] {
  const busy = items.filter((i) => i.state === "sending").length;
  return items.filter((i) => i.state === "waiting").slice(0, Math.max(0, parallel - busy));
}

export interface Progress {
  total: number;
  sent: number;
  failed: number;
  active: boolean;
  percent: number;
}

export function progressOf(items: LocalItem[]): Progress {
  const bytes = items.reduce((n, i) => n + i.file.size, 0);
  const done = items.reduce((n, i) => n + (i.state === "sent" ? i.file.size : i.offset), 0);
  return {
    total: items.length,
    sent: items.filter((i) => i.state === "sent").length,
    failed: items.filter((i) => i.state === "failed").length,
    active: items.some((i) => i.state === "waiting" || i.state === "sending"),
    percent: bytes === 0 ? 0 : Math.round((done / bytes) * 100),
  };
}

// The runner speaks the editor upload protocol; an import answers with the fields it uses.
const api = (item: LocalItem): RunnerApi => ({
  createUpload: () =>
    reupApi.createImport({
      workspace_id: item.workspaceId,
      filename: item.file.name,
      size: item.file.size,
      batch_id: item.batchId,
      item: { source_class: item.sourceClass },
    }) as unknown as Promise<UploadSession>,
  fetchUpload: (id) => reupApi.fetchImport(id) as unknown as Promise<UploadSession>,
  uploadChunk,
  completeUpload: (id) => reupApi.completeImport(id) as unknown as Promise<UploadSession>,
});

let counter = 0;

export function useSourceImport() {
  const client = useQueryClient();
  const [items, setItems] = useState<LocalItem[]>([]);
  const running = useRef(new Set<number>());

  const patch = useCallback((key: number, change: Partial<LocalItem>) => {
    setItems((all) => all.map((i) => (i.key === key ? { ...i, ...change } : i)));
  }, []);

  useEffect(() => {
    for (const item of nextToStart(items)) {
      if (running.current.has(item.key)) continue;
      running.current.add(item.key);
      patch(item.key, { state: "sending" });
      const runner = new ItemRunner(item.file, api(item), {
        onSession: (session) => patch(item.key, { uploadId: session.id }),
        onProgress: (offset) => patch(item.key, { offset, error: null }),
        onDone: (outcome) => {
          running.current.delete(item.key);
          if (outcome.state === "failed" && "error" in outcome) {
            // Slots are taken by other uploads: wait for one instead of failing.
            if (outcome.code === "upload_quota_exceeded") {
              patch(item.key, { error: WAITING });
              setTimeout(() => patch(item.key, { state: "waiting" }), 3_000);
              return;
            }
            patch(item.key, {
              state: "failed",
              error: outcome.error,
              // A session the server dropped cannot be resumed; the next try starts over.
              ...(outcome.code === "upload_gone" ? { uploadId: null, offset: 0 } : {}),
            });
          } else patch(item.key, { state: "sent", error: null });
          void client.invalidateQueries({ queryKey: reupQueries.all() });
        },
      });
      void runner.run(item.uploadId, {} as never);
    }
  }, [items, patch, client]);

  const active = progressOf(items).active;
  useEffect(() => {
    if (!active) return;
    const warn = (event: BeforeUnloadEvent) => event.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [active]);

  const add = useCallback(
    (files: File[], workspaceId: string, sourceClass: SourceClass, extensions: string[]) => {
      const videos = files.filter((f) => f.size > 0 && isVideoFile(f.name, extensions));
      const batchId = crypto.randomUUID();
      setItems((all) => [
        // A new import replaces the list of the previous one; unfinished files stay.
        ...all.filter((i) => i.state !== "sent"),
        ...videos.map((file) => ({
          key: ++counter,
          file,
          workspaceId,
          sourceClass,
          batchId,
          state: "waiting" as const,
          offset: 0,
          uploadId: null,
          error: null,
        })),
      ]);
      return { added: videos.length, skipped: files.length - videos.length };
    },
    [],
  );

  const retry = useCallback(
    () =>
      setItems((all) =>
        all.map((i) => (i.state === "failed" ? { ...i, state: "waiting", error: null } : i)),
      ),
    [],
  );

  return { items, add, retry };
}
