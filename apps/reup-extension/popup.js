import { readPage } from "./douyin.js";
import { idbStore } from "./queue-store.js";

// The toolbar popup: the same status and buttons as the panel on the Douyin page, for the tab the
// operator clicked on. The page's panel does the work, so closing the popup stops nothing.

const $ = (id) => document.getElementById(id);

function render(state) {
  if (!state) return;
  $("badge").className = `badge ${state.tone ?? ""}`;
  $("badge").textContent = state.badge;
  $("msg").textContent = state.message;
  $("actions").hidden = false;
  $("send").disabled = !state.send;
  $("download").disabled = !state.save;
  $("retry").hidden = !state.retry;
  $("cancel").hidden = !state.cancel;
  // Only ever Douyin's own address for the video, as the panel worked it out.
  const own = /^https:\/\/www\.douyin\.com\/jingxuan\?modal_id=\d{15,21}$/.test(state.open ?? "");
  $("own").hidden = !own;
  if (own) $("own").href = state.open;
  $("queue-row").hidden = false;
  $("queue").disabled = !state.send;
  $("bar").hidden = state.bar === null || state.bar === undefined;
  if (!$("bar").hidden) $("fill").style.width = `${state.bar}%`;
}

function plain(badge, message) {
  render({ badge, message, send: false, save: false, retry: false, bar: null });
  $("actions").hidden = true;
  $("queue-row").hidden = true;
}

async function main() {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  const { affilioUrl } = await chrome.storage.sync.get("affilioUrl");
  if (!affilioUrl) return plain("Setup", "Open Settings and enter the AFFILIO address first.");
  const page = readPage(tab?.url ?? "");
  if (page.kind === "not_douyin") return plain("—", "Open a Douyin video, then click again.");
  if (page.kind === "not_video") {
    return plain(
      "Unsupported",
      "This Douyin page is not a single video (photo post, live stream or profile).",
    );
  }
  const ask = (message) => chrome.tabs.sendMessage(tab.id, message);
  let answer;
  try {
    answer = await ask({ type: "reup:get" });
  } catch {
    return plain("Reload", "Reload this Douyin page once so AFFILIO Reup can work on it.");
  }
  render(answer?.state ?? { badge: "…", message: "Checking…", send: false, save: false });
  chrome.runtime.onMessage.addListener((message, sender) => {
    if (message.type === "reup:state" && sender.tab?.id === tab.id) render(message.state);
  });
  for (const action of ["send", "download", "retry", "queue", "cancel"]) {
    $(action).addEventListener("click", async () =>
      render((await ask({ type: "reup:run", action }))?.state),
    );
  }
}

$("options").addEventListener("click", () => chrome.runtime.openOptionsPage());
void main();

// ------------------------------------------------------------------------------ the queue
// The service worker owns the queue; this page shows it and passes on the operator's clicks.
// It reads the stored files itself for two things a worker cannot do: a small picture of each
// video, and saving files with Chrome's downloads.

const files = idbStore();
const LABEL = {
  QUEUED: ["Queued", ""],
  TRANSFERRING: ["Sending", "new"],
  COMPLETED: ["Imported", "ok"],
  DUPLICATE: ["Already in AFFILIO", "ok"],
  FAILED: ["Failed", "warn"],
  CANCELLED: ["Cancelled", ""],
};
const ACTIONS = {
  QUEUED: [["Remove", "queue:remove"]],
  TRANSFERRING: [["Cancel", "queue:cancel"]],
  COMPLETED: [["Remove", "queue:remove"]],
  DUPLICATE: [["Remove", "queue:remove"]],
  FAILED: [
    ["Retry", "queue:retry"],
    ["Remove", "queue:remove"],
  ],
  CANCELLED: [
    ["Retry", "queue:retry"],
    ["Remove", "queue:remove"],
  ],
};
const tell = (message) => chrome.runtime.sendMessage(message).then(draw);
const size = (bytes) => (bytes ? `${(bytes / 1048576).toFixed(1)} MB` : "");
const clock = (seconds) =>
  seconds ? `${Math.floor(seconds / 60)}:${String(Math.round(seconds % 60)).padStart(2, "0")}` : "";
const element = (tag, className, text) => {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
};
const pictured = new Set();
let saving = false;
let saveNote = null;

