import { readPage } from "./douyin.js";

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
  $("bar").hidden = state.bar === null || state.bar === undefined;
  if (!$("bar").hidden) $("fill").style.width = `${state.bar}%`;
}

function plain(badge, message) {
  render({ badge, message, send: false, save: false, retry: false, bar: null });
  $("actions").hidden = true;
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
  for (const action of ["send", "download", "retry"]) {
    $(action).addEventListener("click", async () =>
      render((await ask({ type: "reup:run", action }))?.state),
    );
  }
}

$("options").addEventListener("click", () => chrome.runtime.openOptionsPage());
void main();
