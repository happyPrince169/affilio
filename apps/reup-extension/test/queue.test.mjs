import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

import { StepError } from "../importer.js";
import { createQueue, MAX_ENTRIES, STATUS, STORAGE_RESERVE } from "../queue.js";
import { memoryStore } from "../queue-store.js";

const WORKSPACE = { id: "11111111-1111-4111-8111-111111111111", name: "Reup" };
const CHUNK = 256;
const id = (n) => `77061275543269${String(n).padStart(5, "0")}`;
const page = (n) => `https://www.douyin.com/user/MS4w?modal_id=${id(n)}`;
const mp4 = (n, length = 600) =>
  new Blob([
    new Uint8Array([0, 0, 0, 24, 0x66, 0x74, 0x79, 0x70, 0x69, 0x73, 0x6f, 0x6d]),
    new Uint8Array(length).fill(n % 251),
  ]);
const media = (n) => ({
  urls: [`https://v.douyinvod.com/${n}`],
  title: `Video ${n} - 抖音`,
  creator: "someone",
});
const nowait = async () => undefined;

/** AFFILIO's import API as the extension sees it, with switches for what can go wrong. */
function affilio() {
  const server = {
    library: new Set(), // Douyin video ids this workspace has
    sessions: new Map(),
    creates: 0,
    chunks: 0,
    signedOut: false,
    offline: false,
    loseAnswer: null, // "create" | "complete": the server does it, the answer never arrives
    failChunks: 0,
    rejectFile: false,
    // R1D: `null` stands for an AFFILIO from before categories (the route answers 404).
    options: { categories: [{ id: "cat-fitness", name: "Fitness" }], ai_available: true },
    items: [], // what each created import was told about its video
  };
  const refuse = (message, extra) => {
    throw new StepError("failed", message, extra);
  };
  server.api = async (path, { method = "GET", body, raw, headers = {} } = {}) => {
    if (server.offline) throw new StepError("network", "AFFILIO is not reachable. Is it running?");
    if (server.signedOut)
      throw new StepError("affilio_login", "Sign in to AFFILIO, then press Retry.");
    const one = path.match(/^\/studio\/reup\/imports\/([\w-]+)(\/complete)?$/);
    if (path === "/studio/reup/douyin/check") {
      const video = body.text.match(/\d{15,21}/)[0];
      return [{ state: server.library.has(video) ? "in_library" : "new" }];
    }
    if (path === "/studio/reup/categories") {
      if (!server.options) refuse("Not Found", { status: 404, code: "not_found" });
      return server.options;
    }
    if (path === "/studio/reup/pages") {
      // An AFFILIO that knows no Pages yet answers 404 and is told nothing about one (R1E).
      if (!server.pages) refuse("Not Found", { status: 404, code: "not_found" });
      return server.pages;
    }
    if (path.startsWith("/studio/reup/summary"))
      return { can_import: true, max_file_bytes: 1 << 30 };
    if (path === "/studio/reup/imports" && method === "POST") {
      if (server.library.has(body.item.source_video_id))
        refuse("This video is already in this workspace", { status: 409, code: "source_exists" });
      server.creates += 1;
      server.items.push(body.item);
      const session = {
        id: `import-${server.creates}`,
        state: "uploading",
        chunk_bytes: CHUNK,
        committed_offset: 0,
        size: body.size,
        batch_id: body.batch_id,
        video: body.item.source_video_id,
      };
      server.sessions.set(session.id, session);
      if (server.loseAnswer === "create") {
        server.loseAnswer = null;
        throw new StepError("network", "AFFILIO is not reachable. Is it running?");
      }
      return { ...session };
    }
    if (path.startsWith("/studio/reup/imports?")) {
      const batch = new URLSearchParams(path.split("?")[1]).get("batch_id");
      return { items: [...server.sessions.values()].filter((s) => s.batch_id === batch) };
    }
    const chunk = path.match(/^\/media\/uploads\/([\w-]+)\/chunk$/);
    if (chunk) {
      const session = server.sessions.get(chunk[1]);
      if (server.failChunks > 0) {
        server.failChunks -= 1;
        throw new StepError("network", "AFFILIO is not reachable. Is it running?");
      }
      assert.equal(Number(headers["Upload-Offset"]), session.committed_offset);
      session.committed_offset += raw.size;
      server.chunks += 1;
      return { committed_offset: session.committed_offset };
    }
    if (one && one[2]) {
      const session = server.sessions.get(one[1]);
      assert.equal(session.committed_offset, session.size, "complete only a whole file");
      // Completing twice changes nothing, as in AFFILIO.
      if (session.state === "uploading") {
        if (server.rejectFile) {
          session.state = "failed";
          session.message = "This file is not a video that can be read";
        } else {
          session.state = server.library.has(session.video) ? "duplicate" : "imported";
          server.library.add(session.video);
        }
      }
      if (server.loseAnswer === "complete") {
        server.loseAnswer = null;
        throw new StepError("network", "AFFILIO is not reachable. Is it running?");
      }
      return { ...session };
    }
    if (one) {
      const session = server.sessions.get(one[1]);
      if (!session) refuse("Import not found", { status: 404, code: "not_found" });
      return { ...session };
    }
    throw new Error(`unexpected call ${method} ${path}`);
  };
  return server;
}

