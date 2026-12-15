import assert from "node:assert/strict";
import { test } from "node:test";

import {
  categoryOptions,
  createApi,
  DOUYIN_REFUSED,
  fetchMedia,
  fileName,
  importItem,
  pageOptions,
  settle,
  sha256Hex,
  StepError,
  upload,
} from "../importer.js";

const MP4 = new Uint8Array([
  0,
  0,
  0,
  24,
  0x66,
  0x74,
  0x79,
  0x70,
  0x69,
  0x73,
  0x6f,
  0x6d,
  ...new Array(500).fill(7),
]);
const json = (status, body) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
const file = (bytes, status = 200, length = bytes.length) =>
  new Response(bytes, { status, headers: { "content-length": String(length) } });
const nowait = async () => undefined;

test("AFFILIO answers become clear steps", async () => {
  const calls = [];
  const api = createApi("http://localhost:3100", async (url, init) => {
    calls.push([url, init.credentials]);
    if (url.endsWith("/a")) return json(401, { error: { code: "authentication_required" } });
    if (url.endsWith("/b")) return json(403, { error: { code: "csrf_rejected", message: "x" } });
    if (url.endsWith("/c")) throw new TypeError("offline");
    return json(200, { ok: 1 });
  });
  assert.deepEqual(await api("/ok"), { ok: 1 });
  assert.deepEqual(calls[0], ["http://localhost:3100/api/v1/ok", "include"]);
  await assert.rejects(api("/a"), (e) => e.kind === "affilio_login");
  await assert.rejects(api("/b"), (e) => e.kind === "setup" && /CORS_ORIGINS/.test(e.message));
  await assert.rejects(api("/c"), (e) => e.kind === "network");
});

test("the first address that gives a whole video file is used", async () => {
  const seen = [];
  const progress = [];
  const blob = await fetchMedia(["https://a.douyinvod.com/1", "https://b.douyinvod.com/2"], {
    fetchImpl: async (url, init) => {
      seen.push([url, init.credentials]);
      return url.endsWith("/1") ? file(new Uint8Array(0), 404) : file(MP4);
    },
    onProgress: (done, total) => progress.push([done, total]),
  });
  assert.equal(blob.size, MP4.length);
  assert.deepEqual(
    seen.map((s) => s[1]),
    ["omit", "omit"],
  ); // never Douyin's cookies
  assert.deepEqual(progress.at(-1), [MP4.length, MP4.length]);
});

test("Douyin's refusals, damaged and oversized files are reported, never worked around", async () => {
  await assert.rejects(
    fetchMedia(["https://a.douyinvod.com/1"], { fetchImpl: async () => file(MP4, 403) }),
    (e) => e.kind === "douyin_verify" && e.message.startsWith(DOUYIN_REFUSED),
  );
  await assert.rejects(
    fetchMedia(["https://a.douyinvod.com/1"], {
      fetchImpl: async () => file(new TextEncoder().encode("<html>verify</html>")),
    }),
    (e) => e.kind === "not_video_file",
  );
  await assert.rejects(
    fetchMedia(["https://a.douyinvod.com/1"], { fetchImpl: async () => file(MP4), maxBytes: 100 }),
    (e) => e.kind === "too_large",
  );
  await assert.rejects(
    fetchMedia(["https://a.douyinvod.com/1"], {
      fetchImpl: async () => file(MP4, 200, MP4.length + 10),
    }),
    (e) => e.kind === "network", // cut off
  );
  await assert.rejects(fetchMedia([], {}), (e) => e.kind === "blocked_media");
  // The page states the size: a different one is not the file it described.
  await assert.rejects(
    fetchMedia(["https://a.zjcdn.com/1"], {
      fetchImpl: async () => file(MP4),
      expectedSize: MP4.length + 1,
    }),
    (e) => e.kind === "network",
  );
  assert.equal(
    (
      await fetchMedia(["https://a.zjcdn.com/1"], {
        fetchImpl: async () => file(MP4),
        expectedSize: MP4.length,
      })
    ).size,
    MP4.length,
  );
});

