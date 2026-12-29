const status = document.getElementById("status");
const videoBtn = document.getElementById("videoBtn");
const audioBtn = document.getElementById("audioBtn");

function send(url, kind) {
  chrome.runtime.sendMessage({ type: "importVideo", url, kind });
  window.close();
}

chrome.tabs.query({ active: true, currentWindow: true }, ([tab]) => {
  const url = cleanYouTubeUrl(tab?.url || "");
  if (!url) {
    status.className = "err";
    status.textContent = "Open a YouTube video first. Playlist params like &list= are ignored.";
    return;
  }
  status.textContent = url;
  videoBtn.hidden = false;
  audioBtn.hidden = false;
  videoBtn.addEventListener("click", () => send(url, "video"));
  audioBtn.addEventListener("click", () => send(url, "audio"));
});