function setup({ store = memoryStore(), server = affilio(), room = null, fetched = [] } = {}) {
  const changes = { count: 0 };
  const queue = createQueue({
    store,
    connect: async () => ({ api: server.api, workspace: WORKSPACE }),
    fetchMediaImpl: async (urls, { maxBytes }) => {
      fetched.push(urls[0]);
      const n = Number(urls[0].split("/").pop());
      const blob = mp4(n);
      if (maxBytes && blob.size > maxBytes)
        throw new StepError("too_large", "This video is larger than AFFILIO accepts.");
      return blob;
    },
    storage: async () => room,
    notify: () => (changes.count += 1),
    sleep: nowait,
    settleLimit: 2,
  });
  return { queue, store, server, fetched, changes };
}
const statuses = async (queue) => (await queue.state()).entries.map((e) => e.status);
const run = async (queue) => {
  await queue.sendAll();
  return queue.pump();
};

test("ten videos are added, each with its file, and all are sent with one action", async () => {
  const { queue, store, server, fetched } = setup();
  for (let n = 1; n <= 10; n += 1) {
    const result = await queue.add(page(n), media(n));
    assert.deepEqual(result, { state: "queued", count: n });
  }
  const before = await queue.state();
  assert.equal(before.entries.length, 10);
  assert.ok(before.entries.every((e) => e.status === STATUS.QUEUED && e.hasFile && e.sha256));
  assert.equal(before.entries[0].title, "Video 1");
  assert.equal(before.entries[0].filename, `Video 1 ${id(1)}.mp4`);
  assert.equal(fetched.length, 10); // the file is taken when added, not when sent
  assert.equal(server.creates, 0); // nothing goes to AFFILIO before Send all

  const state = await run(queue);
  assert.deepEqual(state, { active: false, note: "Done: 10 imported." });
  assert.deepEqual(await statuses(queue), new Array(10).fill(STATUS.COMPLETED));
  assert.equal(server.library.size, 10);
  assert.equal(server.creates, 10);
  assert.equal(fetched.length, 10); // sent from the kept files: Douyin is not asked again
  assert.ok(await store.getFile(id(1)), "files stay until the operator clears them");

  // Send all again: completed entries are not uploaded a second time.
  assert.equal((await run(queue)).note, "Nothing to send.");
  assert.equal(server.creates, 10);
});

