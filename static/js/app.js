const songsContainer = document.getElementById("songs");
const audioPlayer = document.getElementById("audioPlayer");
const videoPlayer = document.getElementById("videoPlayer");
const playerBar = document.getElementById("playerBar");
const playerTitle = document.getElementById("playerTitle");
const playerUploader = document.getElementById("playerUploader");
const playerThumbnail = document.getElementById("playerThumbnail");
const libraryTitle = document.getElementById("libraryTitle");
const sheetCountLabel = document.getElementById("sheetCountLabel");
const importPanel = document.getElementById("importPanel");
const downloadForm = document.getElementById("downloadForm");
const urlInput = document.getElementById("urlInput");
const searchInput = document.getElementById("searchInput");
const statsLine = document.getElementById("statsLine");
const sheetSongs = document.getElementById("sheetSongs");
const sheetStorage = document.getElementById("sheetStorage");
const themeSwitch = document.getElementById("themeSwitch");
const playlistBar = document.getElementById("playlistBar");
const localFileInput = document.getElementById("localFileInput");
const localFileBtn = document.getElementById("localFileBtn");
const exportAllBtn = document.getElementById("exportAllBtn");
const exportStatus = document.getElementById("exportStatus");
const exportDownload = document.getElementById("exportDownload");
const exportDialog = document.getElementById("exportDialog");
const exportItems = document.getElementById("exportItems");
const exportSelectAll = document.getElementById("exportSelectAll");
const exportConfirm = document.getElementById("exportConfirm");
const exportPickerStatus = document.getElementById("exportPickerStatus");

function syncExportSelection() {
  const checkboxes = [...exportItems.querySelectorAll("input[type=checkbox]")];
  const selected = checkboxes.filter((item) => item.checked).length;
  exportSelectAll.checked = selected > 0 && selected === checkboxes.length;
  exportSelectAll.indeterminate = selected > 0 && selected < checkboxes.length;
  exportSelectAll.disabled = !checkboxes.length;
  exportConfirm.disabled = selected === 0;
  document.getElementById("exportSelectionCount").textContent = `${selected} selected`;
}

exportSelectAll?.addEventListener("change", () => {
  exportItems.querySelectorAll("input[type=checkbox]").forEach((item) => {
    item.checked = exportSelectAll.checked;
  });
  syncExportSelection();
});
exportItems?.addEventListener("change", syncExportSelection);
document.getElementById("exportClose")?.addEventListener("click", () => exportDialog.close());

exportAllBtn?.addEventListener("click", async () => {
  exportItems.replaceChildren();
  syncExportSelection();
  exportPickerStatus.textContent = "Loading music and videos…";
  exportDialog.showModal();
  try {
    const items = await exportRequest("/api/exports/items");
    if (!exportDialog.open) return;
    for (const item of items) {
      const label = document.createElement("label");
      label.className = "export-item";
      const checkbox = document.createElement("input");
      checkbox.type = "checkbox";
      checkbox.value = item.id;
      const details = document.createElement("span");
      details.textContent = item.title;
      const subtitle = document.createElement("small");
      subtitle.textContent = `${item.media_kind === "video" ? "Video" : "Music"} · ${item.uploader}`;
      details.appendChild(subtitle);
      label.append(checkbox, details);
      exportItems.appendChild(label);
    }
    exportPickerStatus.textContent = items.length ? "" : "Your library is empty.";
    syncExportSelection();
  } catch (error) {
    exportPickerStatus.textContent = error.message;
  }
});

async function exportRequest(url, options) {
  const response = await fetch(url, options);
  if (response.redirected) {
    window.location.href = response.url;
    throw new Error("Please sign in to export your library.");
  }
  const payload = await response.json();
  if (!response.ok) throw new Error(payload.error || "Could not export your library.");
  return payload;
}

