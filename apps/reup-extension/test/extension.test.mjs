import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

import { canonicalUrl, normalizeBase, readPage } from "../douyin.js";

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

test("the canonical video address", () => {
  assert.equal(canonicalUrl(ID), `https://www.douyin.com/video/${ID}`);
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

test("permissions stay as decided (R1B, and 0.4 for the queue)", () => {
  const manifest = JSON.parse(readFileSync(new URL("../manifest.json", import.meta.url)));
  assert.equal(manifest.manifest_version, 3);
  // 0.4 adds two, neither shown to the user as a warning and neither reaching any site:
  // `alarms` restarts an interrupted queue run, `unlimitedStorage` keeps queued files from being
  // evicted by the browser before they are sent.
  assert.deepEqual(manifest.permissions, [
    "activeTab",
    "storage",
    "downloads",
    "alarms",
    "unlimitedStorage",
  ]);
  assert.deepEqual(manifest.host_permissions, [
    "https://www.douyin.com/*",
    "https://*.douyinvod.com/*",
    "https://*.zjcdn.com/*",
    "https://*.douyincdn.com/*",
    "https://*.bytecdn.cn/*",
    "https://*.bytevcloudcdn.com/*",
  ]);
  // AFFILIO's own address is asked for at setup, one origin, by the operator.
  assert.deepEqual(manifest.optional_host_permissions, ["http://*/*", "https://*/*"]);
  assert.deepEqual(manifest.content_scripts, [
    {
      matches: ["https://www.douyin.com/*"],
      js: ["details.js", "panel.js"],
      run_at: "document_start",
    },
  ]);
  for (const key of [
    "externally_connectable",
    "web_accessible_resources",
    "optional_permissions",
  ]) {
    assert.equal(manifest[key], undefined, key);
  }
  assert.match(manifest.key, /^MII[A-Za-z0-9+/=]+$/); // a fixed id, so AFFILIO can trust it
  const code = [
    "background.js",
    "details.js",
    "douyin.js",
    "importer.js",
    "options.js",
    "panel.js",
    "popup.js",
    "queue.js",
    "queue-store.js",
  ]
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
    // The queue never moves the browser or asks Douyin for lists (ADR 0019, amendment 0.4).
    "tabs.update",
    "tabs.create",
    "location.assign",
    "location.href = ",
    "/aweme/v1/web",
  ]) {
    assert.ok(!code.includes(forbidden), forbidden);
  }
});

test("the toolbar opens the popup; nothing opens AFFILIO", () => {
  const manifest = JSON.parse(readFileSync(new URL("../manifest.json", import.meta.url)));
  assert.equal(manifest.action.default_popup, "popup.html");
  const background = readFileSync(new URL("../background.js", import.meta.url), "utf8");
  const popup = readFileSync(new URL("../popup.js", import.meta.url), "utf8");
  for (const code of [background, popup]) {
    assert.ok(!code.includes("tabs.create"), "no tab is opened");
    assert.ok(!code.includes("onClicked"), "the popup replaces the click handler");
  }
  // The popup only presses the panel's own buttons.
  assert.match(popup, /reup:run/);
  const panel = readFileSync(new URL("../panel.js", import.meta.url), "utf8");
  assert.match(
    panel,
    /\["send", "download", "retry", "queue", "cancel"\]\.includes\(message\.action\)/,
  );
  assert.match(panel, /sender\.id !== chrome\.runtime\.id/);
});
