// sw.js - Service Worker for Heartnotes
const CACHE_NAME = "heartnotes-cache-v9"; // bumped to invalidate old caches
const OFFLINE_URL = "offline.html";
// Files to cache
const FILES_TO_CACHE = [
  "/",
  "/index.html",
  "/offline.html",
  "/manifest.json",
  "/sw.js",
  "/apple-touch-icon.png",
  "/icon-192.png",
  "/icon-512.png"
];
// Install: cache files
self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => {
      console.log("Service Worker: Pre-caching files");
      return cache.addAll(FILES_TO_CACHE);
    })
  );
  self.skipWaiting();
});
// Activate: cleanup old caches
self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((keyList) =>
      Promise.all(
        keyList.map((key) => {
          if (/^heartnotes-cache-v[0-9]+$/.test(key) && key !== CACHE_NAME) {
            console.log("Service Worker: Removing old cache", key);
            return caches.delete(key);
          }
        })
      )
    )
  );
  self.clients.claim();
});
// Only handle the journal shell. Let Firebase Auth and Firestore manage
// their own requests, including redirect helpers and streaming responses.
self.addEventListener("fetch", event => {
  const request = event.request;
  const url = new URL(request.url);
  if (request.method !== "GET" || url.origin !== self.location.origin ||
      !FILES_TO_CACHE.includes(url.pathname)) return;
  if (request.mode === "navigate" || ["/", "/index.html", "/sw.js"].includes(url.pathname)) {
    event.respondWith(fetch(request, {cache:"reload"}).catch(async () => {
      const cache = await caches.open(CACHE_NAME);
      return (await cache.match(OFFLINE_URL)) || Response.error();
    }));
  } else {
    event.respondWith(caches.open(CACHE_NAME).then(async cache =>
      (await cache.match(request)) || fetch(request)));
  }
});
