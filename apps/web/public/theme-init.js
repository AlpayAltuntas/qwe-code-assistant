// Runs before first paint so an explicit light/dark choice applies
// immediately — no flash of the wrong theme while React mounts. A file rather
// than an inline script because the CSP doesn't allow inline scripts.
(function () {
  var stored = localStorage.getItem("theme");
  if (stored === "light" || stored === "dark") document.documentElement.dataset.theme = stored;
})();
