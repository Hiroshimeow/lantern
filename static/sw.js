/* Lantern PWA service worker (spec 13.2, REG-PWA-INSTALL).
 *
 * No-stale rules (the whole point):
 *  - Navigations and /api/ are NETWORK-FIRST / network-only. The index
 *    HTML is never served from cache, so a new build (new build stamp,
 *    new ?v= asset URLs) is seen immediately, never pinned by cache.
 *  - Only versioned static assets (/static/...?v=<etag>) and icons are
 *    cache-first: their URL changes when their bytes change.
 *  - User files, previews, downloads and API responses are never cached
 *    (privacy + staleness).
 *  - A new worker activates immediately (skipWaiting + clients.claim)
 *    and deletes every older lantern-pwa-* cache on activate.
 *  - Offline navigation falls back to the static offline shell, which
 *    says so plainly and reopens the last workspace when back online.
 */
"use strict";

const PWA_VERSION = "v1";
const SHELL_CACHE = `lantern-pwa-shell-${PWA_VERSION}`;
const ASSET_CACHE = `lantern-pwa-assets-${PWA_VERSION}`;
const KNOWN_CACHES = [SHELL_CACHE, ASSET_CACHE];
const OFFLINE_URL = "/static/offline.html";
const SHELL_URLS = [
  OFFLINE_URL,
  "/static/manifest.webmanifest",
  "/static/icons/icon-192.png",
  "/static/icons/icon-512.png",
  "/static/icons/icon-maskable-512.png",
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches
      .open(SHELL_CACHE)
      .then((cache) => cache.addAll(SHELL_URLS))
      .then(() => self.skipWaiting())
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) =>
        Promise.all(
          keys
            .filter((key) => key.startsWith("lantern-pwa-") && !KNOWN_CACHES.includes(key))
            .map((key) => caches.delete(key))
        )
      )
      .then(() => self.clients.claim())
  );
});

self.addEventListener("message", (event) => {
  if (event.data && event.data.type === "SKIP_WAITING") self.skipWaiting();
});

function isVersionedAsset(url) {
  return url.pathname.startsWith("/static/") && url.searchParams.has("v");
}

function isIcon(url) {
  return url.pathname.startsWith("/static/icons/");
}

async function cacheFirst(request) {
  const cache = await caches.open(ASSET_CACHE);
  const hit = await cache.match(request);
  if (hit) return hit;
  const response = await fetch(request);
  if (response.ok) cache.put(request, response.clone());
  return response;
}

async function networkFirstShell(request) {
  const cache = await caches.open(SHELL_CACHE);
  try {
    const response = await fetch(request);
    if (response.ok) cache.put(request, response.clone());
    return response;
  } catch (err) {
    const hit = await cache.match(request, { ignoreSearch: true });
    if (hit) return hit;
    throw err;
  }
}

self.addEventListener("fetch", (event) => {
  const request = event.request;
  if (request.method !== "GET") return;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;
  if (request.headers.has("range")) return;

  // API / websocket / user content: network only, never cached.
  if (
    url.pathname.startsWith("/api/") ||
    url.pathname === "/ws" ||
    url.searchParams.has("download")
  ) {
    return;
  }

  if (request.mode === "navigate") {
    event.respondWith(
      fetch(request).catch(async () => {
        const cache = await caches.open(SHELL_CACHE);
        const offline = await cache.match(OFFLINE_URL);
        return offline || Response.error();
      })
    );
    return;
  }

  if (isVersionedAsset(url) || isIcon(url)) {
    event.respondWith(cacheFirst(request));
    return;
  }

  if (
    url.pathname === "/static/manifest.webmanifest" ||
    url.pathname === OFFLINE_URL
  ) {
    event.respondWith(networkFirstShell(request));
    return;
  }

  // Everything else (file previews, thumbnails, unversioned assets):
  // plain network, no cache reads or writes.
});
