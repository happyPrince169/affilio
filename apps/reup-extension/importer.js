// One Douyin video into AFFILIO: check it, fetch the file the page plays, upload it through the
// R0B source import. No Douyin cookies, no signatures, no stream reassembly: if Douyin refuses,
// the operator is told what to do.

export class StepError extends Error {
  constructor(kind, message, extra = {}) {
    super(message);
    this.kind = kind;
    Object.assign(this, extra);
  }
}

export const DOUYIN_REFUSED =
  "Douyin refused the video file. Complete any verification or login on the page, reload it, then press Retry.";

/** Calls AFFILIO with the operator's own session (the browser sends its cookie). */
export function createApi(base, fetchImpl = fetch) {
  return async function api(path, { method = "GET", body, raw, headers = {}, signal } = {}) {
    let response;
    try {
      response = await fetchImpl(`${base}/api/v1${path}`, {
        method,
        credentials: "include",
        headers: raw ? headers : { "Content-Type": "application/json", ...headers },
        body: raw ?? (body === undefined ? undefined : JSON.stringify(body)),
        signal,
      });
    } catch {
      // Stopped by the operator, not by the network: never retried, never called "offline".
      if (signal?.aborted) throw new StepError("cancelled", "Cancelled.");
      throw new StepError("network", "AFFILIO is not reachable. Is it running?");
    }
    if (response.status === 401) {
      throw new StepError("affilio_login", "Sign in to AFFILIO, then press Retry.");
    }
    const data = response.status === 204 ? null : await response.json().catch(() => null);
    if (!response.ok) {
      const error = data?.error ?? {};
      if (error.code === "csrf_rejected") {
        throw new StepError(
          "setup",
          "AFFILIO does not accept this extension yet: add its address to CORS_ORIGINS.",
        );
      }
      throw new StepError("failed", error.message ?? `AFFILIO answered ${response.status}`, {
        status: response.status,
        code: error.code,
        details: error.details,
      });
    }
    return data;
  };
}

export async function workspaceOf(api, wanted) {
  const list = await api("/studio/workspaces");
  if (!list.length) throw new StepError("setup", "AFFILIO has no workspace yet.");
  return list.find((w) => w.id === wanted) ?? list[0];
}

/**
 * The product categories of this AFFILIO and whether AI can choose (R1D). `null` for an AFFILIO
 * that does not know categories yet: nothing new is sent to it then.
 */
export async function categoryOptions(api) {
  try {
    const options = await api("/studio/reup/categories");
    return {
      categories: Array.isArray(options?.categories) ? options.categories : [],
      ai_available: Boolean(options?.ai_available),
    };
  } catch (error) {
    if (error.status === 404) return null;
    throw error;
  }
}

/**
 * The Pages a video can be sent to (R1E). `null` for an AFFILIO that does not know them yet:
 * nothing about a Page is sent to it then.
 */
export async function pageOptions(api) {
  try {
    const options = await api("/studio/reup/pages");
    return {
      pages: Array.isArray(options?.pages) ? options.pages : [],
      ai_available: Boolean(options?.ai_available),
    };
  } catch (error) {
    if (error.status === 404) return null;
    throw error;
  }
}

/**
 * What AFFILIO is told about one Douyin video. The category is the operator's choice when the
 * video was sent or queued: "" (none), "ai" (AFFILIO's AI chooses) or a category id. A choice
 * AFFILIO no longer offers is left out, never guessed. The Page works the same way: ""
 * (AFFILIO's rules choose when the video is planned), "ai" or a Page id.
 */
export function importItem(video, { choice = "", options = null, page = "", pages = null } = {}) {
  const item = {
    source_platform: "douyin",
    source_url: video.url,
    source_video_id: video.id,
    creator_name: video.creator || null,
    source_class: "third_party",
  };
  if (video.creatorId) item.creator_id = video.creatorId;
  if (pages) {
    if (page === "ai") {
      if (pages.ai_available) item.target_ai = true;
    } else if (page && pages.pages.some((p) => p.id === page)) {
      item.target_account_id = page;
    }
  }
  if (!options) return item;
  if (video.details) item.details = video.details;
  if (choice === "ai") {
    if (options.ai_available) item.category_ai = true;
  } else if (choice && options.categories.some((c) => c.id === choice)) {
    item.category_id = choice;
  }
  return item;
}

/** new | in_library | unsupported | … for one canonical video link. */
export async function videoState(api, workspaceId, url) {
  const [link] = await api("/studio/reup/douyin/check", {
    method: "POST",
    body: { workspace_id: workspaceId, text: url },
  });
  return link ?? { state: "invalid" };
}

export async function sha256Hex(blob) {
  const digest = await crypto.subtle.digest("SHA-256", await blob.arrayBuffer());
  return Array.from(new Uint8Array(digest), (b) => b.toString(16).padStart(2, "0")).join("");
}

/** MP4/MOV (`ftyp` box) or WebM/Matroska (EBML header). */
export async function looksLikeVideo(blob) {
  const head = new Uint8Array(await blob.slice(0, 12).arrayBuffer());
  const ftyp = String.fromCharCode(...head.slice(4, 8)) === "ftyp";
  const ebml = head[0] === 0x1a && head[1] === 0x45 && head[2] === 0xdf && head[3] === 0xa3;
  return ftyp || ebml;
}

/** No byte for this long means the download is stuck. */
export const STALL_MS = 60000;
class Stalled extends Error {}

