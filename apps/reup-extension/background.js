import { affilioTarget, readPage } from "./douyin.js";

// One click on a Douyin video: AFFILIO opens with that video, checks it and takes the file.
// The extension holds no AFFILIO credentials and reads nothing but the clicked tab's address.

const HINTS = {
  not_video: "This Douyin page is not a single video (photo post, live stream or profile).",
  not_douyin: "Open a Douyin video page, then click again.",
};

async function hint(tabId, kind) {
  await chrome.action.setBadgeBackgroundColor({ tabId, color: "#b42318" });
  await chrome.action.setBadgeText({ tabId, text: "!" });
  await chrome.action.setTitle({ tabId, title: HINTS[kind] });
  setTimeout(() => {
    chrome.action.setBadgeText({ tabId, text: "" });
    chrome.action.setTitle({ tabId, title: "Send to AFFILIO" });
  }, 6000);
}

export async function send(tab) {
  const { affilioUrl } = await chrome.storage.sync.get("affilioUrl");
  if (!affilioUrl) {
    await chrome.runtime.openOptionsPage();
    return "setup";
  }
  const page = readPage(tab.url ?? "");
  if (page.kind !== "video") {
    await hint(tab.id, page.kind);
    return page.kind;
  }
  await chrome.tabs.create({ url: affilioTarget(affilioUrl, page.id), index: tab.index + 1 });
  return "sent";
}

chrome.action.onClicked.addListener((tab) => void send(tab));
