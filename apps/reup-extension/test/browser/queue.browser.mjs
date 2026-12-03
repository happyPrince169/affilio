// Local browser test of the 0.4 queue: real Chromium, the extension loaded unpacked, Douyin and
// its video host replaced by a local HTTPS stand-in (DNS mapped), AFFILIO replaced by a local
// server that speaks the import API and can misbehave on request. Not real Douyin, not real
// AFFILIO. Not part of `node --test`; run by hand:
//
//   PLAYWRIGHT_CORE=/path/to/node_modules/playwright-core \
//   CHROME=/path/to/chrome CERT=cert.pem KEY=key.pem SAMPLE=sample.mp4 \
//   node apps/reup-extension/test/browser/queue.browser.mjs
//
// CERT/KEY: a self-signed certificate for www.douyin.com and v.douyinvod.com. SAMPLE: any small
// MP4 Chrome can play. Test-only difference from the shipped extension: the stand-in AFFILIO
// address is granted in a copy of the manifest (Chrome's permission question cannot be automated).

import assert from "node:assert/strict";
import { cpSync, mkdtempSync, readdirSync, readFileSync, statSync, writeFileSync } from "node:fs";
import http from "node:http";
import https from "node:https";
import { createRequire } from "node:module";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const need = (name) => process.env[name] ?? assert.fail(`set ${name}`);
const { chromium } = createRequire(import.meta.url)(need("PLAYWRIGHT_CORE"));
const SAMPLE = readFileSync(need("SAMPLE"));
const EXTENSION = join(dirname(fileURLToPath(import.meta.url)), "..", "..");
const ID = "kdpklcfnaljiakddjnmkeijldjfadcib";
const vid = (n) => `77061275543269${String(n).padStart(5, "0")}`;
// A different file per video: the sample plus a trailing `free` box naming the video.
const LARGE_MB = Number(process.env.LARGE_MB) || 0; // optional: one large file (step 14)
const LARGE = 99;
const fileOf = (id) => {
  const tail = Buffer.alloc(8 + id.length + (Number(id.slice(-5)) === LARGE ? LARGE_MB << 20 : 0));
  tail.writeUInt32BE(tail.length, 0);
  tail.write("free", 4);
  tail.write(id, 8);
  return Buffer.concat([SAMPLE, tail]);
};

const slowFiles = { on: false, release: null, closed: 0 };
// ------------------------------------------------------------------ Douyin stand-in (HTTPS)
const douyin = https.createServer(
  { cert: readFileSync(need("CERT")), key: readFileSync(need("KEY")) },
  (request, response) => {
    const url = new URL(request.url, `https://${request.headers.host}`);
    const file = url.pathname.match(/^\/file\/(\d+)\.mp4$/);
    if (file) {
      const bytes = fileOf(file[1]);
      response.writeHead(200, { "content-type": "video/mp4", "content-length": bytes.length });
      if (slowFiles.on) {
        // A long video: the first part comes, the rest only when the test lets it.
        response.write(bytes.subarray(0, 2000));
        slowFiles.release = () => response.end(bytes.subarray(2000));
        request.on("close", () => (slowFiles.closed += 1));
        return undefined;
      }
      return response.end(bytes);
    }
    // A feed as Douyin builds it: neighbouring videos stay loaded, the one on screen is marked,
    // and (here, always) the address does not follow a swipe.
    if (url.pathname.startsWith("/search/")) {
      const ids = url.searchParams
        .get("feed")
        .split(",")
        .map((n) => vid(Number(n)));
      response.writeHead(200, { "content-type": "text/html; charset=utf-8" });
      return response.end(`<!doctype html><title>发现更多精彩视频 - 抖音搜索</title>
        <style>body{margin:0}.slide{height:100vh}
          ${url.searchParams.has("closed") ? ".slide{position:absolute;left:-5000px;width:400px}" : ""}</style>
        ${ids
          .map(
            (
              id,
              i,
            ) => `<div class="slide" data-e2e-vid="${id}"${i ? "" : ' data-e2e="feed-active-video"'}>
              <div>
                <a href="//www.douyin.com/user/MS4wLjABAAAAfeed${id.slice(-5)}_0123456789">
                  <span data-e2e="video-author-title">@feedcreator${Number(id.slice(-5))}<span>认证徽章</span></span>
                </a>
                <span>· 5月3日</span>
              </div>
              <p>A comment: 1月1日 <a href="//www.douyin.com/user/MS4wLjABAAAAsomeoneelse_0000">@other</a></p>
              <span data-e2e="video-player-digg">13.9万</span>
              <span data-e2e="feed-comment-icon">613</span>
              <span>合集 · 训练 | 更新至第92集</span>
              <div data-e2e="video-desc">Feed video ${Number(id.slice(-5))} #tag</div>
              <video muted width="360" height="480" ${
                url.searchParams.has("nofile") ? "" : `src="https://v.douyinvod.com/file/${id}.mp4"`
              }></video>
            </div>`,
          )
          .join("")}
        <script>
          window.swipe = (step) => {
            const slides = [...document.querySelectorAll(".slide")];
            const at = slides.findIndex((s) => s.dataset.e2e === "feed-active-video");
            slides[at].removeAttribute("data-e2e");
            slides[at + step].setAttribute("data-e2e", "feed-active-video");
            slides[at + step].scrollIntoView();
          };
        </script>`);
    }
    const id = url.pathname.match(/^\/video\/(\d+)/)?.[1] ?? url.searchParams.get("modal_id");
    response.writeHead(200, { "content-type": "text/html; charset=utf-8" });
    response.end(
      id
        ? `<!doctype html><title>Video ${Number(id.slice(-5))} - 抖音</title>
           <span data-e2e="video-author-title">@creator${Number(id.slice(-5))}</span>
           <video muted width="360" height="640" style="display:block;margin:auto"
             src="https://v.douyinvod.com/file/${id}.mp4"></video>`
        : "<!doctype html><title>profile</title>",
    );
  },
);

