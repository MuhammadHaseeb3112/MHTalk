/*
 * Applies the saved light/dark theme before anything paints (no flash).
 * A separate file, not an inline <script>, so the Content-Security-Policy
 * can forbid inline scripts entirely.
 */
(function () {
  var pref = "system";
  try { pref = localStorage.getItem("mhtalk_theme") || "system"; } catch (e) { /* private mode */ }
  var light = pref === "light" || (pref !== "dark" && window.matchMedia && window.matchMedia("(prefers-color-scheme: light)").matches);
  var theme = light ? "light" : "dark";
  document.documentElement.setAttribute("data-theme", theme);
  document.documentElement.style.colorScheme = theme;
  var meta = document.createElement("meta");
  meta.name = "theme-color";
  meta.content = light ? "#f0f2f5" : "#161717";
  document.head.appendChild(meta);
})();
