/* Caches the field app shell so it opens with no network. API calls always go to the network. */
const VERSION = "aapda-field-v2";
const SHELL = ["/field/", "/static/field/app.js", "/static/field/app.css", "/static/field/icon.svg", "/field/manifest.webmanifest",
  "/static/fonts/mukta.css", "/static/fonts/mukta-latin-400.woff2", "/static/fonts/mukta-latin-700.woff2",
  "/static/fonts/mukta-devanagari-400.woff2", "/static/fonts/mukta-devanagari-700.woff2"];

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(VERSION).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()));
});
self.addEventListener("activate", (e) => {
  e.waitUntil(caches.keys().then((keys) => Promise.all(keys.filter((k) => k !== VERSION).map((k) => caches.delete(k)))).then(() => self.clients.claim()));
});
self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  if (e.request.method !== "GET" || url.pathname.startsWith("/api/")) return;
  e.respondWith(
    fetch(e.request).then((res) => {
      if (res.ok && SHELL.includes(url.pathname)) {
        const copy = res.clone();
        caches.open(VERSION).then((c) => c.put(e.request, copy));
      }
      return res;
    }).catch(() => caches.match(e.request, { ignoreSearch: true }).then((r) => r || caches.match("/field/")))
  );
});
