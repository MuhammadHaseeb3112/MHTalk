/* Offline page: theme + retry (a file, not inline, for the CSP). */
(function () {
  var pref = "system";
  try { pref = localStorage.getItem("mhtalk_theme") || "system"; } catch (e) { /* ignore */ }
  var light = pref === "light" || (pref !== "dark" && window.matchMedia && window.matchMedia("(prefers-color-scheme: light)").matches);
  document.documentElement.setAttribute("data-theme", light ? "light" : "dark");
  window.addEventListener("online", function () { location.reload(); });
  document.addEventListener("DOMContentLoaded", function () {
    var button = document.getElementById("retry");
    if (button) button.addEventListener("click", function () { location.reload(); });
  });
})();
