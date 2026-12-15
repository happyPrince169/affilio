// The batch queue (0.4). The operator adds the video being watched, one click per video; the
// file is fetched at that moment (Douyin's addresses expire) and kept in the browser until it is
// sent. Send all moves the queue into AFFILIO one video at a time through the same R0B import as
// Send to AFFILIO. Every step is written down first, so a closed popup, a reloaded page or a
// restarted service worker picks up where it stopped. Nothing here opens pages, lists a
// creator's videos or runs without a click.

import { canonicalUrl, readPage } from "./douyin.js";
import {
  categoryOptions,
  pageOptions,
  fetchMedia,
  fileName,
  importItem,
  settle,
  sha256Hex,
  StepError,
  upload,
  videoState,
} from "./importer.js";

export const STATUS = Object.freeze({
  QUEUED: "QUEUED",
  TRANSFERRING: "TRANSFERRING",
  COMPLETED: "COMPLETED",
  FAILED: "FAILED",
  DUPLICATE: "DUPLICATE",
  CANCELLED: "CANCELLED",
});
export const MAX_ENTRIES = 100;
export const MAX_ACQUIRING = 3;
/** Kept free in the browser's storage on top of the file being added. */
export const STORAGE_RESERVE = 64 * 1024 * 1024;
const RUN = "run";
const FINISHED = [STATUS.COMPLETED, STATUS.DUPLICATE];
// AFFILIO itself is the problem, not this video: stop the run, keep the video queued.
const PAUSING = new Set(["affilio_login", "network", "setup"]);
const AGAIN = " Open the video again and press Add to queue.";

class Cancelled extends Error {}

const mb = (bytes) => `${Math.ceil(bytes / 1048576)} MB`;