async function pollExport(jobId) {
  try {
    const job = await exportRequest(`/api/exports/${encodeURIComponent(jobId)}`);
    exportStatus.textContent = job.message;
    if (job.status === "done" || job.status === "failed") {
      localStorage.removeItem("musiceater-export");
      exportAllBtn.disabled = false;
      if (job.status === "done") {
        exportDownload.href = `/api/exports/${encodeURIComponent(job.id)}/download`;
        exportDownload.hidden = false;
        exportStatus.textContent += " Download available for one hour.";
      }
      return;
    }
    setTimeout(() => pollExport(jobId), 1000);
  } catch (error) {
    exportStatus.textContent = `${error.message} Click Export MP3 to retry.`;
    exportAllBtn.disabled = false;
  }
}

document.getElementById("exportForm")?.addEventListener("submit", async (event) => {
  event.preventDefault();
  const songIds = [...exportItems.querySelectorAll("input:checked")].map((item) => item.value);
  if (!songIds.length || exportConfirm.disabled) return;
  exportConfirm.disabled = true;
  exportAllBtn.disabled = true;
  try {
    const job = await exportRequest("/api/exports", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ song_ids: songIds }),
    });
    exportDialog.close();
    exportDownload.hidden = true;
    exportStatus.textContent = "Preparing selected items for MP3 export…";
    localStorage.setItem("musiceater-export", job.id);
    pollExport(job.id);
  } catch (error) {
    exportPickerStatus.textContent = error.message;
    syncExportSelection();
    exportAllBtn.disabled = false;
  }
});

const pendingExport = localStorage.getItem("musiceater-export");
if (pendingExport && exportAllBtn) {
  exportAllBtn.disabled = true;
  pollExport(pendingExport);
}
const playlistSheet = document.getElementById("playlistSheet");
const playlistBackdrop = document.getElementById("playlistBackdrop");
const playlistSheetList = document.getElementById("playlistSheetList");
const playlistSheetTitle = document.getElementById("playlistSheetTitle");
const newPlaylistForm = document.getElementById("newPlaylistForm");
const newPlaylistName = document.getElementById("newPlaylistName");

let allSongs = [];
let playlists = [];
let selectedPlaylistId = null;
let playlistSong = null;
let queue = [];
let currentIndex = -1;
let shuffle = false;
let repeat = false;
let importPoll = null;
let lastCompletedCount = 0;
let libraryKind = localStorage.getItem("musiceater-library") || "audio";
const queues = { audio: [], video: [] };
const indexes = { audio: -1, video: -1 };
const selectedPlaylists = {
  audio: localStorage.getItem("musiceater-playlist-audio"),
  video: localStorage.getItem("musiceater-playlist-video"),
};

const ACTIVE_STATUSES = new Set(["queued", "listing", "downloading", "processing", "uploading", "retrying"]);

function jobTitle(job) {
  if (job.status === "failed") return "Import failed";
  if (job.status === "cancelled") return "Import stopped";
  if (job.status === "done") return job.failed ? "Imported with errors" : "Import complete";
  if (job.cancel) return "Stopping…";
  if (job.status === "queued") return "Waiting…";
  if (job.status === "retrying") return "Retrying…";
  if (job.status === "listing") return "Finding tracks…";
  if (job.status === "uploading" || job.status === "processing") return "Saving…";
  return "Importing…";
}