/** The first of the page's media addresses that gives a whole video file. */
export async function fetchMedia(
  urls,
  {
    fetchImpl = fetch,
    maxBytes = 0,
    expectedSize = 0,
    onProgress,
    signal,
    stallMs = STALL_MS,
  } = {},
) {
  let last = null;
  const stopped = () => new StepError("cancelled", "Cancelled.");
  for (const url of urls) {
    if (signal?.aborted) throw stopped();
    let response;
    try {
      response = await fetchImpl(url, { credentials: "omit", signal });
    } catch {
      if (signal?.aborted) throw stopped();
      last = new StepError("network", "The video file could not be downloaded (network).");
      continue;
    }
    if (response.status === 401 || response.status === 403) {
      last = new StepError("douyin_verify", `${DOUYIN_REFUSED} (HTTP ${response.status})`);
      continue;
    }
    if (!response.ok || !response.body) {
      last = new StepError(
        "blocked_media",
        `Douyin answered ${response.status} for the video file.`,
      );
      continue;
    }
    const total = Number(response.headers.get("content-length")) || 0;
    if (maxBytes && total > maxBytes) {
      throw new StepError("too_large", "This video is larger than AFFILIO accepts.");
    }
    const reader = response.body.getReader();
    const parts = [];
    let received = 0;
    for (;;) {
      let step;
      let watch;
      try {
        // A file that stops coming is given up after a while, instead of waiting for ever.
        step = await Promise.race([
          reader.read(),
          new Promise((_, reject) => {
            watch = setTimeout(() => reject(new Stalled()), stallMs);
          }),
        ]);
      } catch (error) {
        if (signal?.aborted) throw stopped();
        if (error instanceof Stalled) {
          await reader.cancel().catch(() => undefined);
          throw new StepError(
            "network",
            `Douyin stopped sending the file after ${(received / 1048576).toFixed(1)} MB. Press Retry.`,
          );
        }
        throw error;
      } finally {
        clearTimeout(watch);
      }
      const { done, value } = step;
      if (done) break;
      parts.push(value);
      received += value.length;
      if (maxBytes && received > maxBytes) {
        await reader.cancel();
        throw new StepError("too_large", "This video is larger than AFFILIO accepts.");
      }
      onProgress?.(received, total);
    }
    if ((total && received !== total) || (expectedSize && received !== expectedSize)) {
      last = new StepError("network", "The download was incomplete. Press Retry.");
      continue;
    }
    const blob = new Blob(parts, { type: "video/mp4" });
    if (!(await looksLikeVideo(blob))) {
      last = new StepError("not_video_file", "Douyin did not send a playable video file.");
      continue;
    }
    return blob;
  }
  throw (
    last ?? new StepError("blocked_media", "No downloadable video file was found on this page.")
  );
}

const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

/**
 * The R0B import: create (or resume) the session, send chunks with their SHA-256 at the
 * server's offset, complete. Transient failures are retried a few times.
 */
export async function upload(api, job, { onProgress, onSession, sleep = wait, signal } = {}) {
  let session = null;
  if (job.importId) {
    session = await api(`/studio/reup/imports/${job.importId}`, { signal }).catch(() => null);
    if (session && session.state === "failed") session = null;
  }
  if (!session) {
    try {
      session = await api("/studio/reup/imports", {
        method: "POST",
        signal,
        body: {
          workspace_id: job.workspaceId,
          filename: job.filename,
          size: job.blob.size,
          batch_id: job.batchId ?? crypto.randomUUID(),
          sha256: job.sha256,
          item: job.item,
        },
      });
    } catch (error) {
      if (error.code === "source_exists") {
        throw new StepError("duplicate", "Already imported in this workspace.");
      }
      throw error;
    }
  }
  onSession?.(session.id);
  if (session.state !== "uploading") return session;
  let offset = session.committed_offset;
  let tries = 0;
  while (offset < job.blob.size) {
    const chunk = job.blob.slice(offset, Math.min(offset + session.chunk_bytes, job.blob.size));
    try {
      const answer = await api(`/media/uploads/${session.id}/chunk`, {
        method: "PATCH",
        signal,
        raw: chunk,
        headers: {
          "Content-Type": "application/offset+octet-stream",
          "Upload-Offset": String(offset),
          "X-Upload-Chunk-Sha256": await sha256Hex(chunk),
        },
      });
      offset = answer.committed_offset;
      tries = 0;
      onProgress?.(offset, job.blob.size);
    } catch (error) {
      if (
        error.code === "upload_offset_mismatch" &&
        Number.isInteger(error.details?.committed_offset)
      ) {
        offset = error.details.committed_offset;
        continue;
      }
      const transient = error.kind === "network" || error.status >= 500 || error.status === 423;
      if (!transient || ++tries > 3) throw error;
      await sleep(1000 * 2 ** tries);
    }
  }
  return api(`/studio/reup/imports/${session.id}/complete`, { method: "POST", signal });
}

/** Waits for the worker: imported, duplicate or failed. */
export async function settle(api, importId, { sleep = wait, limit = 90, signal } = {}) {
  for (let i = 0; i < limit; i += 1) {
    const state = await api(`/studio/reup/imports/${importId}`, { signal });
    if (["imported", "duplicate", "failed"].includes(state.state)) return state;
    await sleep(2000);
  }
  return { state: "processing" };
}

/** A filename from the page's title: safe characters, bounded, the video id kept. */
export function fileName(title, id) {
  const clean = (title ?? "")
    .replace(/\s*-\s*抖音\s*$/u, "")
    .replace(/[\u0000-\u001f\u007f/\\:*?"<>|#]+/gu, " ")
    .replace(/\s+/gu, " ")
    .trim()
    .slice(0, 80)
    .trim();
  return `${clean ? `${clean} ` : ""}${id}.mp4`;
}
