const CACHE_NAME = "meetmaker-v1";
const SHELL_ASSETS = ["/", "/index.html", "/styles.css", "/app.js", "/manifest.json", "/assets/seminar.jpg", "/assets/lecture.jpg"];

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(CACHE_NAME).then((cache) => cache.addAll(SHELL_ASSETS)));
});

self.addEventListener("fetch", (event) => {
  if (event.request.url.includes("/api/") || event.request.url.includes("/health")) {
    return;
  }
  event.respondWith(
    fetch(event.request).catch(() => caches.match(event.request))
  );
});