function renderJobs(jobs) {
  if (!importPanel) return;
  if (!jobs.length) {
    importPanel.classList.remove("open");
    importPanel.innerHTML = "";
    return;
  }

  importPanel.classList.add("open");
  importPanel.innerHTML = jobs
    .map((job) => {
      const progress = Math.max(0, Math.min(100, Number(job.progress) || 0));
      const counts =
        job.total > 1
          ? `${job.completed || 0}/${job.total} saved${job.failed ? ` · ${job.failed} failed` : ""}`
          : "";
      const statusLine = job.message || "";
      const error = job.errors?.length ? job.errors[job.errors.length - 1].error : "";
      const detail = job.status === "failed" || job.failed ? error || job.message : job.current || job.url;
      return `
        <article class="import-card ${job.status}" data-job-id="${job.id}">
          <div class="import-card-top">
            <div>
              <h2>${jobTitle(job)}</h2>
              <p>${statusLine}${counts ? ` · ${counts}` : ""}</p>
              <p class="${job.status === "failed" || job.failed ? "error-line" : ""}">${detail || ""}</p>
            </div>
            <div class="import-card-actions">
              ${ACTIVE_STATUSES.has(job.status) && !job.cancel
                ? `<button class="stop-btn" type="button" data-stop="${job.id}">Stop</button>`
                : ""}
              <button class="dismiss-btn" type="button" data-dismiss="${job.id}" aria-label="Dismiss">×</button>
            </div>
          </div>
          <div class="progress-track">
            <div class="progress-fill" style="width:${progress}%"></div>
          </div>
        </article>
      `;
    })
    .join("");

  importPanel.querySelectorAll("[data-dismiss]").forEach((button) => {
    button.addEventListener("click", () => dismissJob(button.getAttribute("data-dismiss")));
  });
  importPanel.querySelectorAll("[data-stop]").forEach((button) => {
    button.addEventListener("click", () => stopJob(button.getAttribute("data-stop")));
  });
}

async function loadJobs() {
  const response = await fetch("/api/jobs");
  const contentType = response.headers.get("content-type") || "";
  if (!response.ok || !contentType.includes("application/json")) return [];

  const jobs = await response.json();
  const completed = jobs.reduce((sum, job) => sum + (job.completed || 0), 0);
  if (completed > lastCompletedCount) {
    lastCompletedCount = completed;
    loadPlaylists();
    loadSongs();
    loadStats();
  }
  renderJobs(jobs);

  const active = jobs.some((job) => ACTIVE_STATUSES.has(job.status));
  if (active && !importPoll) {
    importPoll = setInterval(loadJobs, 1000);
  }
  if (!active && importPoll) {
    clearInterval(importPoll);
    importPoll = null;
  }
  return jobs;
}

async function dismissJob(jobId) {
  await fetch(`/api/jobs/${jobId}`, { method: "DELETE" });
  loadJobs();
}

async function stopJob(jobId) {
  await fetch(`/api/jobs/${jobId}/cancel`, { method: "POST" });
  loadJobs();
}

function formatBytes(bytes) {
  const value = Number(bytes) || 0;
  if (value < 1024) return `${value} B`;
  if (value < 1024 ** 2) return `${(value / 1024).toFixed(1)} KB`;
  if (value < 1024 ** 3) return `${(value / 1024 ** 2).toFixed(1)} MB`;
  return `${(value / 1024 ** 3).toFixed(2)} GB`;
}

function formatCount(count) {
  const value = Number(count) || 0;
  const noun = libraryKind === "video" ? "video" : "song";
  return `${value} ${noun}${value === 1 ? "" : "s"}`;
}