function server({ failChunk = 0, mismatchAt = -1, exists = false } = {}) {
  const state = { offset: 0, chunks: 0, created: null, completed: false, failures: failChunk };
  const fetchImpl = async (url, init) => {
    const path = url.replace("http://x/api/v1", "");
    if (path === "/studio/reup/imports" && init.method === "POST") {
      if (exists) return json(409, { error: { code: "source_exists", message: "x" } });
      state.created = JSON.parse(init.body);
      return json(201, { id: "i1", state: "uploading", chunk_bytes: 100, committed_offset: 0 });
    }
    if (path === "/studio/reup/imports/i1") {
      return json(200, {
        id: "i1",
        state: state.completed ? "imported" : "uploading",
        chunk_bytes: 100,
        committed_offset: state.offset,
      });
    }
    if (path === "/media/uploads/i1/chunk") {
      const offset = Number(init.headers["Upload-Offset"]);
      if (state.failures > 0) {
        state.failures -= 1;
        return json(503, { error: { code: "busy" } });
      }
      if (state.chunks === mismatchAt) {
        state.chunks += 1;
        return json(409, {
          error: { code: "upload_offset_mismatch", details: { committed_offset: state.offset } },
        });
      }
      assert.equal(offset, state.offset);
      const bytes = new Uint8Array(await init.body.arrayBuffer());
      assert.equal(init.headers["X-Upload-Chunk-Sha256"], await sha256Hex(new Blob([bytes])));
      state.offset += bytes.length;
      state.chunks += 1;
      return json(200, { committed_offset: state.offset });
    }
    if (path === "/studio/reup/imports/i1/complete") {
      state.completed = true;
      return json(200, { id: "i1", state: "processing" });
    }
    return json(404, {});
  };
  return { state, api: createApi("http://x", fetchImpl) };
}

const job = async () => {
  const blob = new Blob([MP4]);
  return {
    blob,
    sha256: await sha256Hex(blob),
    workspaceId: "w",
    filename: "clip 1.mp4",
    item: { source_platform: "douyin", source_video_id: "1", source_class: "third_party" },
  };
};

test("upload through the R0B import, chunk by chunk, with the file's SHA-256", async () => {
  const { state, api } = server({ failChunk: 2, mismatchAt: 3 });
  const progress = [];
  const done = await upload(api, await job(), {
    sleep: nowait,
    onProgress: (d, t) => progress.push([d, t]),
  });
  assert.equal(done.state, "processing");
  assert.equal(state.offset, MP4.length);
  assert.equal(state.created.sha256, (await job()).sha256);
  assert.equal(state.created.item.source_class, "third_party");
  assert.deepEqual(progress.at(-1), [MP4.length, MP4.length]);
  assert.equal((await settle(api, "i1", { sleep: nowait })).state, "imported");
});

test("a known video is not uploaded; a broken upload resumes where it stopped", async () => {
  await assert.rejects(
    upload(server({ exists: true }).api, await job()),
    (e) => e.kind === "duplicate",
  );
  const { state, api } = server({ failChunk: 9 });
  const first = await job();
  let id = null;
  await assert.rejects(
    upload(api, first, { sleep: nowait, onSession: (s) => (id = s) }),
    (e) => e instanceof StepError,
  );
  state.failures = 0;
  state.offset = 200; // the server had kept two chunks
  const resumed = await upload(api, { ...first, importId: id }, { sleep: nowait });
  assert.equal(resumed.state, "processing");
  assert.equal(state.offset, MP4.length);
});

test("file names", () => {
  assert.equal(
    fileName("Áo khoác mùa đông #fashion - 抖音", "77"),
    "Áo khoác mùa đông fashion 77.mp4",
  );
  assert.equal(fileName("../../etc/passwd", "77"), ".. .. etc passwd 77.mp4");
  assert.equal(fileName("", "77"), "77.mp4");
  assert.equal(fileName("x".repeat(300), "77").length, 80 + 1 + 6);
});

test("categories: asked from AFFILIO; an older AFFILIO simply has none", async () => {
  const options = { categories: [{ id: "c1", name: "Fitness" }], ai_available: true };
  assert.deepEqual(await categoryOptions(async () => options), options);
  assert.deepEqual(await categoryOptions(async () => ({})), {
    categories: [],
    ai_available: false,
  });
  const missing = async () => {
    throw new StepError("failed", "Not Found", { status: 404 });
  };
  assert.equal(await categoryOptions(missing), null);
  await assert.rejects(
    categoryOptions(async () => {
      throw new StepError("affilio_login", "Sign in");
    }),
    (e) => e.kind === "affilio_login",
  );
  const video = { id: "1", url: "https://www.douyin.com/video/1", creator: "x", details: { a: 1 } };
  assert.equal(importItem(video, { choice: "c1", options }).category_id, "c1");
  assert.equal(importItem(video, { choice: "ai", options }).category_ai, true);
  assert.equal(importItem(video, { choice: "", options }).category_id, undefined);
  assert.deepEqual(importItem(video, { choice: "c1", options }).details, { a: 1 });
  assert.equal(importItem(video, { choice: "c1", options: null }).details, undefined);
});

