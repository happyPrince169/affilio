import { canonicalUrl, readPage } from "./douyin.js";
import {
  categoryOptions,
  pageOptions,
  createApi,
  fetchMedia,
  fileName,
  importItem,
  settle,
  sha256Hex,
  StepError,
  upload,
  videoState,
  workspaceOf,
} from "./importer.js";
import { createQueue } from "./queue.js";
import { idbStore } from "./queue-store.js";

// The toolbar popup and the panel on Douyin video pages talk to this worker; everything starts
// with a click. AFFILIO is never opened by the extension: files go straight to its import.

const HINTS = {
  not_video: "This Douyin page is not a single video (photo post, live stream or profile).",
};
const PARALLEL = 2;
const jobs = new Map(); // video id → { blob, sha256, importId } kept for Retry
const sending = new Map(); // video id → AbortController of a Send to AFFILIO in progress
let running = 0;

async function connection() {
  const { affilioUrl, workspaceId } = await chrome.storage.sync.get(["affilioUrl", "workspaceId"]);
  if (!affilioUrl)
    throw new StepError("setup", "Set the AFFILIO address in the extension options.");
  const allowed = await chrome.permissions.contains({ origins: [`${affilioUrl}/*`] });
  if (!allowed)
    throw new StepError("setup", "Allow the extension to reach AFFILIO (options page).");
  const api = createApi(affilioUrl);
  return { api, base: affilioUrl, workspace: await workspaceOf(api, workspaceId) };
}

const chosenCategory = async () => (await chrome.storage.sync.get("category")).category ?? "";
const chosenPage = async () => (await chrome.storage.sync.get("page")).page ?? "";

/** For the panel and the popup: the choices, or none when AFFILIO cannot be asked right now. */
async function categoryChoices() {
  try {
    const { api } = await connection();
    const options = (await categoryOptions(api)) ?? { categories: [], ai_available: false };
    // R1E: the Pages a video can be sent to travel with the categories.
    return { ...options, pages: (await pageOptions(api))?.pages ?? [] };
  } catch {
    return { categories: [], ai_available: false, pages: [] };
  }
}

async function status(url) {
  const page = readPage(url);
  if (page.kind !== "video") return { state: "unsupported", page: page.kind };
  const { api, workspace } = await connection();
  const link = await videoState(api, workspace.id, canonicalUrl(page.id));
  const state = link.state === "new" && (await queue.has(page.id)) ? "queued" : link.state;
  return { state, message: link.message, id: page.id, workspace: workspace.name };
}

async function importVideo(url, media, report) {
  const page = readPage(url);
  if (page.kind !== "video") throw new StepError("unsupported", HINTS.not_video);
  const stop = new AbortController();
  sending.set(page.id, stop);
  try {
    return await importSteps(page, media, report, stop.signal);
  } finally {
    sending.delete(page.id);
  }
}

async function importSteps(page, media, report, signal) {
  const halt = () => {
    if (signal.aborted) throw new StepError("cancelled", "Cancelled. Press Retry to continue.");
  };
  if (!media?.urls?.length) {
    throw new StepError(
      "blocked_media",
      media?.streamed
        ? `This video is streamed and its file address was not found (${media.seen}). Open it on its own page (the link below) and press the button there; otherwise use Douyin's own download and choose the file in AFFILIO.`
        : `No video file was found on this page (${media?.seen ?? "no video"}). Let the video play, then press Retry.`,
    );
  }
  halt();
  const { api, base, workspace } = await connection();
  const link = await videoState(api, workspace.id, canonicalUrl(page.id));
  if (link.state === "in_library") return { state: "in_library" };
  if (link.state !== "new") throw new StepError(link.state, link.message ?? "Not a video link.");
  const summary = await api(`/studio/reup/summary?workspace_id=${workspace.id}`);
  if (!summary.can_import)
    throw new StepError("setup", "Importing is not set up on this AFFILIO server.");
  const job = jobs.get(page.id) ?? {};
  if (!job.blob) {
    report({ phase: "download", done: 0, total: 0 });
    job.blob = await fetchMedia(media.urls, {
      maxBytes: summary.max_file_bytes,
      expectedSize: Number(media.size) || 0,
      onProgress: (done, total) => report({ phase: "download", done, total }),
      signal,
    });
    job.sha256 = await sha256Hex(job.blob);
    jobs.set(page.id, job);
  }
  const completed = await upload(
    api,
    {
      ...job,
      workspaceId: workspace.id,
      filename: fileName(media.title, page.id),
      item: importItem(
        {
          id: page.id,
          url: canonicalUrl(page.id),
          creator: media.creator,
          creatorId: media.creatorId,
          details: media.details,
        },
        {
          choice: await chosenCategory(),
          options: await categoryOptions(api),
          page: await chosenPage(),
          pages: await pageOptions(api),
        },
      ),
    },
    {
      signal,
      onSession: (id) => (job.importId = id),
      // Between chunks: what has arrived stays in AFFILIO, and Retry sends only the rest.
      onProgress: (done, total) => {
        halt();
        report({ phase: "upload", done, total });
      },
    },
  );
  report({ phase: "processing" });
  const result = await settle(api, completed.id, { signal });
  if (result.state === "failed") {
    throw new StepError("failed", result.message ?? "AFFILIO could not import the file.");
  }
  jobs.delete(page.id);
  return {
    state: result.state === "duplicate" ? "in_library" : result.state,
    library: `${base}/reup`,
  };
}

