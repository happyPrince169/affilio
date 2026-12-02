import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

import { affilioTarget, canonicalUrl, normalizeBase, readPage } from "../douyin.js";

const ID = "7706127554326903360";

test("video pages and their ids", () => {
  for (const address of [
    `https://www.douyin.com/video/${ID}`,
    `https://www.douyin.com/video/${ID}?previous_page=web_code_link`,
    `https://www.douyin.com/user/MS4w?modal_id=${ID}`,
    `https://www.douyin.com/discover?modal_id=${ID}`,
    `https://www.iesdouyin.com/share/video/${ID}/`,
    `https://m.douyin.com/video/${ID}`,
  ]) {
    assert.deepEqual(readPage(address), { kind: "video", id: ID }, address);
  }
});

test("Douyin pages without a single video", () => {
  for (const address of [
    `https://www.douyin.com/note/${ID}`,
    "https://www.douyin.com/user/MS4w",
    "https://live.douyin.com/123456",
    "https://www.douyin.com/",
    "https://www.douyin.com/video/123",
  ]) {
    const kind = readPage(address).kind;
    assert.ok(kind === "not_video" || kind === "not_douyin", address);
  }
  assert.equal(readPage("https://www.douyin.com/note/1").kind, "not_video");
  assert.equal(readPage("https://live.douyin.com/123456").kind, "not_video"); // live stream
});

test("anything else is not Douyin", () => {
  for (const address of [
    `https://douyin.com.evil.net/video/${ID}`,
    `https://evildouyin.com/video/${ID}`,
    `https://user:pw@www.douyin.com/video/${ID}`,
    `file:///home/me/douyin.com/video/${ID}`,
    "chrome://extensions",
    "",
    "not a url",
  ]) {
    assert.equal(readPage(address).kind, "not_douyin", address);
  }
});

test("only the canonical video address is sent", () => {
  const target = new URL(affilioTarget("https://affilio.example.com", ID));
  assert.equal(target.origin + target.pathname, "https://affilio.example.com/reup");
  assert.deepEqual([...target.searchParams.keys()], ["douyin"]);
  assert.equal(target.searchParams.get("douyin"), canonicalUrl(ID));
});

test("the AFFILIO address", () => {
  assert.equal(
    normalizeBase(" https://affilio.example.com/reup?x=1 "),
    "https://affilio.example.com",
  );
  assert.equal(normalizeBase("http://192.168.1.10:3000"), "http://192.168.1.10:3000");
  for (const bad of [
    "affilio",
    "javascript:alert(1)",
    "https://a:b@affilio.example.com",
    "ftp://x",
  ]) {
    assert.equal(normalizeBase(bad), null, bad);
  }
});

test("permissions stay as decided (R1B)", () => {
  const manifest = JSON.parse(readFileSync(new URL("../manifest.json", import.meta.url)));
  assert.equal(manifest.manifest_version, 3);
  assert.deepEqual(manifest.permissions, ["activeTab", "storage", "downloads"]);
  assert.deepEqual(manifest.host_permissions, [
    "https://www.douyin.com/*",
    "https://*.douyinvod.com/*",
    "https://*.zjcdn.com/*",
    "https://*.douyincdn.com/*",
  ]);
  // AFFILIO's own address is asked for at setup, one origin, by the operator.
  assert.deepEqual(manifest.optional_host_permissions, ["http://*/*", "https://*/*"]);
  assert.deepEqual(manifest.content_scripts, [
    { matches: ["https://www.douyin.com/*"], js: ["panel.js"], run_at: "document_idle" },
  ]);
  for (const key of [
    "externally_connectable",
    "web_accessible_resources",
    "optional_permissions",
  ]) {
    assert.equal(manifest[key], undefined, key);
  }
  assert.match(manifest.key, /^MII[A-Za-z0-9+/=]+$/); // a fixed id, so AFFILIO can trust it
  const code = ["background.js", "douyin.js", "importer.js", "options.js", "panel.js"]
    .map((f) => readFileSync(new URL(`../${f}`, import.meta.url), "utf8"))
    .join("\n");
  for (const forbidden of [
    "chrome.cookies",
    "document.cookie",
    "executeScript",
    "chrome.debugger",
    "eval(",
    "new Function",
    "localStorage",
    "webRequest",
    "declarativeNetRequest",
  ]) {
    assert.ok(!code.includes(forbidden), forbidden);
  }
});

test("one click: video page opens AFFILIO next to it; other pages only hint", async () => {
  const calls = [];
  const store = { affilioUrl: "https://affilio.example.com" };
  globalThis.chrome = {
    storage: { sync: { get: async () => store } },
    runtime: {
      openOptionsPage: async () => calls.push(["options"]),
      onConnect: { addListener: () => undefined },
    },
    tabs: { create: async (props) => calls.push(["tab", props]) },
    action: {
      onClicked: { addListener: () => undefined },
      setBadgeBackgroundColor: async () => undefined,
      setBadgeText: async (p) => calls.push(["badge", p.text]),
      setTitle: async (p) => calls.push(["title", p.title]),
    },
  };
  const { send } = await import("../background.js");
  assert.equal(await send({ id: 1, index: 4, url: `https://www.douyin.com/video/${ID}` }), "sent");
  assert.deepEqual(calls, [["tab", { url: affilioTarget(store.affilioUrl, ID), index: 5 }]]);
  calls.length = 0;
  assert.equal(await send({ id: 1, index: 0, url: "https://www.douyin.com/note/1" }), "not_video");
  assert.equal(calls.filter((c) => c[0] === "tab").length, 0);
  assert.ok(calls.some((c) => c[0] === "title" && /not a single video/.test(c[1])));
  delete store.affilioUrl;
  assert.equal(await send({ id: 1, index: 0, url: `https://www.douyin.com/video/${ID}` }), "setup");
  assert.deepEqual(calls.at(-1), ["options"]);
});