test("the same video twice is one entry; a video AFFILIO has is not fetched", async () => {
  const { queue, server, fetched } = setup();
  await queue.add(page(1), media(1));
  assert.deepEqual(await queue.add(page(1), media(1)), { state: "already_queued", count: 1 });
  // the plain /video/ address of the same video is the same entry
  assert.equal(
    (await queue.add(`https://www.douyin.com/video/${id(1)}`, media(1))).state,
    "already_queued",
  );
  assert.equal(fetched.length, 1);

  server.library.add(id(2));
  assert.equal((await queue.add(page(2), media(2))).state, "in_library");
  assert.equal(fetched.length, 1);
  assert.deepEqual(await statuses(queue), [STATUS.QUEUED, STATUS.DUPLICATE]);
  assert.equal(await queue.has(id(1)), true);
  assert.equal(await queue.has(id(9)), false);
});

test("a video imported elsewhere in the meantime ends as a duplicate, not a second record", async () => {
  const { queue, server } = setup();
  await queue.add(page(1), media(1));
  await queue.add(page(2), media(2));
  server.library.add(id(1)); // e.g. Send to AFFILIO was pressed for it as well
  await run(queue);
  assert.deepEqual(await statuses(queue), [STATUS.DUPLICATE, STATUS.COMPLETED]);
  assert.equal(server.creates, 1);
});

test("the queue is on disk: a new worker sees it and continues a run that was on", async () => {
  const store = memoryStore();
  const server = affilio();
  const first = setup({ store, server });
  for (let n = 1; n <= 3; n += 1) await first.queue.add(page(n), media(n));
  // The worker is stopped in the middle of the second upload: its state is what was written.
  await first.queue.sendAll();
  await first.queue.pump();
  await store.patch(id(2), { status: STATUS.TRANSFERRING, phase: "upload" });
  await store.patch(id(3), { status: STATUS.QUEUED });
  server.library.delete(id(2));
  server.library.delete(id(3));
  const session = server.sessions.get("import-2");
  session.state = "uploading";
  session.committed_offset = CHUNK; // one chunk had arrived
  server.sessions.delete("import-3");
  await store.patch(id(3), { importId: null, createTried: false });
  await store.setMeta("run", { active: true, note: null });
  const chunksBefore = server.chunks;

  const second = setup({ store, server }); // a fresh worker: nothing in memory
  assert.equal((await second.queue.state()).entries.length, 3);
  const resumed = await second.queue.resume();
  assert.equal(resumed.active, true);
  await second.queue.pump();
  assert.deepEqual(await statuses(second.queue), new Array(3).fill(STATUS.COMPLETED));
  assert.equal(server.creates, 4, "video 2 continued its own import; only video 3 got a new one");
  // video 2 sent only what was missing: 612 bytes, 256 already there → 2 chunks
  assert.equal(server.chunks - chunksBefore, 2 + 3);
  assert.equal(second.fetched.length, 0);
});

test("a worker stopped while adding leaves a failed entry, never a silent gap", async () => {
  const store = memoryStore();
  await store.put({
    id: id(1),
    url: `https://www.douyin.com/video/${id(1)}`,
    status: STATUS.QUEUED,
    phase: "acquiring",
    hasFile: false,
    addedAt: 1,
  });
  const { queue } = setup({ store });
  await queue.resume();
  const [entry] = (await queue.state()).entries;
  assert.equal(entry.status, STATUS.FAILED);
  assert.match(entry.error, /interrupted.*Open the video again/);
  // Adding it again on its page replaces the failed entry.
  assert.equal((await queue.add(page(1), media(1))).state, "queued");
  assert.deepEqual(await statuses(queue), [STATUS.QUEUED]);
});

test("the network drops during an upload: the run pauses, then continues the same import", async () => {
  const { queue, server } = setup();
  await queue.add(page(1), media(1));
  await queue.add(page(2), media(2));
  await queue.sendAll();
  await queue.pump();
  assert.deepEqual(await statuses(queue), [STATUS.COMPLETED, STATUS.COMPLETED]);

  const again = setup();
  await again.queue.add(page(1), media(1));
  await again.queue.add(page(2), media(2));
  again.server.failChunks = 99; // every chunk fails after the first import was created
  const paused = await run(again.queue);
  assert.equal(paused.active, false);
  assert.match(paused.note, /not reachable/);
  // Not failed: the video waits, with its import, and the next one was not burned through.
  const entries = (await again.queue.state()).entries;
  assert.deepEqual(
    entries.map((e) => e.status),
    [STATUS.QUEUED, STATUS.QUEUED],
  );
  assert.equal(entries[0].importId, "import-1");
  assert.equal(again.server.creates, 1);

  again.server.failChunks = 0;
  await run(again.queue);
  assert.deepEqual(await statuses(again.queue), [STATUS.COMPLETED, STATUS.COMPLETED]);
  assert.equal(again.server.creates, 2, "the first video reused import-1");
});