function escapeHtml(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function currentPlaylist() {
  return playlists.find((item) => item.id === selectedPlaylistId) || playlists.find((item) => item.is_system);
}

function playlistStorageKey(kind = libraryKind) {
  return `musiceater-playlist-${kind}`;
}

function syncLibraryUI() {
  document.body.classList.toggle("library-video", libraryKind === "video");
  document.querySelectorAll(".segment").forEach((button) => {
    button.classList.toggle("on", button.dataset.kind === libraryKind);
  });
  if (libraryTitle) libraryTitle.textContent = libraryKind === "video" ? "Videos" : "Music";
  if (sheetCountLabel) sheetCountLabel.textContent = libraryKind === "video" ? "Videos added" : "Songs added";
  if (urlInput) {
    urlInput.placeholder =
      libraryKind === "video" ? "Paste a YouTube video URL" : "Paste a YouTube or Spotify link";
  }
  if (localFileInput) {
    localFileInput.accept =
      libraryKind === "video"
        ? "video/*,.mp4,.webm,.mkv,.mov,.m4v"
        : "audio/*,.mp3,.m4a,.aac,.ogg,.opus,.wav,.flac";
  }
  if (localFileBtn) {
    localFileBtn.textContent = libraryKind === "video" ? "Add videos from Finder" : "Add music from Finder";
  }
  queue = queues[libraryKind];
  currentIndex = indexes[libraryKind];
  if (playerBar) {
    playerBar.classList.toggle("video-mode", libraryKind === "video");
    playerBar.classList.toggle("audio-mode", libraryKind === "audio");
  }
  stopInactivePlayer();
}

function stopInactivePlayer() {
  if (libraryKind === "video") {
    audioPlayer?.pause();
    audioPlayer?.removeAttribute("src");
  } else {
    videoPlayer?.pause();
    videoPlayer?.removeAttribute("src");
  }
}

function activePlayer() {
  return libraryKind === "video" ? videoPlayer : audioPlayer;
}

function setLibrary(kind) {
  if (kind !== "audio" && kind !== "video") return;
  indexes[libraryKind] = currentIndex;
  queues[libraryKind] = queue;
  libraryKind = kind;
  localStorage.setItem("musiceater-library", kind);
  queue = queues[kind] || [];
  currentIndex = indexes[kind] ?? -1;
  syncLibraryUI();
  loadPlaylists().then(() => {
    loadSongs();
    loadStats();
  });
  renderQueue();
}

function syncThemeSwitch() {
  if (!themeSwitch) return;
  themeSwitch.classList.toggle("on", getTheme() === "dark");
}

async function loadStats() {
  const response = await fetch(`/api/stats?kind=${libraryKind}`);
  const contentType = response.headers.get("content-type") || "";
  if (!response.ok || !contentType.includes("application/json")) return;

  const stats = await response.json();
  const songsLabel = formatCount(stats.songs_added);
  const storageLabel = formatBytes(stats.storage_bytes);

  if (statsLine) statsLine.textContent = `${songsLabel} · ${storageLabel} used`;
  if (sheetSongs) sheetSongs.textContent = songsLabel;
  if (sheetStorage) sheetStorage.textContent = storageLabel;
}

async function loadPlaylists() {
  const response = await fetch(`/api/playlists?kind=${libraryKind}`);
  const contentType = response.headers.get("content-type") || "";
  if (!response.ok || !contentType.includes("application/json")) return [];
  playlists = await response.json();
  const stored = selectedPlaylists[libraryKind];
  const match = playlists.find((item) => item.id === stored) || playlists.find((item) => item.is_system);
  selectedPlaylistId = match ? match.id : null;
  selectedPlaylists[libraryKind] = selectedPlaylistId;
  if (selectedPlaylistId) localStorage.setItem(playlistStorageKey(), selectedPlaylistId);
  renderPlaylistBar();
  return playlists;
}

function renderPlaylistBar() {
  if (!playlistBar) return;
  playlistBar.innerHTML = playlists
    .map((playlist) => {
      const on = playlist.id === selectedPlaylistId ? "on" : "";
      const count = Number(playlist.count) || 0;
      const remove = playlist.is_system
        ? ""
        : `<button class="chip-x" type="button" data-delete-playlist="${playlist.id}" aria-label="Delete playlist">×</button>`;
      return `<span class="playlist-chip ${on}"><button type="button" data-playlist="${playlist.id}">${escapeHtml(playlist.name)} · ${count}</button>${remove}</span>`;
    })
    .join("");
  playlistBar.insertAdjacentHTML(
    "beforeend",
    `<button class="playlist-chip" type="button" data-new-playlist="1">+ New</button>`,
  );
  playlistBar.querySelectorAll("[data-playlist]").forEach((button) => {
    button.addEventListener("click", (event) => {
      if (event.target.closest("[data-delete-playlist]")) return;
      selectPlaylist(button.getAttribute("data-playlist"));
    });
  });
  playlistBar.querySelectorAll("[data-delete-playlist]").forEach((button) => {
    button.addEventListener("click", (event) => {
      event.stopPropagation();
      deletePlaylist(button.getAttribute("data-delete-playlist"));
    });
  });
  playlistBar.querySelector("[data-new-playlist]")?.addEventListener("click", () => openPlaylistSheet(null));
}

function selectPlaylist(playlistId) {
  selectedPlaylistId = playlistId;
  selectedPlaylists[libraryKind] = playlistId;
  localStorage.setItem(playlistStorageKey(), playlistId);
  renderPlaylistBar();
  loadSongs();
}

async function loadSongs() {
  const playlistQuery = selectedPlaylistId ? `&playlist_id=${encodeURIComponent(selectedPlaylistId)}` : "";
  const response = await fetch(`/api/songs?kind=${libraryKind}${playlistQuery}`);
  const contentType = response.headers.get("content-type") || "";
  if (!response.ok || !contentType.includes("application/json")) {
    window.location.href = "/login";
    return;
  }

  allSongs = await response.json();
  renderSongs(allSongs);
}

function renderSongs(songs) {
  songsContainer.innerHTML = "";

  if (!songs.length) {
    const empty = document.createElement("div");
    empty.className = "empty-state";
    const viewingAll = !currentPlaylist() || currentPlaylist().is_system;
    empty.textContent = viewingAll
      ? libraryKind === "video"
        ? "No videos yet. Import from YouTube or add files from Finder."
        : "Your library is empty. Import from YouTube or add files from Finder."
      : "This playlist is empty. Add items from All, or import while this playlist is selected.";
    songsContainer.appendChild(empty);
    return;
  }

  const list = document.createElement("div");
  list.className = "song-list";

  songs.forEach((song) => {
    const div = document.createElement("div");
    div.className = "song-row";
    const payload = JSON.stringify(song).replace(/"/g, "&quot;");

    div.innerHTML = `
      <img src="${song.thumbnail_url || ""}" alt="">
      <div class="song-meta">
        <h2>${song.title || "Untitled"}</h2>
        <p>${song.uploader || "Unknown"}</p>
      </div>
      <div class="row-actions">
        <button class="ghost-btn" type="button" data-action="next" data-song="${payload}">Play Next</button>
        <button class="ghost-btn" type="button" data-action="queue" data-song="${payload}">Add</button>
        <button class="ghost-btn" type="button" data-action="playlist" data-song="${payload}">Playlist</button>
        <button class="ghost-btn danger" type="button" data-action="delete" data-id="${song.id}">Remove</button>
      </div>
    `;

    div.querySelectorAll("button").forEach((button) => {
      button.addEventListener("click", (event) => {
        event.stopPropagation();
        if (button.dataset.action === "delete") {
          deleteItem(button.dataset.id);
          return;
        }
        const selected = JSON.parse(button.getAttribute("data-song"));
        if (button.dataset.action === "next") playNext(selected);
        if (button.dataset.action === "queue") addToQueue(selected);
        if (button.dataset.action === "playlist") openPlaylistSheet(selected);
      });
    });

    div.addEventListener("click", () => {
      queue = [...allSongs];
      currentIndex = queue.findIndex((item) => item.id === song.id);
      playCurrent();
      renderQueue();
    });

    list.appendChild(div);
  });

  songsContainer.appendChild(list);
}

searchInput.addEventListener("input", () => {
  const value = searchInput.value.toLowerCase();
  const filtered = allSongs.filter((song) => {
    return (
      (song.title || "").toLowerCase().includes(value) ||
      (song.uploader || "").toLowerCase().includes(value)
    );
  });
  renderSongs(filtered);
});

async function startImport(url, kind = libraryKind) {
  if (!url) return;
  const formData = new FormData();
  formData.append("url", url);
  formData.append("kind", kind);
  if (kind === libraryKind && currentPlaylist() && !currentPlaylist().is_system) {
    formData.append("playlist_id", currentPlaylist().id);
  }

  const response = await fetch("/download", {
    method: "POST",
    body: formData,
    headers: { Accept: "application/json" },
  });

  if (response.redirected) {
    window.location.href = response.url;
    return;
  }

  if (!response.ok) {
    const payload = await response.json().catch(() => ({}));
    window.alert(payload.error || "Could not import this link.");
    return;
  }

  if (urlInput) urlInput.value = "";
  await loadJobs();
}

downloadForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  await startImport(urlInput.value, libraryKind);
});