// ------------------------------------------------------------------ AFFILIO stand-in (HTTP)
const server = {
  library: new Set(),
  sessions: new Map(),
  creates: 0,
  signedOut: false,
  dropChunks: 0, // connections cut on the next chunk requests
  holdChunks: false, // a slow line: chunks are not answered while this is on
  heldClosed: 0,
  loseComplete: false, // complete is done, every answer to it is cut while this is on
  completeDelay: 1200,
};
const body = (request) =>
  new Promise((resolve) => {
    const parts = [];
    request.on("data", (part) => parts.push(part));
    request.on("end", () => resolve(Buffer.concat(parts)));
  });
const affilio = http.createServer(async (request, response) => {
  const url = new URL(request.url, "http://x");
  const path = url.pathname.replace(/^\/api\/v1/, "");
  const data = await body(request);
  const json = (status, value) => {
    response.writeHead(status, { "content-type": "application/json" });
    response.end(JSON.stringify(value));
  };
  if (server.signedOut) return json(401, { error: { code: "authentication_required" } });
  if (path === "/auth/me") return json(200, { email: "operator@example.com" });
  if (path === "/studio/workspaces") return json(200, [{ id: "w1", name: "Reup" }]);
  if (path === "/studio/reup/categories")
    return json(200, {
      categories: [
        { id: "cat-fitness", name: "Fitness" },
        { id: "cat-pets", name: "Pets" },
      ],
      ai_available: true,
    });
  if (path === "/studio/reup/summary")
    return json(200, { can_import: true, max_file_bytes: 1 << 30 });
  if (path === "/studio/reup/douyin/check") {
    const id = JSON.parse(data).text.match(/\d{15,21}/)[0];
    return json(200, [{ state: server.library.has(id) ? "in_library" : "new" }]);
  }
  if (path === "/studio/reup/imports" && request.method === "POST") {
    const asked = JSON.parse(data);
    if (server.library.has(asked.item.source_video_id))
      return json(409, { error: { code: "source_exists", message: "Already in this workspace" } });
    server.creates += 1;
    const session = {
      id: `import-${server.creates}`,
      state: "uploading",
      chunk_bytes: asked.size > 1 << 20 ? 8 << 20 : 4096, // AFFILIO's 8 MB for a large file
      committed_offset: 0,
      size: asked.size,
      batch_id: asked.batch_id,
      video: asked.item.source_video_id,
      item: asked.item,
      creator: asked.item.creator_name,
      filename: asked.filename,
      sha256: asked.sha256,
    };
    server.sessions.set(session.id, session);
    return json(201, session);
  }
  if (path === "/studio/reup/imports") {
    const batch = url.searchParams.get("batch_id");
    return json(200, {
      items: [...server.sessions.values()].filter((s) => s.batch_id === batch),
    });
  }
  const chunk = path.match(/^\/media\/uploads\/([\w-]+)\/chunk$/);
  if (chunk) {
    if (server.holdChunks) {
      request.socket.on("close", () => (server.heldClosed += 1));
      return undefined; // never answered: only a cancel ends it
    }
    if (server.dropChunks > 0) {
      server.dropChunks -= 1;
      return request.socket.destroy();
    }
    const session = server.sessions.get(chunk[1]);
    const offset = Number(request.headers["upload-offset"]);
    if (offset !== session.committed_offset)
      return json(409, {
        error: {
          code: "upload_offset_mismatch",
          details: { committed_offset: session.committed_offset },
        },
      });
    session.committed_offset += data.length;
    return json(200, { committed_offset: session.committed_offset });
  }
  const one = path.match(/^\/studio\/reup\/imports\/([\w-]+)(\/complete)?$/);
  if (one) {
    const session = server.sessions.get(one[1]);
    if (!session) return json(404, { error: { code: "not_found" } });
    if (one[2]) {
      await new Promise((resolve) => setTimeout(resolve, server.completeDelay));
      // Completing twice changes nothing, as in AFFILIO.
      if (session.state === "uploading") {
        session.state = server.library.has(session.video) ? "duplicate" : "imported";
        server.library.add(session.video);
      }
      if (server.loseComplete) return request.socket.destroy();
    }
    return json(200, session);
  }
  json(404, { error: { code: "not_found", message: path } });
});

