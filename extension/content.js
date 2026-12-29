function currentWatchUrl() {
  return cleanYouTubeUrl(window.location.href);
}

function sendToApp(kind) {
  const url = currentWatchUrl();
  if (!url) return;
  chrome.runtime.sendMessage({ type: "importVideo", url, kind });
}

function mountButton() {
  const url = currentWatchUrl();
  const existing = document.getElementById("musiceater-bar");
  if (!url) {
    existing?.remove();
    return;
  }
  if (existing) return;

  const host =
    document.querySelector("ytd-watch-metadata #actions") ||
    document.querySelector("#actions.ytd-watch-metadata") ||
    document.querySelector("#top-level-buttons-computed") ||
    document.querySelector("ytd-reel-player-overlay-renderer") ||
    document.querySelector("#owner");
  if (!host) return;

  const bar = document.createElement("div");
  bar.id = "musiceater-bar";
  bar.innerHTML = `
    <button type="button" class="musiceater-btn" data-kind="video">Save video</button>
    <button type="button" class="musiceater-btn secondary" data-kind="audio">Save audio</button>
  `;
  bar.querySelectorAll("button").forEach((button) => {
    button.addEventListener("click", (event) => {
      event.preventDefault();
      event.stopPropagation();
      sendToApp(button.dataset.kind);
    });
  });

  if (host.id === "owner" || host.tagName === "YTD-REEL-PLAYER-OVERLAY-RENDERER") {
    host.prepend(bar);
  } else {
    host.appendChild(bar);
  }
}

document.addEventListener("yt-navigate-finish", () => {
  document.getElementById("musiceater-bar")?.remove();
  mountButton();
});

const observer = new MutationObserver(() => mountButton());
observer.observe(document.documentElement, { childList: true, subtree: true });
mountButton();