test("an import created without the answer arriving is found again, not created twice", async () => {
  const { queue, server } = setup();
  await queue.add(page(1), media(1));
  server.loseAnswer = "create";
  const paused = await run(queue);
  assert.equal(paused.active, false);
  assert.equal(server.creates, 1);
  const [entry] = (await queue.state()).entries;
  assert.equal(entry.status, STATUS.QUEUED);
  assert.equal(entry.importId, null); // the id never arrived
  await run(queue);
  assert.deepEqual(await statuses(queue), [STATUS.COMPLETED]);
  assert.equal(server.creates, 1, "found by its batch id");
  assert.equal(server.library.size, 1);
});

test("the upload succeeded but the answer was lost: one record, shown as imported", async () => {
  const { queue, server } = setup();
  await queue.add(page(1), media(1));
  server.loseAnswer = "complete";
  const paused = await run(queue);
  assert.equal(paused.active, false);
  assert.equal(server.library.size, 1, "AFFILIO has it");
  assert.deepEqual(await statuses(queue), [STATUS.QUEUED], "not claimed before AFFILIO says so");
  await run(queue);
  assert.deepEqual(await statuses(queue), [STATUS.COMPLETED]);
  assert.equal(server.creates, 1);
  assert.equal(server.library.size, 1);
});

test("an expired AFFILIO session pauses the run; after signing in it goes on", async () => {
  const { queue, server } = setup();
  for (let n = 1; n <= 3; n += 1) await queue.add(page(n), media(n));
  server.signedOut = true;
  const paused = await run(queue);
  assert.deepEqual(paused, { active: false, note: "Sign in to AFFILIO, then press Send all." });
  assert.deepEqual(await statuses(queue), new Array(3).fill(STATUS.QUEUED));
  assert.equal(server.creates, 0);
  server.signedOut = false;
  await run(queue);
  assert.deepEqual(await statuses(queue), new Array(3).fill(STATUS.COMPLETED));
});

test("a file AFFILIO rejects fails alone; the rest go on, and Retry starts a new import", async () => {
  const { queue, server } = setup();
  for (let n = 1; n <= 3; n += 1) await queue.add(page(n), media(n));
  // Only the first file is rejected.
  const api = server.api;
  let completes = 0;
  server.api = async (path, init) => {
    if (path.endsWith("/complete")) server.rejectFile = (completes += 1) === 1;
    return api(path, init);
  };
  const done = await run(queue);
  assert.equal(done.note, "Done: 2 imported, 1 failed.");
  const [failed] = (await queue.state()).entries;
  assert.equal(failed.status, STATUS.FAILED);
  assert.equal(failed.error, "This file is not a video that can be read");
  assert.equal(failed.hasFile, true);
  await queue.retry(failed.id);
  await queue.pump();
  assert.deepEqual(await statuses(queue), new Array(3).fill(STATUS.COMPLETED));
  assert.equal(server.creates, 4, "a failed import is not reused");
  assert.equal(server.library.size, 3);
});

test("cancel, remove, clear finished", async () => {
  const { queue, store, server } = setup();
  for (let n = 1; n <= 4; n += 1) await queue.add(page(n), media(n));
  await queue.cancel(id(2));
  assert.equal(await queue.remove(id(3)), true);
  assert.equal(await store.getFile(id(3)), null);
  await run(queue);
  assert.deepEqual(await statuses(queue), [STATUS.COMPLETED, STATUS.CANCELLED, STATUS.COMPLETED]);
  assert.equal(server.library.has(id(2)), false);
  await queue.clearFinished();
  assert.deepEqual(await statuses(queue), [STATUS.CANCELLED]);
  assert.ok(await store.getFile(id(2)), "a cancelled video keeps its file");
  await queue.retry(id(2));
  await queue.pump();
  assert.deepEqual(await statuses(queue), [STATUS.COMPLETED]);
});