test("a download can be stopped: before it starts, and in the middle of the file", async () => {
  const before = new AbortController();
  before.abort();
  let asked = 0;
  await assert.rejects(
    fetchMedia(["https://a.douyinvod.com/1"], {
      signal: before.signal,
      fetchImpl: async () => ((asked += 1), file(MP4)),
    }),
    (e) => e.kind === "cancelled",
  );
  assert.equal(asked, 0);

  const during = new AbortController();
  const slow = new ReadableStream({
    start(controller) {
      controller.enqueue(MP4.slice(0, 100));
      during.signal.addEventListener("abort", () =>
        controller.error(new DOMException("aborted", "AbortError")),
      );
    },
  });
  const seen = [];
  const download = fetchMedia(["https://a.douyinvod.com/1", "https://b.douyinvod.com/2"], {
    signal: during.signal,
    fetchImpl: async (url, init) => {
      seen.push(url);
      assert.equal(init.signal, during.signal);
      return new Response(slow, { headers: { "content-length": String(MP4.length) } });
    },
    onProgress: () => during.abort(),
  });
  await assert.rejects(download, (e) => e.kind === "cancelled");
  assert.equal(seen.length, 1, "the other address is not tried after a cancel");
});

test("a file that stops coming is given up, with what had arrived", async () => {
  const stuck = new ReadableStream({
    start(controller) {
      controller.enqueue(MP4.slice(0, 100)); // and then nothing, for ever
    },
  });
  await assert.rejects(
    fetchMedia(["https://a.douyinvod.com/1"], {
      stallMs: 30,
      fetchImpl: async () =>
        new Response(stuck, { headers: { "content-length": String(MP4.length) } }),
    }),
    (e) => e.kind === "network" && /stopped sending the file after 0\.0 MB/.test(e.message),
  );
});

test("a request to AFFILIO that is cancelled is not mistaken for a network failure", async () => {
  const stop = new AbortController();
  const api = createApi("http://localhost:3100", (url, init) => {
    assert.equal(init.signal, stop.signal);
    return new Promise((_, reject) => {
      init.signal.addEventListener("abort", () =>
        reject(new DOMException("aborted", "AbortError")),
      );
    });
  });
  const pending = api("/media/uploads/u1/chunk", {
    method: "PATCH",
    raw: new Blob(["x"]),
    signal: stop.signal,
  });
  stop.abort();
  await assert.rejects(pending, (e) => e.kind === "cancelled");
  // upload() does not retry it as a transient failure
  let calls = 0;
  const session = { id: "u1", state: "uploading", chunk_bytes: 4, committed_offset: 0 };
  const cut = async (path) => {
    calls += 1;
    if (path.endsWith("/chunk")) throw new StepError("cancelled", "Cancelled.");
    return session;
  };
  await assert.rejects(
    upload(
      cut,
      { blob: new Blob(["abcdefgh"]), workspaceId: "w", filename: "a.mp4", item: {} },
      { sleep: nowait },
    ),
    (e) => e.kind === "cancelled",
  );
  assert.equal(calls, 2, "create, one chunk, and no retry");
});

test("a video is sent to the Page the operator chose, or AI is asked, or nothing is said", async () => {
  const pages = { pages: [{ id: "p1", name: "Shop" }], ai_available: true };
  assert.deepEqual(await pageOptions(async () => pages), pages);
  const missing = async () => {
    throw Object.assign(new Error("no"), { status: 404 });
  };
  assert.equal(await pageOptions(missing), null);
  const video = { id: "1", url: "https://www.douyin.com/video/1", creator: "c" };
  assert.equal(importItem(video, { page: "p1", pages }).target_account_id, "p1");
  assert.equal(importItem(video, { page: "ai", pages }).target_ai, true);
  const none = importItem(video, { page: "", pages });
  assert.equal(none.target_account_id, undefined);
  assert.equal(none.target_ai, undefined);
  // A Page AFFILIO no longer offers is left out, and an older AFFILIO is told nothing.
  assert.equal(importItem(video, { page: "gone", pages }).target_account_id, undefined);
  assert.equal(importItem(video, { page: "p1", pages: null }).target_account_id, undefined);
  assert.equal(
    importItem(video, { page: "ai", pages: { pages: [], ai_available: false } }).target_ai,
    undefined,
  );
});