async function importFromQuery() {
  const params = new URLSearchParams(window.location.search);
  const importUrl = params.get("import");
  if (!importUrl) return;
  const kind = params.get("kind") === "audio" ? "audio" : "video";
  history.replaceState({}, "", window.location.pathname);
  if (kind !== libraryKind) {
    libraryKind = kind;
    localStorage.setItem("musiceater-library", kind);
    syncLibraryUI();
  }
  await startImport(importUrl, kind);
}

async function uploadLocalFiles(fileList) {
  const files = [...fileList];
  if (!files.length) return;
  const formData = new FormData();
  formData.append("kind", libraryKind);
  if (currentPlaylist() && !currentPlaylist().is_system) {
    formData.append("playlist_id", currentPlaylist().id);
  }
  files.forEach((file) => formData.append("files", file, file.name));
  if (localFileBtn) localFileBtn.disabled = true;
  const response = await fetch("/api/local-import", {
    method: "POST",
    body: formData,
    headers: { Accept: "application/json" },
  });
  const payload = await response.json().catch(() => ({}));
  if (localFileBtn) localFileBtn.disabled = false;
  if (localFileInput) localFileInput.value = "";
  if (!response.ok) {
    window.alert(payload.error || "Could not import those files");
    return;
  }
  await loadJobs();
}