test("cancelling the video being sent stops it between chunks", async () => {
  const { queue, server } = setup();
  await queue.add(page(1), media(1));
  await queue.add(page(2), media(2));
  const api = server.api;
  server.api = async (path, init) => {
    const answer = await api(path, init);
    if (path.includes("/chunk") && server.chunks === 1) await queue.cancel(id(1));
    return answer;
  };
  await run(queue);
  assert.deepEqual(await statuses(queue), [STATUS.CANCELLED, STATUS.COMPLETED]);
  assert.equal(server.library.has(id(1)), false);
});

test("Stop ends the run after the video in hand; Send all continues", async () => {
  const { queue, server } = setup();
  for (let n = 1; n <= 3; n += 1) await queue.add(page(n), media(n));
  const api = server.api;
  server.api = async (path, init) => {
    if (path.endsWith("/complete") && server.library.size === 0) await queue.stop();
    return api(path, init);
  };
  await run(queue);
  assert.deepEqual(await statuses(queue), [STATUS.COMPLETED, STATUS.QUEUED, STATUS.QUEUED]);
  await run(queue);
  assert.deepEqual(await statuses(queue), new Array(3).fill(STATUS.COMPLETED));
});

test("too large, no room, no file on the page: each is said, and kept visible", async () => {
  const tight = setup({ room: { quota: STORAGE_RESERVE + 100, usage: 0 } });
  await assert.rejects(
    tight.queue.add(page(1), media(1)),
    (e) => e.kind === "storage" && /Not enough browser storage/.test(e.message),
  );
  let [entry] = (await tight.queue.state()).entries;
  assert.equal(entry.status, STATUS.FAILED);
  assert.equal(entry.hasFile, false);
  assert.match(entry.error, /Not enough browser storage.*Open the video again/);
  await tight.queue.retry(entry.id); // nothing to retry without a file
  assert.deepEqual(await statuses(tight.queue), [STATUS.FAILED]);

  const full = setup();
  full.store.putFile = async () => {
    throw new DOMException("full", "QuotaExceededError");
  };
  await assert.rejects(full.queue.add(page(1), media(1)), (e) => e.kind === "storage");
  [entry] = (await full.queue.state()).entries;
  assert.match(entry.error, /storage is full/);

  const large = setup();
  const api = large.server.api;
  large.server.api = async (path, init) =>
    path.startsWith("/studio/reup/summary")
      ? { can_import: true, max_file_bytes: 100 }
      : api(path, init);
  await assert.rejects(large.queue.add(page(1), media(1)), (e) => e.kind === "too_large");
  [entry] = (await large.queue.state()).entries;
  assert.match(entry.error, /larger than AFFILIO accepts/);

  const none = setup();
  await assert.rejects(
    none.queue.add(page(1), { urls: [], streamed: true, seen: "1 video(s)" }),
    (e) => e.kind === "blocked_media",
  );
  await assert.rejects(
    none.queue.add("https://www.douyin.com/user/MS4w", media(1)),
    (e) => e.kind === "unsupported",
  );
  assert.equal((await none.queue.state()).entries.length, 0);
});

test("AFFILIO unreachable while adding: the file is kept anyway", async () => {
  const { queue, server } = setup();
  server.offline = true;
  assert.equal((await queue.add(page(1), media(1))).state, "queued");
  server.offline = false;
  await run(queue);
  assert.deepEqual(await statuses(queue), [STATUS.COMPLETED]);
});