const listen = (srv) =>
  new Promise((resolve) => srv.listen(0, "127.0.0.1", () => resolve(srv.address().port)));
const until = async (what, check, timeout = 60000) => {
  const end = Date.now() + timeout;
  for (;;) {
    const value = await check();
    if (value) return value;
    if (Date.now() > end) assert.fail(`timed out: ${what}`);
    await new Promise((resolve) => setTimeout(resolve, 250));
  }
};
const results = [];
const step = async (name, work) => {
  const started = Date.now();
  try {
    await work();
    results.push(["PASS", name]);
    console.log(`PASS  ${name} (${Date.now() - started} ms)`);
  } catch (error) {
    results.push(["FAIL", name]);
    if (popup && !popup.isClosed())
      console.log(
        `      popup: note=${JSON.stringify(
          await popup
            .locator("#q-note")
            .textContent()
            .catch(() => "?"),
        )} rows=${JSON.stringify(
          await popup
            .locator("#q-list .item .sub")
            .allTextContents()
            .catch(() => []),
        )} server: creates=${server.creates} drop=${server.dropChunks}`,
      );
    console.log(
      `FAIL  ${name}\n      ${String(error.stack).split("\n").slice(0, 12).join("\n      ")}`,
    );
  }
};

const douyinPort = await listen(douyin);
const affilioPort = await listen(affilio);
const base = `http://127.0.0.1:${affilioPort}`;
const copy = mkdtempSync(join(tmpdir(), "reup-ext-"));
cpSync(EXTENSION, copy, { recursive: true, filter: (source) => !source.includes("/test") });
const manifest = JSON.parse(readFileSync(join(copy, "manifest.json"), "utf8"));
manifest.host_permissions.push(`${base}/*`);
writeFileSync(join(copy, "manifest.json"), JSON.stringify(manifest));
const downloads = mkdtempSync(join(tmpdir(), "reup-dl-"));