if (localFileBtn && localFileInput) {
  localFileBtn.addEventListener("click", () => localFileInput.click());
  localFileInput.addEventListener("change", () => uploadLocalFiles(localFileInput.files || []));
}

function playCurrent() {
  const song = queue[currentIndex];
  if (!song) return;

  stopInactivePlayer();
  const media = activePlayer();
  media.src = `/api/stream/${song.id}`;
  media.play();
  playerTitle.innerText = song.title;
  playerUploader.innerText = song.uploader || "-";
  playerThumbnail.src = song.thumbnail_url || "/static/img/icon.png";
  renderQueue();
}

function openPlaylistSheet(song) {
  playlistSong = song || null;
  if (playlistSheetTitle) {
    playlistSheetTitle.textContent = playlistSong ? "Add to playlist" : "Playlists";
  }
  renderPlaylistSheet();
  playlistBackdrop?.classList.add("open");
  playlistSheet?.classList.add("open");
  newPlaylistName?.focus();
}

function closePlaylistSheet() {
  playlistBackdrop?.classList.remove("open");
  playlistSheet?.classList.remove("open");
  playlistSong = null;
}

function renderPlaylistSheet() {
  if (!playlistSheetList) return;
  const custom = playlists.filter((item) => !item.is_system);
  if (!custom.length && !playlistSong) {
    playlistSheetList.innerHTML = `<div class="sheet-row"><span>Create a playlist to organize this library.</span></div>`;
    return;
  }
  playlistSheetList.innerHTML = custom
    .map((playlist) => {
      const checked = playlistSong?.playlist_ids?.includes(playlist.id);
      const label = playlistSong ? (checked ? "Added" : "Add") : "Open";
      return `
        <div class="sheet-row">
          <button class="playlist-check" type="button" data-toggle-playlist="${playlist.id}">
            <span>${escapeHtml(playlist.name)}</span>
            <span>${label}</span>
          </button>
        </div>
      `;
    })
    .join("");
  playlistSheetList.querySelectorAll("[data-toggle-playlist]").forEach((button) => {
    button.addEventListener("click", () => toggleSongPlaylist(button.getAttribute("data-toggle-playlist")));
  });
}