test("the queue has a size, and a lost file is reported", async () => {
  const { queue, store } = setup();
  for (let n = 1; n <= MAX_ENTRIES; n += 1) {
    await store.put({ id: id(n), status: STATUS.COMPLETED, addedAt: n, hasFile: false });
  }
  await assert.rejects(queue.add(page(MAX_ENTRIES + 1), media(1)), (e) => e.kind === "queue_full");

  const other = setup();
  await other.queue.add(page(1), media(1));
  await other.store.putFile(id(1), null);
  await run(other.queue);
  const [entry] = (await other.queue.state()).entries;
  assert.equal(entry.status, STATUS.FAILED);
  assert.match(entry.error, /no longer in the browser's storage/);
});

test("what the popup may write on an entry is narrow", async () => {
  const { queue } = setup();
  await queue.add(page(1), media(1));
  await queue.describe(id(1), {
    thumb: "data:image/jpeg;base64,AAAA",
    duration: 12.5,
    savedAt: 5,
    status: STATUS.COMPLETED,
  });
  await queue.describe(id(1), { thumb: "https://example.com/x.jpg", duration: -1 });
  const [entry] = (await queue.state()).entries;
  assert.equal(entry.thumb, "data:image/jpeg;base64,AAAA");
  assert.equal(entry.duration, 12.5);
  assert.equal(entry.savedAt, 5);
  assert.equal(entry.status, STATUS.QUEUED);
});

test("the queue is driven by clicks and keeps the single-video actions", () => {
  const read = (f) => readFileSync(new URL(`../${f}`, import.meta.url), "utf8");
  const background = read("background.js");
  // The worker wakes itself only to continue a run the operator started.
  assert.match(background, /chrome\.alarms\.create\(ALARM/);
  assert.match(background, /queue\.resume\(\)/);
  // Queue commands come from this extension's own pages only.
  assert.match(background, /sender\.url\?\.startsWith\(chrome\.runtime\.getURL\(""\)\)/);
  // The existing actions are still there, untouched in name.
  for (const type of ['"status"', '"download"', '"send"']) {
    assert.ok(background.includes(`message.type === ${type}`), type);
  }
  const panel = read("panel.js");
  assert.match(panel, /\$\("queue"\)\.addEventListener\("click"/);
  const popup = read("popup.js");
  // Batch download starts from its button and nowhere else.
  assert.equal(popup.match(/saveAll\(\)/g).length, 2);
  assert.match(popup, /\$\("q-save"\)\.addEventListener\("click", \(\) => void saveAll\(\)\)/);
  assert.match(popup, /conflictAction: "uniquify"/);
});

const FACTS = {
  creatorId: "MS4wLjABAAAAAdkJOtOOpwsCEcJ",
  details: { hashtags: ["fitness"], stats: { likes: 139000 }, read_from: "screen" },
};

test("the category chosen when a video is queued goes to AFFILIO with what the page said", async () => {
  const { queue, server } = setup();
  await queue.add(page(1), { ...media(1), ...FACTS }, undefined, { choice: "cat-fitness" });
  await queue.add(page(2), media(2), undefined, { choice: "ai" });
  await queue.add(page(3), media(3));
  const entries = (await queue.state()).entries;
  assert.deepEqual(
    entries.map((e) => [e.category, e.categoryName]),
    [
      ["cat-fitness", "Fitness"],
      ["ai", "AI chooses"],
      ["", null],
    ],
  );
  await run(queue);
  assert.deepEqual(await statuses(queue), new Array(3).fill(STATUS.COMPLETED));
  const [first, second, third] = server.items;
  assert.equal(first.category_id, "cat-fitness");
  assert.equal(first.creator_id, FACTS.creatorId);
  assert.deepEqual(first.details, FACTS.details);
  assert.equal(first.category_ai, undefined);
  assert.equal(second.category_ai, true);
  assert.equal(second.category_id, undefined);
  assert.equal(third.category_id, undefined);
  assert.equal(third.category_ai, undefined);
  assert.equal(third.source_class, "third_party");
});

test("a category AFFILIO no longer offers, or AI where it is off, is left out, never guessed", async () => {
  const { queue, server } = setup();
  await queue.add(page(1), media(1), undefined, { choice: "cat-gone" });
  await queue.add(page(2), media(2), undefined, { choice: "ai" });
  server.options = { categories: [{ id: "cat-fitness", name: "Fitness" }], ai_available: false };
  await run(queue);
  assert.deepEqual(await statuses(queue), [STATUS.COMPLETED, STATUS.COMPLETED]);
  for (const item of server.items) {
    assert.equal(item.category_id, undefined);
    assert.equal(item.category_ai, undefined);
  }
});

test("an AFFILIO from before categories is sent nothing it would refuse", async () => {
  const { queue, server } = setup();
  server.options = null;
  await queue.add(page(1), { ...media(1), ...FACTS }, undefined, { choice: "cat-fitness" });
  await run(queue);
  assert.deepEqual(await statuses(queue), [STATUS.COMPLETED]);
  assert.deepEqual(Object.keys(server.items[0]).sort(), [
    "creator_id", // a field AFFILIO has had since R0B
    "creator_name",
    "source_class",
    "source_platform",
    "source_url",
    "source_video_id",
  ]);
});

test("a file still being fetched can be cancelled: nothing is kept, and it can be added again", async () => {
  const store = memoryStore();
  let release;
  const queue = createQueue({
    store,
    connect: async () => {
      throw new StepError("network", "offline");
    },
    // A long video: the fetch only ends when it is aborted (or released).
    fetchMediaImpl: (urls, { signal }) =>
      new Promise((resolve, reject) => {
        release = () => resolve(mp4(1));
        signal.addEventListener("abort", () => reject(new StepError("cancelled", "Cancelled.")));
      }),
    sleep: nowait,
  });
  const adding = queue.add(page(1), media(1));
  await new Promise((resolve) => setTimeout(resolve, 5));
  let [entry] = (await queue.state()).entries;
  assert.equal(entry.phase, "acquiring");
  assert.equal(await queue.remove(id(1)), false, "not removable while it is fetched: cancel it");
  assert.equal(queue.cancelAdd(id(2)), false, "another video is not touched");
  await queue.cancel(id(1));
  await assert.rejects(
    adding,
    (e) => e.kind === "cancelled" && /Nothing was added/.test(e.message),
  );
  assert.deepEqual((await queue.state()).entries, []);
  assert.equal(await store.getFile(id(1)), null);

  const again = queue.add(page(1), media(1));
  await new Promise((resolve) => setTimeout(resolve, 5));
  release();
  assert.equal((await again).state, "queued");
  [entry] = (await queue.state()).entries;
  assert.equal(entry.status, STATUS.QUEUED);
  assert.equal(entry.hasFile, true);
});

test("Cancel cuts the chunk being sent at once; Retry continues the same import", async () => {
  const { queue, server } = setup();
  await queue.add(page(1), media(1));
  await queue.add(page(2), media(2));
  const api = server.api;
  let held = 0;
  // A slow line: the second chunk of the first video never finishes by itself.
  server.api = (path, init = {}) => {
    if (path.includes("/chunk") && server.chunks === 1 && !held) {
      held += 1;
      return new Promise((_, reject) => {
        init.signal.addEventListener("abort", () =>
          reject(new StepError("cancelled", "Cancelled.")),
        );
        setTimeout(() => void queue.cancel(id(1)), 5);
      });
    }
    return api(path, init);
  };
  const started = Date.now();
  await run(queue);
  assert.ok(Date.now() - started < 2000, "did not wait for the chunk");
  assert.deepEqual(await statuses(queue), [STATUS.CANCELLED, STATUS.COMPLETED]);
  const [first] = (await queue.state()).entries;
  assert.equal(first.importId, "import-1");
  assert.equal(first.hasFile, true);
  assert.equal(server.sessions.get("import-1").committed_offset, CHUNK, "one chunk had arrived");

  await queue.retry(id(1));
  await queue.pump();
  assert.deepEqual(await statuses(queue), [STATUS.COMPLETED, STATUS.COMPLETED]);
  assert.equal(server.creates, 2, "no second import for the cancelled video");
});
