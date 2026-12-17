/* CallTrack service worker — offline app shell.
   __VERSION__ is replaced by the server (calltrack/__init__.py) so each release gets a fresh cache. */
const VERSION = "__VERSION__";
const CACHE = "calltrack-" + VERSION;
const SHELL = [
  "/offline",
  "/static/css/app.css?v=" + VERSION,
  "/static/js/core.js?v=" + VERSION,
  "/static/js/app.js?v=" + VERSION,
  "/static/js/auth.js?v=" + VERSION,
  "/static/icons/icon-64.png",
  "/static/icons/icon-128.png",
  "/static/icons/icon-192.png",
  "/static/icons/icon-32.png",
  "/manifest.webmanifest",
];

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k.startsWith("calltrack-") && k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;
  if (url.pathname.startsWith("/api/")) return;          // live data: always network

  // Pages: network first (they are per-user and never cached), offline page as fallback.
  if (req.mode === "navigate") {
    event.respondWith(fetch(req).catch(() => caches.match("/offline")));
    return;
  }

  // Static assets: cache first, then network (and remember it).
  if (url.pathname.startsWith("/static/") || url.pathname === "/manifest.webmanifest") {
    event.respondWith(
      caches.match(req).then((hit) => hit || fetch(req).then((res) => {
        if (res.ok) { const copy = res.clone(); caches.open(CACHE).then((c) => c.put(req, copy)); }
        return res;
      }))
    );
  }
});