/** A frame and the duration, read once from the stored file and remembered on the entry. */
async function picture(entry) {
  if (pictured.has(entry.id) || entry.thumb || !entry.hasFile) return;
  pictured.add(entry.id);
  const blob = await files.getFile(entry.id).catch(() => null);
  if (!blob) return;
  const video = document.createElement("video");
  const address = URL.createObjectURL(blob);
  video.muted = true;
  video.preload = "auto";
  video.src = address;
  const end = () => URL.revokeObjectURL(address);
  video.addEventListener("error", end, { once: true }); // a codec Chrome cannot show: no picture
  video.addEventListener(
    "loadeddata",
    () => {
      video.currentTime = Math.min(0.5, (video.duration || 1) / 2);
    },
    { once: true },
  );
  video.addEventListener(
    "seeked",
    () => {
      let thumb = null;
      try {
        const canvas = document.createElement("canvas");
        canvas.width = 80;
        canvas.height = 112;
        const scale = Math.max(80 / video.videoWidth, 112 / video.videoHeight);
        const [w, h] = [video.videoWidth * scale, video.videoHeight * scale];
        canvas.getContext("2d").drawImage(video, (80 - w) / 2, (112 - h) / 2, w, h);
        thumb = canvas.toDataURL("image/jpeg", 0.6);
      } catch {
        // no picture
      }
      end();
      void tell({ type: "queue:describe", id: entry.id, thumb, duration: video.duration });
    },
    { once: true },
  );
}

function row(entry, run) {
  const item = element("li", "item");
  const thumb = entry.thumb ? element("img", "thumb") : element("div", "thumb");
  if (entry.thumb) thumb.src = entry.thumb;
  const info = element("div", "info");
  const title = element("div", "title", entry.title || entry.creator || entry.id);
  title.title = `${entry.title ?? ""}\n${entry.url}`;
  info.append(title);
  const adding = entry.phase === "acquiring";
  const [label] = LABEL[entry.status];
  const state = adding
    ? `Getting the file…${entry.done ? ` ${(entry.done / 1048576).toFixed(1)}${entry.total ? ` of ${(entry.total / 1048576).toFixed(1)}` : ""} MB` : ""}`
    : entry.status === "TRANSFERRING" && entry.phase === "processing"
      ? "AFFILIO is checking it…"
      : entry.status === "QUEUED" && run.active
        ? "Waiting"
        : label;
  const facts = [
    entry.title ? entry.creator : null,
    entry.categoryName,
    clock(entry.duration),
    adding ? null : size(entry.size),
  ];
  if (entry.savedAt) facts.push("saved");
  info.append(element("div", "sub", [state, ...facts].filter(Boolean).join(" · ")));
  if (entry.status === "TRANSFERRING" && entry.total) {
    const bar = element("div", "bar");
    const fill = element("div");
    fill.style.width = `${Math.round((entry.done / entry.total) * 100)}%`;
    bar.append(fill);
    info.append(bar);
  }
  if (entry.error) info.append(element("div", "err", entry.error));
  for (const [text, type] of adding ? [["Cancel", "queue:cancel"]] : ACTIONS[entry.status]) {
    if (type === "queue:retry" && !entry.hasFile) {
      const open = element("a", "sub", "Open the video");
      open.href = entry.url;
      open.target = "_blank";
      open.rel = "noreferrer";
      info.append(open, " ");
      continue;
    }
    const button = element("button", "", text);
    button.addEventListener("click", () => tell({ type, id: entry.id }));
    info.append(button);
  }
  item.append(thumb, info);
  return item;
}

function draw(state) {
  if (!state) return;
  const { entries, run, usage } = state;
  const count = (status) => entries.filter((e) => e.status === status).length;
  const waiting = entries.filter((e) => e.status === "QUEUED" && !e.phase).length;
  const sending = count("TRANSFERRING");
  const finished = count("COMPLETED") + count("DUPLICATE");
  $("q-title").textContent = entries.length ? `Queue (${entries.length})` : "Queue";
  $("q-empty").hidden = entries.length > 0;
  $("q-actions").hidden = entries.length === 0;
  $("q-foot").hidden = entries.length === 0;
  $("q-badge").hidden = !run.active;
  $("q-badge").className = "badge new";
  $("q-badge").textContent =
    `Sending ${finished + count("FAILED") + count("CANCELLED") + 1} of ${entries.length}`;
  $("q-send").disabled = run.active || waiting + sending === 0;
  $("q-send").textContent = waiting ? `Send all to AFFILIO (${waiting})` : "Send all to AFFILIO";
  $("q-stop").hidden = !run.active;
  $("q-save").disabled = saving || !entries.some((e) => e.hasFile && !e.savedAt);
  $("q-clear").disabled = finished === 0;
  const note = saveNote ?? run.note;
  $("q-note").hidden = !note;
  $("q-note").textContent = note ?? "";
  const kept = entries.reduce((sum, e) => sum + (e.hasFile ? e.size : 0), 0);
  $("q-usage").textContent = kept
    ? `${size(kept)} kept in the browser${usage ? `, ${size(usage.quota - usage.usage)} free` : ""}`
    : "";
  $("q-list").replaceChildren(...entries.map((entry) => row(entry, run)));
  for (const entry of entries) void picture(entry);
}

