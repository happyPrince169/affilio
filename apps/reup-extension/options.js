import { normalizeBase } from "./douyin.js";
import { createApi } from "./importer.js";

const input = document.getElementById("address");
const status = document.getElementById("status");
const choice = document.getElementById("workspace");

async function showConnection(base) {
  const allowed = await chrome.permissions.contains({ origins: [`${base}/*`] });
  if (!allowed) {
    status.textContent = "Press Save and allow, then accept Chrome's question.";
    return;
  }
  const api = createApi(base);
  try {
    const me = await api("/auth/me");
    const list = await api("/studio/workspaces");
    const { workspaceId } = await chrome.storage.sync.get("workspaceId");
    choice.replaceChildren(
      ...list.map((w) => new Option(w.name, w.id, false, w.id === workspaceId)),
    );
    document.getElementById("workspaces").hidden = list.length < 2;
    status.textContent = `Connected as ${me.email}. Open a Douyin video to import it.`;
  } catch (error) {
    status.textContent =
      error.kind === "affilio_login"
        ? `Allowed. Now sign in at ${base} in this browser.`
        : error.message;
  }
}

chrome.storage.sync.get("affilioUrl").then(({ affilioUrl }) => {
  if (!affilioUrl) return;
  input.value = affilioUrl;
  void showConnection(affilioUrl);
});

document.getElementById("save").addEventListener("click", async () => {
  const base = normalizeBase(input.value);
  if (!base) {
    status.textContent = "Enter the address you open AFFILIO with, e.g. http://localhost:3100";
    return;
  }
  // Must run inside the click: Chrome only asks during a user gesture.
  const granted = await chrome.permissions.request({ origins: [`${base}/*`] });
  await chrome.storage.sync.set({ affilioUrl: base });
  input.value = base;
  if (!granted) {
    status.textContent = "Without this permission the panel cannot send videos to AFFILIO.";
    return;
  }
  await showConnection(base);
});

choice.addEventListener("change", () => chrome.storage.sync.set({ workspaceId: choice.value }));
