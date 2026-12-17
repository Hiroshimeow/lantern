/* Lantern PWA client (spec 13.2): registration, install prompt,
 * offline/online banner, update notice, last-workspace restore.
 * No workspace list here (that is the workspace slice); this only
 * remembers the last path on this origin so an installed launch
 * reopens where the user left off instead of asking for an IP/path.
 */
(function () {
  "use strict";
  var LAST_PATH_KEY = "lantern-pwa-last-path";
  var INSTALL_DISMISSED_KEY = "lantern-pwa-install-dismissed-at";
  var DISMISS_MS = 7 * 24 * 3600 * 1000;

  function isStandalone() {
    return (
      window.matchMedia("(display-mode: standalone)").matches ||
      window.navigator.standalone === true
    );
  }
  if (isStandalone()) document.documentElement.classList.add("pwa-standalone");

  /* --- last workspace path ------------------------------------------- */
  function rememberPath() {
    try {
      var path = location.pathname || "/";
      if (path.startsWith("/static/") || path.startsWith("/api/")) return;
      localStorage.setItem(LAST_PATH_KEY, path);
    } catch (e) { /* private mode: restore is best-effort */ }
  }
  function restoreLastPathOnLaunch() {
    try {
      var params = new URLSearchParams(location.search);
      if (params.get("source") !== "pwa") return false;
      if (sessionStorage.getItem("lantern-pwa-restored")) return false;
      sessionStorage.setItem("lantern-pwa-restored", "1");
      var last = localStorage.getItem(LAST_PATH_KEY);
      if (last && last !== "/" && last !== location.pathname) {
        location.replace(last);
        return true;
      }
    } catch (e) { /* ignore */ }
    return false;
  }
  if (!restoreLastPathOnLaunch()) rememberPath();
  var seenPath = location.pathname;
  setInterval(function () {
    if (location.pathname !== seenPath) {
      seenPath = location.pathname;
      rememberPath();
    }
  }, 1000);
  window.addEventListener("pagehide", rememberPath);

  /* --- banner --------------------------------------------------------- */
  var banner = null;
  function showBanner(id, text, actionLabel, onAction) {
    hideBanner();
    banner = document.createElement("div");
    banner.id = id;
    banner.className = "pwa-banner";
    banner.setAttribute("role", "status");
    var span = document.createElement("span");
    span.className = "pwa-banner-text";
    span.textContent = text;
    banner.appendChild(span);
    if (actionLabel) {
      var btn = document.createElement("button");
      btn.type = "button";
      btn.className = "pwa-banner-action";
      btn.textContent = actionLabel;
      btn.addEventListener("click", onAction);
      banner.appendChild(btn);
    }
    var close = document.createElement("button");
    close.type = "button";
    close.className = "pwa-banner-close";
    close.setAttribute("aria-label", "Dismiss");
    close.textContent = "✕";
    close.addEventListener("click", hideBanner);
    banner.appendChild(close);
    document.body.appendChild(banner);
    return banner;
  }
  function hideBanner() {
    if (banner) { banner.remove(); banner = null; }
  }

  /* --- offline / online ---------------------------------------------- */
  function reflectOnline() {
    if (navigator.onLine) {
      if (banner && banner.id === "pwaOfflineBanner") hideBanner();
    } else {
      showBanner("pwaOfflineBanner",
        "Offline — Lantern cannot reach this host. Changes are not saved until you reconnect.",
        null, null);
    }
  }
  window.addEventListener("offline", reflectOnline);
  window.addEventListener("online", reflectOnline);
  if (!navigator.onLine) reflectOnline();

  /* --- install prompt ------------------------------------------------- */
  var deferredInstall = null;
  window.addEventListener("beforeinstallprompt", function (event) {
    event.preventDefault();
    deferredInstall = event;
    if (isStandalone()) return;
    try {
      var dismissed = Number(localStorage.getItem(INSTALL_DISMISSED_KEY) || 0);
      if (dismissed && Date.now() - dismissed < DISMISS_MS) return;
    } catch (e) { /* ignore */ }
    var el = showBanner("pwaInstallBanner",
      "Install Lantern as an app on this device?",
      "Install",
      function () {
        hideBanner();
        if (!deferredInstall) return;
        deferredInstall.prompt();
        deferredInstall.userChoice.then(function () { deferredInstall = null; });
      });
    var close = el.querySelector(".pwa-banner-close");
    if (close) close.addEventListener("click", function () {
      try { localStorage.setItem(INSTALL_DISMISSED_KEY, String(Date.now())); } catch (e) {}
    });
  });
  window.addEventListener("appinstalled", function () {
    deferredInstall = null;
    if (banner && banner.id === "pwaInstallBanner") hideBanner();
  });

  /* --- service worker ------------------------------------------------- */
  if ("serviceWorker" in navigator &&
      (location.protocol === "https:" ||
       location.hostname === "localhost" ||
       location.hostname === "127.0.0.1")) {
    var hadController = Boolean(navigator.serviceWorker.controller);
    navigator.serviceWorker.addEventListener("controllerchange", function () {
      if (!hadController) { hadController = true; return; }
      showBanner("pwaUpdateBanner",
        "Lantern was updated in the background.",
        "Reload",
        function () { location.reload(); });
    });
    window.addEventListener("load", function () {
      navigator.serviceWorker
        .register("/static/sw.js", { scope: "/", updateViaCache: "none" })
        .then(function (registration) {
          window.__lanternPwaRegistration = registration;
          registration.update().catch(function () {});
        })
        .catch(function () { /* PWA is progressive enhancement */ });
    });
  }
})();