async function toggleSongPlaylist(playlistId) {
  if (!playlistSong) {
    closePlaylistSheet();
    selectPlaylist(playlistId);
    return;
  }
  const already = playlistSong.playlist_ids?.includes(playlistId);
  if (already) {
    await fetch(`/api/playlists/${playlistId}/items/${playlistSong.id}`, { method: "DELETE" });
  } else {
    await fetch(`/api/playlists/${playlistId}/items`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ song_id: playlistSong.id }),
    });
  }
  await loadPlaylists();
  await loadSongs();
  playlistSong = allSongs.find((item) => item.id === playlistSong.id) || playlistSong;
  if (already && playlistSong.playlist_ids) {
    playlistSong.playlist_ids = playlistSong.playlist_ids.filter((id) => id !== playlistId);
  } else if (playlistSong.playlist_ids && !playlistSong.playlist_ids.includes(playlistId)) {
    playlistSong.playlist_ids.push(playlistId);
  }
  renderPlaylistSheet();
}

async function createPlaylist(name) {
  const response = await fetch("/api/playlists", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name, kind: libraryKind }),
  });
  const playlist = await response.json().catch(() => ({}));
  if (!response.ok) {
    window.alert(playlist.error || "Could not create playlist");
    return null;
  }
  await loadPlaylists();
  return playlist;
}

async function deletePlaylist(playlistId) {
  if (!window.confirm("Delete this playlist? Items stay in All.")) return;
  const response = await fetch(`/api/playlists/${playlistId}`, { method: "DELETE" });
  if (!response.ok) return;
  if (selectedPlaylistId === playlistId) {
    const all = playlists.find((item) => item.is_system);
    selectedPlaylistId = all ? all.id : null;
    selectedPlaylists[libraryKind] = selectedPlaylistId;
    if (selectedPlaylistId) localStorage.setItem(playlistStorageKey(), selectedPlaylistId);
  }
  await loadPlaylists();
  loadSongs();
}

async function deleteItem(id) {
  const playlist = currentPlaylist();
  const label = libraryKind === "video" ? "video" : "song";
  if (playlist && !playlist.is_system) {
    if (!window.confirm(`Remove this ${label} from ${playlist.name}?`)) return;
    const response = await fetch(`/api/playlists/${playlist.id}/items/${id}`, { method: "DELETE" });
    if (!response.ok) return;
    loadPlaylists();
    loadSongs();
    loadStats();
    return;
  }
  if (!window.confirm(`Remove this ${label} from your library?`)) return;

  const response = await fetch(`/api/songs/${id}`, { method: "DELETE" });
  if (!response.ok) return;

  if (queue[currentIndex]?.id === id) {
    activePlayer().pause();
    activePlayer().removeAttribute("src");
    playerTitle.innerText = "Not Playing";
  }
  queue = queue.filter((item) => item.id !== id);
  queues[libraryKind] = queue;
  if (currentIndex >= queue.length) currentIndex = queue.length - 1;
  indexes[libraryKind] = currentIndex;
  loadPlaylists();
  loadSongs();
  loadStats();
  renderQueue();
}

