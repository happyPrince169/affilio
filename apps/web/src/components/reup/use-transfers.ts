"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { ItemRunner, type RunnerApi } from "@/lib/uploads/runner";

/** One file on its way from this browser. Once it is sent, the server takes over. */
export interface Transfer {
  key: number;
  file: File;
  state: "waiting" | "sending" | "sent" | "failed";
  offset: number;
  uploadId: string | null;
  error: string | null;
}

export const PARALLEL = 3;
export const WAITING = "Waiting for room on the server";

/** Items that may start now. */
export function nextToStart<T extends Transfer>(items: T[], parallel = PARALLEL): T[] {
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

export function progressOf(items: Transfer[]): Progress {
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

let counter = 0;
export const nextKey = () => ++counter;

export function fresh(file: File): Transfer {
  return { key: nextKey(), file, state: "waiting", offset: 0, uploadId: null, error: null };
}

/**
 * Sends files a few at a time through the resumable upload protocol. `apiFor` says where an
 * item's session is created; chunks and completion are the editor upload routes. A failed
 * item resumes its own session when retried.
 */
export function useTransfers<T extends Transfer>(
  apiFor: (item: T) => RunnerApi,
  onSettled: () => void,
) {
  const [items, setItems] = useState<T[]>([]);
  const running = useRef(new Set<number>());
  const latest = useRef({ apiFor, onSettled });
  useEffect(() => {
    latest.current = { apiFor, onSettled };
  });

  const patch = useCallback((key: number, change: Partial<Transfer>) => {
    setItems((all) => all.map((i) => (i.key === key ? { ...i, ...change } : i)));
  }, []);

  useEffect(() => {
    for (const item of nextToStart(items)) {
      if (running.current.has(item.key)) continue;
      running.current.add(item.key);
      patch(item.key, { state: "sending" });
      const runner = new ItemRunner(item.file, latest.current.apiFor(item), {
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
          latest.current.onSettled();
        },
      });
      void runner.run(item.uploadId, {} as never);
    }
  }, [items, patch]);

  const active = progressOf(items).active;
  useEffect(() => {
    if (!active) return;
    const warn = (event: BeforeUnloadEvent) => event.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [active]);

  const retry = useCallback(
    () =>
      setItems((all) =>
        all.map((i) => (i.state === "failed" ? { ...i, state: "waiting", error: null } : i)),
      ),
    [],
  );

  return { items, setItems, retry };
}
