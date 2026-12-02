import { normalizeBase } from "./douyin.js";

const input = document.getElementById("address");
const status = document.getElementById("status");

chrome.storage.sync.get("affilioUrl").then(({ affilioUrl }) => {
  if (affilioUrl) input.value = affilioUrl;
});

document.getElementById("save").addEventListener("click", async () => {
  const base = normalizeBase(input.value);
  if (!base) {
    status.textContent =
      "Enter the address you open AFFILIO with, e.g. https://affilio.example.com";
    return;
  }
  await chrome.storage.sync.set({ affilioUrl: base });
  input.value = base;
  status.textContent = "Saved. Open a Douyin video and click the AFFILIO button.";
});