/** One finished download per file, so nothing is cut off and nothing is saved twice. */
function saved(id) {
  return new Promise((resolve) => {
    const settle = (state) => {
      if (!state || state === "in_progress") return;
      chrome.downloads.onChanged.removeListener(watch);
      resolve(state === "complete");
    };
    const watch = (delta) => {
      if (delta.id === id) settle(delta.state?.current);
    };
    chrome.downloads.onChanged.addListener(watch);
    // A small file can be done before anyone listens: ask once as well.
    void chrome.downloads.search({ id }).then(([item]) => settle(item?.state));
  });
}

async function saveAll() {
  saving = true;
  saveNote = "Saving…";
  const { entries } = await chrome.runtime.sendMessage({ type: "queue:get" });
  const failed = [];
  let done = 0;
  for (const entry of entries.filter((e) => e.hasFile && !e.savedAt)) {
    const blob = await files.getFile(entry.id).catch(() => null);
    if (!blob) {
      failed.push(entry.title || entry.id);
      continue;
    }
    const address = URL.createObjectURL(blob);
    try {
      const id = await chrome.downloads.download({
        url: address,
        filename: `AFFILIO Reup/${entry.filename}`,
        conflictAction: "uniquify",
      });
      if (await saved(id)) {
        done += 1;
        await tell({ type: "queue:describe", id: entry.id, savedAt: Date.now() });
      } else failed.push(entry.title || entry.id);
    } catch {
      failed.push(entry.title || entry.id);
    } finally {
      URL.revokeObjectURL(address);
    }
  }
  saving = false;
  saveNote = failed.length
    ? `Saved ${done}. Not saved (${failed.length}): ${failed.join("; ").slice(0, 200)}`
    : `Saved ${done} file${done === 1 ? "" : "s"} to Downloads/AFFILIO Reup.`;
  await tell({ type: "queue:get" });
}

/** The category new videos are filed under: the same choice as on the Douyin panel. */
async function showCategory() {
  const select = $("category");
  const options = await chrome.runtime.sendMessage({ type: "reup:categories" }).catch(() => null);
  const list = [
    ["", "None"],
    ...(options?.ai_available ? [["ai", "AI chooses"]] : []),
    ...(options?.categories ?? []).map((c) => [c.id, c.name]),
  ];
  select.replaceChildren(...list.map(([value, label]) => new Option(label, value)));
  $("pick").hidden = list.length < 2;
  const { category } = await chrome.storage.sync.get("category");
  select.value = list.some(([value]) => value === category) ? category : "";
  select.addEventListener("change", () => chrome.storage.sync.set({ category: select.value }));
  // R1E: the Page new videos are for, the same choice as on the Douyin panel.
  const pick = $("page");
  const pages = [
    ["", "AFFILIO chooses"],
    ...(options?.ai_available && (options?.pages ?? []).length ? [["ai", "AI chooses"]] : []),
    ...(options?.pages ?? []).map((p) => [p.id, p.name]),
  ];
  pick.replaceChildren(...pages.map(([value, label]) => new Option(label, value)));
  $("pick-page").hidden = pages.length < 2;
  const { page } = await chrome.storage.sync.get("page");
  pick.value = pages.some(([value]) => value === page) ? page : "";
  pick.addEventListener("change", () => chrome.storage.sync.set({ page: pick.value }));
}

async function showQueue() {
  void showCategory();
  $("q-send").addEventListener("click", () => tell({ type: "queue:send" }));
  $("q-stop").addEventListener("click", () => tell({ type: "queue:stop" }));
  $("q-clear").addEventListener("click", () => tell({ type: "queue:clear" }));
  $("q-save").addEventListener("click", () => void saveAll());
  chrome.runtime.onMessage.addListener((message) => {
    if (message.type === "queue:changed") void tell({ type: "queue:get" });
  });
  await tell({ type: "queue:get" });
}

void showQueue();