function renderQueue() {
  const list = document.getElementById("queueList");
  list.innerHTML = "";

  queue.forEach((song, index) => {
    const div = document.createElement("div");
    div.className = "queue-item" + (index === currentIndex ? " active" : "");
    div.draggable = true;
    div.innerHTML = `
      <div class="truncate">${index === currentIndex ? "▶ " : ""}${song.title}</div>
      <div class="row-actions">
        <button class="ghost-btn" type="button">Play</button>
        <button class="ghost-btn" type="button">Remove</button>
      </div>
    `;

    const [playButton, removeButton] = div.querySelectorAll("button");
    playButton.onclick = () => playNow(index);
    removeButton.onclick = () => removeFromQueue(index);

    div.ondragstart = (event) => event.dataTransfer.setData("index", index);
    div.ondragover = (event) => event.preventDefault();
    div.ondrop = (event) => {
      const from = Number(event.dataTransfer.getData("index"));
      const moved = queue.splice(from, 1)[0];
      queue.splice(index, 0, moved);
      renderQueue();
    };

    list.appendChild(div);
  });
}

function playNow(index) {
  currentIndex = index;
  playCurrent();
}

function removeFromQueue(index) {
  queue.splice(index, 1);
  if (currentIndex >= queue.length) currentIndex = queue.length - 1;
  renderQueue();
}

function playNext(song) {
  if (currentIndex === -1) {
    queue = [song];
    currentIndex = 0;
  } else {
    queue.splice(currentIndex + 1, 0, song);
  }
  renderQueue();
}

function addToQueue(song) {
  queue.push(song);
  renderQueue();
}

function toggleShuffle() {
  shuffle = !shuffle;
}

function toggleRepeat() {
  repeat = !repeat;
}

function toggleQueue() {
  document.getElementById("queuePanel").classList.toggle("open");
}

function toggleSettings(open) {
  const backdrop = document.getElementById("settingsBackdrop");
  const sheet = document.getElementById("settingsSheet");
  const shouldOpen = open ?? !sheet.classList.contains("open");
  backdrop.classList.toggle("open", shouldOpen);
  sheet.classList.toggle("open", shouldOpen);
}

function onMediaEnded() {
  if (repeat) {
    playCurrent();
    return;
  }
  if (shuffle) {
    currentIndex = Math.floor(Math.random() * queue.length);
    playCurrent();
    return;
  }
  if (currentIndex < queue.length - 1) {
    currentIndex += 1;
    playCurrent();
  }
}

audioPlayer?.addEventListener("ended", onMediaEnded);
videoPlayer?.addEventListener("ended", onMediaEnded);

document.querySelectorAll(".segment").forEach((button) => {
  button.addEventListener("click", () => setLibrary(button.dataset.kind));
});

if (themeSwitch) {
  themeSwitch.addEventListener("click", () => {
    toggleTheme();
    syncThemeSwitch();
  });
}

window.addEventListener("themechange", syncThemeSwitch);
syncThemeSwitch();

if (newPlaylistForm) {
  newPlaylistForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    const name = (newPlaylistName.value || "").trim();
    if (!name) return;
    const playlist = await createPlaylist(name);
    newPlaylistName.value = "";
    if (!playlist) return;
    if (playlistSong) {
      await fetch(`/api/playlists/${playlist.id}/items`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ song_id: playlistSong.id }),
      });
      await loadPlaylists();
      await loadSongs();
      playlistSong = allSongs.find((item) => item.id === playlistSong.id) || playlistSong;
      renderPlaylistSheet();
    } else {
      closePlaylistSheet();
      selectPlaylist(playlist.id);
    }
  });
}

setInterval(() => {
  loadPlaylists();
  loadSongs();
  loadStats();
}, 5000);

syncLibraryUI();
loadPlaylists().then(() => {
  loadSongs();
  loadStats();
});
loadJobs().then(() => importFromQuery());

window.deleteItem = deleteItem;
window.setLibrary = setLibrary;

window.playNow = playNow;
window.removeFromQueue = removeFromQueue;
window.playNext = playNext;
window.addToQueue = addToQueue;
window.toggleShuffle = toggleShuffle;
window.toggleRepeat = toggleRepeat;
window.toggleQueue = toggleQueue;
window.toggleSettings = toggleSettings;
window.closePlaylistSheet = closePlaylistSheet;
