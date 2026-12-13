/**
 * Runs before hydration. Applies the saved theme and sidebar width so the
 * first paint matches the user's preference.
 */
export const THEME_BOOT_SCRIPT = `(function(){
  var root = document.documentElement;
  try {
    var stored = localStorage.getItem("relay-theme");
    var mode = stored === "light" || stored === "dark" || stored === "system" ? stored : "system";
    var prefersDark = window.matchMedia("(prefers-color-scheme: dark)").matches;
    var resolved = mode === "system" ? (prefersDark ? "dark" : "light") : mode;
    root.classList.toggle("dark", resolved === "dark");
    root.setAttribute("data-theme", resolved);
  } catch (e) {}
  try {
    var collapsed = localStorage.getItem("relay-sidebar-collapsed") === "1";
    root.setAttribute("data-sidebar", collapsed ? "collapsed" : "expanded");
  } catch (e) {
    root.setAttribute("data-sidebar", "expanded");
  }
})();`;
