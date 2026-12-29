const input = document.getElementById("appUrl");
const saved = document.getElementById("saved");

chrome.storage.sync.get({ appUrl: "http://localhost:8080" }, ({ appUrl }) => {
  input.value = appUrl;
});

document.getElementById("save").addEventListener("click", () => {
  const appUrl = (input.value || "http://localhost:8080").replace(/\/$/, "");
  chrome.storage.sync.set({ appUrl }, () => {
    saved.hidden = false;
    setTimeout(() => {
      saved.hidden = true;
    }, 1200);
  });
});
