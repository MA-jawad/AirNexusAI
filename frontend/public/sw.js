// Service worker (production build only; registered in src/main.tsx).
// - App files under /assets/ and /icons/ are cache-first: their names change with every build.
// - Pages are network-first, so a new version is picked up; offline they come from the cache.
// - /api is network-first. A copy of each good response is saved with the time it was saved.
//   Only if the network or the server fails is the saved copy returned, marked with the header
//   X-Airq-From-Cache: <saved at>, so the app can say it is showing saved data.
// - Requests to other sites (map tiles, fonts) are left alone.
const VERSION = "v1";
const APP_CACHE = `airq-app-${VERSION}`;
const API_CACHE = `airq-api-${VERSION}`;
const APP_SHELL = ["/", "/manifest.webmanifest", "/icons/icon-192.png", "/icons/icon-512.png", "/icons/icon.svg"];
const MAX_API_ENTRIES = 80;

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(APP_CACHE).then((cache) => cache.addAll(APP_SHELL)));
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) => Promise.all(keys.filter((k) => k.startsWith("airq-") && k !== APP_CACHE && k !== API_CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim()),
  );
});

self.addEventListener("fetch", (event) => {
  const request = event.request;
  const url = new URL(request.url);
  if (request.method !== "GET" || url.origin !== self.location.origin) return;
  if (url.pathname.startsWith("/api/")) event.respondWith(apiNetworkFirst(request));
  else if (request.mode === "navigate") event.respondWith(pageNetworkFirst(request));
  else if (url.pathname.startsWith("/assets/") || url.pathname.startsWith("/icons/")) event.respondWith(cacheFirst(request));
});

async function apiNetworkFirst(request) {
  const cache = await caches.open(API_CACHE);
  try {
    const response = await fetch(request);
    if (response.status >= 500) throw new Error(`server error ${response.status}`);
    if (response.ok) {
      const headers = new Headers(response.headers);
      headers.set("X-Airq-Saved-At", new Date().toISOString());
      const body = await response.clone().blob();
      await cache.put(request, new Response(body, { status: response.status, statusText: response.statusText, headers }));
      await trim(cache);
    }
    return response;
  } catch (error) {
    const saved = await cache.match(request);
    if (!saved) throw error;
    const headers = new Headers(saved.headers);
    headers.set("X-Airq-From-Cache", saved.headers.get("X-Airq-Saved-At") ?? "");
    return new Response(await saved.blob(), { status: 200, headers });
  }
}

async function pageNetworkFirst(request) {
  const cache = await caches.open(APP_CACHE);
  try {
    const response = await fetch(request);
    if (response.ok) await cache.put("/", response.clone());
    return response;
  } catch (error) {
    return (await cache.match("/")) ?? Promise.reject(error);
  }
}

async function cacheFirst(request) {
  const cache = await caches.open(APP_CACHE);
  const saved = await cache.match(request);
  if (saved) return saved;
  const response = await fetch(request);
  if (response.ok) await cache.put(request, response.clone());
  return response;
}

async function trim(cache) {
  const keys = await cache.keys();
  await Promise.all(keys.slice(0, Math.max(0, keys.length - MAX_API_ENTRIES)).map((k) => cache.delete(k)));
}
