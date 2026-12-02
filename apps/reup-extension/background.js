import { canonicalUrl, readPage } from "./douyin.js";
import {
  createApi,
  fetchMedia,
  fileName,
  settle,
  sha256Hex,
  StepError,
  upload,
  videoState,
  workspaceOf,
} from "./importer.js";

// The toolbar popup and the panel on Douyin video pages talk to this worker; everything starts
// with a click. AFFILIO is never opened by the extension: files go straight to its import.

const HINTS = {
  not_video: "This Douyin page is not a single video (photo post, live stream or profile).",
};
const PARALLEL = 2;
const jobs = new Map(); // video id → { blob, sha256, importId } kept for Retry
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

async function status(url) {
  const page = readPage(url);
  if (page.kind !== "video") return { state: "unsupported", page: page.kind };
  const { api, workspace } = await connection();
  const link = await videoState(api, workspace.id, canonicalUrl(page.id));
  return { state: link.state, message: link.message, id: page.id, workspace: workspace.name };
}

async function importVideo(url, media, report) {
  const page = readPage(url);
  if (page.kind !== "video") throw new StepError("unsupported", HINTS.not_video);
  if (!media?.urls?.length) {
    throw new StepError(
      "blocked_media",
      media?.streamed
        ? `This video is streamed and its file address was not found (${media.seen}). Reload the page (F5) and press Retry; otherwise use Douyin's own download and choose the file in AFFILIO.`
        : `No video file was found on this page (${media?.seen ?? "no video"}). Let the video play, then press Retry.`,
    );
  }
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
      item: {
        source_platform: "douyin",
        source_url: canonicalUrl(page.id),
        source_video_id: page.id,
        creator_name: media.creator || null,
        source_class: "third_party",
      },
    },
    {
      onSession: (id) => (job.importId = id),
      onProgress: (done, total) => report({ phase: "upload", done, total }),
    },
  );
  report({ phase: "processing" });
  const result = await settle(api, completed.id);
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
        ? `This video is streamed and its file address was not found (${media.seen}). Reload the page (F5) and press Download again; otherwise use Douyin's own download.`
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
    const url = port.sender.tab.url ?? "";
    try {
      if (message.type === "status") reply({ type: "status", ...(await status(url)) });
      else if (message.type === "download")
        reply({ type: "done", ...(await download(url, message.media)) });
      else if (message.type === "send") {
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
