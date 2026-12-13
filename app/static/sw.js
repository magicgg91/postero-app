// Service worker de Postero : seulement une page « hors ligne » quand le serveur ne répond pas.
// Rien d'autre n'est gardé : ni l'API, ni les affiches, ni les pages (elles demandent une session valide).
const CACHE = "postero-offline-1";
const OFFLINE = "/static/offline.html";
const FILES = [OFFLINE, "/static/style.css", "/static/boot.js", "/static/icons/icon-192.png",
  "/static/icons/favicon-64.png", "/static/fonts/inter-latin.woff2", "/static/fonts/space-grotesk-latin.woff2"];

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(FILES)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (e) => {
  e.waitUntil(caches.keys()
    .then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
    .then(() => self.clients.claim()));
});

self.addEventListener("fetch", (e) => {
  const req = e.request;
  if (req.method !== "GET" || new URL(req.url).origin !== self.location.origin) return;
  if (req.mode === "navigate") {
    // Réseau d'abord, toujours ; la page hors ligne seulement si le serveur est injoignable.
    e.respondWith(fetch(req).catch(() => caches.match(OFFLINE)));
  } else if (FILES.includes(new URL(req.url).pathname)) {
    // Fichiers de la page hors ligne : réseau d'abord aussi, le cache seulement en secours.
    e.respondWith(fetch(req).catch(() => caches.match(req, { ignoreSearch: true })));
  }
});