const context = await chromium.launchPersistentContext(mkdtempSync(join(tmpdir(), "reup-ud-")), {
  executablePath: need("CHROME"),
  headless: false,
  acceptDownloads: true,
  downloadsPath: downloads,
  args: [
    "--headless=new",
    `--disable-extensions-except=${copy}`,
    `--load-extension=${copy}`,
    `--host-resolver-rules=MAP www.douyin.com 127.0.0.1:${douyinPort}, MAP v.douyinvod.com 127.0.0.1:${douyinPort}`,
    "--ignore-certificate-errors",
  ],
});
const worker = async () =>
  context.serviceWorkers()[0] ?? (await context.waitForEvent("serviceworker"));
await (
  await worker()
).evaluate((address) => chrome.storage.sync.set({ affilioUrl: address }), base);

const page = await context.newPage();
const open = async (n, kind = "modal") => {
  await page.goto(
    kind === "modal"
      ? `https://www.douyin.com/user/MS4w?modal_id=${vid(n)}`
      : `https://www.douyin.com/video/${vid(n)}`,
  );
  await page
    .locator("#badge")
    .filter({ hasText: /New|Queued|Already imported/ })
    .waitFor();
};
const message = () => page.locator("#msg").textContent();
const addCurrent = async () => {
  await page.locator("#queue").click();
  await page
    .locator("#badge")
    .filter({ hasText: /Queued|Already imported|Not added/ })
    .waitFor();
};
let popup = null;
const openPopup = async () => {
  popup = await context.newPage();
  popup.on("pageerror", (error) => console.log(`      popup error: ${error.message}`));
  popup.on("console", (entry) => {
    if (entry.type() === "error") console.log(`      popup console: ${entry.text()}`);
  });
  await popup.goto(`chrome-extension://${ID}/popup.html`);
  await popup.locator("#q-title").waitFor();
  return popup;
};
const rows = () => popup.locator("#q-list .item");
const rowStates = async () =>
  (await popup.locator("#q-list .item .sub").allTextContents()).map((t) => t.split(" · ")[0]);
const savedFiles = () =>
  readdirSync(downloads)
    .map((name) => statSync(join(downloads, name)).size)
    .filter((size) => size > 0);

await step("1. ten videos are added while browsing (page changes between each)", async () => {
  for (let n = 1; n <= 10; n += 1) {
    await open(n, n % 2 ? "modal" : "video");
    assert.match(await message(), /Not in Reup yet/);
    await addCurrent();
    assert.match(await message(), /In the queue\. Keep browsing/);
    assert.equal(await page.locator("#queue").textContent(), `Add to queue (${n})`);
  }
  assert.equal(server.creates, 0, "nothing was sent to AFFILIO yet");
});

await step("2. after a page refresh a queued video says so and cannot be added twice", async () => {
  await page.reload();
  await page.locator("#badge").filter({ hasText: "Queued" }).waitFor();
  assert.equal(await message(), "In the queue.");
  assert.equal(await page.locator("#queue").isDisabled(), true);
  await open(3);
  assert.equal(await page.locator("#badge").textContent(), "Queued");
});

await step(
  "3. the Queue Manager lists them with picture, title, creator, duration, size",
  async () => {
    await openPopup();
    await until("10 rows", async () => (await rows().count()) === 10);
    assert.equal(await popup.locator("#q-title").textContent(), "Queue (10)");
    await until("pictures", async () => (await popup.locator("#q-list img.thumb").count()) === 10);
    const first = await rows().first().textContent();
    assert.match(first, /Video 1/);
    assert.match(first, /creator1/);
    assert.match(first, /0:02/);
    assert.match(first, /MB/);
    assert.deepEqual(await rowStates(), new Array(10).fill("Queued"));
  },
);

await step("4. closing and reopening the popup keeps the queue", async () => {
  await popup.close();
  await openPopup();
  await until("10 rows", async () => (await rows().count()) === 10);
  assert.equal(await popup.locator("#q-list img.thumb").count(), 10, "pictures were remembered");
});

await step("5. Download all saves every file once", async () => {
  await popup.locator("#q-save").click();
  await popup.locator("#q-note").filter({ hasText: "Saved 10 files" }).waitFor({ timeout: 60000 });
  const sizes = savedFiles().sort();
  const expected = Array.from({ length: 10 }, (_, i) => fileOf(vid(i + 1)).length).sort();
  assert.deepEqual(sizes, expected);
  assert.equal(await popup.locator("#q-save").isDisabled(), true, "nothing left to save");
  const names = await (
    await worker()
  ).evaluate(async () => (await chrome.downloads.search({})).map((d) => d.state));
  assert.deepEqual(names, new Array(10).fill("complete"));
});

