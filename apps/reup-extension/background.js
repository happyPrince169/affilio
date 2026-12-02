import { affilioTarget, canonicalUrl, readPage } from "./douyin.js";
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

// The toolbar button opens AFFILIO with the video (manual file import, the fallback). The panel
// on Douyin video pages talks to this worker through a port; everything starts with a click.

const HINTS = {
  not_video: "This Douyin page is not a single video (photo post, live stream or profile).",
  not_douyin: "Open a Douyin video page, then click again.",
};
const PARALLEL = 2;
const jobs = new Map(); // video id → { blob, sha256, importId } kept for Retry
let running = 0;

async function hint(tabId, kind) {
  await chrome.action.setBadgeBackgroundColor({ tabId, color: "#b42318" });
  await chrome.action.setBadgeText({ tabId, text: "!" });
  await chrome.action.setTitle({ tabId, title: HINTS[kind] });
  setTimeout(() => {
    chrome.action.setBadgeText({ tabId, text: "" });
    chrome.action.setTitle({ tabId, title: "Send to AFFILIO" });
  }, 6000);
}

export async function send(tab) {
  const { affilioUrl } = await chrome.storage.sync.get("affilioUrl");
  if (!affilioUrl) {
    await chrome.runtime.openOptionsPage();
    return "setup";
  }
  const page = readPage(tab.url ?? "");
  if (page.kind !== "video") {
    await hint(tab.id, page.kind);
    return page.kind;
  }
  await chrome.tabs.create({ url: affilioTarget(affilioUrl, page.id), index: tab.index + 1 });
  return "sent";
}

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
        ? "This video is streamed in pieces; it cannot be saved directly. Use Douyin's own download and choose the file in AFFILIO."
        : "No video file was found on this page. Let the video play, then press Retry.",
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
  if (!target)
    throw new StepError("blocked_media", "No downloadable video file was found on this page.");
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

chrome.action.onClicked.addListener((tab) => void send(tab));
