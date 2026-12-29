(function applyThemeEarly() {
  const saved = localStorage.getItem("musiceater-theme");
  const theme =
    saved ||
    (window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
  document.documentElement.setAttribute("data-theme", theme);
})();

function getTheme() {
  return document.documentElement.getAttribute("data-theme") === "dark"
    ? "dark"
    : "light";
}

function setTheme(theme) {
  document.documentElement.setAttribute("data-theme", theme);
  localStorage.setItem("musiceater-theme", theme);
  window.dispatchEvent(new CustomEvent("themechange", { detail: theme }));
}

function toggleTheme() {
  setTheme(getTheme() === "dark" ? "light" : "dark");
}

window.getTheme = getTheme;
window.setTheme = setTheme;
window.toggleTheme = toggleTheme;
