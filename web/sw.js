/* Keeps the app itself available offline. API calls are never cached —
   punches wait in the app's own queue instead. Bump VERSION on each release. */
var VERSION = "tc-v4";
var SHELL = ["./", "index.html", "app.js", "app.css", "config.js", "manifest.webmanifest", "icon.svg",
             "demo.html", "demo.js", "demo.webmanifest"];

self.addEventListener("install", function (e) {
  e.waitUntil(caches.open(VERSION).then(function (c) { return c.addAll(SHELL); }));
  self.skipWaiting();
});

self.addEventListener("activate", function (e) {
  e.waitUntil(caches.keys().then(function (keys) {
    return Promise.all(keys.filter(function (k) { return k !== VERSION; }).map(function (k) { return caches.delete(k); }));
  }));
  self.clients.claim();
});

self.addEventListener("fetch", function (e) {
  var url = new URL(e.request.url);
  if (e.request.method !== "GET" || url.pathname.indexOf("/api/") !== -1) return;
  // network first so updates arrive when there's signal; cache when there isn't
  e.respondWith(fetch(e.request).then(function (resp) {
    var copy = resp.clone();
    if (resp.ok && url.origin === location.origin) caches.open(VERSION).then(function (c) { c.put(e.request, copy); });
    return resp;
  }).catch(function () {
    return caches.match(e.request).then(function (hit) { return hit || caches.match("index.html"); });
  }));
});