async function download(url, media) {
  const page = readPage(url);
  if (page.kind !== "video") throw new StepError("unsupported", HINTS.not_video);
  const target = media?.urls?.[0];
  if (!target) {
    throw new StepError(
      "blocked_media",
      media?.streamed
        ? `This video is streamed and its file address was not found (${media.seen}). Open it on its own page (the link below) and press the button there; otherwise use Douyin's own download and choose the file in AFFILIO.`
        : `No downloadable video file was found on this page (${media?.seen ?? "no video"}). Let the video play, then press Retry.`,
    );
  }
  await chrome.downloads.download({
    url: target,
    filename: `AFFILIO Reup/${fileName(media.title, page.id)}`,
    conflictAction: "uniquify",
  });
  return { state: "downloading" };
}

// ------------------------------------------------------------------------- the queue (0.4)
// Entries and files are in IndexedDB, so the queue outlives this worker. Chrome stops an idle
// worker after about 30 seconds: while a run is on, a light extension call keeps it awake, and
// an alarm starts it again (and the run with it) if Chrome stopped it anyway.
const ALARM = "reup-queue";
const queue = createQueue({
  store: idbStore(),
  connect: connection,
  storage: async () => {
    try {
      const { quota, usage } = await navigator.storage.estimate();
      return Number.isFinite(quota) && Number.isFinite(usage) ? { quota, usage } : null;
    } catch {
      return null;
    }
  },
  notify: () => void chrome.runtime.sendMessage({ type: "queue:changed" }).catch(() => undefined),
});

let awake = null;
async function work() {
  await chrome.alarms.create(ALARM, { periodInMinutes: 0.5 });
  awake ??= setInterval(() => void chrome.runtime.getPlatformInfo(), 20000);
  try {
    const run = await queue.pump();
    if (!run.active) await chrome.alarms.clear(ALARM);
    return run;
  } finally {
    clearInterval(awake);
    awake = null;
  }
}

chrome.alarms.onAlarm.addListener((alarm) => {
  if (alarm.name === ALARM) void work();
});
// Every start of the worker: after Chrome stopped it, after a browser restart, after an update.
void queue.resume().then((run) => (run.active ? work() : undefined));

const QUEUE_ACTIONS = {
  "queue:get": () => undefined,
  "queue:send": async () => {
    await queue.sendAll();
    void work();
  },
  "queue:stop": () => queue.stop(),
  "queue:retry": async (m) => {
    await queue.retry(m.id);
    void work();
  },
  "queue:cancel": (m) => queue.cancel(m.id),
  "queue:remove": (m) => queue.remove(m.id),
  "queue:clear": () => queue.clearFinished(),
  "queue:describe": (m) => queue.describe(m.id, m),
};
// Only this extension's own pages (the popup) manage the queue.
chrome.runtime.onMessage.addListener((message, sender, respond) => {
  const action = QUEUE_ACTIONS[message?.type];
  const own = sender.id === chrome.runtime.id && sender.url?.startsWith(chrome.runtime.getURL(""));
  if (message?.type === "reup:categories" && own) {
    void categoryChoices().then(respond);
    return true;
  }
  if (!action || !own) return false;
  Promise.resolve(action(message))
    .then(() => queue.state())
    .then(respond, () => respond(null));
  return true;
});

function failure(error) {
  return error instanceof StepError
    ? { error: error.kind, message: error.message }
    : { error: "failed", message: "Something went wrong. Press Retry." };
}

chrome.runtime.onConnect.addListener((port) => {
  if (port.name !== "reup" || !port.sender?.tab) return;
  const reply = (message) => {
    try {
      port.postMessage(message);
    } catch {
      // the page went away
    }
  };
  port.onMessage.addListener(async (message) => {
    // The panel names the video on screen (a feed keeps one address for several videos). Its
    // word is taken only on a Douyin page and only for something shaped like a video id.
    const tab = port.sender.tab.url ?? "";
    const named =
      /^\d{15,21}$/.test(message.id ?? "") && readPage(tab).kind !== "not_douyin"
        ? canonicalUrl(message.id)
        : null;
    const url = named ?? tab;
    try {
      if (message.type === "cancel") {
        // Stops what this video is doing: a file being fetched for the queue, or a send.
        const id = named ? message.id : readPage(tab).id;
        sending.get(id)?.abort();
        queue.cancelAdd(id);
      } else if (message.type === "categories")
        reply({ type: "categories", ...(await categoryChoices()) });
      else if (message.type === "status") reply({ type: "status", ...(await status(url)) });
      else if (message.type === "download")
        reply({ type: "done", ...(await download(url, message.media)) });
      else if (message.type === "queue") {
        // Answers carry the video id: the operator may be on the next video by then.
        const id = message.id;
        try {
          const result = await queue.add(
            url,
            message.media,
            (p) => reply({ type: "queue", id, event: "progress", ...p }),
            { choice: await chosenCategory(), target: await chosenPage() },
          );
          reply({ type: "queue", id, event: "done", ...result });
        } catch (error) {
          reply({ type: "queue", id, event: "failed", ...failure(error) });
        }
      } else if (message.type === "send") {
        if (running >= PARALLEL)
          throw new StepError("busy", "Two imports are running; try again in a moment.");
        running += 1;
        try {
          const result = await importVideo(url, message.media, (p) =>
            reply({ type: "progress", ...p }),
          );
          reply({ type: "done", ...result });
        } finally {
          running -= 1;
        }
      }
    } catch (error) {
      reply({ type: "failed", ...failure(error) });
    }
  });
});