await step(
  "6. Send all; the service worker is stopped mid-run and the run finishes by itself",
  async () => {
    await popup.locator("#q-send").click();
    await until("two imported", () => server.library.size >= 2);
    await popup.close(); // nothing left to wake the worker but its own alarm
    const cdp = await context.newCDPSession(page);
    await cdp.send("ServiceWorker.enable");
    await cdp.send("ServiceWorker.stopAllWorkers");
    const atStop = server.library.size;
    assert.ok(atStop < 10, "stopped before the end");
    await until("all ten imported", () => server.library.size === 10, 120000);
    assert.equal(server.creates, 10, "one import per video, none created twice");
    const sent = [...server.sessions.values()];
    assert.ok(sent.every((s) => s.committed_offset === s.size && /^[0-9a-f]{64}$/.test(s.sha256)));
    assert.equal(sent[0].creator, "creator1");
    assert.match(sent[0].filename, new RegExp(`^Video 1 ${vid(1)}\\.mp4$`));
    console.log(`      worker stopped at ${atStop}/10, finished without the popup`);
  },
);

await step("7. results are shown; Clear finished empties the queue", async () => {
  await openPopup();
  await until(
    "all imported",
    async () =>
      (await rowStates()).every((state) => state === "Imported") && (await rows().count()) === 10,
  );
  assert.match(await popup.locator("#q-note").textContent(), /Done: 10 imported/);
  await popup.locator("#q-clear").click();
  await until("empty", async () => (await rows().count()) === 0);
  assert.equal(await popup.locator("#q-empty").isVisible(), true);
});

await step(
  "8. an expired AFFILIO session pauses the run; signing in lets it continue",
  async () => {
    await open(11);
    await addCurrent();
    await open(12);
    await addCurrent();
    server.signedOut = true;
    await popup.bringToFront();
    await popup.locator("#q-send").click();
    await popup
      .locator("#q-note")
      .filter({ hasText: "Sign in to AFFILIO, then press Send all." })
      .waitFor();
    assert.deepEqual(await rowStates(), ["Queued", "Queued"]);
    server.signedOut = false;
    await popup.locator("#q-send").click();
    await until("both imported", async () => (await rowStates()).every((s) => s === "Imported"));
    assert.equal(server.creates, 12);
  },
);

await step(
  "9. the connection is cut during an upload; the same import continues afterwards",
  async () => {
    await page.bringToFront();
    await open(13);
    await addCurrent();
    server.dropChunks = 99;
    await popup.bringToFront();
    await popup.locator("#q-send").click();
    await popup.locator("#q-note").filter({ hasText: "not reachable" }).waitFor({ timeout: 60000 });
    assert.equal((await rowStates()).at(-1), "Queued", "waiting, not failed");
    assert.equal(server.creates, 13);
    server.dropChunks = 0;
    await popup.locator("#q-send").click();
    await until("imported", async () => (await rowStates()).at(-1) === "Imported");
    assert.equal(server.creates, 13, "no second import for the same video");
  },
);

await step(
  "10. the upload succeeds but the answer is lost: one record, then Imported",
  async () => {
    await page.bringToFront();
    await open(14);
    await addCurrent();
    // On for as long as it takes: Chrome may repeat a request whose connection was reset.
    server.loseComplete = true;
    await popup.bringToFront();
    await popup.locator("#q-send").click();
    await popup.locator("#q-note").filter({ hasText: "not reachable" }).waitFor({ timeout: 60000 });
    assert.ok(server.library.has(vid(14)), "AFFILIO has it");
    assert.equal((await rowStates()).at(-1), "Queued", "not claimed without AFFILIO's answer");
    server.loseComplete = false;
    await popup.locator("#q-send").click();
    await until("imported", async () => (await rowStates()).at(-1) === "Imported");
    assert.equal(server.creates, 14);
  },
);

