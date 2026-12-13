// Service worker de Postero : seulement une page « hors ligne » quand le serveur ne répond pas.
// Rien d'autre n'est gardé : ni l'API, ni les affiches, ni les pages (elles demandent une session valide).
// VERSION : empreinte de l'interface, écrite par le serveur. Elle change à chaque mise à jour : sw.js change donc
// aussi, le navigateur installe ce nouveau service worker, qui recharge les fichiers et efface l'ancien cache.
const VERSION = "dev";
const CACHE = "postero-offline-" + VERSION;
const OFFLINE = "/static/offline.html";
const FILES = [OFFLINE, "/static/style.css", "/static/boot.js", "/static/icons/icon-192.png",
  "/static/icons/favicon-64.png", "/static/fonts/inter-latin.woff2", "/static/fonts/space-grotesk-latin.woff2"];

self.addEventListener("install", (e) => {
  // cache: "reload" : depuis le serveur, jamais une copie gardée par le navigateur.
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(FILES.map((f) => new Request(f, { cache: "reload" }))))
    .then(() => self.skipWaiting()));
});

self.addEventListener("activate", (e) => {
  e.waitUntil(caches.keys()
    .then((keys) => Promise.all(keys.filter((k) => k.startsWith("postero-") && k !== CACHE).map((k) => caches.delete(k))))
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