export function createQueue({
  store,
  connect,
  fetchMediaImpl = fetchMedia,
  storage = async () => null,
  notify = () => undefined,
  now = () => Date.now(),
  sleep,
  settleLimit = 15,
}) {
  const acquiring = new Map(); // video id → AbortController of the file being fetched
  const cancelled = new Set();
  let current = null;
  let currentStop = null; // AbortController of the transfer in hand
  let pumping = null;

  const runState = async () => (await store.getMeta(RUN)) ?? { active: false, note: null };
  const setRun = async (run) => {
    await store.setMeta(RUN, run);
    notify();
  };
  const patch = async (id, changes) => {
    const entry = await store.patch(id, { ...changes, updatedAt: now() });
    notify();
    return entry;
  };
  const ordered = async () => (await store.list()).sort((a, b) => a.addedAt - b.addedAt);
  const ready = (entry) => entry.status === STATUS.QUEUED && !entry.phase;

  async function state() {
    return { entries: await ordered(), run: await runState(), usage: await storage() };
  }

  /** Is this video in the queue (with its file, or on its way)? */
  async function has(id) {
    const entry = await store.get(id);
    return Boolean(entry) && !(entry.status === STATUS.FAILED && !entry.hasFile);
  }

  /** One click on one video: fetch its file now and keep it. */
  async function add(url, media, report = () => undefined, { choice = "", target = "" } = {}) {
    const page = readPage(url);
    if (page.kind !== "video") {
      throw new StepError(
        "unsupported",
        "This Douyin page is not a single video (photo post, live stream or profile).",
      );
    }
    const id = page.id;
    const entries = await store.list();
    const existing = entries.find((entry) => entry.id === id);
    const replace = existing && existing.status === STATUS.FAILED && !existing.hasFile;
    if (existing && !replace) return { state: "already_queued", count: entries.length };
    if (acquiring.has(id)) return { state: "already_queued", count: entries.length };
    if (!existing && entries.length >= MAX_ENTRIES) {
      throw new StepError(
        "queue_full",
        `The queue is full (${MAX_ENTRIES} videos). Send them or clear the finished ones first.`,
      );
    }
    if (!media?.urls?.length) {
      throw new StepError(
        "blocked_media",
        media?.streamed
          ? `This video is streamed and its file address was not found (${media.seen}). Open it on its own page (the link below) and press the button there; otherwise use Douyin's own download and choose the file in AFFILIO.`
          : `No video file was found on this page (${media?.seen ?? "no video"}). Let the video play, then try again.`,
      );
    }
    if (acquiring.size >= MAX_ACQUIRING) {
      throw new StepError("busy", "Three videos are being added; try again in a moment.");
    }
    let shown = 0;
    const fetching = new AbortController();
    acquiring.set(id, fetching);
    await store.put({
      id,
      url: canonicalUrl(id),
      title: (media.title ?? "").replace(/\s*-\s*抖音\s*$/u, "").slice(0, 200) || null,
      creator: media.creator || null,
      creatorId: media.creatorId || null,
      details: media.details || null,
      // The operator's choice when it was added: "" (none), "ai" or a category id.
      category: choice,
      categoryName: choice === "ai" ? "AI chooses" : null,
      // R1E: the Page it is for, chosen the same way: "" (AFFILIO's rules), "ai" or an id.
      page: target,
      filename: fileName(media.title, id),
      size: Number(media.size) || 0,
      sha256: null,
      hasFile: false,
      status: STATUS.QUEUED,
      phase: "acquiring",
      done: 0,
      total: 0,
      error: null,
      importId: null,
      batchId: crypto.randomUUID(),
      createTried: false,
      workspaceId: null,
      thumb: null,
      duration: null,
      savedAt: null,
      addedAt: existing?.addedAt ?? now(),
      updatedAt: now(),
    });
    notify();
    try {
      // Best effort: AFFILIO may be unreachable right now, and the file is what cannot wait.
      let maxBytes = 0;
      try {
        const { api, workspace } = await connect();
        const link = await videoState(api, workspace.id, canonicalUrl(id));
        if (link.state === "in_library") {
          await patch(id, { status: STATUS.DUPLICATE, phase: null, error: null });
          return { state: "in_library", count: (await store.list()).length };
        }
        const summary = await api(`/studio/reup/summary?workspace_id=${workspace.id}`);
        maxBytes = summary.max_file_bytes || 0;
        if (choice && choice !== "ai") {
          const options = await categoryOptions(api);
          const named = options?.categories.find((c) => c.id === choice)?.name ?? null;
          await store.patch(id, { categoryName: named });
        }
      } catch {
        // checked again when the queue is sent
      }
      const blob = await fetchMediaImpl(media.urls, {
        maxBytes,
        expectedSize: Number(media.size) || 0,
        onProgress: (done, total) => {
          report({ phase: "download", done, total });
          // For the Queue Manager, about once a second.
          if (now() - shown >= 1000) {
            shown = now();
            void patch(id, { done, total });
          }
        },
        signal: fetching.signal,
      });
      const room = await storage();
      if (room && room.quota - room.usage < blob.size + STORAGE_RESERVE) {
        throw new StepError(
          "storage",
          `Not enough browser storage for this video (${mb(blob.size)}). Send the queue or clear finished videos, then add it again.`,
        );
      }
      const sha256 = await sha256Hex(blob);
      try {
        await store.putFile(id, blob);
      } catch (error) {
        if (error?.name === "QuotaExceededError") {
          throw new StepError(
            "storage",
            `The browser refused to store this video (${mb(blob.size)}): its storage is full. Send the queue or clear finished videos, then add it again.`,
          );
        }
        throw error;
      }
      await patch(id, { phase: null, hasFile: true, size: blob.size, sha256 });
      return { state: "queued", count: (await store.list()).length };
    } catch (error) {
      if (fetching.signal.aborted) {
        // The operator stopped it: there is no file and nothing to retry, so no entry either.
        await store.remove(id);
        notify();
        throw new StepError("cancelled", "Cancelled. Nothing was added.");
      }
      const message =
        error instanceof StepError ? error.message : "The video file could not be kept.";
      // Stays in the queue as failed, so a video the operator has scrolled past is not lost
      // without a word.
      await patch(id, {
        status: STATUS.FAILED,
        phase: null,
        hasFile: false,
        error: message + AGAIN,
      });
      throw error instanceof StepError ? error : new StepError("failed", message);
    } finally {
      acquiring.delete(id);
    }
  }

  async function transfer(entry) {
    const id = entry.id;
    if (cancelled.delete(id)) {
      await patch(id, { status: STATUS.CANCELLED, phase: null });
      return "next";
    }
    current = id;
    const stop = new AbortController();
    currentStop = stop;
    await patch(id, { status: STATUS.TRANSFERRING, phase: entry.phase ?? "upload", error: null });
    try {
      const { api, workspace } = await connect();
      const blob = await store.getFile(id);
      if (!blob) {
        await patch(id, {
          status: STATUS.FAILED,
          phase: null,
          hasFile: false,
          error: "The video file is no longer in the browser's storage." + AGAIN,
        });
        return "next";
      }
      const workspaceId = entry.workspaceId ?? workspace.id;
      let importId = entry.importId;
      if (!importId && entry.createTried) {
        // The import may have been created without the answer arriving: look for it by the
        // batch id only this entry uses, instead of creating a second one.
        const page = await api(
          `/studio/reup/imports?workspace_id=${workspaceId}&batch_id=${entry.batchId}`,
        );
        importId = page.items?.[0]?.id ?? null;
      }
      if (!importId) {
        const link = await videoState(api, workspaceId, entry.url);
        if (link.state === "in_library") {
          await patch(id, { status: STATUS.DUPLICATE, phase: null });
          return "next";
        }
      }
      await patch(id, { workspaceId, importId, createTried: true });
      const completed = await upload(
        api,
        {
          blob,
          sha256: entry.sha256,
          importId,
          batchId: entry.batchId,
          workspaceId,
          filename: entry.filename,
          item: importItem(entry, {
            choice: entry.category ?? "",
            options: await categoryOptions(api),
            page: entry.page ?? "",
            pages: await pageOptions(api),
          }),
        },
        {
          sleep,
          // Cancel cuts the chunk being sent; what AFFILIO already has stays for Retry.
          signal: stop.signal,
          onSession: (session) => void store.patch(id, { importId: session }),
          onProgress: (done, total) => {
            if (cancelled.has(id)) throw new Cancelled();
            void patch(id, { done, total });
          },
        },
      );
      if (cancelled.has(id)) throw new Cancelled();
      await patch(id, {
        importId: completed.id,
        phase: "processing",
        done: blob.size,
        total: blob.size,
      });
      // Only AFFILIO's own answer makes it Completed.
      const result = await settle(api, completed.id, {
        sleep,
        limit: settleLimit,
        signal: stop.signal,
      });
      if (result.state === "imported") {
        await patch(id, { status: STATUS.COMPLETED, phase: null });
      } else if (result.state === "duplicate") {
        await patch(id, { status: STATUS.DUPLICATE, phase: null });
      } else if (result.state === "failed") {
        await patch(id, {
          status: STATUS.FAILED,
          phase: null,
          importId: null,
          createTried: false,
          batchId: crypto.randomUUID(),
          error: result.message ?? "AFFILIO could not import the file.",
        });
      } else {
        return "pending"; // still being checked by AFFILIO: asked again on the next pass
      }
      return "next";
    } catch (error) {
      if (error instanceof Cancelled || stop.signal.aborted) {
        cancelled.delete(id);
        await patch(id, { status: STATUS.CANCELLED, phase: null });
        return "next";
      }
      if (error instanceof StepError && error.kind === "duplicate") {
        await patch(id, { status: STATUS.DUPLICATE, phase: null });
        return "next";
      }
      if (error instanceof StepError && PAUSING.has(error.kind)) {
        await patch(id, { status: STATUS.QUEUED, phase: null });
        await setRun({
          active: false,
          note: error.message.replace("press Retry", "press Send all"),
        });
        return "pause";
      }
      await patch(id, {
        status: STATUS.FAILED,
        phase: null,
        error: error instanceof StepError ? error.message : "Something went wrong. Press Retry.",
      });
      return "next";
    } finally {
      current = null;
      currentStop = null;
    }
  }

  async function pass() {
    const visited = new Set();
    for (;;) {
      if (!(await runState()).active) return;
      const entries = await ordered();
      const next =
        entries.find((e) => e.status === STATUS.TRANSFERRING && !visited.has(e.id)) ??
        entries.find((e) => ready(e) && !visited.has(e.id));
      if (!next) break;
      visited.add(next.id);
      if ((await transfer(next)) === "pause") return;
    }
    const entries = await store.list();
    if (entries.some((e) => e.status === STATUS.TRANSFERRING)) return; // waiting for AFFILIO
    const count = (status) => entries.filter((e) => e.status === status).length;
    const parts = [
      [count(STATUS.COMPLETED), "imported"],
      [count(STATUS.DUPLICATE), "already in AFFILIO"],
      [count(STATUS.FAILED), "failed"],
      [count(STATUS.CANCELLED), "cancelled"],
    ]
      .filter(([n]) => n)
      .map(([n, label]) => `${n} ${label}`);
    await setRun({ active: false, note: parts.length ? `Done: ${parts.join(", ")}.` : null });
  }

  /** Works through the queue while a run is on. One at a time; safe to call at any moment. */
  function pump() {
    pumping ??= pass()
      .catch(() => undefined)
      .finally(() => {
        pumping = null;
      });
    return pumping.then(runState);
  }

  async function sendAll() {
    const entries = await store.list();
    if (!entries.some((e) => ready(e) || e.status === STATUS.TRANSFERRING)) {
      await setRun({ active: false, note: "Nothing to send." });
      return runState();
    }
    await setRun({ active: true, note: null });
    void pump();
    return runState();
  }

  async function stop() {
    await setRun({ active: false, note: "Stopped. Press Send all to continue." });
  }

  async function retry(id) {
    const entry = await store.get(id);
    if (!entry || ![STATUS.FAILED, STATUS.CANCELLED].includes(entry.status)) return;
    if (!entry.hasFile) return; // the file must be fetched again on the video's page
    cancelled.delete(id);
    await patch(id, { status: STATUS.QUEUED, phase: null, error: null });
    await setRun({ active: true, note: null });
    void pump();
  }

  async function cancel(id) {
    if (acquiring.has(id)) return void acquiring.get(id).abort();
    const entry = await store.get(id);
    if (!entry) return;
    if (current === id) {
      cancelled.add(id);
      currentStop?.abort();
    } else if (entry.status === STATUS.TRANSFERRING || ready(entry)) {
      await patch(id, { status: STATUS.CANCELLED, phase: null });
    }
  }

  /** Stops a file that is still being fetched for the queue; touches nothing else. */
  function cancelAdd(id) {
    acquiring.get(id)?.abort();
    return acquiring.has(id);
  }

  /** The operator removes one entry and its file. Not while it is being sent: cancel first. */
  async function remove(id) {
    if (current === id || acquiring.has(id)) return false;
    await store.remove(id);
    notify();
    return true;
  }

  async function clearFinished() {
    for (const entry of await store.list()) {
      if (FINISHED.includes(entry.status)) await store.remove(entry.id);
    }
    notify();
  }

  /** What the popup learns about an entry by looking at its file. */
  async function describe(id, { thumb, duration, savedAt }) {
    const changes = {};
    if (typeof thumb === "string" && thumb.startsWith("data:image/") && thumb.length < 60000)
      changes.thumb = thumb;
    if (Number.isFinite(duration) && duration > 0) changes.duration = duration;
    if (Number.isFinite(savedAt)) changes.savedAt = savedAt;
    if (Object.keys(changes).length) await store.patch(id, changes);
  }

  /** After the service worker starts: tidy what an interruption left, then go on. */
  async function resume() {
    for (const entry of await store.list()) {
      if (entry.phase === "acquiring" && !acquiring.has(entry.id)) {
        await patch(entry.id, {
          status: STATUS.FAILED,
          phase: null,
          hasFile: false,
          error: "Adding this video was interrupted." + AGAIN,
        });
      }
    }
    const run = await runState();
    if (run.active) void pump();
    return run;
  }

  return {
    add,
    cancel,
    cancelAdd,
    clearFinished,
    describe,
    has,
    pump,
    remove,
    resume,
    retry,
    sendAll,
    state,
    stop,
  };
}