await step("11. a queued entry can be removed; the rest is sent", async () => {
  await page.bringToFront();
  await open(15);
  await addCurrent();
  await open(16);
  await addCurrent();
  await popup.bringToFront();
  const queued = async () => (await rowStates()).filter((s) => s === "Queued").length;
  await until("two queued", async () => (await queued()) === 2);
  await rows().last().getByRole("button", { name: "Remove" }).click();
  await until("one queued", async () => (await queued()) === 1);
  await popup.locator("#q-send").click();
  await until("imported", async () => (await rowStates()).at(-1) === "Imported");
  assert.equal(server.library.has(vid(16)), false);
  assert.equal(server.library.has(vid(15)), true);
});

await step(
  "12. regression: Send to AFFILIO, Download and the duplicate check on one video",
  async () => {
    await page.bringToFront();
    await open(20, "video");
    const before = savedFiles().length;
    await page.locator("#download").click();
    await page.locator("#badge").filter({ hasText: "Saved" }).waitFor();
    await until("file saved", () => savedFiles().length === before + 1);
    await page.locator("#send").click();
    await page.locator("#badge").filter({ hasText: "Imported" }).waitFor({ timeout: 60000 });
    assert.ok(server.library.has(vid(20)));
    await page.reload();
    await page.locator("#badge").filter({ hasText: "Already imported" }).waitFor();
    assert.equal(await page.locator("#send").isDisabled(), true);
    assert.equal(await page.locator("#queue").isDisabled(), true);
    // a video AFFILIO already has is not queued either
    await open(1);
    assert.equal(await page.locator("#badge").textContent(), "Already imported");
  },
);

await step("13. a profile page offers nothing to add", async () => {
  await page.goto("https://www.douyin.com/user/MS4w");
  await page.locator("#badge").filter({ hasText: "Unsupported" }).waitFor();
  assert.equal(await page.locator("#queue").isDisabled(), true);
});

