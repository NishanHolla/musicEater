importScripts("url.js");

const YOUTUBE_PATTERNS = [
  "https://www.youtube.com/*",
  "https://m.youtube.com/*",
  "https://music.youtube.com/*",
  "https://youtu.be/*",
];

chrome.runtime.onInstalled.addListener(() => {
  chrome.contextMenus.removeAll(() => {
    chrome.contextMenus.create({
      id: "musiceater-video",
      title: "Save video to musicEater",
      contexts: ["page", "link", "video"],
      documentUrlPatterns: YOUTUBE_PATTERNS,
    });
    chrome.contextMenus.create({
      id: "musiceater-audio",
      title: "Save audio to musicEater",
      contexts: ["page", "link", "video"],
      documentUrlPatterns: YOUTUBE_PATTERNS,
    });
  });
});

function openImport(videoUrl, kind) {
  const clean = cleanYouTubeUrl(videoUrl);
  if (!clean) return;
  chrome.storage.sync.get({ appUrl: "http://localhost:8080" }, ({ appUrl }) => {
    const dest = `${String(appUrl).replace(/\/$/, "")}/?import=${encodeURIComponent(clean)}&kind=${kind}`;
    chrome.tabs.create({ url: dest });
  });
}

chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
  if (message?.type === "importVideo") {
    openImport(message.url, message.kind || "video");
    sendResponse({ ok: true });
  }
  return false;
});

chrome.contextMenus.onClicked.addListener((info, tab) => {
  const kind = info.menuItemId === "musiceater-audio" ? "audio" : "video";
  const raw = info.linkUrl || info.pageUrl || tab?.url || "";
  openImport(raw, kind);
});
