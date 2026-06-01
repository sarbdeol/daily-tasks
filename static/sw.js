// Daily Tasks service worker — makes the app installable + launchable offline.
// Bump CACHE when you change the app shell so phones pick up the new version.
const CACHE = "daily-tasks-v1";
const SHELL = [
  "/",
  "/manifest.webmanifest",
  "/icon-192.png",
  "/icon-512.png",
  "/icon-maskable-512.png",
  "/apple-touch-icon.png",
];

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (e) => {
  e.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k)))
    ).then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (e) => {
  const { request } = e;
  if (request.method !== "GET") return; // never cache logins/writes

  const url = new URL(request.url);

  // API calls are always live data — go to network, no caching.
  if (url.origin === self.location.origin && url.pathname.startsWith("/api/")) {
    return; // let the browser handle it normally
  }

  // Page navigation: try network first (fresh app), fall back to cached shell.
  if (request.mode === "navigate") {
    e.respondWith(
      fetch(request).catch(() => caches.match("/"))
    );
    return;
  }

  // Everything else (icons, manifest, CDN libs): cache-first, then network.
  e.respondWith(
    caches.match(request).then((hit) =>
      hit ||
      fetch(request).then((res) => {
        const copy = res.clone();
        caches.open(CACHE).then((c) => c.put(request, copy)).catch(() => {});
        return res;
      })
    )
  );
});