await step("15. in a feed that keeps one address, each swipe is its own video", async () => {
  const sha = async (id) =>
    Buffer.from(await crypto.subtle.digest("SHA-256", fileOf(id))).toString("hex");
  await page.bringToFront();
  await page.goto(`https://www.douyin.com/search/abc?feed=31,32,33&modal_id=${vid(31)}`);
  const badge = (text) => page.locator("#badge").filter({ hasText: text }).waitFor();
  await badge("New");
  await addCurrent();
  assert.match(await message(), /In the queue\. Keep browsing/);
  const address = page.url();
  await page.evaluate(() => window.swipe(1));
  await badge("New"); // not "Already in the queue": it is another video
  assert.equal(page.url(), address, "the address did not change");
  await addCurrent();
  assert.match(await message(), /In the queue\. Keep browsing/);
  await page.evaluate(() => window.swipe(-1));
  // back on the first one: it says so before any click
  await page
    .locator("#msg")
    .filter({ hasText: /^In the queue\.$/ })
    .waitFor();
  assert.equal(await page.locator("#badge").textContent(), "Queued");
  await page.evaluate(() => window.swipe(2));
  await badge("New");
  await page.locator("#send").click(); // the single-video action follows the swipe too
  await page.locator("#badge").filter({ hasText: "Imported" }).waitFor({ timeout: 60000 });

  await popup.bringToFront();
  const texts = await rows().allTextContents();
  const mine = texts.filter((text) => text.includes("Feed video"));
  assert.equal(mine.length, 2);
  assert.match(mine[0], /Feed video 31 #tag.*feedcreator31/s);
  assert.match(mine[1], /Feed video 32 #tag.*feedcreator32/s);
  await popup.locator("#q-send").click();
  await until("both imported", async () =>
    (await rowStates()).slice(-2).every((s) => s === "Imported"),
  );
  for (const n of [31, 32, 33]) {
    const session = [...server.sessions.values()].find((s) => s.video === vid(n));
    assert.equal(session.sha256, await sha(vid(n)), `video ${n} carries its own file`);
    assert.equal(session.creator, `feedcreator${n}`);
    assert.match(session.filename, new RegExp(`^Feed video ${n} tag ${vid(n)}\\.mp4$`));
  }
});

await step(
  "16. the category chosen on the panel and the page's details go to AFFILIO",
  async () => {
    await page.bringToFront();
    await page.goto(`https://www.douyin.com/search/abc?feed=41,42&modal_id=${vid(41)}`);
    await page.locator("#badge").filter({ hasText: "New" }).waitFor();
    const category = page.locator("#category");
    await until("choices", async () => (await category.locator("option").count()) === 4);
    assert.deepEqual(await category.locator("option").allTextContents(), [
      "None",
      "AI chooses",
      "Fitness",
      "Pets",
    ]);
    await category.selectOption("cat-fitness");
    await addCurrent();
    await page.evaluate(() => window.swipe(1));
    await page.locator("#badge").filter({ hasText: "New" }).waitFor();
    await category.selectOption("ai");
    await page.locator("#send").click();
    await page.locator("#badge").filter({ hasText: "Imported" }).waitFor({ timeout: 60000 });

    await popup.close();
    await openPopup(); // the popup shows the same choice, and the entry's category
    assert.equal(await popup.locator("#category").inputValue(), "ai");
    const queued = (await rows().allTextContents()).find((text) => text.includes("Feed video 41"));
    assert.match(queued, /Fitness/);
    await popup.locator("#q-send").click();
    await until("imported", async () => (await rowStates()).at(-1) === "Imported");

    const sent = (n) => [...server.sessions.values()].find((s) => s.video === vid(n)).item;
    assert.equal(sent(41).category_id, "cat-fitness");
    assert.equal(sent(41).category_ai, undefined);
    assert.equal(sent(41).creator_id, "MS4wLjABAAAAfeed00041_0123456789");
    assert.deepEqual(sent(41).details.hashtags, ["tag"]);
    assert.deepEqual(sent(41).details.stats, { likes: 139000, comments: 613 });
    assert.deepEqual(sent(41).details.collection, { name: "训练" });
    assert.equal(sent(41).details.read_from, "screen");
    assert.match(sent(41).details.posted_at, /^20\d\d-05-02T16:00:00/);
    assert.equal(sent(42).category_ai, true);
    assert.equal(sent(42).category_id, undefined);
    assert.equal(sent(42).creator_id, "MS4wLjABAAAAfeed00042_0123456789");
  },
);

await step("17. no whole file in a feed: the video's own page is offered, and works", async () => {
  await page.bringToFront();
  await page.goto(`https://www.douyin.com/search/abc?feed=51,52&nofile=1&modal_id=${vid(51)}`);
  await page.locator("#badge").filter({ hasText: "New" }).waitFor();
  assert.equal(await page.locator("#own").isVisible(), false);
  await page.locator("#queue").click();
  await page.locator("#badge").filter({ hasText: "Not added" }).waitFor();
  assert.match(await message(), /No video file was found on this page|its own page/);
  const own = page.locator("#own");
  assert.equal(
    await own.getAttribute("href"),
    `https://www.douyin.com/jingxuan?modal_id=${vid(51)}`,
  );
  assert.equal(await own.getAttribute("target"), "_blank");
  const [opened] = await Promise.all([context.waitForEvent("page"), own.click()]);
  await opened.locator("#badge").filter({ hasText: "New" }).waitFor();
  await opened.locator("#queue").click();
  await opened.locator("#badge").filter({ hasText: "Queued" }).waitFor();
  assert.equal(await opened.locator("#own").isVisible(), false, "already on its own page");
  await opened.close();
});

await step("18. a closed video's slide left in the page is not taken for a video", async () => {
  await page.bringToFront();
  await page.goto("https://www.douyin.com/search/abc?feed=61,62&closed=1");
  await page.locator("#badge").filter({ hasText: "Unsupported" }).waitFor();
  assert.equal(await page.locator("#send").isDisabled(), true);
  assert.equal(await page.locator("#queue").isDisabled(), true);
});

await step(
  "19. Cancel stops a long file: while adding (panel and popup) and during a send",
  async () => {
    await page.bringToFront();
    await open(71, "video");
    slowFiles.on = true; // from here on the file comes slowly, as a long video does
    const creates = server.creates;
    // 1. Adding, cancelled on the panel.
    await page.locator("#queue").click();
    await page.locator("#msg").filter({ hasText: "Getting the video" }).waitFor();
    assert.equal(await page.locator("#cancel").isVisible(), true);
    await page.locator("#cancel").click();
    await page.locator("#badge").filter({ hasText: "Cancelled" }).waitFor();
    assert.match(await message(), /Nothing was added/);
    assert.equal(await page.locator("#cancel").isVisible(), false);
    await until("the download was dropped", () => slowFiles.closed >= 1);
    // 2. Adding, cancelled in the Queue Manager.
    await page.locator("#queue").click();
    await page.locator("#msg").filter({ hasText: "Getting the video" }).waitFor();
    await popup.bringToFront();
    const row = rows().filter({ hasText: "Getting the file" });
    await row.getByRole("button", { name: "Cancel" }).click();
    await until("entry gone", async () => (await row.count()) === 0);
    // 3. Send to AFFILIO, cancelled while the file comes; Retry finishes it.
    await page.bringToFront();
    await page.locator("#badge").filter({ hasText: "Cancelled" }).waitFor();
    await page.locator("#send").click();
    await page.locator("#badge").filter({ hasText: "Downloading" }).waitFor();
    await page.locator("#cancel").click();
    await page.locator("#badge").filter({ hasText: "Cancelled" }).waitFor();
    assert.match(await message(), /Press Retry to continue/);
    assert.equal(server.creates, creates, "nothing reached AFFILIO");
    assert.equal(server.library.has(vid(71)), false);
    slowFiles.on = false;
    await page.locator("#retry").click();
    await page.locator("#badge").filter({ hasText: "Imported" }).waitFor({ timeout: 60000 });
    assert.equal(server.creates, creates + 1);
  },
);

await step(
  "20. Cancel while a queued video is being uploaded stops at once; Retry finishes it",
  async () => {
    // Whatever earlier steps left in the queue goes first, on a normal line.
    await popup.bringToFront();
    if (await popup.locator("#q-send").isEnabled()) await popup.locator("#q-send").click();
    await until("queue drained", async () =>
      (await rowStates()).every((state) => state === "Imported" || state === "Already in AFFILIO"),
    );
    await page.bringToFront();
    await open(72, "video");
    await addCurrent();
    const creates = server.creates;
    server.holdChunks = true;
    await popup.bringToFront();
    await popup.locator("#q-send").click();
    const row = rows().filter({ hasText: "Video 72" });
    await until("sending", async () => (await row.textContent()).includes("Sending"));
    await until("the import exists", () => server.creates === creates + 1);
    await row.getByRole("button", { name: "Cancel" }).click();
    await until("cancelled", async () => (await row.textContent()).includes("Cancelled"), 8000);
    await until("the request was dropped", () => server.heldClosed >= 1, 8000);
    assert.equal(server.library.has(vid(72)), false);
    server.holdChunks = false;
    await row.getByRole("button", { name: "Retry" }).click();
    await until("imported", async () => (await row.textContent()).includes("Imported"));
    assert.equal(server.creates, creates + 1, "the same import was continued");
  },
);

if (LARGE_MB) {
  await step(
    `14. a ${LARGE_MB} MB file is kept in the browser and sent in 8 MB chunks`,
    async () => {
      await page.bringToFront();
      await open(LARGE, "video");
      await page.locator("#queue").click();
      await page
        .locator("#badge")
        .filter({ hasText: /Queued|Not added/ })
        .waitFor({ timeout: 180000 });
      assert.match(await message(), /In the queue/);
      await popup.bringToFront();
      await popup.locator("#q-send").click();
      await until("imported", async () => (await rowStates()).at(-1) === "Imported", 300000);
      const session = [...server.sessions.values()].at(-1);
      assert.equal(session.size, fileOf(vid(LARGE)).length);
      assert.equal(session.committed_offset, session.size);
      console.log(`      ${(session.size / 1048576).toFixed(0)} MB sent`);
    },
  );
}

await context.close();
douyin.close();
affilio.close();
const failed = results.filter(([result]) => result === "FAIL").length;
console.log(`\n${results.length - failed} passed, ${failed} failed`);
process.exit(failed ? 1 : 0);
