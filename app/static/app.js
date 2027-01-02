// @ts-check
"use strict";
// Types vérifiés sans compilation (jsconfig.json, « tsc -p jsconfig.json » en CI). $ rend un élément HTML.
/** @type {(s: string, r?: ParentNode) => any} */
const $ = (s, r = document) => r.querySelector(s);
/** Menu ouvert sous un bouton (popMenu) : { el, btn }. */
let popM = /** @type {{el: HTMLElement, btn: HTMLElement} | null} */ (null);
// Images de TMDB et de Fanart.tv relayées par Postero : ces sites ne voient pas le navigateur (audit RGPD-04).
/** @param {any} u */
const ext = (u) => typeof u === "string" && /^https:\/\/(image\.tmdb\.org|assets\.fanart\.tv)\//.test(u) ? "/api/ext-image?u=" + encodeURIComponent(u) : u;
const el = (tag, attrs = {}, ...kids) => {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") e.className = v;
    else if (k === "src") e.setAttribute(k, ext(v));
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (v === true) e.setAttribute(k, "");
    else if (v !== false && v != null) e.setAttribute(k, v);
  }
  for (const c of kids.flat()) e.append(c);
  return e;
};

// Langue de l'interface (Réglages › Compte) : le serveur envoie la page traduite et, en anglais, les textes de ce
// fichier dans <script id="i18n"> ; le texte français sert de clé. L("Texte {nom}", { nom }) ou L`Texte ${x}`
// (les ${…} deviennent {0}, {1}…) ; {srv} et {de} donnent le nom du serveur (« Emby », « d'Emby »).
const LANG = document.documentElement.lang === "en" ? "en" : "fr";
const LOCALE = LANG === "en" ? (navigator.language?.startsWith("en") ? navigator.language : "en-GB") : "fr-FR";
/** @type {Record<string, string>} */
const I18N = (() => { try { return JSON.parse(document.getElementById("i18n")?.textContent || "{}"); } catch (_) { return {}; } })();
/** @param {string | TemplateStringsArray} s @param {...any} v @returns {string} */
function L(s, ...v) {
  const key = typeof s === "string" ? s : s.reduce((a, p, i) => a + "{" + (i - 1) + "}" + p);
  const vals = typeof s === "string" ? (v[0] || {}) : v;
  return (I18N[key] ?? key).replace(/\{(\w+)\}/g, (m, k) => (k in vals ? String(vals[k])
    : k === "srv" ? SRV : k === "de" ? SRV_DE : m));
}
/** Nombre et mot accordé : n<=1 au singulier en français, n==1 seulement en anglais. Les deux formes sont des clés.
 * @param {number} n @param {string} one @param {string} many */
const nt = (n, one, many, more = {}) => L(LANG === "en" ? (n === 1 ? one : many) : (n > 1 ? many : one), { n: fmtN(n), ...more });
const fmtN = (n) => Number(n).toLocaleString(LOCALE);

// Serveur multimédia (Réglages > Serveur) : son nom remplace « Emby » dans toute l'interface. Les textes fixes
// le portent dans <span class="srv"> (nom) ou <span class="srv-de"> (« d'Emby », « de Jellyfin »), les options
// dans data-srv et les boutons dans data-seg (« {S} »). Gardé sur l'appareil pour s'afficher dès le chargement.
const SERVERS = LANG === "en" ? { emby: ["Emby", "Emby"], jellyfin: ["Jellyfin", "Jellyfin"], plex: ["Plex", "Plex"] }
  : { emby: ["Emby", "d'Emby"], jellyfin: ["Jellyfin", "de Jellyfin"], plex: ["Plex", "de Plex"] };
let SRV = "Emby", SRV_DE = "d'Emby";
function setServer(kind, keep = true) {
  const k = SERVERS[kind] ? kind : "emby";
  [SRV, SRV_DE] = SERVERS[k];
  // Choix pas encore enregistré (keep = false) : affiché, mais pas gardé sur l'appareil.
  if (keep) try { localStorage.setItem("postero.srv", k); } catch (_) { /* stockage indisponible */ }
  document.querySelectorAll(".srv").forEach((e) => (e.textContent = SRV));
  document.querySelectorAll(".srv-de").forEach((e) => (e.textContent = SRV_DE));
  document.querySelectorAll("option[data-srv]").forEach((o) => (o.textContent = o.dataset.srv.replace("{S}", SRV)));
  // Plex lit l'affiche d'un film rangé avec d'autres au nom exact du fichier vidéo, sans « -poster ».
  const mn = document.querySelector("#settings [name=movie_naming]");
  if (mn) {
    mn.dataset.seg = k === "plex" ? L("Auto|poster.jpg|nom") : L("Auto|poster.jpg|nom-poster");
    mn.options[2].textContent = k === "plex" ? L("Toujours nom-du-film.jpg") : L("Toujours nom-du-film-poster.jpg");
  }
  document.querySelectorAll("select.has-seg").forEach((x) => x._segLabels?.());
  // Plex : un jeton plutôt qu'une clé, son port, et ses réglages propres (.plex-only).
  document.body.dataset.srv = k;
  document.querySelectorAll(".key-lbl").forEach((e) => (e.textContent = k === "plex" ? L("Jeton") : L("Clé API")));
  const url = document.querySelector("#settings [name=emby_url]");
  if (url) url.placeholder = `http://${k}:${k === "plex" ? 32400 : 8096}`;
}
try { setServer(localStorage.getItem("postero.srv")); } catch (_) { setServer("emby"); }

// Amorçage (audit PERF-07) : les réponses demandées à chaque chargement arrivent en un appel (/api/boot) ; la
// première demande de chacune dans les 15 premières secondes la prend là, les autres passent par sa route.
// Lancé dès la tête de la page par boot.js ; sinon (ancienne page gardée par le navigateur) ici.
const BOOT = /** @type {any} */ (window).POSTERO_BOOT || fetch("/api/boot").then((r) => (r.ok ? r.json() : {})).catch(() => ({}));
const BOOT_UNTIL = Date.now() + 15000;
/** @param {string} path @param {{ json?: any, body?: any, headers?: any, method?: string, [k: string]: any }} [opts] */
async function api(path, opts = {}) {
  if (!Object.keys(opts).length) {
    if (Date.now() < BOOT_UNTIL) {
      const b = await BOOT;
      if (Object.hasOwn(b, path)) { const v = b[path]; delete b[path]; return v; }
    }
    // Lecture déjà en cours (deux parties de la page demandent la même chose en même temps : la file, les
    // connexions) : une seule demande au serveur, chacun reçoit sa copie (audit de performance du 27 décembre 2026).
    let p = INFLIGHT.get(path);
    if (!p) {
      p = apiFetch(path, opts).finally(() => INFLIGHT.delete(path));
      INFLIGHT.set(path, p);
    }
    const v = await p;
    return v instanceof Response ? v.clone() : structuredClone(v);
  }
  return apiFetch(path, opts);
}
/** @type {Map<string, Promise<any>>} */
const INFLIGHT = new Map();
/** @param {string} path @param {{ json?: any, body?: any, headers?: any, method?: string, [k: string]: any }} opts */
async function apiFetch(path, opts) {
  const o = { ...opts };
  if (o.json !== undefined) {
    o.body = JSON.stringify(o.json);
    o.headers = { "Content-Type": "application/json" };
    o.method = o.method || "POST";
    delete o.json;
  }
  let r;
  try {
    r = await fetch(path, o);
  } catch (e) {  // réseau coupé, serveur arrêté : un message lisible, pas « Failed to fetch » (audit UX-03)
    if (e instanceof TypeError) throw new Error(L("Serveur injoignable : vérifiez la connexion"));
    throw e;
  }
  if (r.status === 401) {  // session expirée : retour à la page de connexion, puis ici
    location.href = "/auth/login?" + new URLSearchParams({ next: location.pathname + location.search });
    throw new Error(L("Connexion nécessaire"));
  }
  if (!r.ok) {
    let d = r.statusText;
    try { d = (await r.json()).detail || d; } catch (_) { /* pas de JSON */ }
    throw new Error(d);
  }
  return (r.headers.get("content-type") || "").includes("json") ? r.json() : r;
}

// Messages : affichés 5 s (gardés tant que le pointeur ou le focus est dessus), et lus par les lecteurs d'écran par
// deux régions toujours présentes : « status » pour une confirmation, « alert » pour une erreur (audit A11Y-09).
let toastTimer;
// Téléphone : hauteur du clavier (--kb), pour qu'une fenêtre en bas d'écran remonte au-dessus (retour du 28 décembre 2026)
if (window.visualViewport) {
  const vv = window.visualViewport;
  const kb = () => {
    const h = Math.max(0, Math.round(document.documentElement.clientHeight - vv.height - vv.offsetTop));
    document.documentElement.style.setProperty("--kb", h > 80 ? h + "px" : "0px");
    document.documentElement.classList.toggle("kb-on", h > 80);
    // iPhone et iPad : la barre du clavier (flèches et ✓) passe par-dessus la page sans compter dans sa hauteur
    document.documentElement.classList.toggle("kb-bar", h > 80 && navigator.maxTouchPoints > 1 && /iPhone|iPad|Macintosh/.test(navigator.userAgent));
  };
  vv.addEventListener("resize", kb);
  vv.addEventListener("scroll", kb);
}
function toast(msg, ok = false) {
  const t = $("#toast"), say = $(ok ? "#toast-say" : "#toast-alert");
  t.textContent = msg;
  t.className = ok ? "ok" : "";
  t.hidden = false;
  // Au-dessus d'une fenêtre ouverte (retour du 28 décembre 2026 : une erreur de « Déplacer » restait cachée derrière)
  if (t.showPopover) { try { if (t.matches(":popover-open")) t.hidePopover(); t.showPopover(); } catch (_) { /* rien */ } }
  say.textContent = "";
  setTimeout(() => { say.textContent = msg; }, 50);  // vidée puis remplie : le même message est relu
  clearTimeout(toastTimer);
  const hide = () => {
    if (t.matches(":hover, :focus-within")) { toastTimer = setTimeout(hide, 1000); return; }
    t.hidden = true;
    if (t.hidePopover && t.matches(":popover-open")) t.hidePopover();
  };
  toastTimer = setTimeout(hide, 5000);
}
// Icône SVG d'un tracé, construite élément par élément (jamais par innerHTML avec un gabarit, audit SEC-33)
function svgPath(d) {
  const NS = "http://www.w3.org/2000/svg", v = document.createElementNS(NS, "svg"), p = document.createElementNS(NS, "path");
  v.setAttribute("viewBox", "0 0 24 24"); v.setAttribute("aria-hidden", "true"); p.setAttribute("d", d); v.append(p);
  return v;
}
/** Icône SVG de plusieurs formes ([balise, attributs]), construite élément par élément, sans innerHTML (carte du
 * 28 décembre 2026, suite de l'audit SEC-33). @param {[string, Record<string, string|number>][]} shapes */
function svgShapes(shapes) {
  const NS = "http://www.w3.org/2000/svg", v = document.createElementNS(NS, "svg");
  v.setAttribute("viewBox", "0 0 24 24"); v.setAttribute("aria-hidden", "true");
  for (const [tag, attrs] of shapes) {
    const x = document.createElementNS(NS, tag);
    for (const [k, val] of Object.entries(attrs)) x.setAttribute(k, String(val));
    v.append(x);
  }
  return v;
}
const SVG_SEARCH = () => svgShapes([["circle", { cx: 11, cy: 11, r: 7 }], ["path", { d: "m20 20-3.5-3.5" }]]);
const guard = (fn) => async (...a) => { try { await fn(...a); } catch (e) { toast(e.message); } };
// Page qui n'arrive pas à charger (audit UX-02, maquette m74 B du 27 décembre 2026) : un bandeau « Impossible de
// charger… [Réessayer] » sous l'en-tête de la page ; ce qui était déjà affiché reste. Il s'en va au chargement suivant réussi.
const PAGE_FAIL = {
  "tab-home": "Impossible de charger l'accueil.", "tab-history": "Impossible de charger le Journal.",
  "tab-items": "Impossible de charger la Médiathèque.", "tab-collections": "Impossible de charger les collections.",
  "tab-reco": "Impossible de charger les recommandations.", "tab-health": "Impossible de charger la Santé.",
  "tab-stats": "Impossible de charger les Statistiques.", "tab-settings": "Impossible de charger les Réglages.",
};
/** @param {string} id @param {Function} fn */
function pageGuard(id, fn) {
  const run = async (...a) => {
    const sec = $("#" + id);
    try {
      await fn(...a);
      sec.querySelector(":scope > .ux-ban")?.remove();
    } catch (e) {
      sec.querySelectorAll(".ux-sk, .tile.skel, .lt-skel").forEach((x) => x.remove());  // plus de chargement en cours
      let ban = sec.querySelector(":scope > .ux-ban");
      if (!ban) {
        ban = el("div", { class: "ux-ban", role: "alert" });
        const head = sec.querySelector(":scope > .home-head, :scope > h2");
        if (id === "tab-items") $("#grid").before(ban);  // sous les filtres, au-dessus des titres
        else if (head) head.after(ban); else sec.prepend(ban);
      }
      ban.replaceChildren(svgPath("M12 3a9 9 0 1 0 0 18a9 9 0 1 0 0-18M12 7.5v5.5M12 16.5v.5"),
        el("span", {}, el("b", {}, L(PAGE_FAIL[id])), " ", e.message || ""),
        el("button", { type: "button", onclick: () => run(...a) }, L("Réessayer")));
    }
  };
  return run;
}
/** Blocs gris animés pendant le premier chargement d'une liste vide (Accueil, Journal). @param {Element} box @param {number} n @param {string} cls */
function pageSkel(box, n, cls) {
  if (box.children.length) return;
  box.replaceChildren(el("div", { class: "ux-sk " + cls, "aria-busy": "true", "aria-label": L("Chargement") },
    ...Array.from({ length: n }, () => el("div", { class: "skel" }))));
}

// --- onglets ------------------------------------------------------------------
document.body.dataset.tab = "items";
// Boutons d'onglet : le menu (refonte du 22 décembre 2026 : Accueil, Médiathèque, Affiches, Système).
// Nouvelle version de l'interface (voir checkReload, en fin de fichier) : empreinte de cette page, celle de ce script.
const UPDATE = {
  version: new URL($('script[src*="/static/app.js"]').getAttribute("src"), location.href).searchParams.get("v"),
  ready: false,
  last: Date.now(),
};
const AFTER_UPDATE = "postero.tab-after-update";
function setTab(tab) {
  closePopMenu();
  if (tab === "stream") {  // ancienne page Streaming : le filtre « Place récupérable » de la Médiathèque
    if (SAVED.builtin[0]) { applySaved(SAVED.builtin[0]); return; }
    tab = "items";
  }
  if (S.model && !$("#drawer").hidden && modelDirty() && !confirm(MODEL_LEAVE)) return;
  if (UPDATE.ready) { reloadForUpdate(tab); return; }  // nouvelle version : on change d'écran en rechargeant
  if (!$("#drawer").hidden) closeDrawer(false);
  // Hors des Réglages, le serveur affiché redevient celui qui est enregistré (choix non enregistré abandonné).
  if (tab !== "settings") { try { setServer(localStorage.getItem("postero.srv")); } catch (_) { /* rien */ } }
  document.body.dataset.tab = tab;
  closeTbMore();
  markMenu();
  // Médiathèque › Manquants : la page de l'Activité, sans ses onglets (demande du 26 décembre 2026).
  document.querySelectorAll("main > section").forEach((s) => (s.hidden = s.id !== "tab-" + (tab === "missing" ? "activity" : tab)));
  if (HOME.edit && tab !== "home") homeEdit(false);  // changer d'écran abandonne la modification de l'accueil
  if (tab === "home") pageGuard("tab-home", loadHome)();
  if (tab === "history") pageGuard("tab-history", loadJournal)();
  if (tab === "activity") setAcSub(AC.sub === "missing" ? "file" : AC.sub);
  if (tab === "missing") setAcSub("missing");
  if (tab === "search") rqShow();
  if (tab === "collections") pageGuard("tab-collections", clShow)(null);
  if (tab === "reco") pageGuard("tab-reco", rcShow)();
  if (tab === "health") pageGuard("tab-health", loadHealth)();
  if (tab === "settings") { openSub(wide.matches ? pcPart : null, false); pageGuard("tab-settings", loadSettings)(); guard(loadAbout)(); }
  if (tab === "import" || tab === "posters") {  // anciennes pages (24 décembre 2026) : l'Import est dans Réglages › Fichiers
    if (tab === "import") { setTab("settings"); openSub("set-files", false); } else goList();  // la page Affiches n'existe plus
    return;
  }
  if (tab === "lot") guard(loadLot)();
  if (tab === "tags") { setTab("settings"); openSub("set-tags"); return; }  // ancienne page Tags (liens gardés)
  if (tab === "stats") { pageGuard("tab-stats", loadStats)(); guard(loadCoverage)(); }
  if (tab !== "items" && SEL.on) setSel(false);
  if (tab === "items") guard(lotCheck)();
  pageUrl();
}
// Page affichée dans l'adresse (retour du 24 décembre 2026 : recharger ramenait à la Médiathèque) : « ?tab=activity&sub=calendar »,
// « ?tab=settings&sub=set-emby ». La Médiathèque garde ses filtres dans l'adresse, l'accueil est « / ».
// replaceState : changer de page n'ajoute pas d'entrée à l'historique, comme avant.
// Titre de l'onglet du navigateur : la page (et la partie des Réglages), ou le titre ouvert (audit A11Y-10)
function docTitle() {
  if ($("#media").open && $("#mf-title").textContent) { document.title = `${$("#mf-title").textContent} · Postero`; return; }
  const tab = document.body.dataset.tab || "items";
  const page = $("#nav button.on .lbl")?.textContent || (tab === "items" ? L("Médiathèque") : "");
  const sub = tab === "settings" && $("#tab-settings").dataset.sub ? $("#sub-title").textContent : "";
  document.title = [sub, page, "Postero"].filter(Boolean).join(" · ");
  // Le logo (titre de niveau 1) est caché sur téléphone hors de l'Accueil : la page prend sa place (audit A11Y-12)
  const h1 = $("#page-h1");
  h1.textContent = page;
  h1.hidden = !(matchMedia("(max-width:600px)").matches && tab !== "home" && page);
}
function pageUrl() {
  docTitle();
  const tab = document.body.dataset.tab || "items", here = location.pathname + location.search;
  const had = new URLSearchParams(location.search).has("tab");
  if (tab === "items") { if (had) writeUrl(false); return; }
  let url = location.pathname;
  if (tab !== "home") {
    const u = new URLSearchParams({ tab });
    const sub = tab === "activity" ? AC.sub : tab === "settings" ? $("#tab-settings").dataset.sub : "";
    if (sub) u.set("sub", sub);
    url += "?" + u;
  } else if (!had) return;  // accueil : l'adresse est déjà « / » (ou une fiche s'y ouvre)
  if (url !== here) history.replaceState(history.state, "", url);
  listSearch = listPart(location.search);
}
// Entrée Médiathèque : la liste des titres, sans filtre.
$(".side").addEventListener("click", (e) => {
  const b = e.target.closest("button[data-tab], button[data-list]");
  if (!b) return;
  if (b.dataset.tab === "home") goHome();
  else if (b.dataset.tab) setTab(b.dataset.tab);
  else goList();
});
// Entrée allumée : l'onglet ; Remplir en lot et Import sont des outils de la page Affiches.
const TAB_OF = { items: "lib", lot: "lib" };
function markMenu() {
  const tab = document.body.dataset.tab, cur = TAB_OF[tab] || tab;
  document.querySelectorAll("#nav button[data-tab], #nav button[data-list]").forEach((x) => {
    const on = (x.dataset.list || x.dataset.tab) === cur;
    x.classList.toggle("on", on);
    if (on) x.setAttribute("aria-current", "page"); else x.removeAttribute("aria-current");
  });
  renderNavSaved();
  hqSync();
  docTitle();
}
// Téléphone et tablette (retour du 23 décembre 2026) : la recherche de la page en cours est dans la barre du haut, à
// côté du thème ; elle écrit dans le champ de la page, caché, qui garde sa logique. Ouverte tant qu'il y a un texte ;
// « Annuler » vide la recherche et remet la barre.
// File, Demandes et Manquants (retour du 28 décembre 2026) : le champ de l'Activité, seulement sur ces vues (pas le Calendrier).
const HQ_FIELDS = { items: "#f-q", history: "#jg-q", reco: "#rc-q", collections: "#cl-q", activity: "#ac-q-in", missing: "#ac-q-in" };
const hqIn = /** @type {HTMLInputElement} */ ($("#hq-in"));
const hqTarget = () => {
  const sel = HQ_FIELDS[document.body.dataset.tab || ""];
  if (!sel || (sel === "#ac-q-in" && $("#ac-q").hidden)) return null;
  return /** @type {HTMLInputElement} */ ($(sel));
};
/** @param {boolean} [open] */
function hqSync(open = false) {
  const t = hqTarget(), typing = document.activeElement === hqIn;
  $("#hq-open").hidden = !t;
  const on = !!t && (open || typing || !!t.value);
  document.body.classList.toggle("hq-on", on);
  $("#hq").hidden = !on;
  if (!t) return;
  const label = t.getAttribute("aria-label") || L("Rechercher");
  $("#hq-open").setAttribute("aria-label", label);
  hqIn.setAttribute("aria-label", label);
  hqIn.placeholder = t.placeholder;
  if (!typing) hqIn.value = t.value;
  $("#hq-clear").hidden = !hqIn.value;
}
const hqPush = () => {
  const t = hqTarget();
  $("#hq-clear").hidden = !hqIn.value;
  if (t && t.value !== hqIn.value) { t.value = hqIn.value; t.dispatchEvent(new Event("input", { bubbles: true })); }
};
// Une croix pour effacer dans chaque champ de recherche (retour du 28 décembre 2026), ceux de la page comme ceux créés
// ensuite (Recommandations, Collections, Recherche manuelle…). Montrée par le CSS seulement quand le champ contient du texte.
function searchClear(inp) {
  if (inp.dataset.sx || inp.nextElementSibling?.classList.contains("clear")) return;
  inp.dataset.sx = "1";
  if (!inp.hasAttribute("placeholder")) inp.placeholder = " ";  // :placeholder-shown dit si le champ est vide
  let box = inp.parentElement;
  if (!box?.classList.contains("search")) {  // champ seul : un cadre qui prend sa place et ses classes de taille
    box = el("span", { class: ["sx", inp.className].filter(Boolean).join(" ") });
    inp.className = "";
    inp.replaceWith(box);
    box.append(inp);
  }
  const x = el("button", { type: "button", class: "clear sxc", "aria-label": L("Vider la recherche"), title: L("Vider la recherche") }, svgPath("M6 6l12 12M18 6L6 18"));
  x.addEventListener("click", () => { inp.value = ""; inp.dispatchEvent(new Event("input", { bubbles: true })); inp.focus(); });
  inp.after(x);
}
const searchClearIn = (root) => root.querySelectorAll?.('input[type="search"]').forEach((i) => searchClear(/** @type {HTMLInputElement} */ (i)));
searchClearIn(document);
new MutationObserver((ms) => {
  for (const m of ms) for (const n of m.addedNodes) {
    if (n.nodeType !== 1) continue;
    if (/** @type {Element} */ (n).matches('input[type="search"]')) searchClear(/** @type {HTMLInputElement} */ (n));
    else if (/** @type {Element} */ (n).firstElementChild) searchClearIn(/** @type {Element} */ (n));
  }
}).observe(document.body, { childList: true, subtree: true });
$("#hq-open").addEventListener("click", () => { hqSync(true); hqIn.focus(); });
hqIn.addEventListener("input", hqPush);
$("#hq-clear").addEventListener("click", () => { hqIn.value = ""; hqPush(); hqIn.focus(); });
$("#hq-cancel").addEventListener("click", () => {
  hqIn.value = "";
  hqPush();
  hqIn.blur();
  hqSync();
  /** @type {HTMLElement} */ ($("#hq-open")).focus({ preventScroll: true });
});
hqIn.addEventListener("keydown", (e) => { if (e.key === "Escape") { e.preventDefault(); $("#hq-cancel").click(); } });
hqIn.addEventListener("blur", () => setTimeout(() => hqSync(), 150));  // champ vide quitté : la barre revient
// Téléphone et tablette : barre du bas (maquette du 23 décembre 2026, choix de Guillaume) : 5 pages choisies, puis
// « Plus », une feuille avec les autres pages et « Modifier la barre ». Le menu, caché, reste la source : entrées
// montrées, page en cours et nombres ; un clic sur la barre est un clic sur son entrée du menu.
const TB = { pages: /** @type {string[] | null} */ (null), edit: false, raf: 0, went: false, sig: "", home: false, svc: false };
// Ouverture (vidéo du 24 décembre 2026) : la barre passait par trois états, celui par défaut, puis sans les services pas
// encore connus, puis le choix de la personne. Elle garde la dernière barre montrée (stockage du navigateur) et ne
// change qu'une fois le choix et les services connus.
const TB_LAST = (() => { try { return /** @type {string[] | null} */ (JSON.parse(localStorage.getItem("postero.tabbar") || "null")); } catch (_) { return null; } })();
const tbLive = () => TB.home && TB.svc;
// Si le serveur tarde ou échoue, la barre se montre quand même au bout de 4 secondes.
setTimeout(() => { if (!tbLive()) { TB.home = TB.svc = true; requestAnimationFrame(renderTabbar); } }, 4000);
const TB_MAX = 5;
const TB_DEFAULT = ["home", "lib", "activity", "search", "stats", "reco", "collections", "missing", "history", "health", "settings"];
const TB_BADGE = new Set(["activity", "health"]);  // pastilles : ce qui demande de l'attention, pas le nombre de titres
const TB_SHORT = { reco: () => L("Recos") };  // libellé court (retour du 23 décembre 2026)
/** @param {HTMLElement} b */
const tbKey = (b) => b.dataset.list || b.dataset.tab || "";
const tbLabel = (/** @type {HTMLElement} */ b) => TB_SHORT[tbKey(b)]?.() || b.querySelector(".lbl")?.textContent || "";
/** @returns {HTMLElement[]} */
const tbShown = () => [.../** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("#nav > button[data-tab], #nav > button[data-list]"))].filter((b) => !b.hidden);
function tbBar() {
  const shown = tbShown(), by = (/** @type {string} */ k) => shown.find((b) => tbKey(b) === k);
  if (!tbLive()) {
    const all = [.../** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("#nav > button[data-tab], #nav > button[data-list]"))];
    return /** @type {HTMLElement[]} */ ((TB_LAST || []).map((k) => all.find((b) => tbKey(b) === k)).filter(Boolean));
  }
  if (TB.pages) return /** @type {HTMLElement[]} */ (TB.pages.map(by).filter(Boolean));
  return /** @type {HTMLElement[]} */ (TB_DEFAULT.map(by).filter(Boolean)).slice(0, TB_MAX);
}
const tbIcon = (/** @type {HTMLElement} */ b) => b.querySelector("svg")?.cloneNode(true) || "";
/** @param {HTMLElement} b @param {string} cls */
function tbItem(b, cls) {
  const n = TB_BADGE.has(tbKey(b)) && b.querySelector(".n")?.textContent || "";
  return el("button", { type: "button", class: cls, "data-key": tbKey(b), "aria-current": b.getAttribute("aria-current") ? "page" : false,
    onclick: () => { TB.went = true; closeTbMore(); b.click(); } },
  tbIcon(b), n ? el("span", { class: "tb-n" }, n) : "", el("span", { class: "tb-l" }, tbLabel(b)));
}
function renderTabbar() {
  const bar = tbBar(), keys = new Set(bar.map(tbKey));
  const more = tbShown().filter((b) => !keys.has(tbKey(b)));
  // Redessinée seulement si elle change : les nombres du menu se rafraîchissent souvent, un appui ne doit pas se perdre.
  const sig = JSON.stringify([...bar, ...more].map((b) => [tbKey(b), keys.has(tbKey(b)), tbLabel(b), b.querySelector(".n")?.textContent || "",
    b.getAttribute("aria-current")]));
  if (sig === TB.sig) return;
  TB.sig = sig;
  if (tbLive()) try { localStorage.setItem("postero.tabbar", JSON.stringify(bar.map(tbKey))); } catch (_) { /* stockage indisponible */ }
  if ($("#tb-more").open) renderTbMore();
  const dots = svgPath("M5 12h.01M12 12h.01M19 12h.01");
  $("#tabbar").replaceChildren(...bar.map((b) => tbItem(b, "tb-b")),
    el("button", { type: "button", id: "tb-more-open", class: "tb-b" + (more.some((b) => b.getAttribute("aria-current")) ? " on" : ""),
      "aria-haspopup": "dialog", onclick: openTbMore }, dots, el("span", { class: "tb-l" }, L("Plus"))));
}
new MutationObserver(() => { cancelAnimationFrame(TB.raf); TB.raf = requestAnimationFrame(renderTabbar); })
  .observe($("#nav"), { subtree: true, childList: true, characterData: true, attributes: true, attributeFilter: ["hidden", "aria-current"] });
function openTbMore() {
  TB.edit = false;
  renderTbMore();
  /** @type {HTMLDialogElement} */ ($("#tb-more")).showModal();
}
function closeTbMore() { const d = /** @type {HTMLDialogElement} */ ($("#tb-more")); if (d.open) d.close(); }
/** @param {string[]} pages */
async function tbSave(pages) {
  const r = await api("/api/home/tabbar", { method: "PUT", json: { pages } });
  TB.pages = r.tabbar;
  renderTabbar();
}
// « Modifier la barre » : cocher les pages de la barre (5 au plus), les ranger par ↑ ↓ ; chaque changement est enregistré.
function renderTbMore() {
  const edit = TB.edit, bar = tbBar(), keys = bar.map(tbKey);
  $("#tb-more-title").textContent = edit ? L("Barre du bas") : L("Plus");
  $("#tb-grid").hidden = edit;
  $("#tb-edit").hidden = edit;
  $("#tb-editor").hidden = !edit;
  if (!edit) {
    $("#tb-grid").replaceChildren(...tbShown().filter((b) => !keys.includes(tbKey(b))).map((b) => tbItem(b, "tb-g")));
    return;
  }
  const focus = /** @type {HTMLElement | null} */ (document.activeElement)?.closest?.("[data-f]")?.getAttribute("data-f");
  const full = keys.length >= TB_MAX;
  const row = (/** @type {HTMLElement} */ b, /** @type {number} */ i) => {
    const k = tbKey(b), on = i >= 0, name = tbLabel(b);
    const move = (/** @type {number} */ d) => { const p = [...keys]; [p[i], p[i + d]] = [p[i + d], p[i]]; guard(tbSave)(p); };
    return el("li", {},
      el("label", {}, tbIcon(b), el("span", {}, name),
        el("input", { type: "checkbox", checked: on, disabled: !on && full, "data-f": "c" + k,
          onchange: () => guard(tbSave)(on ? keys.filter((x) => x !== k) : [...keys, k]) })),
      on ? el("button", { type: "button", class: "tb-mv", "data-f": "u" + k, disabled: i === 0, "aria-label": L`Monter ${name}`, title: L("Monter"), onclick: () => move(-1) },
        svgPath("M12 19V5M6 11l6-6 6 6")) : "",
      on ? el("button", { type: "button", class: "tb-mv", "data-f": "d" + k, disabled: i === keys.length - 1, "aria-label": L`Descendre ${name}`, title: L("Descendre"), onclick: () => move(1) },
        svgPath("M12 5v14M6 13l6 6 6-6")) : "");
  };
  $("#tb-in").replaceChildren(...bar.map(row));
  $("#tb-out").replaceChildren(...tbShown().filter((b) => !keys.includes(tbKey(b))).map((b) => row(b, -1)));
  if (focus) /** @type {HTMLElement | null} */ ($(`#tb-editor [data-f="${focus}"]`))?.focus();
}
$("#tb-close").addEventListener("click", closeTbMore);
// Fermée sans choisir de page (Échap, croix, fond, OK) : le focus revient sur « Plus », la barre ayant été redessinée.
$("#tb-more").addEventListener("close", () => { if (!TB.went) /** @type {HTMLElement | null} */ ($("#tb-more-open"))?.focus(); TB.went = false; });
$("#tb-more").addEventListener("click", (e) => { if (e.target === e.currentTarget) closeTbMore(); });  // le fond
$("#tb-edit").addEventListener("click", () => { TB.edit = true; renderTbMore(); /** @type {HTMLElement} */ ($("#tb-in input"))?.focus(); });
$("#tb-done").addEventListener("click", closeTbMore);
$("#tb-reset").addEventListener("click", guard(async () => {
  TB.pages = (await api("/api/home/tabbar", { method: "DELETE" })).tabbar;
  renderTabbar();
}));
// Logo : retour à l'accueil (adresse « / »), fiche fermée.
function goHome() {
  if (document.body.classList.contains("sheet-open")) closeSheet();
  if (location.search) history.pushState(null, "", location.pathname);
  listSearch = "";
  setTab("home");
  window.scrollTo(0, 0);
}
$("#home").addEventListener("click", (e) => {
  if (e.metaKey || e.ctrlKey || e.shiftKey || e.button) return; // nouvel onglet : lien normal
  e.preventDefault();
  goHome();
});

// --- liste des titres ---------------------------------------------------------
// L'état de la liste vit dans l'adresse (?type=&lib=&status=&q=&page=&n=) : le bouton Précédent
// du navigateur, le rechargement et les liens gardent filtres et page.
// « Par page » se compte en lignes de vignettes : titres par page = lignes × vignettes par ligne,
// pour que la dernière ligne soit toujours complète, quels que soient l'écran et la taille des vignettes.
const ROWS = [5, 10, 20, 40];
const OLD_LIMITS = { 30: 5, 60: 10, 120: 20, 240: 40 }; // ancien réglage en nombre de titres
const STATUS = { todo: L("à traiter"), redhead: L("importée"), done: L("remplacée"), ignored: L("ignorée") };
// Statuts de la barre latérale : libellé du filtre et titre de la liste.
const KIND = { Movie: L("film"), Series: L("série"), Season: L("saison"), BoxSet: L("collection") };
// Libellés des types et catégories de médiathèques ; les types affichés sont ceux qu'Emby renvoie.
const KINDS = { Movie: L("Films"), Series: L("Séries"), Season: L("Saisons"), BoxSet: L("Collections") };
// Tout / Films / Séries en icônes seules, sur téléphone comme sur ordinateur ;
// le mot reste le nom du bouton (aria-label, avec le nombre affiché à côté s'il y en a un).
const KIND_IC = { all: "M12 3 21 8l-9 5-9-5 9-5zM3 13l9 5 9-5M3 17.5l9 5 9-5", movie: "M4 4h16v16H4zM8 4v16M16 4v16M4 8.5h4M4 15.5h4M16 8.5h4M16 15.5h4",
  series: "M3 7h18v13H3zM8 2.5l4 4 4-4", box: "M4 9h16v11H4zM6 6h12M8 3h8", mixed: "M3 9h11v11H3zM8 4h13v11h-3" };
const KIND_OF = { "": "all", all: "all", Movie: "movie", movie: "movie", Series: "series", series: "series", tv: "series", Season: "series", BoxSet: "box", mixed: "mixed" };
/** Contenu d'un bouton de type : icône, mot (caché, lu comme nom du bouton), nombre. @param {HTMLElement} b */
function kindFace(b, v, label, n = "") {
  const d = KIND_IC[KIND_OF[v]];
  if (!d) { b.replaceChildren(label, n ? el("span", { class: "ac-n" }, n) : ""); return b; }
  const s = document.createElementNS("http://www.w3.org/2000/svg", "svg"); s.setAttribute("viewBox", "0 0 24 24"); s.setAttribute("aria-hidden", "true");
  const p = document.createElementNS("http://www.w3.org/2000/svg", "path"); p.setAttribute("d", d); s.append(p);
  b.replaceChildren(s, el("span", { class: "lbl" }, label), ...(n ? [" ", el("span", { class: "ac-n" }, n)] : []));  // l'espace : « Tout 5 » lu comme affiché
  b.setAttribute("aria-label", n ? `${label} ${n}` : label); b.title = label;
  b.closest(".seg")?.classList.add("kseg");
  return b;
}
const kindBtn = (v, label, n, attrs) => {
  const b = el("button", { type: "button", "data-v": v, ...attrs });
  b.classList.add("kb"); kindFace(b, v, label, n); return b;
};
// Filtres de la Médiathèque (refonte du 22 décembre 2026) : état d'affiche et médiathèques en listes (vide : tout),
// xstatus pour exclure les états cochés ; tags : avec (tag) et sans (notag) ; les autres filtres sont des cases.
const F = { type: "", lib: /** @type {string[]} */ ([]), status: /** @type {string[]} */ ([]), xstatus: false, q: "", page: 1, rows: 10, cols: 6, n: 60,
  sort: "alpha", missing: false, new: false, badges: false, notmdb: false, repose: false, tag: /** @type {string[]} */ ([]), notag: /** @type {string[]} */ ([]),
  res: /** @type {string[]} */ ([]), hdr: /** @type {string[]} */ ([]), vcodec: /** @type {string[]} */ ([]), acodec: /** @type {string[]} */ ([]),
  version: /** @type {string[]} */ ([]), lang: /** @type {string[]} */ ([]), sub: /** @type {string[]} */ ([]) };
const FLAGS = ["missing", "new", "badges", "notmdb", "repose"];
// Filtres Fichier (analyse des fichiers, ou flux lus par le scan pour les films) : un bouton chacun, ajouté par « + filtre ».
const FILE_KEYS = ["res", "hdr", "vcodec", "acodec", "version", "lang", "sub", "gb", "year", "genre", "note", "plat", "fit", "score", "reco"];
// « + filtre » (maquette filt) : critères par groupe.
const ADD_GROUPS = /** @type {[string, string[]][]} */ ([[L("Fichier"), ["res", "hdr", "vcodec", "acodec", "lang", "sub", "version", "gb"]], [L("Titre"), ["year", "genre", "note"]],
  [L("Qualité"), ["score", "reco"]], [L("Gestion"), ["fit", "plat"]]]);
// Mes filtres : filtres de la Médiathèque enregistrés dans la base (nom et adresse de la liste).
// builtin : « Place récupérable » (mes plateformes, sans tag protégé), donné par le serveur ; cur : le dernier appliqué (nom prérempli).
// Accueil personnalisable (plus bas) : déclaré ici, setTab le lit dès le chargement.
// Activité (reprise d'arr-mcp) : déclarée tôt, loadConn et setTab la lisent (voir la fin du fichier).
const AC = { sub: "file", svc: /** @type {any} */ (null), cal: { view: "week", at: new Date(), day: "", hide: false }, timer: 0, q: /** @type {any} */ (null),
  qsel: /** @type {Set<string> | null} */ (null),
  kind: "all", qst: /** @type {Set<string>} */ (new Set(["active", "paused", "blocked"])), rby: /** @type {Set<string>} */ (new Set()), rst: /** @type {Set<string>} */ (new Set()), fxOpen: "", req: /** @type {any[]} */ ([]),
  rview: (() => { try { return localStorage.getItem("postero.acrview") === "cards" ? "cards" : "table"; } catch (_) { return "table"; } })(),
  // choix gardé ; sans choix : la grille (acMView, 26 décembre 2026)
  mview: /** @type {string} */ ((() => { try { return localStorage.getItem("postero.acmview") || ""; } catch (_) { return ""; } })()),
  rsort: (() => { try { const v = JSON.parse(localStorage.getItem("postero.acrsort") || "null"); if (v && v.k) return { k: String(v.k), desc: !!v.desc }; } catch (_) { /* rien */ } return { k: "date", desc: true }; })(), qview: (() => { try { return localStorage.getItem("postero.acview") === "cards" ? "cards" : "table"; } catch (_) { return "table"; } })(),
  qsort: /** @type {{k: string, desc: boolean}} */ ((() => { try { const v = JSON.parse(localStorage.getItem("postero.acsort") || "null"); return v && typeof v.k === "string" ? { k: v.k, desc: !!v.desc } : { k: "", desc: false }; } catch (_) { return { k: "", desc: false }; } })()),
  bar: /** @type {any} */ (null), calData: /** @type {any} */ (null), missData: /** @type {any} */ (null),
  find: { file: "", requests: "", missing: "" },  // champ de recherche en tête, sur ordinateur (26 décembre 2026)
  miss: { when: "aired", sort: (() => { try { const v = localStorage.getItem("postero.acmsort") || ""; return /^(recent|old|(title|kind|count|by)(_desc)?)$/.test(v) ? v : "recent"; } catch (_) { return "recent"; } })(), page: 1, open: new Set(), sel: new Map() } };
const HOME = { h: /** @type {any} */ (null), edit: false, draft: /** @type {any} */ (null), reset: false,
  filters: /** @type {Record<string, {n: number, size: number}>} */ ({}), stats: /** @type {any} */ (null), addOpen: false, q: "" };
const SAVED = { list: /** @type {{id: number, name: string, query: string}[]} */ ([]), builtin: /** @type {{id: string, name: string, query: string}[]} */ ([]), cur: "" };
// Même filtre, quel que soit l'ordre des paramètres de l'adresse.
const sameQuery = (a, b) => {
  const n = (q) => [...new URLSearchParams(q)].map(([k, v]) => k + "=" + v).sort().join("&");
  return n(a) === n(b);
};
const noFile = () => Object.fromEntries(FILE_KEYS.map((k) => [k, []]));
const ST_KEYS = ["todo", "redhead", "done", "ignored"];
// Mode « affiches » : un état d'affiche choisi (Inclure) ; un clic sur une vignette ouvre alors l'éditeur d'affiche.
const posterMode = () => F.status.length > 0 && !F.xstatus;
// Paramètres de la liste pour le serveur (valeurs multiples : paramètre répété).
function listParams(extra = {}) {
  const p = new URLSearchParams();
  const set = { type: F.type, q: F.q, sort: F.sort, ...extra };
  for (const [k, v] of Object.entries(set)) if (v !== "" && v != null) p.set(k, String(v));
  for (const k of FLAGS) if (F[k]) p.set(k, "true");
  for (const v of F.lib) p.append("library", v);
  for (const v of F.status) p.append("status", v);
  for (const v of F.tag) p.append("tag", v);
  for (const v of F.notag) p.append("notag", v);
  for (const k of FILE_KEYS) for (const v of F[k]) p.append(k, v);
  if (F.xstatus && F.status.length) p.set("xstatus", "true");
  return p;
}
// Sélection de la Médiathèque (tags en lot, plus bas) : déclarée ici, setTab la lit dès le démarrage.
const SEL = { on: false, ids: /** @type {Set<string>} */ (new Set()), sizes: /** @type {Map<string, number>} */ (new Map()),
  arr: false, page: /** @type {Map<string, any>} */ (new Map()), lot: false };
const SORTS = ["alpha", "added", "year", "year_asc", "size", "excess"];
let lastTotal = 0;

function readUrl() {
  const u = new URLSearchParams(location.search);
  const stored = Number(localStorage.getItem("postero.rows")) || OLD_LIMITS[localStorage.getItem("postero.n")];
  F.type = u.get("type") || "";
  F.lib = u.getAll("lib").filter(Boolean);
  F.status = [...new Set(u.getAll("status").flatMap((x) => x.split(",")).filter((x) => ST_KEYS.includes(x)))];
  F.xstatus = u.get("xstatus") === "1";
  F.q = u.get("q") || "";
  const sort = u.get("sort") || localStorage.getItem("postero.sort");
  F.sort = SORTS.includes(sort) ? sort : "alpha";
  F.missing = u.get("missing") === "1";
  F.new = u.get("new") === "1";
  F.badges = u.get("badges") === "1";
  F.notmdb = u.get("notmdb") === "1";
  F.repose = u.get("repose") === "1";
  F.tag = u.getAll("tag").filter(Boolean);
  F.notag = u.getAll("notag").filter(Boolean);
  if (u.get("xtag") === "1") { F.notag = [...new Set([...F.notag, ...F.tag])]; F.tag = []; }  // ancien « Exclure »
  for (const k of FILE_KEYS) F[k] = u.getAll(k).filter(Boolean);
  $("#f-sort").value = F.sort;
  F.page = Math.max(1, parseInt(u.get("page"), 10) || 1);
  const rows = Number(u.get("rows")) || stored;
  F.rows = ROWS.includes(rows) ? rows : 10;
  F.cols = gridCols() || Number(localStorage.getItem("postero.cols")) || 6;
  F.n = F.rows * F.cols;
  document.querySelectorAll("#f-type button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.v === F.type)));
  $("#f-q").value = F.q;
  $("#f-q-clear").hidden = !F.q;
  $("#f-limit").value = String(F.rows);
  limitLabels();
}

// Vignettes par ligne, lues sur la grille affichée (0 si elle est cachée).
function gridCols() {
  const g = $("#grid");
  if (!g || !g.offsetParent) return 0;
  const cols = getComputedStyle(g).gridTemplateColumns.split(" ").filter((x) => x && x !== "none").length;
  return cols > 0 && cols < 50 ? cols : 0;
}
function limitLabels() {
  // Sur téléphone, la feuille met tri, nombre et taille sur une ligne : le nombre de titres seul.
  const phone = matchMedia("(max-width:999px)").matches;
  for (const o of $("#f-limit").options) o.textContent = phone ? L`${Number(o.value) * F.cols} titres` : L`${o.value} lignes (${Number(o.value) * F.cols})`;
  for (const o of $("#f-sort").options) {
    o.dataset.long ??= o.textContent;
    o.textContent = phone ? o.dataset.long.replace(" (A → Z)", " A→Z") : o.dataset.long;
  }
  if (!$("#view-pop").hidden) renderViewPop();
}
// Largeur de la fenêtre, du menu ou taille des vignettes changée : nouveau nombre par ligne,
// même premier titre en haut de la page.
function syncCols() {
  const cols = gridCols();
  if (!cols || cols === F.cols) return;
  const firstIndex = (F.page - 1) * F.n;
  F.cols = cols;
  F.n = F.rows * F.cols;
  try { localStorage.setItem("postero.cols", String(cols)); } catch { /* stockage indisponible */ }
  limitLabels();
  F.page = Math.floor(firstIndex / F.n) + 1;
  writeUrl(false);
  pageGuard("tab-items", loadItems)();
}

function writeUrl(push) {
  const u = new URLSearchParams();
  if (F.type) u.set("type", F.type);
  for (const v of F.lib) u.append("lib", v);
  u.set("status", F.status.length ? F.status.join(",") : "all");  // toujours écrit : l'adresse sans filtre (« / ») est l'accueil
  if (F.xstatus && F.status.length) u.set("xstatus", "1");
  if (F.q) u.set("q", F.q);
  if (F.missing) u.set("missing", "1");
  if (F.new) u.set("new", "1");
  if (F.badges) u.set("badges", "1");
  if (F.notmdb) u.set("notmdb", "1");
  if (F.repose) u.set("repose", "1");
  for (const v of F.tag) u.append("tag", v);
  for (const v of F.notag) u.append("notag", v);
  for (const k of FILE_KEYS) for (const v of F[k]) u.append(k, v);
  if (F.sort !== "alpha") u.set("sort", F.sort);
  if (F.page > 1) u.set("page", String(F.page));
  if (F.rows !== 10) u.set("rows", String(F.rows));
  const url = location.pathname + (u.toString() ? "?" + u : "");
  if (url !== location.pathname + location.search) history[push ? "pushState" : "replaceState"](null, "", url);
  listSearch = listPart(location.search);
}

// Pages de la Médiathèque ; les Collections passent o : leur page, le nombre par page, le changement de page, la position
// (haut, bas) et le libellé du total (retour du 26 décembre 2026 : « pagination comme la Médiathèque »).
// Partout la même navigation (maquette 2 du 26 décembre 2026) : « ‹ Page 3 sur 53 › », en haut et en bas, à droite sur
// ordinateur, centrée sur téléphone. Toucher « Page 3 sur 53 » ouvre le champ « Page _ / N OK » ; ✕, Échap ou ailleurs le ferme.
function renderPager(box, total, pages, o = /** @type {{page?: number, n?: number, go?: (p: number) => void}} */ ({})) {
  const cur = o.page ?? F.page, go = o.go ?? goPage;
  box.classList.add("pgx"); box.classList.remove("jumping");
  if (!total || pages <= 1) { box.replaceChildren(); return; }
  const btn = (label, page, attrs = {}) =>
    el("button", { type: "button", disabled: page < 1 || page > pages || page === cur, onclick: () => go(page), ...attrs }, label);
  const arrow = svgPath;
  // « Aller à la page » : champ texte numérique (pas de flèches, clavier numérique sur iPhone), Entrée ou « OK ».
  const input = el("input", { type: "text", inputmode: "numeric", pattern: "[0-9]*", autocomplete: "off", enterkeyhint: "go",
    placeholder: String(cur), "aria-label": L`Numéro de page, de 1 à ${pages}` });
  input.addEventListener("input", () => { input.value = input.value.replace(/\D/g, "").slice(0, 5); input.classList.remove("bad"); });
  const close = () => box.classList.remove("jumping");
  input.addEventListener("keydown", (e) => { if (e.key === "Escape") { e.stopPropagation(); close(); } });
  input.addEventListener("blur", () => setTimeout(() => { if (!box.contains(document.activeElement)) close(); }, 150));
  const jump = el("form", { class: "jump", title: L`Aller à une page (1 à ${pages})`,
    onsubmit: (e) => {
      e.preventDefault();
      const v = parseInt(input.value, 10);
      if (!v) { input.classList.add("bad"); input.focus(); return; }
      go(Math.min(pages, Math.max(1, v)));
    } },
  el("label", {}, el("span", { class: "muted" }, L("Page")), input, el("span", { class: "muted" }, `/ ${fmt(pages)}`)),
  el("button", { type: "submit" }, "OK"));
  const of = L`Page ${cur} sur ${fmt(pages)}`;
  box.replaceChildren(
    el("span", { class: "pages" },
      btn(arrow("M15 6l-6 6 6 6"), cur - 1, { class: "arr", "aria-label": L("Page précédente"), title: L("Page précédente") }),
      el("button", { type: "button", class: "pg-of", "aria-label": L`${of} : aller à une page`, title: L("Aller à une page"),
        onclick: () => { box.classList.add("jumping"); input.value = ""; input.classList.remove("bad"); input.focus(); } }, of),
      btn(arrow("M9 6l6 6-6 6"), cur + 1, { class: "arr", "aria-label": L("Page suivante"), title: L("Page suivante") })),
    jump,
    el("button", { type: "button", class: "x", "aria-label": L("Annuler"), onclick: close }, "✕"));
}

const fmt = (n) => n.toLocaleString(LOCALE);

// Un filtre : un bouton (nom et valeurs choisies) et sa liste à cocher. Ordinateur : la liste s'ouvre sous le
// bouton ; téléphone : section repliable de la feuille des filtres. opts : [valeur, libellé, nombre, intertitre?].
const FX = { open: "", added: new Set(), last: /** @type {any} */ (null) };
const chev = () => svgIcon("m6 9 6 6 6-6");
function fxGroup({ key, label, opts, on, toggle, excl = null, extra = [], xon = on, xtoggle = toggle, summary = "", menu = false }) {
  const id = "fx-" + key, open = FX.open === key;
  const btn = el("button", { type: "button", class: "fx-btn" + (summary ? " on" : "") + (menu ? " fx-add" : ""), "aria-expanded": String(open), "aria-controls": id,
    onclick: () => openFx(FX.open === key ? "" : key) },
    el("span", { class: "fx-l" }, label), summary ? el("span", { class: "fx-v" }, summary) : "", chev());
  const row = (isOn, flip) => ([v, lbl, n, head]) => head ? el("h3", { class: "fx-h" }, lbl)
    : menu ? el("button", { type: "button", class: "fx-opt fx-pick", onclick: () => flip(v) }, el("span", { class: "lbl" }, lbl))
    : el("button", { type: "button", class: "fx-opt", "aria-pressed": String(isOn(v)), onclick: () => flip(v) },
      el("span", { class: "box", "aria-hidden": "true" }), el("span", { class: "lbl" }, lbl), n == null ? "" : el("span", { class: "n" }, n));
  const pop = el("div", { class: "fx-pop", id, role: "group", "aria-label": label, hidden: !open },
    excl ? el("div", { class: "seg fx-mode", role: "group", "aria-label": L`${label} : inclure ou exclure` },
      ...[[false, L("Inclure")], [true, L("Exclure")]].map(([x, t]) =>
        el("button", { type: "button", "aria-pressed": String(excl.value === x), onclick: () => excl.set(x) }, t))) : "",
    el("div", { class: "fx-list" }, ...opts.map(row(on, toggle))),
    extra.length ? el("div", { class: "fx-list fx-extra" }, ...extra.map(row(xon, xtoggle))) : "");
  return el("div", { class: "fx", "data-k": key }, btn, pop);
}
// Filtre Tag : une ligne par tag, avec trois choix (indifférent, avec, sans) ; « avec » : l'un des tags cochés,
// « sans » : aucun d'eux.
function tagGroup(all, counts) {
  const key = "tag", id = "fx-tag", open = FX.open === key;
  const summary = [F.tag.length ? L`avec ${F.tag.map(tagName).join(", ")}` : "", F.notag.length ? L`sans ${F.notag.map(tagName).join(", ")}` : ""]
    .filter(Boolean).join(" · ");
  const btn = el("button", { type: "button", class: "fx-btn" + (summary ? " on" : ""), "aria-expanded": String(open), "aria-controls": id,
    onclick: () => openFx(FX.open === key ? "" : key) }, el("span", { class: "fx-l" }, L("Tag")), summary ? el("span", { class: "fx-v" }, summary) : "", chev());
  const put = (t, mode) => {
    F.tag = F.tag.filter((x) => x !== t); F.notag = F.notag.filter((x) => x !== t);
    if (mode === "with") F.tag.push(t);
    if (mode === "without") F.notag.push(t);
    setFilter("tag", F.tag);
  };
  const rows = all.map((t) => {
    const mode = F.tag.includes(t) ? "with" : F.notag.includes(t) ? "without" : "";
    return el("div", { class: "fx-tri" }, el("span", { class: "lbl" }, tagName(t)), el("span", { class: "n" }, fmt(counts[t] || 0)),
      el("span", { class: "seg fx-tri-seg", role: "group", "aria-label": tagName(t) },
        ...[["", "—", L("Indifférent")], ["with", L("avec"), ""], ["without", L("sans"), ""]].map(([m, txt, aria]) =>
          el("button", { type: "button", class: m === "without" ? "no" : "", "aria-pressed": String(mode === m), "aria-label": aria || null,
            onclick: () => put(t, m) }, txt))));
  });
  const pop = el("div", { class: "fx-pop", id, role: "group", "aria-label": L("Tag"), hidden: !open }, el("div", { class: "fx-list" }, ...rows));
  return el("div", { class: "fx", "data-k": key }, btn, pop);
}
// Mes filtres : la liste (un clic l'applique, ✕ la supprime) et, avec des filtres en cours, de quoi les enregistrer.
function savedQuery() {
  const u = new URLSearchParams(location.search);
  u.delete("page"); u.delete("item");
  return u.toString();
}
function savedGroup() {
  const key = "saved", id = "fx-saved", open = FX.open === key, cur = savedQuery();
  const btn = el("button", { type: "button", class: "fx-btn", "aria-expanded": String(open), "aria-controls": id,
    onclick: () => openFx(FX.open === key ? "" : key) }, el("span", { class: "fx-l" }, L("Mes filtres")), chev());
  // « Place récupérable » (donné par le serveur) se supprime comme les autres (retour du 26 décembre 2026)
  const del = (f) => guard(async () => {
    await api("/api/filters/" + f.id, { method: "DELETE" });
    if (SAVED.cur === f.name) SAVED.cur = "";
    await loadSaved();
  });
  const rows = [...SAVED.builtin, ...SAVED.list].map((f) => el("div", { class: "fx-saved" },
    el("button", { type: "button", class: "fx-opt fx-pick", "aria-current": sameQuery(f.query, cur) ? "true" : false, onclick: () => applySaved(f) },
      el("span", { class: "lbl" }, f.name)),
    el("button", { type: "button", class: "icon-btn fx-del", "aria-label": L`Supprimer le filtre ${f.name}`, title: L`Supprimer le filtre ${f.name}`, onclick: del(f) })));
  for (const r of rows) r.querySelector(".fx-del").replaceChildren(svgPath("M6 6l12 12M18 6L6 18"));
  const form = activeFilters() ? el("form", { class: "fx-save", onsubmit: guard(async (e) => {
    e.preventDefault();
    const name = $("#fx-save-name").value.trim();
    if (!name) return;
    await api("/api/filters", { json: { name, query: savedQuery() } });
    SAVED.cur = name;
    toast(L`Filtre ${name} enregistré`, true);
    await loadSaved();
  }) }, // Modifier un filtre : l'appliquer, changer les filtres, Enregistrer sous le même nom (prérempli)
  el("input", { id: "fx-save-name", "aria-label": L("Nom du filtre"), placeholder: L("Nom du filtre"), maxlength: "60", autocomplete: "off", value: SAVED.cur }),
  el("button", { type: "submit", class: "primary" }, L("Enregistrer"))) : "";
  const pop = el("div", { class: "fx-pop", id, role: "group", "aria-label": L("Mes filtres"), hidden: !open },
    rows.length ? el("div", { class: "fx-list" }, ...rows) : "", form,
    !rows.length && !form ? el("p", { class: "muted fx-empty" }, L("Aucun filtre enregistré.")) : "");
  return el("div", { class: "fx", "data-k": key }, btn, pop);
}
function applySaved(f) {
  SAVED.cur = f.name;
  history.pushState(null, "", "/?" + (f.query || "status=all"));
  listSearch = listPart(location.search);
  FX.open = ""; FX.added.clear();
  closeTbMore();
  if (small.matches && document.body.classList.contains("sheet-open")) closeSheet();
  showRoute();
}
async function loadSaved() {
  const r = await api("/api/filters");
  SAVED.list = r.filters;
  SAVED.builtin = r.builtin || [];
  renderSaved();
}
// Le menu (sous Médiathèque) et la liste « Mes filtres » de la barre.
function renderSaved() {
  renderNavSaved();
  if (FX.last && document.body.dataset.tab === "items") renderFilters(FX.last);
}
function renderNavSaved() {
  const cur = document.body.dataset.tab === "items" ? savedQuery() : null;
  const all = [...SAVED.builtin, ...SAVED.list];
  $("#nav-saved").hidden = !all.length;
  $("#nav-saved").replaceChildren(...all.map((f) => el("button", { type: "button", class: "nav-sub" + (cur != null && sameQuery(f.query, cur) ? " on" : ""),
    "aria-current": cur != null && sameQuery(f.query, cur) ? "page" : false, onclick: () => applySaved(f) }, el("span", { class: "lbl" }, f.name))));
}

function openFx(key) {
  FX.open = key;
  for (const g of document.querySelectorAll("#fbar .fx")) {
    const on = g.dataset.k === key;
    g.querySelector(".fx-btn").setAttribute("aria-expanded", String(on));
    g.querySelector(".fx-pop").hidden = !on;
  }
  // Feuille (téléphone) : la partie ouverte monte en haut de la feuille, pour que ses choix ne restent pas sous le
  // bouton du bas (comme à l'ouverture sur un filtre).
  const g = key && document.body.classList.contains("sheet-open") && $(`#fbar .fx[data-k="${key}"]`);
  if (g) requestAnimationFrame(() => { $("#filters").scrollTop = g.offsetTop - ($(".sheet-head")?.offsetHeight || 0) - 6; });
}
// Ordinateur : un clic ailleurs ou Échap ferme la liste ouverte.
document.addEventListener("click", (e) => { if (FX.open && !small.matches && !e.target.closest?.("#fbar .fx")) openFx(""); });
document.addEventListener("keydown", (e) => {
  if (e.key !== "Escape" || !FX.open || small.matches) return;
  const b = $(`#fbar .fx[data-k="${FX.open}"] .fx-btn`);
  openFx(""); b?.focus();
});
const toggleIn = (list, v) => (list.includes(v) ? list.filter((x) => x !== v) : [...list, v]);
const sumOf = (names, x) => names.length ? (x ? L("sans ") : "") + (names.length > 2 ? `${names[0]} +${names.length - 1}` : names.join(", ")) : "";
const ST_NAMES = { todo: L("À traiter"), redhead: L("Importée"), done: L("Remplacée"), ignored: L("Ignorée") };
const tagName = (t) => (t === NO_TAG ? L("Aucun tag") : t);
const FILE_NAMES = { res: L("Résolution"), hdr: L("HDR"), vcodec: L("Codec vidéo"), acodec: L("Codec audio"), version: L("Version"),
  lang: L("Langue audio"), sub: L("Sous-titres"), gb: L("Taille"), year: L("Année"), genre: L("Genre"), note: L("Note"),
  plat: L("Plateforme"), fit: L("Taille attendue"), score: L("Score"), reco: L("Recommandations") };
// Score de qualité (règles de MyMediaLibrary) : niveaux 1 à 5 par tranches de 20 ; types de recommandation.
const SCORE_NAMES = { 5: L("81 à 100"), 4: L("61 à 80"), 3: L("41 à 60"), 2: L("21 à 40"), 1: L("0 à 20") };
const RECO_NAMES = { quality: L("Qualité"), space: L("Place"), languages: L("Langues"), series: L("Séries"), none: L("Aucune") };
const scoreLevel = (n) => (n <= 20 ? 1 : n <= 40 ? 2 : n <= 60 ? 3 : n <= 80 ? 4 : 5);
// Pastille du score : le nombre, la couleur de son niveau en repère (jamais seule).
/** Anneau du score sur une affiche (en verre), caché aux lecteurs d'écran : le score est lu dans la légende. */
const scoreRing = (n) => el("span", { class: `qs ring lv${scoreLevel(n)}`, style: `--p:${Math.max(0, Math.min(100, n))}`, title: L`Score de qualité : ${n} sur 100`, "aria-hidden": "true" }, String(n));
const scorePill = (n, cls = "qs", hidden = false) => el("span", { class: `${cls} lv${scoreLevel(n)}`, title: L`Score de qualité : ${n} sur 100`,
  ...(hidden ? { "aria-hidden": "true" } : {}) }, String(n));
const FIT_NAMES = { over: L("Trop gros"), ok: L("Dans la cible") };
const GB_NAMES = { lt5: L("Moins de 5 Go"), "5-20": L("5 à 20 Go"), "20-50": L("20 à 50 Go"), "50-100": L("50 à 100 Go"), gt100: L("Plus de 100 Go") };
const NOTE_NAMES = { 8: L("8 et plus"), 7: L("7 à 8"), 6: L("6 à 7"), lt6: L("Moins de 6"), none: L("Sans note") };
const PLAT_NAMES = /** @type {Record<string, string>} */ ({});  // nom des plateformes, donné par la liste
let langNames = null;
// Langue d'après son code (fr, en, ja…), dans la langue de l'interface : « Français », « Anglais ».
function audioLang(code) {
  if (code === "none") return L("Aucun");
  try { langNames ??= new Intl.DisplayNames([LOCALE], { type: "language" }); } catch { return code; }
  let n = code;
  try { n = langNames.of(code) || code; } catch { /* code inconnu : tel quel */ }
  return n.charAt(0).toLocaleUpperCase(LOCALE) + n.slice(1);
}
// Genres rapprochés par le serveur sous leur nom français (genre_names.canon) : affichés dans la langue de l'interface
// (retour du 26 décembre 2026).
const GENRE_L = /** @type {Record<string, string>} */ ({ "Aventure": L("Aventure"), "Comédie": L("Comédie"), "Documentaire": L("Documentaire"),
  "Drame": L("Drame"), "Familial": L("Familial"), "Fantastique": L("Fantastique"), "Histoire": L("Histoire"), "Horreur": L("Horreur"),
  "Musique": L("Musique"), "Mystère": L("Mystère"), "Science-Fiction": L("Science-Fiction"), "Guerre": L("Guerre"), "Téléfilm": L("Téléfilm"),
  "Action & Aventure": L("Action & Aventure"), "Enfants": L("Enfants"), "Actualités": L("Actualités"), "Réalité": L("Réalité"),
  "Science-Fiction & Fantastique": L("Science-Fiction & Fantastique"), "Feuilleton": L("Feuilleton"), "Guerre & Politique": L("Guerre & Politique"),
  "Biographie": L("Biographie"), "Sport": L("Sport"), "Comédie musicale": L("Comédie musicale"), "Suspense": L("Suspense"), "Mini-série": L("Mini-série") });
const genreName = (g) => GENRE_L[g] || g;
function fileValue(k, v) {
  if (v === "?") return L("Inconnu");
  if (k === "sub" && v === "nofr") return L("Sans français");
  if (k === "lang" || k === "sub") return audioLang(v);
  if (k === "hdr" && v === "SDR") return L("SDR (sans HDR)");
  if (k === "gb") return GB_NAMES[v] || v;
  if (k === "note") return NOTE_NAMES[v] || v;
  if (k === "year") return v === "none" ? L("Sans année") : v === "old" ? L("Avant 1970") : L`Années ${v}`;
  if (k === "genre") return v === "none" ? L("Sans genre") : genreName(v);
  if (k === "plat") return v === "none" ? L("Aucune") : PLAT_NAMES[v] || v;
  if (k === "fit") return FIT_NAMES[v] || v;
  if (k === "score") return SCORE_NAMES[v] || v;
  if (k === "reco") return RECO_NAMES[v] || v;
  return v;
}

function renderFilters(d) {
  // Types : ceux que contient Emby (au dernier scan), plus celui qui est choisi s'il a disparu.
  const types = [...(d.types || []), ...(F.type && !(d.types || []).includes(F.type) ? [F.type] : [])];
  $("#f-type").classList.add("kseg");
  $("#f-type").replaceChildren(...[["", L("Tout")], ...types.map((t) => [t, KINDS[t] || t])].map(([v, label]) =>
    kindBtn(v, label, "", { "aria-pressed": String(F.type === v) })));
  setTagNames(d.tags || []);
  // Sélection : toujours (Affiches en lot) ; Tags seulement avec Radarr ou Sonarr.
  SEL.arr = !!d.arr;
  SEL.page = new Map(d.items.map((it) => [it.id, it]));
  const fx = [];
  // Affiche : état de l'affiche (À traiter comprend les titres qui ont une affiche importée), puis « sans affiche ».
  fx.push(fxGroup({ key: "status", label: L("Affiche"),
    opts: ST_KEYS.map((k) => [k, ST_NAMES[k], fmt(d.counts[k] || 0)]),
    on: (v) => F.status.includes(v), toggle: (v) => setFilter("status", toggleIn(F.status, v)),
    excl: { value: F.xstatus, set: (x) => setFilter("xstatus", x) },
    extra: [["missing", L`Sans affiche dans ${SRV}`, fmt(d.counts.missing || 0)]], xon: () => F.missing, xtoggle: () => setFilter("missing", !F.missing),
    summary: [sumOf(F.status.map((k) => ST_NAMES[k].toLowerCase()), F.xstatus), F.missing ? L("sans affiche") : ""].filter(Boolean).join(" · ") }));
  // Médiathèques d'Emby, rangées par catégorie d'après leur contenu ; les saisons comptées à côté des séries.
  const catOf = (n) => {
    const t = new Set((d.lib_types?.[n] || []).map((x) => (x === "Season" ? "Series" : x)));
    return t.size === 1 ? [...t][0] : "";
  };
  const seasons = d.lib_seasons || {};
  const shown = d.libraries.filter((l) => !F.type || (d.lib_types?.[l] || []).includes(F.type) || F.lib.includes(l));
  const cats = [...new Set(shown.map(catOf))];
  const libOpts = cats.flatMap((c) => [...(cats.length > 1 ? [["", KINDS[c] || L("Mixtes"), null, true]] : []),
    ...shown.filter((l) => catOf(l) === c).map((l) => [l, l, fmt(d.lib_counts[l] || 0) + (seasons[l] ? L` · ${fmt(seasons[l])} saisons` : "")])]);
  if (d.libraries.length > 1 || F.lib.length) {
    fx.push(fxGroup({ key: "lib", label: L("Médiathèque"), opts: libOpts,
      on: (v) => F.lib.includes(v), toggle: (v) => setFilter("lib", toggleIn(F.lib, v)), summary: sumOf(F.lib, false) }));
  }
  // Tags Radarr et Sonarr : seulement avec un service ; « aucun tag » en tête. Pour chaque tag : —, avec, sans
  // (maquette streaming du 22 décembre 2026).
  const names = d.tags || [];
  if (names.length || F.tag.length || F.notag.length) {
    const picked = [...F.tag, ...F.notag];
    const all = [NO_TAG, ...names, ...picked.filter((t, i) => t !== NO_TAG && !names.includes(t) && picked.indexOf(t) === i)];
    fx.push(tagGroup(all, d.tag_counts || {}));
  }
  // Fichier : un bouton par critère choisi (« + filtre ») ou en cours ; valeurs lues dans les fiches techniques.
  FX.last = d;
  Object.assign(PLAT_NAMES, d.platforms || {});
  const fc = d.file_counts || {};
  const avail = FILE_KEYS.filter((k) => Object.keys(fc[k] || {}).length || F[k].length);
  for (const k of FILE_KEYS) {
    if (!avail.includes(k) || !(F[k].length || FX.added.has(k))) continue;
    const vals = [...Object.keys(fc[k] || {}), ...F[k].filter((v) => !(v in (fc[k] || {})))];
    fx.push(fxGroup({ key: k, label: FILE_NAMES[k], opts: vals.map((v) => [v, fileValue(k, v), fmt(fc[k]?.[v] || 0)]),
      on: (v) => F[k].includes(v), toggle: (v) => { FX.added.add(k); setFilter(k, toggleIn(F[k], v)); }, summary: k === "plat" && d.subs?.length && F.plat.length === d.subs.length && d.subs.every((x) => F.plat.includes(x))
        ? nt(d.subs.length, "mon abonnement", "mes {n} abonnements") : sumOf(F[k].map((v) => fileValue(k, v)), false) }));
  }
  // Autres filtres : une case chacun ; « badges », « à reposer » et « sans TMDB » n'apparaissent que s'il y en a.
  const more = [["new", L`Ajoutés depuis ${d.new_days} jours`], ...(d.counts.badges || F.badges ? [["badges", L("Badges à refaire")]] : []),
    ...(d.counts.repose || F.repose ? [["repose", L("À reposer")]] : []), ...(d.counts.notmdb || F.notmdb ? [["notmdb", L("Sans correspondance TMDB")]] : [])];
  const MORE = Object.fromEntries(more);
  fx.push(fxGroup({ key: "more", label: L("Autres"), opts: more.map(([k, lbl]) => [k, lbl, fmt(d.counts[k] || 0)]),
    on: (k) => F[k], toggle: (k) => setFilter(k, !F[k]), summary: sumOf(FLAGS.filter((k) => k !== "missing" && F[k]).map((k) => MORE[k] || k), false) }));
  // « + filtre » : les critères Fichier qui ne sont pas encore à l'écran (maquette filt, validée le 22 décembre 2026).
  const addable = avail.filter((k) => !F[k].length && !FX.added.has(k));
  if (addable.length) {
    const opts = ADD_GROUPS.flatMap(([g, keys]) => {
      const ks = keys.filter((k) => addable.includes(k));
      return ks.length ? [["", g, null, true], ...ks.map((k) => [k, FILE_NAMES[k]])] : [];
    });
    fx.push(fxGroup({ key: "add", label: L("+ filtre"), menu: true, opts,
      on: () => false, toggle: (k) => {
        FX.added.add(k);
        FX.open = k;
        renderFilters(FX.last);
        renderQuick(lastTotal);
        $(`#fbar .fx[data-k="${k}"] .fx-opt`)?.focus();
      } }));
  }
  // Le focus reste sur le bouton touché : la liste est redessinée à chaque réponse.
  const all = () => [...$("#fbar").querySelectorAll("button")];
  const foc = document.activeElement?.closest?.("#fbar") ? all().indexOf(/** @type {any} */ (document.activeElement)) : -1;
  fx.push(savedGroup());
  const known = [...SAVED.builtin, ...SAVED.list].some((x) => sameQuery(x.query, savedQuery()));
  $("#fbar").replaceChildren(...fx,
    el("button", { type: "button", class: "link fx-reset", hidden: !activeFilters() && !F.q && !F.type, onclick: resetFilters }, L("Tout effacer")),
    el("button", { type: "button", class: "link fx-star", hidden: !activeFilters() || known, onclick: (e) => {
      e.stopPropagation();  // sinon le clic, hors des listes, referme celle qu'on ouvre
      openFx("saved");
      if (small.matches) $('#fbar .fx[data-k="saved"]')?.scrollIntoView({ block: "nearest" });
      $("#fx-save-name")?.focus();
    } }, L("☆ Enregistrer")));
  if (foc >= 0) all()[foc]?.focus({ preventScroll: true });
}
// Nombre de filtres actifs (le type a ses onglets, il n'est pas compté).
function activeFilters() {
  return [F.status.length, F.lib.length, F.tag.length + F.notag.length, ...FLAGS.map((k) => F[k]), ...FILE_KEYS.map((k) => F[k].length)].filter(Boolean).length;
}
// « Tout effacer » : filtres, recherche et type (retour à « Tout »).
function resetFilters() {
  clearTimeout(qTimer);
  $("#f-q").value = "";
  $("#f-q-clear").hidden = true;
  Object.assign(F, { type: "", q: "", status: [], xstatus: false, lib: [], tag: [], notag: [], missing: false, new: false, badges: false, notmdb: false, repose: false, page: 1, ...noFile() });
  FX.open = ""; FX.added.clear();
  document.querySelectorAll("#f-type button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.v === "")));
  hqSync();
  writeUrl(true);
  pageGuard("tab-items", loadItems)();
}

// Cases animées le temps du chargement (seulement si la grille est vide : sinon on garde l'ancienne page en place).
// Vue Liste (vidéo du 24 décembre 2026) : des lignes, pas la grille, pour ne pas changer de forme une fois chargé.
function skeletons(n) {
  syncView();
  if (VIEW === "table") {
    if ($("#ltable").children.length) return;
    $("#grid").hidden = true; $("#ltable").hidden = false;
    $("#ltable").replaceChildren(...Array.from({ length: Math.min(n, 12) }, () => el("div", { class: "lt-skel skel", "aria-hidden": "true" })));
    return;
  }
  if ($("#grid").children.length && !$("#grid .empty")) return;
  $("#ltable").hidden = true; $("#grid").hidden = false;
  $("#grid").replaceChildren(...Array.from({ length: Math.min(n, 18) }, () => el("div", { class: "tile skel", "aria-hidden": "true" }, el("span", { class: "pic" }), el("span", { class: "over" }, el("i"), el("i")))));
}

// --- Vue Tableau (maquette lib2) : une ligne par titre ; sur téléphone, une liste (affiche, titre, détails, tags). ---
let VIEW = localStorage.getItem("postero.view") === "table" ? "table" : "grid";
let SCORE_ON = false;  // score de qualité calculé (Réglages › Score) : colonne Score du tableau
function syncView() {
  for (const b of document.querySelectorAll("#f-view button")) b.setAttribute("aria-pressed", String(b.dataset.v === VIEW));
  document.body.classList.toggle("view-table", VIEW === "table");
}
$("#f-view").addEventListener("click", (e) => {
  const b = e.target.closest("button[data-v]");
  if (!b || b.dataset.v === VIEW) return;
  VIEW = b.dataset.v;
  localStorage.setItem("postero.view", VIEW);
  syncView();
  pageGuard("tab-items", loadItems)();
});
// État de l'affiche, en mots : manquante (aucune dans le serveur), à remplacer, importée, remplacée, ignorée.
// Sur téléphone et tablette, une pastille de couleur et son icône (maquette du 24 décembre 2026).
const PS_IC = { done: "M5 12.5l4.5 4.5L19 7", redhead: "M12 5v10M7.5 11l4.5 4.5 4.5-4.5", todo: "M4 8h13l-3-3M20 16H7l3 3", miss: "M12 6v8M12 18.5v.5", ignored: "M7 12h10" };
function posterState(it) {
  if (!it.has_primary && it.status !== "ignored") return ["miss", L("manquante")];
  return [it.status, { todo: L("à remplacer"), redhead: L("importée"), done: L("remplacée"), ignored: L("ignorée") }[it.status] || ""];
}
function tableRow(it) {
  const kind = KIND[it.type] || "", kindCap = kind && kind[0].toUpperCase() + kind.slice(1);
  const [pk, ptxt] = posterState(it);
  const open = () => (posterMode() ? openDrawer(it.id) : openMedia(it.id, true, true));
  const meta = [kindCap, it.res, it.size ? size(it.size) : "", it.score != null ? L`score ${it.score}` : ""].filter(Boolean).join(" · ");
  const tagChips = (it.tags || []).map((t) => el("span", { class: "chip tag" + (t === "delete" ? " del" : "") }, t));
  return el("tr", { "data-id": it.id, class: SEL.ids.has(it.id) ? "on" : "" },
    el("td", { class: "c-sel" }, el("input", { type: "checkbox", class: "rsel", checked: SEL.ids.has(it.id),
      "aria-label": L`Sélectionner ${it.display}`, onchange: (e) => {
        const on = e.target.checked;
        if (!SEL.on) setSel(true, false);  // efface la sélection et les cases : on remet celle-ci
        e.target.checked = on;
        selPut(it.id, on);
        e.target.closest("tr").classList.toggle("on", e.target.checked);
        selBar();
      } })),
    el("td", { class: "c-title" }, el("button", { type: "button", class: "r-open", onclick: () => (SEL.on ? toggleRow(it.id) : open()) },
      // Téléphone et tablette (maquette du 24 décembre 2026) : l'état de l'affiche en pastille sur la vignette, pas en mots
      el("span", { class: "r-thumb" }, el("img", { loading: "lazy", alt: "", src: `/api/emby-image/${it.id}?w=120`, onerror: (e) => { e.target.replaceWith(el("span", { class: "r-noimg", "aria-hidden": "true" })); } }),
        el("span", { class: "r-dot ps-" + pk, title: L`Affiche : ${ptxt}` }, svgPath(PS_IC[pk] || PS_IC.ignored), el("span", { class: "sr-only" }, L`Affiche : ${ptxt}`))),
      el("span", { class: "r-t" }, el("b", {}, it.display), el("span", { class: "r-y" }, it.year || ""),
        el("span", { class: "r-meta" }, meta),
        tagChips.length ? el("span", { class: "r-tags" }, ...tagChips.map((c) => c.cloneNode(true))) : ""))),
    el("td", { class: "c-type" }, kindCap),
    el("td", { class: "c-res" }, it.res || "—"),
    el("td", { class: "c-size" }, it.size ? size(it.size) : "—"),
    ...(SCORE_ON ? [el("td", { class: "c-score" }, it.score != null ? scorePill(it.score, "qs-t") : "—")] : []),
    el("td", { class: "c-poster" }, el("span", { class: "ps ps-" + pk }, ptxt)),
    el("td", { class: "c-stream" }, it.platforms == null ? "—" : it.platforms.length ? it.platforms.join(", ") : el("span", { class: "muted" }, L("aucune"))),
    el("td", { class: "c-tags" }, ...tagChips));
}
function toggleRow(id) {
  const box = $(`#ltable tr[data-id="${id}"] .rsel`);
  if (!box) return;
  box.checked = !box.checked;
  box.dispatchEvent(new Event("change"));
}
function renderTable(items) {
  const th = (t, cls) => el("th", { scope: "col", class: cls }, t);
  $("#ltable").replaceChildren(el("table", {},
    el("caption", { class: "sr-only" }, L("Titres de la Médiathèque")),
    el("thead", {}, el("tr", {}, th(el("span", { class: "sr-only" }, L("Sélection")), "c-sel"), th(L("Titre"), "c-title"),
      th(L("Type"), "c-type"), th(L("Résolution"), "c-res"), th(L("Taille"), "c-size"),
      ...(SCORE_ON ? [th(L("Score"), "c-score")] : []), th(L("Affiche"), "c-poster"),
      th(L("Streaming"), "c-stream"), th(L("Tags"), "c-tags"))),
    el("tbody", {}, ...items.map(tableRow))));
}

// Badges des vignettes : deux au plus, en haut à gauche (maquette 5 validée le 23 décembre 2026). Par défaut
// la résolution et le HDR ; les autres au choix dans Affichage (sur téléphone, dans la feuille des filtres).
// Le score garde sa pastille en haut à droite.
const BADGES = [
  { k: "res", name: () => L("Résolution"), f: (it) => it.res && it.res !== "?" ? [it.res, it.res === "4K" ? "uhd" : ""] : null },
  { k: "hdr", name: () => L("HDR, Dolby Vision"), f: (it) => it.hdr === "Dolby Vision" ? ["DV", "dv"] : it.hdr === "HDR10+" ? ["HDR10+", "hdr"]
    : it.hdr && it.hdr !== "SDR" ? ["HDR", "hdr"] : null },
  { k: "lang", name: () => L("Langues (VF, VO, MULTI)"), f: (it) => it.version ? [it.version, ""] : null },
  { k: "over", name: () => L("Trop gros"), f: (it) => it.over ? [L("Trop gros"), "warn"] : null },
  { k: "codec", name: () => L("Codec"), f: (it) => it.vcodec ? [it.vcodec, ""] : null },
  { k: "audio", name: () => L("Audio (Atmos, DTS)"), f: (it) => it.atmos ? ["Atmos", ""] : /^(DTS|TrueHD)/.test(it.acodec || "") ? [it.acodec, ""] : null },
  // Série : ses saisons dont l'affiche reste à traiter, en option seulement (retour du 27 décembre 2026)
  { k: "todo", name: () => L("Saisons à traiter"), f: (it) => it.seasons_todo ? [`${it.seasons_todo}` + L(" à traiter"), ""] : null },
];
let BADGE_ON = ["res", "hdr"];
try { const b = JSON.parse(localStorage.getItem("postero.badges") || "null"); if (Array.isArray(b)) BADGE_ON = b.filter((k) => BADGES.some((x) => x.k === k)).slice(0, 2); } catch { /* stockage indisponible */ }
function tileBadges(it) {
  const out = BADGES.filter((b) => BADGE_ON.includes(b.k)).map((b) => b.f(it)).filter(Boolean);
  return out.map(([t, c]) => el("span", { class: "tb" + (c ? " " + c : "") }, t));
}
// Choix des badges : un bouton par badge ; un troisième remplace le plus ancien des deux.
function badgePick() {
  return el("div", { class: "badge-pick", role: "group", "aria-label": L("Badges") },
    ...BADGES.map(({ k, name }) => el("button", { type: "button", "aria-pressed": String(BADGE_ON.includes(k)),
      onclick: (e) => {
        BADGE_ON = BADGE_ON.includes(k) ? BADGE_ON.filter((x) => x !== k) : [...BADGE_ON, k].slice(-2);
        try { localStorage.setItem("postero.badges", JSON.stringify(BADGE_ON)); } catch { /* stockage indisponible */ }
        const box = e.currentTarget.parentElement, i = [...box.children].indexOf(e.currentTarget), nb = badgePick();
        box.replaceWith(nb);
        /** @type {HTMLElement} */ (nb.children[i]).focus();  // le choix redessiné garde le focus
        if (!$("#tab-items").hidden) pageGuard("tab-items", loadItems)();
      } }, name())));
}

/** Barre de complétude au bas d'une affiche : verte et pleine si tout est là, orange sinon (maquette m69 A). */
const epBar = (have, all) => el("span", { class: "ep-bar", "aria-hidden": "true" },
  el("i", { class: have >= all ? "full" : "", style: `width:${Math.min(100, Math.round(have / all * 100))}%` }));
// Adresse de l'affiche, avec sa version quand le serveur la donne (pv) : gardée alors une semaine par le navigateur
// (audit de performance du 27 décembre 2026).
const posterUrl = (it, w) => `/api/emby-image/${it.id}?w=${w}` + (it.pv ? `&v=${encodeURIComponent(it.pv)}` : "");
function tile(it) {
  const kind = KIND[it.type] || "";
  const label = STATUS[it.status] + (it.status === "redhead" && it.redhead > 1 ? ` (${it.redhead})` : "");
  // Nom accessible = textes visibles de la vignette (titre, catégorie · année, saisons, « Nouveau ») suivis du statut
  // en texte masqué : la commande vocale trouve la vignette par ce qui y est écrit. Le titre de secours (sans image)
  // est dessiné en CSS (data-t) pour ne pas être lu deux fois.
  const sep = () => el("span", { class: "sr-only" }, ", ");
  const lacks = it.eps && it.eps[0] < it.eps[1];
  const t = el("button", { type: "button", class: "tile skel", "data-id": it.id, ...(SEL.on ? { "aria-pressed": String(SEL.ids.has(it.id)) } : {}),
    onclick: () => (SEL.on ? toggleSel(it.id, t) : posterMode() ? openDrawer(it.id) : openMedia(it.id, true, true)) },
    // L'affiche à coins arrondis : anneau du score en haut à droite, badges et « Nouveau » en haut à gauche, complétude en bas.
    el("span", { class: "pic" },
      el("img", { loading: "lazy", alt: "", src: posterUrl(it, 300),
        onload: () => t.classList.remove("skel"),
        onerror: (e) => { e.target.remove(); t.classList.remove("skel"); t.classList.add("noimg"); } }),
      el("span", { class: "fallback", "data-t": it.display, "aria-hidden": "true" }),
      it.score != null ? scoreRing(it.score) : "",  // lu après le titre et l'année (audit A11Y-15)
      it.eps ? epBar(it.eps[0], it.eps[1]) : "",
      // Coin haut gauche, en colonne : badges choisis (les saisons à traiter d'une série en sont une), puis « Nouveau ».
      el("span", { class: "tl" },
        ...tileBadges(it).flatMap((b) => [sep(), b]),
        it.new ? [sep(), el("span", { class: "new-badge" }, L("Nouveau"))] : "")),
    // Légende sous l'affiche : titre, puis statut (pastille), année et résolution, ou épisodes présents sur sortis.
    el("span", { class: "over" },
      el("span", { class: "t" }, it.display), sep(),
      el("span", { class: "m" }, el("span", { class: "dot st-" + it.status, title: label, "aria-hidden": "true" }),
        el("span", { class: "sr-only" }, (kind && kind[0].toUpperCase() + kind.slice(1)) + " · "),
        [it.year, it.res && it.res !== "?" ? it.res : ""].filter(Boolean).join(" · "),
        it.eps ? [" · ", el("span", { class: "ep-n" + (lacks ? " lacks" : "") }, L`${it.eps[0]} / ${it.eps[1]} ép.`)] : ""),
      it.score != null ? el("span", { class: "sr-only" }, ", " + L`score ${it.score}`) : ""),
    el("span", { class: "sr-only" }, `, ${label}`));
  return t;
}

// Feuille des filtres ouverte (téléphone, vidéo du 24 décembre 2026) : un appui ne compte que les titres (filtres et
// « Voir 2 351 titres ») ; la liste est refaite une fois la feuille fermée, pas à chaque appui. Seule la dernière
// réponse compte, si plusieurs appuis se suivent.
let itemsSeq = 0, itemsStale = false;
async function loadItems() {
  const seq = ++itemsSeq, counting = document.body.classList.contains("sheet-open");
  const p = listParams({ limit: counting ? 0 : F.n, offset: (F.page - 1) * F.n });
  if (!counting) skeletons(F.n);
  const d = await api("/api/items?" + p);
  if (seq !== itemsSeq) return;
  if (counting) {
    itemsStale = true;
    lastTotal = d.total;
    renderFilters(d);
    renderQuick(d.total);
    return;
  }
  itemsStale = false;
  const pages = Math.max(1, Math.ceil(d.total / F.n));
  if (F.page > pages) { F.page = pages; writeUrl(false); return loadItems(); }
  lastTotal = d.total;
  SCORE_ON = !!d.score_on;
  renderFilters(d);
  markMenu();
  $("#list-title").replaceChildren(L("Médiathèque"), " ", el("span", { class: "n" }, fmt(d.total)), d.size ? el("span", { class: "n lt-size" }, " · " + size(d.size)) : "");
  lastScan = d.last_scan || 0;
  showScanAgo();
  hqSync();
  syncView();
  $("#grid").hidden = VIEW === "table";
  $("#ltable").hidden = VIEW !== "table";
  if (VIEW === "table") { $("#grid").replaceChildren(); renderTable(d.items); }
  else { $("#ltable").replaceChildren(); $("#grid").replaceChildren(...d.items.map(tile)); }
  if (!d.total) {
    $("#ltable").hidden = true; $("#grid").hidden = false;
    $("#grid").replaceChildren(el("p", { class: "muted empty" }, F.q || F.type || activeFilters()
      ? L("Aucun titre pour ces filtres.")
      : L`Aucun titre ici : lancez un scan ${SRV_DE} ou choisissez un autre statut.`));
  }
  renderPager($("#pager-top"), d.total, pages);
  renderPager($("#pager-bottom"), d.total, pages);
  renderQuick(d.total);
  if (F.badges || !$("#badges-panel").hidden) guard(loadBadges)();
  if (F.repose || !$("#repose-panel").hidden) guard(loadRepose)();
}

function goPage(page) {
  if (page === F.page) return;
  F.page = page;
  writeUrl(true);
  pageGuard("tab-items", loadItems)();
  window.scrollTo({ top: 0, behavior: "smooth" });
}

function setFilter(key, value, push = true) {
  if (!$("#drawer").hidden) closeDrawer(false); // filtre choisi dans la barre latérale pendant qu'une fiche est ouverte
  F[key] = value;
  F.page = 1;
  writeUrl(push);
  pageGuard("tab-items", loadItems)();
}
$("#f-type").addEventListener("click", (e) => {
  const b = e.target.closest("button[data-v]");
  if (!b || b.dataset.v === F.type) return;
  document.querySelectorAll("#f-type button").forEach((x) => x.setAttribute("aria-pressed", String(x === b)));
  setFilter("type", b.dataset.v);
});
$("#f-sort").addEventListener("change", (e) => {
  localStorage.setItem("postero.sort", e.target.value); // le tri choisi reste d'une visite à l'autre
  setFilter("sort", e.target.value);
});
$("#f-limit").addEventListener("change", (e) => {
  // Garde en vue le premier titre affiché en changeant le nombre par page.
  const firstIndex = (F.page - 1) * F.n;
  F.rows = Number(e.target.value);
  F.n = F.rows * F.cols;
  localStorage.setItem("postero.rows", String(F.rows));
  F.page = Math.floor(firstIndex / F.n) + 1;
  writeUrl(true);
  pageGuard("tab-items", loadItems)();
});
let qTimer;
$("#f-q").addEventListener("input", (e) => {
  $("#f-q-clear").hidden = !e.target.value;
  clearTimeout(qTimer);
  qTimer = setTimeout(() => setFilter("q", e.target.value.trim(), false), 300);
});
// Croix de la recherche : vide le champ tout de suite et garde le curseur dedans pour une nouvelle saisie.
$("#f-q-clear").addEventListener("click", () => {
  clearTimeout(qTimer);
  $("#f-q").value = "";
  $("#f-q-clear").hidden = true;
  $("#f-q").focus();
  if (F.q) setFilter("q", "", false);
});
let listSearch = listPart(location.search);
function listPart(search) {
  const u = new URLSearchParams(search), tab = u.get("tab");
  if (tab && tab !== "items") return "";  // une autre page que la Médiathèque
  for (const k of ["item", "tab", "sub"]) u.delete(k);
  return u.toString() || (tab ? "status=all" : "");  // « ?tab=items » : la Médiathèque sans filtre
}
window.addEventListener("popstate", () => {
  const item = new URLSearchParams(location.search).get("item");
  if (item) { if (S.item?.id !== item || $("#drawer").hidden) guard(openDrawer)(item, false); }
  else if (!$("#drawer").hidden) {
    // Précédent du navigateur dans un modèle modifié : on reste si la personne le demande.
    if (S.model && modelDirty() && !confirm(MODEL_LEAVE)) { history.pushState({ model: M.name }, ""); return; }
    showDrawer(false);
  }
  if (listPart(location.search) !== listSearch) { listSearch = listPart(location.search); showRoute(); }
  const media = history.state?.media, mtitle = history.state?.mtitle;
  if (media && $("#drawer").hidden && !$("#media").open) guard(openMedia)(media, false);
  else if (mtitle && !$("#media").open) guard(openTitle)(mtitle, false);
  else if (!media && !mtitle && $("#media").open) $("#media").close();
});
// Accueil : l'adresse sans filtre de liste (« / ») ; la liste des titres a toujours au moins son statut dans l'adresse.
// Page connue : une section de la page, ou Manquants (la section de l'Activité, sans ses onglets).
const hasPage = (/** @type {string} */ tab) => tab === "missing" || !!document.getElementById("tab-" + tab);
function showRoute() {
  readUrl();
  const pg = new URLSearchParams(location.search).get("tab");
  if (pg && pg !== "items" && hasPage(pg)) { if (document.body.dataset.tab !== pg) setTab(pg); return; }
  if (!listPart(location.search)) { if (document.body.dataset.tab !== "home") setTab("home"); return; }
  if (document.body.dataset.tab !== "items") setTab("items");
  pageGuard("tab-items", loadItems)();
}
window.matchMedia("(max-width: 600px)").addEventListener("change", () => pageGuard("tab-items", loadItems)());
// Échap (retour du 24 décembre 2026) : ferme la fenêtre du dessus, et elle seule, même là où le navigateur ne le fait pas.
// Les fenêtres s'empilent dans l'ordre d'ouverture ; « cancel » garde la fermeture propre à chacune (fiche, sauvegarde…).
// iPhone : ni zoom au pincement ni au double toucher (demandes du 24 décembre 2026 ; le double toucher : touch-action
// dans la feuille de style). Les champs passent en 16 px sur écran tactile : sinon l'iPhone zoome à la saisie et on
// ne pourrait plus revenir en arrière.
for (const t of ["gesturestart", "gesturechange"]) document.addEventListener(t, (e) => e.preventDefault(), { passive: false });
document.addEventListener("touchmove", (e) => { if (e.touches.length > 1) e.preventDefault(); }, { passive: false });
// Feuille « Filtres » du téléphone : Activité y range ses filtres à chaque dessin ; le Journal y prête ses listes, rendues
// à la fermeture.
const phone = matchMedia("(max-width:600px)");
const flDlg = /** @type {HTMLDialogElement} */ ($("#fl-dlg"));
let flBack = /** @type {[HTMLElement[], HTMLElement] | null} */ (null);
/** @param {HTMLElement[]} nodes @param {HTMLElement} [back] */
function flOpen(nodes, back) { $("#fl-body").replaceChildren(...nodes); flBack = back ? [nodes, back] : null; flDlg.showModal(); }
flDlg.addEventListener("close", () => { if (flBack) { flBack[1].append(...flBack[0]); flBack = null; } });
flDlg.addEventListener("click", (e) => { if (e.target === flDlg) flDlg.close(); });  // toucher le voile ferme
$("#fl-x").addEventListener("click", () => flDlg.close());
const DLG_STACK = /** @type {HTMLDialogElement[]} */ ([]);
const dlgShow = HTMLDialogElement.prototype.showModal;
HTMLDialogElement.prototype.showModal = function () {
  dlgShow.call(this);
  const i = DLG_STACK.indexOf(this); if (i >= 0) DLG_STACK.splice(i, 1);
  DLG_STACK.push(this);
};
function escTopDialog() {
  for (let i = DLG_STACK.length - 1; i >= 0; i--) if (!DLG_STACK[i].open) DLG_STACK.splice(i, 1);
  const top = DLG_STACK[DLG_STACK.length - 1];
  if (!top) return false;
  if (top.dispatchEvent(new Event("cancel", { cancelable: true }))) top.close();
  return true;
}
// Flèches gauche et droite : page précédente ou suivante (hors saisie, tiroir fermé).
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && mdMenu) { closeMdMenu(true); return; }
  if (e.key === "Escape" && popM) { closePopMenu(true); return; }
  if (e.key === "Escape" && !e.defaultPrevented && escTopDialog()) { e.preventDefault(); return; }
  if (document.querySelector("dialog[open]")) return;  // une fenêtre ouverte garde ses touches
  // ⌘K / Ctrl+K : le champ de recherche de la page, sinon la page Rechercher
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
    e.preventDefault();
    const f = [...document.querySelectorAll("main section:not([hidden]) label.search input")].find((x) => x.offsetParent);
    if (f) f.focus(); else { showTab("search", true); $("#rq-in").focus(); }
    return;
  }
  if (e.key === "Escape" && !$("#drawer").hidden) { closeDrawer(); return; }
  if ((e.ctrlKey || e.metaKey) && e.key === "Enter" && !$("#drawer").hidden) {
    e.preventDefault();
    if (S.model) $("#m-save").click();
    else if (!$("#a-go-next").disabled) $("#a-go-next").click();
    return;
  }
  if (e.altKey || e.ctrlKey || e.metaKey || e.shiftKey) return;
  if (!$("#drawer").hidden && !e.target.closest("input, select, textarea, [contenteditable], [role=tab]")) {
    if (S.model) return;
    if (e.key === "ArrowLeft") goNeighbor("prev");
    if (e.key === "ArrowRight") goNeighbor("next");
    return;
  }
  if ($("#tab-items").hidden || !$("#drawer").hidden) return;
  if (e.target.closest("input, select, textarea, [contenteditable]")) return;
  const pages = Math.max(1, Math.ceil(lastTotal / F.n));
  if (e.key === "ArrowLeft" && F.page > 1) goPage(F.page - 1);
  if (e.key === "ArrowRight" && F.page < pages) goPage(F.page + 1);
});
// Scan : bouton de la grille et bouton « Scanner » sous les médiathèques (Réglages › Serveur). Les deux attendent
// la fin du scan ; ensuite la grille, les médiathèques et l'état du scan des Réglages sont relus.
const scanLabel = [...$("#scan").childNodes];
async function runScan() {
  const other = $("#libs-scan");
  const label = other ? [...other.childNodes] : [];
  $("#scan").disabled = true;
  $("#scan").replaceChildren(scanLabel[0], L("Scan en cours…"));
  if (other) { other.disabled = true; other.replaceChildren(label[0], L("Scan en cours…")); }
  try {
    const r = await api("/api/scan", { method: "POST" });
    toast(nt(r.total, "{n} titre lu dans {srv}", "{n} titres lus dans {srv}")
      + (r.badges_new ? nt(r.badges_new, " · {n} affiche aux badges à refaire", " · {n} affiches aux badges à refaire") : ""), true);
    refreshMenuCounts().catch(() => {});
    if (listPart(location.search)) { F.page = 1; writeUrl(false); await loadItems(); }  // « / » : l'accueil reste l'accueil
    if (document.body.dataset.tab === "home") await loadHome();
    api("/api/settings").then((s) => showScanInfo(s.scan)).catch(() => {});
    await renderEmbyLibs().catch(() => {});
  } finally {
    $("#scan").disabled = false;
    $("#scan").replaceChildren(...scanLabel);
    if (other?.isConnected) { other.disabled = false; other.replaceChildren(...label); }
  }
}
$("#scan").addEventListener("click", guard(runScan));

// Ordinateur : « il y a 2 h » à côté du bouton Scanner, au-dessus de la grille ; la date au survol.
let lastScan = 0;
function ago(t) {
  const m = Math.max(0, Math.round((Date.now() / 1000 - t) / 60));
  if (m < 1) return L("à l'instant");
  if (m < 60) return L`il y a ${m} min`;
  const h = Math.round(m / 60);
  if (h < 48) return L`il y a ${h} h`;
  return L`il y a ${Math.round(h / 24)} jours`;
}
function showScanAgo() {
  $("#scan-ago").textContent = lastScan ? ago(lastScan) : L("jamais scanné");
  $("#scan-ago").title = lastScan ? L("Dernier scan : ") + new Date(lastScan * 1000).toLocaleString(LOCALE, { dateStyle: "medium", timeStyle: "short" }) : "";
  $("#scan").title = lastScan ? L("Dernier scan ") + ago(lastScan) : L("Jamais scanné");
}
setInterval(() => { if (!$("#tab-items").hidden) showScanAgo(); }, 60000);

// --- éditeur ------------------------------------------------------------------
const S = { item: null, source: null, thumb: "", style: null, fonts: [], presets: {}, req: 0,
  tab: "tpdb", tabTouched: false, n: {}, tpdbOn: true, nManual: 0, nRedhead: null, logos: null, model: false };

// Une saison a son propre style retenu (numéro de saison en grand, nom de la série en texte 1).
const isSeason = (item) => item?.type === "Season";
const titleOf = (item) => (isSeason(item) && item.series_name) || item.display;
const textLayer = (o) => ({ enabled: true, text: "", font: "", size: 90, color: "#ffffff", position: "bottom", offset: 0, align: "center",
  upper: false, shadow: true, stroke: 0, stroke_color: "#000000", fit: true, split: false, ...o });
const defaultStyle = (item) => ({
  frame: { enabled: true, thickness: 20, color: "#ffffff" },
  gradient: { enabled: true, color: "#000000", opacity: 85, height: 40, position: "bottom" },
  texts: [
    textLayer({ text: titleOf(item), offset: isSeason(item) ? -150 : 0 }),
    textLayer({ size: 50, position: "top" }),
  ],
  // Logo TMDB à la place du texte 1 (ref : le logo choisi pour ce titre, jamais retenu d'un titre à l'autre).
  logo: { enabled: false, ref: "", width: 70, height: 22, position: "bottom", offset: isSeason(item) ? -150 : 0,
    align: "center", shadow: true, mono_on: false, mono_color: "#ffffff" },
  // Numéro de saison en grand (saisons seulement) : « {n} » devient le numéro, la saison 0 prend le texte des spéciaux.
  season: textLayer({ enabled: isSeason(item), text: "SAISON {n}", special: L("SPÉCIAUX"), size: 110 }),
  // Badges de qualité lus dans Emby au scan (films) : ceux cochés ici sont posés dans le coin choisi.
  badges: { enabled: false, corner: "top-right", size: 34, color: "#ffffff", bg: "#000000", opacity: 70,
    show_4k: true, show_hdr: true, show_dv: true, show_atmos: true },
});

// Réglages de style retenus sur l'appareil d'une affiche à l'autre (et dans les modèles de style). Le texte 1,
// le nom du titre, est gardé sous la forme « {titre} » : il prend le nom du titre suivant, même retouché ici,
// sauf s'il a été vidé. Le texte 2 est gardé tel quel.
const TITLE = "{titre}";
const clone = (o) => JSON.parse(JSON.stringify(o));
function styleOut(style, item) {
  const s = clone(style);
  s.texts.forEach((t, i) => {
    if (item && (t.text === item.display || t.text === titleOf(item) || (i === 0 && t.text.trim()))) t.text = TITLE;
  });
  if (s.logo) s.logo.ref = "";
  if (s.season) delete s.season.number;
  return s;
}
// Style d'un modèle : sans le contenu des textes.
function presetOut(style) {
  const s = clone(style);
  (s.texts || []).forEach((t) => { if (t && typeof t === "object") delete t.text; });
  return s;
}
function styleIn(saved, item) {
  const d = defaultStyle(item);
  if (!saved || typeof saved !== "object") return d;
  const s = { frame: { ...d.frame, ...saved.frame }, gradient: { ...d.gradient, ...saved.gradient },
    texts: d.texts.map((t, i) => ({ ...t, ...(saved.texts || [])[i] })),
    logo: { ...d.logo, ...saved.logo, ref: "" },
    season: { ...d.season, ...saved.season, ...(isSeason(item) && !saved.season ? { enabled: true } : {}) },
    badges: { ...d.badges, ...saved.badges } };
  s.texts.forEach((t) => { t.text = String(t.text ?? "").split(TITLE).join(titleOf(item)); });
  return s;
}
// Style envoyé au serveur : numéro de la saison, couleur unique du logo ; pas de couche saison hors des saisons.
function styleSend(style = S.style, item = S.item) {
  const s = clone(style);
  s.season = isSeason(item) && s.season.enabled ? { ...s.season, number: item.idx ?? null } : { enabled: false };
  s.logo = { ...s.logo, enabled: s.logo.enabled && !!s.logo.ref, mono: s.logo.mono_on ? s.logo.mono_color : "" };
  s.badges = { ...s.badges, items: qualityBadges(item, s.badges) };
  // Modèle : le texte 2 est vide sur l'exemple ; « Texte 2 » montre sa place pendant que son bloc est ouvert.
  if (S.model && style === S.style && S.sec === "Texte 2" && !String(s.texts[1]?.text || "").trim()) s.texts[1].text = "Texte 2";
  return s;
}
// Badges posés pour ce titre : sa qualité dans Emby, limitée aux badges cochés ; Dolby Vision remplace HDR.
const quality = (item) => String(item?.quality || "").split(",").filter(Boolean);
function qualityBadges(item, b) {
  const on = { "4K": b.show_4k, HDR: b.show_hdr, DV: b.show_dv, ATMOS: b.show_atmos };
  const q = quality(item).filter((k) => on[k]);
  return q.includes("DV") ? q.filter((k) => k !== "HDR") : q;
}
const store = {
  get(k) { try { return JSON.parse(localStorage.getItem(k)); } catch { return null; } },
  set(k, v) { try { if (v == null) localStorage.removeItem(k); else localStorage.setItem(k, JSON.stringify(v)); } catch { /* plein ou bloqué */ } },
};
const styleKey = (item) => isSeason(item) ? "postero.style.season" : "postero.style";
const rememberStyle = () => { if (S.item && S.style && !S.model) store.set(styleKey(S.item), styleOut(S.style, S.item)); };
// « Telle quelle » retenu par type de source (TMDB et l'affiche de la série, fond d'une saison, sont retouchées
// par défaut, les autres non).
const rawPref = (kind) => store.get("postero.raw")?.[kind] ?? (kind !== "tmdb" && kind !== "series");

function thumb(kind, ref, src, caption) {
  const f = el("figure", { onclick: () => selectSource(kind, ref, src, f) },
    el("img", { src, loading: "lazy", alt: "" }), el("figcaption", { title: caption }, caption));
  return f;
}

// --- fiche d'un titre (modale) ----------------------------------------------------
// La fiche remplace la liste sous le menu ; ?item= dans l'adresse la rouvre au rechargement
// et le bouton Précédent du navigateur la ferme. La position dans la grille est restaurée.
// Hauteur réelle du menu (il passe sur deux lignes sur petit écran) : l'en-tête de la fiche se colle dessous.
// Bordure comprise (retour du 25 décembre 2026) : la marge de l'encoche (env(safe-area-inset-top)) arrive parfois
// après le premier calcul sur iPhone ; sans elle, la barre des filtres se collait à moitié sous le menu.
new ResizeObserver(([e]) => document.documentElement.style.setProperty("--head-h", /** @type {HTMLElement} */ (e.target).offsetHeight + "px"))
  .observe($("header"), { box: "border-box" });
let scrollBefore = 0;
// La fiche remplace la grille (le menu reste à côté sur ordinateur) : le focus va sur son titre à l'ouverture,
// puis revient à la vignette (ou au bouton) d'où elle a été ouverte, sinon au début de la grille.
let drawerOpener = null;
function showDrawer(on) {
  const open = !$("#drawer").hidden;
  if (on === open) return;
  if (on) {
    scrollBefore = window.scrollY;
    const a = /** @type {HTMLElement} */ (document.activeElement);
    drawerOpener = a && a !== document.body ? { el: a, id: a.dataset?.id } : null;
  }
  $("#drawer").hidden = !on;
  $("#contenu").hidden = on;  // un seul contenu principal à la fois : la fiche ou la page
  if (!on && S.model) endModel();
  document.body.classList.toggle("modal-open", on);
  window.scrollTo(0, on ? 0 : scrollBefore);
  if (on) $("#d-title").focus({ preventScroll: true });
  else {
    const o = drawerOpener;
    const back = o && (o.el.isConnected && o.el.offsetParent ? o.el
      : o.id && document.querySelector(`#grid .tile[data-id="${CSS.escape(o.id)}"]`));
    (back || $("#grid .tile") || $("#grid"))?.focus({ preventScroll: true });
    drawerOpener = null;
    refreshMenuCounts().catch(() => {});  // statut changé dans l'éditeur
    if (UPDATE.ready) setTimeout(reloadIfQuiet);  // fiche fermée : bon moment pour passer à la nouvelle version
  }
}

function closeDrawer(useHistory = true) {
  if ($("#drawer").hidden) return;
  if (S.model) {  // éditeur d'un modèle : retour aux Réglages, après confirmation s'il a été modifié
    if (useHistory && modelDirty() && !confirm(MODEL_LEAVE)) return;
    M.leaving = true;
    if (useHistory && history.state?.model) history.back(); else showDrawer(false);
    return;
  }
  if (useHistory && history.state?.item) { history.back(); return; }
  const u = new URLSearchParams(location.search);
  u.delete("item");
  history.replaceState(null, "", location.pathname + (u.toString() ? "?" + u : ""));
  showDrawer(false);
}

// push : true ajoute une entrée d'historique (ouverture depuis la grille) ; "replace" la remplace
// (passage au titre voisin : Précédent du navigateur et Échap ramènent toujours à la grille).
/** @param {string} id @param {boolean | "replace"} [push] */
async function openDrawer(id, push = true) {
  if (S.model) endModel();
  if (push) {
    const u = new URLSearchParams(location.search);
    u.set("item", id);
    history[push === "replace" ? "replaceState" : "pushState"]({ item: id }, "", location.pathname + "?" + u);
  }
  loadNeighbors(id).catch(() => {});
  const d = await api("/api/items/" + id);
  S.item = d; S.source = null; S.logos = null; S.style = styleIn(store.get(styleKey(d)), d);
  srcSummary();
  $("#d-title").textContent = d.display;
  $("#d-meta").textContent = [d.year, KIND[d.type], quality(d).join(" ").replace("DV", "Dolby Vision").replace("ATMOS", "Atmos")].filter(Boolean).join(" · ");
  showBadgesNotice(d);
  showReposeNotice(d);
  const t = d.target;
  $("#d-target").textContent = t.api_only || (t.error ? L("Écriture impossible : ") + t.error
    : L`Fichier visé : ${t.dir}/${t.file}${t.dir_exists ? "" : L(" (dossier introuvable pour Postero)")}`);
  $("#d-target").title = t.reason || "";
  $("#p-hint").hidden = true; showResult("");
  $("#c-lang").value = "";
  S.match = null; $("#tm-match").hidden = true; closeTmSearch(false);
  // Avant / après : l'affiche actuelle d'Emby à gauche du curseur, l'aperçu à droite.
  $("#cmp").classList.remove("no-before");
  $("#before").src = `/api/emby-image/${d.id}?w=600&v=${Date.now()}`;
  setSplit(50);
  Object.assign(S, { tabTouched: false, n: {}, tpdbOn: true, nManual: 0, nRedhead: null });
  for (const k of ["tpdb", "import", "tmdb", "fanart"]) { $(`#t-${k} .n`).textContent = ""; $("#t-" + k).classList.remove("empty"); }
  $("#c-fanart").replaceChildren(); $("#c-fanart-msg").textContent = "";
  $("#t-tpdb").hidden = false;
  showTab(d.status === "redhead" ? "import" : "tpdb");
  updateActions();
  showDrawer(true);
  const cur = thumb("emby", d.id, `/api/emby-image/${d.id}?w=200&v=${Date.now()}`, L("Affiche actuelle"));
  const box = el("div", { class: "thumbs" }, cur);
  if (isSeason(d) && d.parent_id) { // fond d'une saison : l'affiche de la série, retouchée avec le numéro
    S.seriesFig = thumb("emby", d.parent_id, `/api/emby-image/${d.parent_id}?w=200&v=${Date.now()}`, L("Affiche de la série"));
    box.append(S.seriesFig);
  } else S.seriesFig = null;
  $("#c-current").replaceChildren(box);
  guard(renderFamily)(d);
  buildStyle(true);
  selectSource("emby", d.id, "", cur); // l'affiche actuelle d'Emby s'affiche en premier, dans l'aperçu
  guard(loadTpdb)(false);
  guard(loadFanart)();
  await loadCandidates();
}

// Titres précédent et suivant dans la liste filtrée de la grille (toutes pages confondues).
const NB = { prev: null, next: null, req: 0 };
async function loadNeighbors(id) {
  const req = ++NB.req; // une réponse lente d'un titre quitté entre-temps est ignorée
  NB.prev = NB.next = null;
  for (const k of ["prev", "next"]) { $("#d-" + k).disabled = true; $("#d-" + k).title = ""; }
  $("#d-pos").textContent = "";
  $("#a-go-next").disabled = true;
  const p = listParams();
  const d = await api(`/api/items/${id}/neighbors?` + p);
  if (req !== NB.req) return;
  Object.assign(NB, { prev: d.prev, next: d.next });
  for (const k of ["prev", "next"]) {
    const n = d[k], b = $("#d-" + k);
    b.disabled = !n;
    b.title = n ? `${k === "prev" ? L("Précédent") : L("Suivant")} : ${n.display}${n.year ? ` (${n.year})` : ""} (${k === "prev" ? "←" : "→"})` : "";
  }
  $("#d-pos").textContent = `${d.position} / ${d.total}`;
  $("#a-go-next").disabled = !d.next;
  $("#a-go-next").title = d.next ? L`Enregistrer, puis ouvrir ${d.next.display} (Ctrl + Entrée)` : L("Dernier titre de la liste");
}
function goNeighbor(k) {
  if (!NB[k]) return;
  window.scrollTo(0, 0);
  guard(openDrawer)(NB[k].id, "replace");
}
$("#d-prev").addEventListener("click", () => goNeighbor("prev"));

// Onglets des sources. Tant qu'on n'a pas cliqué un onglet, le premier qui a des affiches s'ouvre :
// importées, puis ThePosterDB, puis TMDB.
const SOURCES = ["tpdb", "import", "tmdb", "fanart", "emby"];
function showTab(k, byUser = false) {
  if (byUser) S.tabTouched = true;
  S.tab = k;
  for (const t of SOURCES) {
    $("#t-" + t).setAttribute("aria-selected", String(t === k));
    $("#t-" + t).tabIndex = t === k ? 0 : -1;  // un seul arrêt de Tab ; les flèches passent d'un onglet à l'autre
    $("#p-" + t).hidden = t !== k;
  }
}
function setCount(k, n) {
  S.n[k] = n;
  $(`#t-${k} .n`).textContent = n == null ? "" : String(n);
  $("#t-" + k).classList.toggle("empty", n === 0);
  srcSummary();
  if (S.tabTouched) return;
  const pick = ["import", "tpdb", "tmdb", "fanart"].find((t) => S.n[t] > 0 && (t !== "tpdb" || S.tpdbOn));
  if (pick) showTab(pick);
  else if ($("#t-" + S.tab)?.hidden) showTab("import");  // onglet masqué (source coupée dans les Réglages)
}
$(".tabs").addEventListener("click", (e) => {
  const b = e.target.closest("[role=tab]");
  if (b) showTab(b.dataset.src, true);
});
// Clavier : flèches gauche et droite, Début et Fin, comme les onglets du Journal (onglets masqués sautés).
$(".tabs").addEventListener("keydown", (e) => {
  const tabs = [...document.querySelectorAll(".tabs [role=tab]:not([hidden])")];
  const i = tabs.indexOf(e.target.closest("[role=tab]"));
  const to = { ArrowRight: i + 1, ArrowLeft: i - 1, Home: 0, End: tabs.length - 1 }[e.key];
  if (to == null || !tabs.length) return;
  e.preventDefault();
  const b = tabs[(to + tabs.length) % tabs.length];
  showTab(b.dataset.src, true); b.focus();
});

// Curseur avant / après : le champ « range », ou un glisser directement sur l'image.
function setSplit(v) {
  v = Math.max(0, Math.min(100, Math.round(v)));
  $("#cmp").style.setProperty("--split", v + "%");
  $("#split").value = v;
}
$("#split").addEventListener("input", (e) => setSplit(Number(e.target.value)));
$("#before").addEventListener("error", () => $("#cmp").classList.add("no-before"));
{
  const box = $("#cmp");
  const at = (e) => { const r = box.getBoundingClientRect(); setSplit(((e.clientX - r.left) / r.width) * 100); };
  box.addEventListener("pointerdown", (e) => { box.setPointerCapture(e.pointerId); at(e); });
  box.addEventListener("pointermove", (e) => { if (box.hasPointerCapture(e.pointerId)) at(e); });
}
$("#d-next").addEventListener("click", () => goNeighbor("next"));

// ThePosterDB : page 1 à l'ouverture ; « Voir plus » charge la page suivante, sur clic seulement.
const TP = { page: 1, results: [], user: "", title: null, cached: true };
function tpdbThumb(r) {
  const f = thumb("tpdb", String(r.id), r.thumb || "", r.user || L("artiste inconnu"));
  f.querySelector("img").referrerPolicy = "no-referrer";
  if (r.mine) f.classList.add("mine");
  return f;
}
function tpdbMessage() {
  const n = TP.results.length, mine = TP.results.filter((r) => r.mine).length, t = TP.title;
  const name = `${t.name}${t.year ? ` (${t.year})` : ""}`;
  $("#c-tpdb-msg").replaceChildren(
    n ? L`${n} affiche(s) les plus téléchargées` + (!TP.user ? "" : mine ? L`, dont ${mine} de ${TP.user}` : L`, aucune de ${TP.user}`) + " · " : L("Aucune affiche · "),
    el("a", { href: t.url, target: "_blank", rel: "noopener noreferrer" }, L`${name} sur ThePosterDB`),
    TP.cached ? L(" (résultat gardé en mémoire)") : "");
}
async function loadTpdb(refresh, page = 1) {
  const id = S.item.id, box = $("#c-tpdb"), msg = $("#c-tpdb-msg"), more = $("#c-tpdb-more");
  more.hidden = true;
  if (page === 1) { box.replaceChildren(); msg.textContent = L("Recherche sur ThePosterDB…"); }
  else { more.hidden = false; more.disabled = true; more.textContent = L("Chargement…"); }
  let d;
  try {
    d = await api(`/api/items/${id}/tpdb?refresh=${refresh ? "true" : "false"}&page=${page}`);
  } finally {
    more.disabled = false; more.textContent = L("Voir plus");
  }
  if (S.item.id !== id) return;
  if (!d.enabled || d.unsupported) {  // désactivé, ou collection (ThePosterDB n'est pas interrogé)
    S.tpdbOn = false; $("#t-tpdb").hidden = true; msg.textContent = "";
    setCount("tpdb", null); return;
  }
  if (d.error) {
    if (page > 1) { toast(d.error); more.hidden = false; return; }
    msg.textContent = d.error; setCount("tpdb", 0); return;
  }
  if (!d.title) {
    msg.textContent = L`Aucun titre trouvé sur ThePosterDB pour « ${d.searched.join(" » / « ")} ».`;
    setCount("tpdb", 0); return;
  }
  if (page === 1) Object.assign(TP, { results: [], user: d.user, title: d.title, cached: d.cached });
  else TP.cached = TP.cached && d.cached;
  const seen = new Set(TP.results.map((r) => r.id));
  const fresh = d.results.filter((r) => !seen.has(r.id));
  TP.page = page;
  TP.results.push(...fresh);
  box.append(...fresh.map(tpdbThumb));
  tpdbMessage();
  more.hidden = !d.more;
  more.title = L`Page ${page + 1} sur ThePosterDB (une requête)`;
  setCount("tpdb", TP.results.length);
}
$("#c-tpdb-more").addEventListener("click", guard(() => loadTpdb(false, TP.page + 1)));
$("#c-tpdb-reload").addEventListener("click", guard(() => loadTpdb(true)));

// Fanart.tv : une requête à l'ouverture de la fiche (réponse gardée 7 jours), seulement si une clé est enregistrée.
async function loadFanart() {
  const id = S.item.id;
  const d = await api(`/api/items/${id}/fanart?languages=${encodeURIComponent($("#c-lang").value)}`);
  if (S.item.id !== id) return;
  $("#t-fanart").hidden = !d.enabled;
  if (!d.enabled) { setCount("fanart", null); return; }
  $("#c-fanart-msg").textContent = d.error || (d.results.length ? "" : L("Aucune affiche sur Fanart.tv pour ce titre."));
  $("#c-fanart").replaceChildren(...d.results.map((p) =>
    thumb("fanart", p.url, p.thumb, L`${(LANG_NAMES[p.lang] || p.lang).toLowerCase()} · ${p.likes} j'aime`)));
  setCount("fanart", d.results.length);
}

// Correspondance TMDB du titre (la série pour une saison, choix du 15 décembre 2026) : d'après le serveur,
// choisie à la main, devinée d'après le titre, ou aucune. « Changer » cherche sur TMDB pour choisir le bon titre ;
// le choix est gardé dans Postero (affiches TMDB, Fanart.tv, affiches importées, lot), jamais écrit dans le serveur.
const TM_KIND = { movie: "film", tv: L("série"), collection: "saga" };
const tmName = (t, y) => t ? `${t}${y ? ` (${y})` : ""}` : "";
function renderMatch(m) {
  S.match = m;
  $("#tm-match").hidden = !m;
  if (!m) { closeTmSearch(false); return; }
  const tmdbLink = (id) => el("a", { href: `https://www.themoviedb.org/${m.kind}/${id}`, target: "_blank", rel: "noopener noreferrer" }, `n° ${id}`);
  const src = {
    emby: [L`D'après ${SRV}`],
    manual: [L("Choisie à la main"), m.emby ? L`${SRV} indiquait n° ${m.emby}` : ""],
    guess: [L("Devinée d'après le titre : à vérifier")],
    none: [L`${SRV} n'a pas de numéro TMDB pour ce titre`],
  }[m.source].filter(Boolean);
  $("#tm-name").textContent = m.id ? tmName(m.title, m.year) || `n° ${m.id}` : L("Aucune correspondance TMDB");
  const parts = [m.series ? L("Pour toute la série") : "", ...src].filter(Boolean).join(" · ");
  $("#tm-src").replaceChildren(parts, ...(m.id ? [" · ", tmdbLink(m.id)] : []));
  $("#tm-match").classList.toggle("guess", m.source === "guess" || m.source === "none");
  $("#tm-change").textContent = m.id ? L("Changer") : L("Chercher");
  $("#tm-search-h").textContent = m.series ? L("Chercher la série sur TMDB") : L`Chercher le bon titre sur TMDB`;
  $(".tm-form").classList.toggle("no-year", m.kind === "collection");
  const reset = $("#tm-reset");
  reset.hidden = m.source !== "manual";
  reset.textContent = m.emby ? L`Revenir à la correspondance ${SRV_DE}` : L("Oublier ce choix");
  if (!$("#tm-search").hidden && $("#tm-search").dataset.item !== S.item.id) closeTmSearch(false);
}
function openTmSearch() {
  const m = S.match;
  $("#tm-search").hidden = false;
  $("#tm-search").dataset.item = S.item.id;
  $("#tm-change").setAttribute("aria-expanded", "true");
  $("#tm-q").value = m.query || "";
  $("#tm-y").value = m.query_year ? String(m.query_year) : "";
  $("#tm-res").replaceChildren(); $("#tm-msg").textContent = "";
  $("#tm-q").focus();
  if (m.query) guard(tmSearch)();  // titre déjà rempli : les résultats tout de suite (une requête)
}
function closeTmSearch(focus = true) {
  if ($("#tm-search").hidden) return;
  $("#tm-search").hidden = true;
  $("#tm-change").setAttribute("aria-expanded", "false");
  if (focus) $("#tm-change").focus();
}
async function tmSearch() {
  const id = S.item.id, q = $("#tm-q").value.trim(), y = $("#tm-y").value.trim();
  if (!q) return;
  $("#tm-msg").textContent = L("Recherche sur TMDB…");
  const p = { q, ...(/^\d{4}$/.test(y) && S.match.kind !== "collection" ? { year: y } : {}) };
  let d;
  try { d = await api(`/api/items/${id}/tmdb/search?` + new URLSearchParams(p)); }
  catch (e) { if (S.item.id === id) $("#tm-msg").textContent = e.message; return; }
  if (S.item.id !== id) return;
  const m = S.match;
  $("#tm-msg").textContent = d.results.length ? nt(d.results.length, "{n} résultat sur TMDB.", "{n} résultats sur TMDB.")
    : L("Aucun résultat sur TMDB.") + (p.year ? L(" Essayez sans l'année.") : "");
  $("#tm-res").replaceChildren(...d.results.map((r) => {
    const cur = r.id === m.id, emby = r.id === m.emby && m.source === "manual";
    const sub = [r.original && r.original !== r.title ? r.original : "", TM_KIND[m.kind],
      cur ? (m.source === "guess" ? L("deviné") : L("actuel")) : "", emby ? L`celui ${SRV_DE}` : ""].filter(Boolean).join(" · ");
    return el("li", {}, el("button", {
      type: "button", class: "tm-pick" + (cur ? " cur" : ""), "aria-current": cur ? "true" : null,
      onclick: guard(() => tmPick(r.id, cur)),
    },
    r.thumb ? el("img", { class: "p", src: r.thumb, alt: "", loading: "lazy" }) : el("span", { class: "p", "aria-hidden": "true" }),
    el("span", { class: "t" }, el("b", {}, tmName(r.title, r.year) || `n° ${r.id}`), el("small", {}, sub),
      r.overview ? el("small", { class: "ov" }, r.overview) : "")));
  }));
}
async function tmPick(tmdb, cur) {
  // Le titre actuel : rien à changer, sauf une correspondance devinée, qui est alors confirmée.
  if (cur && S.match.source !== "guess") { closeTmSearch(); return; }
  await api(`/api/items/${S.item.id}/tmdb`, { json: { tmdb } });
  closeTmSearch();
  toast(L("Correspondance TMDB enregistrée"), true);
  await refreshMatch();
}
async function refreshMatch() {
  await Promise.all([loadCandidates(), $("#t-fanart").hidden ? null : loadFanart()]);
  if (F.notmdb) pageGuard("tab-items", loadItems)();
}
$("#tm-change").addEventListener("click", () => ($("#tm-search").hidden ? openTmSearch() : closeTmSearch()));
$("#tm-close").addEventListener("click", () => closeTmSearch());
$("#tm-search").addEventListener("submit", (e) => { e.preventDefault(); guard(tmSearch)(); });
$("#tm-search").addEventListener("keydown", (e) => { if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); closeTmSearch(); } });
$("#tm-reset").addEventListener("click", guard(async () => {
  await api(`/api/items/${S.item.id}/tmdb`, { json: { tmdb: null } });
  closeTmSearch();
  toast(S.match?.emby ? L`Correspondance ${SRV_DE} rétablie` : L("Choix oublié"), true);
  await refreshMatch();
}));

async function loadCandidates() {
  const id = S.item.id;
  $("#c-redhead").replaceChildren(el("span", { class: "muted" }, L("Chargement…")));
  $("#c-tmdb").replaceChildren();
  $("#c-tmdb-err").textContent = "";
  const [d] = await Promise.all([
    api(`/api/items/${id}/candidates?languages=${encodeURIComponent($("#c-lang").value)}`), loadManual(id)]);
  if (S.item.id !== id) return;
  $("#c-redhead").replaceChildren(...(d.redhead.length
    ? d.redhead.map((r) => thumb("import", r.rel, `/api/import/image?rel=${encodeURIComponent(r.rel)}&w=200`, `${r.title} ${r.year || ""} · ${r.score}`))
    : [el("span", { class: "muted" }, L("Aucune affiche importée ne correspond."))]));
  $("#c-tmdb-err").textContent = d.tmdb_error || "";
  renderMatch(d.match);
  $("#t-tmdb").hidden = d.tmdb_enabled === false;  // TMDB coupé dans les Réglages : pas d'onglet
  TM.all = d.tmdb; TM.min = d.tmdb_min_width || 0; TM.showSmall = false; TM.sim = null; TM.simBusy = false;
  TM.sort = d.tmdb_sort || TM.sort;
  if (TM.on === null && d.tmdb_sort) TM.on = d.tmdb_sort === "similar";
  renderTmdb();
  if (TM.on) guard(loadSimilar)();
  S.logos = d.logos || [];
  if (S.style.logo.enabled && !S.style.logo.ref && S.logos.length) { pickLogo(); schedulePreview(0); }
  renderLogos(); hints();
  S.nRedhead = d.redhead.length;
  setCount("import", S.nRedhead + S.nManual);
  setCount("tmdb", d.tmdb_enabled === false ? null : d.tmdb.length);
}

// Affiches ajoutées à la main dans la fiche : adresse, collage ou fichier. Gardées pour ce titre.
const manualSrc = (ref, w) => `/api/manual/image?ref=${encodeURIComponent(ref)}&w=${w}`;
async function loadManual(id = S.item.id, select = "") {
  const d = await api(`/api/items/${id}/manual`);
  if (S.item.id !== id) return;
  S.nManual = d.images.length;
  $("#c-manual").replaceChildren(...d.images.map((m) => {
    const f = thumb("manual", m.ref, manualSrc(m.ref, 200), L`ajoutée · ${m.width}×${m.height}`);
    const del = el("button", { type: "button", class: "m-del", title: L("Retirer cette image"), "aria-label": L("Retirer cette image") }, "✕");
    del.addEventListener("click", guard(async (e) => {
      e.stopPropagation();
      if (!confirm(L("Retirer cette image ajoutée ?"))) return;
      await api("/api/manual?ref=" + encodeURIComponent(m.ref), { method: "DELETE" });
      if (S.source?.kind === "manual" && S.source.ref === m.ref) S.source = null;
      await loadManual();
    }));
    f.append(del);
    if (m.ref === select) setTimeout(() => f.click());
    return f;
  }));
  if (S.nRedhead != null) setCount("import", S.nRedhead + S.nManual);
}
async function addManual(send) {
  const id = S.item.id;
  showTab("import", true);
  toast(L("Ajout de l'image…"), true);
  const r = await send(id);
  if (S.item.id !== id) return;
  await loadManual(id, r.ref);
  toast(L("Image ajoutée"), true);
}
const addUrl = (url) => addManual((id) => api(`/api/items/${id}/manual/url`, { json: { url } }));
const addFile = (file) => addManual((id) => {
  const fd = new FormData();
  fd.append("file", file, file.name || "image");
  return api(`/api/items/${id}/manual/upload`, { method: "POST", body: fd });
});
$("#m-add").addEventListener("submit", guard(async (e) => {
  e.preventDefault();
  const url = $("#m-url").value.trim();
  if (!url) { $("#m-url").focus(); return; }
  await addUrl(url);
  $("#m-url").value = "";
}));
$("#m-file").addEventListener("change", guard(async (e) => {
  const f = e.target.files[0];
  e.target.value = "";
  if (f) await addFile(f);
}));
// Coller une image (ou une adresse d'image) n'importe où dans la fiche, hors des champs de texte.
document.addEventListener("paste", (e) => {
  if ($("#drawer").hidden || !S.item || S.model) return;
  const file = [...(e.clipboardData?.files || [])].find((f) => f.type.startsWith("image/"));
  if (file) { e.preventDefault(); guard(addFile)(file); return; }
  const t = e.target;
  if (t.closest?.("input, textarea, select, [contenteditable]")) return;
  const text = (e.clipboardData?.getData("text") || "").trim();
  if (/^https?:\/\/\S+$/i.test(text)) { e.preventDefault(); guard(addUrl)(text); }
});
// Affiches TMDB plus petites que la largeur minimale des Réglages : masquées, un clic les montre.
// Si toutes sont petites, elles restent toutes visibles.
// Ordre « Ressemblance » (similar.py, choix du 16 décembre 2026) : dans chaque langue, les affiches proches de
// l'affiche actuelle du titre passent en tête, avec leur score. Le premier choix suit les Réglages, la bascule de la fiche vaut pour
// les titres suivants ; les scores sont demandés une fois par titre et par choix de langues.
const TM = { all: [], min: 0, showSmall: false, sort: "rating", on: null, sim: null, simBusy: false };
const SIM_BASE = { rating: L("Note"), votes: L("Votes"), size: L("Taille") };
const simScore = (p) => (TM.on && TM.sim ? TM.sim.scores[p.file_path] : undefined);
function simOrder(list) {
  if (!TM.on || !TM.sim) return list;
  const out = [];
  let group = [];
  const flush = () => { out.push(...group.sort((a, b) => (simScore(b) ?? -1) - (simScore(a) ?? -1))); group = []; };
  list.forEach((p, i) => { if (i && p.lang !== list[i - 1].lang) flush(); group.push(p); });
  flush();
  return out;
}
function renderSim() {
  $("#c-sim").hidden = !TM.all.length;
  $("#c-sim-base").textContent = SIM_BASE[TM.sort] || SIM_BASE.rating;
  $("#c-sim-base").setAttribute("aria-pressed", String(!TM.on));
  $("#c-sim-on").setAttribute("aria-pressed", String(!!TM.on));
  $("#c-sim-ref").hidden = !TM.on;
  const d = TM.sim;
  $("#c-sim-msg").textContent = !TM.on ? "" : TM.simBusy ? L("Calcul de la ressemblance…")
    : !d ? "" : d.scope === "none" ? L("Pas d'affiche actuelle à comparer.")
    : d.scope === "series" ? L("Pas d'affiche pour cette saison : comparées à celle de la série.")
    : L("Comparées à l'affiche actuelle du titre.");
}
async function loadSimilar() {
  const id = S.item.id, all = TM.all;
  if (!all.length || TM.sim || TM.simBusy) return;
  TM.simBusy = true; renderSim();
  try {
    const r = await api(`/api/items/${id}/similar`, { json: { cands: all.slice(0, 60).map((p) => ({ source: "tmdb", ref: p.file_path })) } });
    if (S.item?.id === id && TM.all === all) TM.sim = r;
  } finally {
    if (TM.all === all) { TM.simBusy = false; renderTmdb(); }
  }
}
$("#c-sim-base").addEventListener("click", () => { TM.on = false; renderTmdb(); });
$("#c-sim-on").addEventListener("click", () => { TM.on = true; renderTmdb(); guard(loadSimilar)(); });
function renderTmdb() {
  renderSim();
  const small = TM.all.filter((p) => p.small);
  const hide = !TM.showSmall && small.length < TM.all.length;
  const shown = simOrder(hide ? TM.all.filter((p) => !p.small) : TM.all);
  $("#c-tmdb").replaceChildren(...shown.map((p) => {
    const f = thumb("tmdb", p.file_path, p.thumb, L`${p.lang} · ${p.width}×${p.height}`);
    if (p.small) f.classList.add("small-img");
    if (S.source?.kind === "tmdb" && S.source.ref === p.file_path) f.classList.add("sel");
    const sc = simScore(p);
    if (sc !== undefined) f.prepend(el("span", { class: "sim-badge" + (sc >= 75 ? " hi" : ""), title: L`Ressemblance avec l'affiche actuelle : ${sc} %` }, L`${sc} %`));
    return f;
  }));
  const box = $("#c-tmdb-small");
  box.hidden = !small.length || small.length === TM.all.length;
  box.firstElementChild.textContent = hide
    ? nt(small.length, "Voir aussi {n} affiche de moins de {w} px de large", "Voir aussi {n} affiches de moins de {w} px de large", { w: TM.min })
    : L`Masquer les affiches de moins de ${TM.min} px`;
}
$("#c-tmdb-small button").addEventListener("click", () => { TM.showSmall = !TM.showSmall; renderTmdb(); });
$("#c-lang").addEventListener("change", guard(() => Promise.all([loadCandidates(), loadFanart()])));
$("#d-close").addEventListener("click", () => closeDrawer());
$("#d-back").addEventListener("click", () => closeDrawer());

// Téléphone et tablette (maquette du 8 décembre 2026) : le choix de l'affiche se replie à la main en une ligne
// (vignette choisie, sa source, « Changer ») pour arriver vite aux retouches ; replié, il le reste d'un titre à l'autre.
const SRC_NAMES = { import: L("Importée"), manual: L("Ajoutée"), tpdb: "ThePosterDB", tmdb: "TMDB", fanart: L("Fanart"), emby: L("Actuelle") };
function srcSummary() {
  const fig = S.source && document.querySelector("#drawer .src figure.sel");
  const img = $("#src-sum img");
  img.hidden = !fig;
  if (fig) img.src = fig.querySelector("img")?.src || "";
  const cap = fig?.querySelector("figcaption")?.textContent.trim();
  $("#src-sum b").textContent = !S.source ? L("Aucune affiche choisie")
    : S.source.kind === "emby" ? cap || L("Affiche actuelle") : [SRC_NAMES[S.source.kind] || L("Affiche"), cap].filter(Boolean).join(" · ");
  // Les sources qui ont des affiches, avec leur nombre.
  const found = [...document.querySelectorAll("#drawer .src .tabs button[data-src]:not([hidden])")]
    .filter((b) => S.n?.[b.dataset.src] > 0).map((b) => b.textContent.replace(/\s+/g, " ").trim());
  $("#src-sum small").textContent = found.length ? found.join(" · ") : L("Aucune autre affiche trouvée");
}
function foldSources(on, save = true) {
  $("#drawer .src").classList.toggle("folded", on);
  $("#src-fold").setAttribute("aria-expanded", String(!on));
  $("#src-sum").setAttribute("aria-expanded", String(!on));
  if (on) srcSummary();
  if (save) store.set("postero.srcFold", on);
}
$("#src-fold").addEventListener("click", () => foldSources(true));
$("#src-sum").addEventListener("click", () => foldSources(false));
foldSources(!!store.get("postero.srcFold"), false);

function selectSource(kind, ref, src, fig) {
  document.querySelectorAll("#drawer .src figure").forEach((f) => f.classList.remove("sel"));
  fig.classList.add("sel");
  S.source = { kind, ref };
  srcSummary();
  S.thumb = kind === "import" ? `/api/import/image?rel=${encodeURIComponent(ref)}&w=600`
    : kind === "manual" ? `/api/manual/image?ref=${encodeURIComponent(ref)}&w=600`
    : kind === "tpdb" ? `/api/tpdb/image/${ref}?w=600`
    : kind === "emby" ? `/api/emby-image/${ref}?w=600` : src.replace("/w342/", "/w500/");
  $("#raw").checked = rawPref(prefKind()); // actuelle, import, ThePosterDB : telles quelles par défaut, puis le dernier choix
  $("#p-hint").hidden = true;
  rawState();
  schedulePreview(0);
}
// L'affiche de la série dans la fiche d'une saison a son propre choix « telle quelle ».
const prefKind = () => S.source?.kind === "emby" && S.source.ref !== S.item.id ? "series" : S.source?.kind;
// « Telle quelle » : les retouches restent visibles mais grisées.
function rawState() { $("#style").classList.toggle("off", $("#raw").checked); }
$("#raw").addEventListener("change", () => {
  if (S.source) store.set("postero.raw", { ...store.get("postero.raw"), [prefKind()]: $("#raw").checked });
  rawState(); schedulePreview(0);
});

let pvTimer;
function schedulePreview(delay = 300) {
  clearTimeout(pvTimer);
  pvTimer = setTimeout(guard(preview), delay);
}
async function preview() {
  if (!S.source) return;
  const n = ++S.req, img = $("#preview");
  if ($("#raw").checked) { img.src = ext(S.thumb); return; }
  const r = await api("/api/preview", { json: { source: S.source, style: styleSend() } });
  const url = URL.createObjectURL(await r.blob());
  if (n === S.req) img.src = url;
}

// Le libellé court tient dans une colonne ; le libellé complet s'affiche au survol.
function field(label, input, cls = "", full = "") {
  return el("label", { class: "f " + cls, title: full || null }, el("span", {}, label), input);
}
function bind(obj, key, input, kind) {
  input.addEventListener("input", () => {
    obj[key] = kind === "check" ? input.checked : kind === "num" ? Number(input.value) : input.value;
    rememberStyle();
    hints();
    schedulePreview();
  });
  return input;
}
const num = (obj, key, min, max) => bind(obj, key, el("input", { type: "number", min, max, value: obj[key] }), "num");
const color = (obj, key) => bind(obj, key, el("input", { type: "color", value: obj[key] }));
const check = (obj, key) => bind(obj, key, el("input", { type: "checkbox", checked: !!obj[key] }), "check");
function select(obj, key, options) {
  const s = el("select", {}, ...options.map(([v, t]) => el("option", { value: v, selected: obj[key] === v }, t)));
  return bind(obj, key, s);
}
// Interrupteur d'une couche, sur la ligne de son bloc (choix C du 8 décembre 2026) : activer ou couper sans ouvrir.
const sw = (obj, label) => {
  const i = check(obj, "enabled");
  i.classList.add("sw"); i.setAttribute("role", "switch"); i.setAttribute("aria-label", label); i.title = label;
  return i;
};
const textOn = (t) => t.enabled !== false;

// Retouches par blocs : en cartes (un seul ouvert à la fois) ou en onglets, au choix dans les réglages
// (sur l'appareil). Le résumé de chaque bloc dit son état ; un interrupteur active ou coupe la couche.
const POS = { top: L("haut"), middle: L("milieu"), bottom: L("bas") };
const TAB_NAMES = { [L("Badges de qualité")]: L("Badges"), [L("Numéro de saison")]: L("Saison") };
const inspLayout = () => (store.get("postero.inspLayout") === "tabs" ? "tabs" : "cards");
const short = (t) => { t = String(t || "").replace(/\s+/g, " ").trim(); return t ? (t.length > 22 ? t.slice(0, 21) + "…" : t) : L("vide"); };
const logoOn = () => S.style.logo.enabled && !!S.style.logo.ref;
let HINTS = [], ACTIVE = [];
function hints() {
  document.querySelectorAll("#style summary .hint").forEach((h, i) => { h.textContent = HINTS[i] ? HINTS[i]() : ""; });
  for (const box of ["#style > .sec > details > summary", "#style .insp-tabs button"]) {
    document.querySelectorAll(box).forEach((b, i) => b.querySelector(".dot")?.classList.toggle("lit", !!ACTIVE[i]?.()));
  }
  // Couche coupée : ses réglages restent modifiables, grisés.
  document.querySelectorAll("#style > .sec").forEach((x) => { const i = x.querySelector(":scope > .sw"); x.lastElementChild.classList.toggle("off", !!i && !i.checked); });
}
function section(title, active, hint, toggle, ...body) {
  HINTS.push(hint);
  ACTIVE.push(active);
  // L'interrupteur est posé sur la ligne du bloc, mais hors du <summary> (une commande dans une autre n'est pas
  // annoncée par les lecteurs d'écran) : sa place y est gardée par .sw-slot.
  const d = el("details", { "data-sec": title },
    el("summary", {}, el("span", { class: "name" }, el("i", { class: "dot", "aria-hidden": "true" }), title), el("span", { class: "hint" }),
      toggle ? el("span", { class: "sw-slot", "aria-hidden": "true" }) : ""),
    el("div", { class: "fields" }, ...body));
  d.addEventListener("toggle", () => {
    if (d.open) openSec(title);
    else if (d.classList.contains("on")) {
      if (inspLayout() === "tabs") d.open = true; // en onglets, le bloc choisi reste ouvert
      else openSec(null);
    }
  });
  if (toggle) toggle.classList.add("sec-sw");
  return el("div", { class: "sec" }, toggle || "", d);
}
// Ouvre un bloc et referme les autres ; null : tous fermés (en cartes seulement). Le bloc choisi est
// retenu d'un titre à l'autre.
function openSec(name) {
  const secs = [...document.querySelectorAll("#style > .sec > details")];
  if (!secs.length) return;
  if (name == null && inspLayout() === "tabs") name = secs[0].dataset.sec;
  if (name != null && !secs.some((d) => d.dataset.sec === name)) name = secs[0].dataset.sec;
  for (const d of secs) {
    const on = d.dataset.sec === name;
    d.classList.toggle("on", on);
    if (d.open !== on) d.open = on;
  }
  document.querySelectorAll("#style .insp-tabs button").forEach((b) => b.setAttribute("aria-selected", String(b.dataset.sec === name)));
  if (S.model && (name === "Texte 2") !== (S.sec === "Texte 2")) schedulePreview(0);  // « Texte 2 » montré ou retiré
  S.sec = name;
  if (name) store.set("postero.inspSec", name);
}
function applyInspLayout() {
  const tabs = inspLayout() === "tabs";
  $(".insp").classList.toggle("as-tabs", tabs);
  const nav = $("#style .insp-tabs");
  if (nav) nav.hidden = !tabs;
  if (tabs && !document.querySelector("#style > .sec > details.on")) openSec(S.sec);
}
// Réglages communs d'une couche de texte (textes 1 et 2, numéro de saison).
function textFields(t) {
  return [
    field(L("Police"), select(t, "font", [["", L("Par défaut")], ...S.fonts.map((f) => [f, f])]), "w4"),
    field(L("Taille"), num(t, "size", 10, 400)), field(L("Couleur"), color(t, "color")),
    field(L("Contour"), num(t, "stroke", 0, 30), "", L("Contour (px)")), field(L("Coul. contour"), color(t, "stroke_color"), "", L("Couleur du contour")),
    field(L("Position"), select(t, "position", [["top", L("Haut")], ["middle", L("Milieu")], ["bottom", L("Bas")]])),
    field(L("Décalage"), num(t, "offset", -1500, 1500), "", L("Décalage (px)")),
    field(L("Alignement"), select(t, "align", [["center", L("Centré")], ["left", L("Gauche")], ["right", L("Droite")]])),
    el("div", { class: "f checks" },
      el("label", { class: "toggle" }, check(t, "upper"), L("Majuscules")),
      el("label", { class: "toggle" }, check(t, "shadow"), L("Ombre")),
      el("label", { class: "toggle", title: L("Le texte rétrécit pour tenir en deux lignes au plus") }, check(t, "fit"), L("Taille automatique")),
      el("label", { class: "toggle", title: L("« Titre : sous-titre » ou « Titre - sous-titre » : le sous-titre passe à la ligne, plus petit") }, check(t, "split"), L("Sous-titre à la ligne"))),
  ];
}
// Choix du logo TMDB (couche « Logo ») : vignettes sur un damier, la transparence se voit.
function renderLogos() {
  const box = $("#logo-pick");
  if (!box) return;
  const lo = S.style.logo;
  if (S.logos == null) { box.replaceChildren(el("span", { class: "muted" }, L("Chargement des logos…"))); return; }
  if (!S.logos.length) {
    box.replaceChildren(el("span", { class: "muted" }, L("Aucun logo TMDB pour ce titre : le texte 1 reste.")));
    return;
  }
  box.replaceChildren(...S.logos.map((l) => {
    const f = el("figure", { class: l.file_path === lo.ref ? "sel" : "", title: L`${l.lang} · ${l.width}×${l.height}` },
      el("img", { src: l.thumb, loading: "lazy", alt: "" }), el("figcaption", {}, l.lang));
    f.addEventListener("click", () => {
      lo.ref = l.file_path; lo.enabled = true;
      box.querySelectorAll("figure").forEach((x) => x.classList.toggle("sel", x === f));
      const tg = $("#logo-on"); if (tg) tg.checked = true;
      rememberStyle(); hints(); schedulePreview(0);
    });
    return f;
  }));
}
function pickLogo() {
  if (S.style.logo.enabled && !S.style.logo.ref && S.logos?.length) S.style.logo.ref = S.logos[0].file_path;
}
/** fresh : ouverture d'une fiche ou d'un modèle ; en cartes, tous les blocs repliés (retour du 28 décembre 2026). */
function buildStyle(fresh = false) {
  const st = S.style;
  HINTS = []; ACTIVE = [];
  const parts = [
    section(L("Cadre"), () => st.frame.enabled, () => st.frame.enabled ? `${st.frame.thickness} px` : L("désactivé"),
      sw(st.frame, L("Cadre autour de l'affiche")),
      field(L("Épaisseur"), num(st.frame, "thickness", 0, 200), "half", L("Épaisseur (px)")), field(L("Couleur"), color(st.frame, "color"), "half")),
    section(L("Dégradé"), () => st.gradient.enabled, () => st.gradient.enabled ? L`${POS[st.gradient.position]} · ${st.gradient.opacity} %` : L("désactivé"),
      sw(st.gradient, L("Dégradé derrière le texte")),
      field(L("Opacité %"), num(st.gradient, "opacity", 0, 100), "half", L("Opacité (%)")),
      field(L("Hauteur %"), num(st.gradient, "height", 5, 100), "half", L("Hauteur (%)")),
      field(L("Position"), select(st.gradient, "position", [["bottom", L("Bas")], ["top", L("Haut")]]), "half"), field(L("Couleur"), color(st.gradient, "color"), "half")),
  ];
  const lo = st.logo;
  const logoToggle = sw(lo, L("Logo du titre (TMDB) à la place du texte 1"));
  logoToggle.id = "logo-on";
  logoToggle.addEventListener("input", () => { pickLogo(); renderLogos(); hints(); });
  parts.push(section(L("Logo"), logoOn, () => !lo.enabled ? L("désactivé") : S.logos && !S.logos.length ? L("aucun logo") : L("à la place du texte 1"), logoToggle,
    el("p", { class: "note wide" }, S.model ? L("Sur chaque titre, son logo TMDB à la place du texte 1. Ici, un logo d'exemple.")
      : L("Logo du titre (TMDB), à la place du texte 1 : choisir un logo l'active.")),
    el("div", { id: "logo-pick", class: "thumbs logo-pick wide" }),
    field(L("Largeur %"), num(lo, "width", 10, 100), "", L("Largeur max (%)")), field(L("Hauteur %"), num(lo, "height", 5, 60), "", L("Hauteur max (%)")),
    field(L("Couleur"), color(lo, "mono_color"), "", L("Couleur unique (case « Une seule couleur »)")),
    field(L("Position"), select(lo, "position", [["top", L("Haut")], ["middle", L("Milieu")], ["bottom", L("Bas")]])),
    field(L("Décalage"), num(lo, "offset", -1500, 1500), "", L("Décalage (px)")),
    field(L("Alignement"), select(lo, "align", [["center", L("Centré")], ["left", L("Gauche")], ["right", L("Droite")]])),
    el("div", { class: "f checks" },
      el("label", { class: "toggle" }, check(lo, "shadow"), L("Ombre")),
      el("label", { class: "toggle", title: L("Le logo prend la couleur choisie (sa forme est gardée)") }, check(lo, "mono_on"), L("Une seule couleur")))));
  st.texts.forEach((t, i) => {
    // Croix : vide le texte d'un geste ; le texte 1 vidé propose de remettre le nom du titre.
    const ta = bind(t, "text", el("textarea", { rows: 2 }, t.text));
    const clear = el("button", { type: "button", class: "clear", "aria-label": L("Vider le texte"), title: L("Vider le texte") }, "✕");
    const back = el("button", { type: "button", class: "link back-title not-model" }, L("Remettre le titre"));
    const put = (v) => { ta.value = v; ta.dispatchEvent(new Event("input", { bubbles: true })); ta.focus(); };
    clear.addEventListener("click", () => put(""));
    back.addEventListener("click", () => put(titleOf(S.item)));
    const sync = () => { clear.hidden = !ta.value; back.hidden = i !== 0 || !!ta.value.trim(); };
    ta.addEventListener("input", sync); sync();
    // Modèle : le texte vient de chaque titre ; seuls ses réglages se modifient ici.
    const mNote = S.model ? el("p", { class: "note wide" }, i === 0 ? L("Le nom de chaque titre (ou le texte 1 de sa fiche).")
      : L("Le texte 2 se remplit dans la fiche d'un titre. Ici, « Texte 2 » montre sa place.")) : "";
    parts.push(section(L`Texte ${i + 1}`, () => textOn(t) && !!String(t.text || "").trim() && !(i === 0 && logoOn()),
      () => !textOn(t) ? L("désactivé") : i === 0 && logoOn() ? L("remplacé par le logo")
        : S.model ? (i === 0 ? L("nom du titre") : L("texte de la fiche")) : short(t.text), sw(t, L`Texte ${i + 1} sur l'affiche`),
      mNote, field(L("Texte"), el("span", { class: "ta-wrap" }, ta, clear), "wide not-model"), back, ...textFields(t)));
  });
  const ba = st.badges;
  const qs = quality(S.item);
  parts.push(section(L("Badges de qualité"), () => ba.enabled, () => !ba.enabled ? L("désactivé")
    : qualityBadges(S.item, ba).join(" · ").replace("DV", "Dolby Vision").replace("ATMOS", "Atmos") || L("aucun pour ce titre"),
    sw(ba, L`Badges 4K, HDR, Dolby Vision, Atmos (lus dans ${SRV})`),
    el("p", { class: "note wide" }, qs.length ? `${S.model ? L("Affiche d'exemple") : L("Ce titre")} : ${qs.join(", ").replace("DV", "Dolby Vision").replace("ATMOS", "Atmos")}.`
      : S.item.type === "Movie" ? L("Aucune qualité particulière connue pour ce film (relancez un scan si besoin).") : L("Les badges ne concernent que les films.")),
    el("div", { class: "f checks" },
      el("label", { class: "toggle" }, check(ba, "show_4k"), "4K"), el("label", { class: "toggle" }, check(ba, "show_hdr"), "HDR"),
      el("label", { class: "toggle" }, check(ba, "show_dv"), "Dolby Vision"), el("label", { class: "toggle" }, check(ba, "show_atmos"), "Atmos")),
    field(L("Coin"), select(ba, "corner", [["top-right", L("En haut à droite")], ["top-left", L("En haut à gauche")],
      ["bottom-right", L("En bas à droite")], ["bottom-left", L("En bas à gauche")]]), "w4"),
    field(L("Taille"), num(ba, "size", 16, 120)), field(L("Fond %"), num(ba, "opacity", 0, 100), "", L("Opacité du fond (%)")),
    field(L("Coul. texte"), color(ba, "color"), "", L("Couleur du texte")), field(L("Coul. fond"), color(ba, "bg"), "", L("Couleur du fond"))));
  if (isSeason(S.item)) {
    const se = st.season;
    const bg = el("button", { type: "button", class: "small wide not-model", disabled: !S.seriesFig,
      title: L("L'affiche actuelle de la série, avec le numéro de saison par-dessus") }, L("Prendre l'affiche de la série comme fond"));
    bg.addEventListener("click", () => { if (S.seriesFig) { showTab("emby", true); S.seriesFig.click(); } });
    parts.push(section(L("Numéro de saison"), () => se.enabled, () => se.enabled
      ? short(S.item.idx === 0 ? se.special : String(se.text).replaceAll("{n}", S.item.idx ?? "?")) : L("désactivé"),
      sw(se, L("Numéro de saison en grand")),
      field(L("Texte ({n} = numéro)"), bind(se, "text", el("input", { value: se.text })), "half", L("Texte (« {n} » devient le numéro)")),
      field(L("Saison 0 (spéciaux)"), bind(se, "special", el("input", { value: se.special })), "half", L("Texte de la saison 0 (spéciaux)")),
      ...textFields(se), bg));
  }
  const nav = el("nav", { class: "insp-tabs", role: "tablist", "aria-label": L("Retouches") }, ...parts.map((d) => {
    const name = d.dataset.sec;
    const b = el("button", { type: "button", role: "tab", "data-sec": name },
      el("i", { class: "dot", "aria-hidden": "true" }), TAB_NAMES[name] || name);
    b.addEventListener("click", () => openSec(name));
    return b;
  }));
  $("#style").replaceChildren(nav, ...parts);
  // Cartes : aucun bloc déplié à l'ouverture d'une fiche (retour du 28 décembre 2026 : « par défaut aucun bloc ne doit
  // être déplié ») ; ensuite, celui qu'on a ouvert reste ouvert quand les retouches se reconstruisent (préréglage…).
  // Onglets : un bloc est toujours choisi, le dernier retenu, sinon le texte 1 (ou le logo).
  if (fresh && inspLayout() === "cards") openSec(null);
  else openSec(S.sec !== undefined && (S.sec || inspLayout() === "cards") ? S.sec : store.get("postero.inspSec") ?? (logoOn() ? L("Logo") : "Texte 1"));
  applyInspLayout();
  renderLogos();
  hints();
  rawState();
}

// modèles de style
async function loadPresets() {
  S.presets = await api("/api/presets");
  const names = Object.keys(S.presets);
  $("#preset").replaceChildren(el("option", { value: "" }, L("Modèle de style…")), ...names.map((n) => el("option", { value: n }, n)));
  $("#sum-models").textContent = names.length ? nt(names.length, "{n} modèle", "{n} modèles") : L("Aucun modèle");
  if ($("#tab-settings").dataset.sub === "set-models" && !S.model) guard(renderModels)();
}
$("#preset").addEventListener("change", () => {
  const p = S.presets[$("#preset").value];
  if (!p) return;
  // Un modèle n'apporte que les réglages : les textes du titre restent ceux de la fiche.
  const keep = S.style.texts.map((t) => t.text);
  S.style = styleIn(presetOut(p), S.item);
  S.style.texts.forEach((t, i) => { if (keep[i] !== undefined) t.text = keep[i]; });
  pickLogo();
  rememberStyle();
  buildStyle(); schedulePreview(0);
});
$("#style-reset").addEventListener("click", () => {
  S.style = defaultStyle(S.item);
  pickLogo();
  store.set(styleKey(S.item), null);
  store.set("postero.raw", null);
  if (S.source) $("#raw").checked = rawPref(prefKind());
  $("#preset").value = "";
  buildStyle(); schedulePreview(0);
  toast(L("Réglages par défaut remis"), true);
});
// Enregistrer comme modèle : bulle sous le bouton, nom prérempli avec le modèle choisi, résumé des réglages ;
// un nom déjà pris avertit et le bouton devient « Mettre à jour ». Entrée enregistre, Échap ou un clic ailleurs ferme.
function presetChips(st) {
  const out = [];
  const pos = { bottom: "bas", top: "haut", center: "milieu" };
  if (st.frame?.enabled) out.push(L`Cadre ${st.frame.thickness} px`);
  if (st.gradient?.enabled) out.push(L`Dégradé ${pos[st.gradient.position] || st.gradient.position} ${st.gradient.opacity} %`);
  if (st.logo?.enabled) out.push(L("Logo"));
  st.texts.forEach((t, i) => {
    if (t.enabled === false || !String(t.text || "").trim() || (i === 0 && st.logo?.enabled)) return;
    out.push(L`Texte ${i + 1} : ${(t.font || L("police par défaut")).replace(/\.(ttf|otf)$/i, "")}, ${t.size} px`);
  });
  if (st.season?.enabled) out.push(L("Numéro de saison"));
  if (st.badges?.enabled) out.push(L("Badges"));
  return out.length ? out : [L("Aucune retouche")];
}
const pop = $("#preset-pop");
function presetPopSync() {
  const n = $("#pp-name").value.trim();
  const taken = !!n && Object.hasOwn(S.presets, n);
  $("#pp-warn").hidden = !taken;
  $("#pp-ok").textContent = taken ? L("Mettre à jour") : L("Enregistrer");
}
function openPresetPop() {
  $("#pp-name").value = $("#preset").value;
  $("#pp-chips").replaceChildren(...presetChips(S.style).map((c) => el("span", {}, c)));
  presetPopSync();
  pop.hidden = false;
  const pr = pop.getBoundingClientRect(), br = $("#preset-save").getBoundingClientRect();
  pop.style.setProperty("--pp-arrow", `${Math.max(10, pr.right - (br.left + br.width / 2) - 6)}px`);
  $("#preset-save").setAttribute("aria-expanded", "true");
  $("#pp-name").focus(); $("#pp-name").select();
}
function closePresetPop(back = true) {
  if (pop.hidden) return;
  pop.hidden = true;
  $("#preset-save").setAttribute("aria-expanded", "false");
  if (back) $("#preset-save").focus({ preventScroll: true });
}
$("#preset-save").addEventListener("click", () => (pop.hidden ? openPresetPop() : closePresetPop()));
$("#pp-name").addEventListener("input", presetPopSync);
$("#pp-cancel").addEventListener("click", () => closePresetPop());
pop.addEventListener("keydown", (e) => { if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); closePresetPop(); } });
document.addEventListener("pointerdown", (e) => { if (!pop.hidden && !e.target.closest("#preset-pop, #preset-save")) closePresetPop(false); });
$("#pp-form").addEventListener("submit", guard(async (e) => {
  e.preventDefault();
  const name = $("#pp-name").value.trim().slice(0, 60);
  if (!name) return;
  const update = Object.hasOwn(S.presets, name);
  await api("/api/presets/" + encodeURIComponent(name), { method: "PUT", json: presetOut(styleOut(S.style, S.item)) });
  await loadPresets(); $("#preset").value = name;
  closePresetPop();
  toast(update ? L`Modèle « ${name} » mis à jour` : L`Modèle « ${name} » enregistré`, true);
}));
$("#preset-del").addEventListener("click", guard(async () => {
  const n = $("#preset").value;
  if (!n || !confirm(L`Supprimer le modèle « ${n} » ?`)) return;
  await api("/api/presets/" + encodeURIComponent(n), { method: "DELETE" });
  await loadPresets();
}));

// --- Réglages › Modèles de style (maquette B du 11 décembre 2026) ----------------------------------------
// La page montre chaque modèle sur l'affiche d'exemple livrée avec Postero. « Modifier » ouvre la fiche en mode
// modèle : l'aperçu en grand et les retouches, sans les sources ni l'écriture. L'exemple (film ou saison) ne
// se pose jamais sur un titre ; le serveur le refuse aussi.
const MODEL_LEAVE = L("Quitter sans enregistrer les changements du modèle ?");
const SAMPLE_SRC = { kind: "sample", ref: "" };
const SAMPLE_LOGO = { file_path: "sample", thumb: "/static/sample-logo.png", lang: L("exemple"), width: 1204, height: 301 };
const M = { name: "", isNew: false, saved: "", ex: "movie", leaving: false };
const sampleItem = (kind) => kind === "season"
  ? { id: "sample", type: "Season", display: L("Saison 1"), series_name: L("La Nuit des montagnes"), idx: 1, quality: "" }
  : { id: "sample", type: "Movie", display: L("La Nuit des montagnes"), quality: "4K,HDR" };
// Un modèle qui pose le numéro de saison se montre sur la saison d'exemple, les autres sur le film.
const modelEx = (p) => (p?.season?.enabled ? "season" : "movie");
function modelStyle(p, item) {
  const st = styleIn(p ? presetOut(p) : null, item);
  if (st.logo.enabled) st.logo.ref = "sample";
  return st;
}
const modelCur = () => JSON.stringify(presetOut(styleOut(S.style, S.item)));
const modelDirty = () => !!S.model && !M.leaving && (M.isNew || modelCur() !== M.saved);

function modelHead() {
  $("#d-title").textContent = L`${M.isNew ? L("Nouveau modèle") : L("Modèle")} « ${M.name} »`;
  $("#d-meta").textContent = "";
  $("#d-back span").textContent = L(" Modèles");
  $("#d-back").title = L("Retour aux modèles (Échap)");
  $("#m-dup").hidden = M.isNew;
  $("#m-del").textContent = M.isNew ? L("Abandonner") : L("Supprimer");
  document.querySelectorAll(".m-ex button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.ex === M.ex)));
}
function openModel(name, isNew = false) {
  const p = isNew ? null : S.presets[name];
  if (!isNew && !p) { toast(L`Aucun modèle « ${name} »`); return; }
  Object.assign(M, { name, isNew, ex: modelEx(p), leaving: false });
  S.model = true;
  S.item = sampleItem(M.ex);
  S.style = modelStyle(p, S.item);
  M.saved = isNew ? "" : modelCur();
  Object.assign(S, { source: SAMPLE_SRC, thumb: "", seriesFig: null, logos: [SAMPLE_LOGO] });
  $("#raw").checked = false;
  $("#preview").removeAttribute("src");
  $("#drawer").classList.add("model");
  modelHead();
  buildStyle(true);
  history.pushState({ model: name }, "");
  showDrawer(true);
  schedulePreview(0);
}
function endModel() {
  S.model = false;
  M.leaving = false;
  $("#drawer").classList.remove("model");
  $("#d-back span").textContent = " Titres";
  $("#d-back").title = L("Retour aux titres (Échap)");
  S.item = null; S.source = null; S.logos = null;
  if ($("#tab-settings").dataset.sub === "set-models") guard(renderModels)();
}
// Film ou saison d'exemple : le même style, vu sur l'un ou l'autre.
function setEx(kind) {
  if (!S.model || kind === M.ex) return;
  M.ex = kind;
  S.item = sampleItem(kind);
  S.style.texts[0].text = titleOf(S.item);
  modelHead(); buildStyle(); schedulePreview(0);
}
document.querySelectorAll(".m-ex button").forEach((b) => b.addEventListener("click", () => setEx(b.dataset.ex)));

// Nom d'un modèle (nouveau, renommer, dupliquer) : un nom déjà pris est refusé.
let ndSync = () => {};
function askName(title, value, ok, except = "") {
  const d = $("#name-dlg");
  $("#nd-title").textContent = title;
  $("#nd-ok").textContent = ok;
  $("#nd-name").value = value;
  ndSync = () => {
    const n = $("#nd-name").value.trim();
    const taken = !!n && n !== except && Object.hasOwn(S.presets, n);
    $("#nd-warn").hidden = !taken;
    $("#nd-ok").disabled = !n || taken || n === except;
  };
  ndSync();
  d.returnValue = "";
  return new Promise((res) => {
    d.addEventListener("close", () => res(d.returnValue === "ok" ? $("#nd-name").value.trim().slice(0, 60) : null), { once: true });
    d.showModal();
    $("#nd-name").select();
  });
}
$("#nd-name").addEventListener("input", () => ndSync());
$("#nd-ok").value = "ok";
$("#nd-cancel").addEventListener("click", () => $("#name-dlg").close(""));
$("#name-dlg").addEventListener("click", (e) => { if (e.target === e.currentTarget) e.currentTarget.close(""); });  // clic à côté

// Le lot garde le nom du modèle choisi : il suit un renommage ou une suppression.
function presetGone(oldName, newName = "") {
  if (LQ.preset === oldName) { LQ.preset = newName; saveLq(); }
}
async function newModel() {
  const n = await askName(L("Nouveau modèle"), "", L("Créer"));
  if (n) openModel(n, true);
}
async function saveModel() {
  const name = M.name, created = M.isNew;
  await api("/api/presets/" + encodeURIComponent(name), { method: "PUT", json: presetOut(styleOut(S.style, S.item)) });
  M.isNew = false; M.saved = modelCur();
  await loadPresets();
  toast(created ? L`Modèle « ${name} » créé` : L`Modèle « ${name} » enregistré`, true);
  closeDrawer();
}
async function renameModel(name, inEditor = false) {
  const n = await askName(L("Renommer le modèle"), name, L("Renommer"), name);
  if (!n) return;
  if (!(inEditor && M.isNew)) {
    await api(`/api/presets/${encodeURIComponent(name)}/rename`, { json: { name: n } });
    presetGone(name, n);
    await loadPresets();
  }
  if (inEditor) { M.name = n; modelHead(); history.replaceState({ model: n }, ""); }
  toast(L`Modèle renommé en « ${n} »`, true);
}
// Depuis la page : une copie tout de suite. Depuis l'éditeur : les réglages en cours sous un autre nom, et
// l'éditeur continue sur la copie (le modèle d'origine ne change pas).
async function dupModel(name, inEditor = false) {
  const n = await askName(L("Dupliquer le modèle"), L`${name} (copie)`, L("Dupliquer"));
  if (!n) return;
  const style = inEditor ? presetOut(styleOut(S.style, S.item)) : S.presets[name];
  await api("/api/presets/" + encodeURIComponent(n), { method: "PUT", json: style });
  if (inEditor) { Object.assign(M, { name: n, isNew: false }); M.saved = modelCur(); modelHead(); history.replaceState({ model: n }, ""); }
  await loadPresets();
  toast(inEditor ? L`Copie « ${n} » enregistrée : vous la modifiez` : L`Copie « ${n} » enregistrée`, true);
}
async function deleteModel(name, inEditor = false) {
  if (inEditor && M.isNew) { M.leaving = true; closeDrawer(); return; }  // jamais enregistré : rien à supprimer
  if (!confirm(L`Supprimer le modèle « ${name} » ?`)) return;
  await api("/api/presets/" + encodeURIComponent(name), { method: "DELETE" });
  presetGone(name);
  if (inEditor) { M.leaving = true; closeDrawer(); }
  await loadPresets();
  toast(L`Modèle « ${name} » supprimé`, true);
}
$("#m-cancel").addEventListener("click", () => closeDrawer());
$("#m-save").addEventListener("click", guard(saveModel));
$("#m-rename").addEventListener("click", guard(() => renameModel(M.name, true)));
$("#m-dup").addEventListener("click", guard(() => dupModel(M.name, true)));
$("#m-del").addEventListener("click", guard(() => deleteModel(M.name, true)));

// Menu « ⋯ » d'une carte : Renommer, Dupliquer, Supprimer.
let mdMenu = null;
function closeMdMenu(focus = false) {
  if (!mdMenu) return;
  mdMenu.btn.setAttribute("aria-expanded", "false");
  mdMenu.el.remove();
  if (focus) mdMenu.btn.focus();
  mdMenu = null;
}
function toggleMdMenu(btn, name) {
  const again = mdMenu?.btn === btn;
  closeMdMenu();
  if (again) return;
  const item = (label, fn, cls = "") => el("button", { type: "button", role: "menuitem", class: cls,
    onclick: () => { closeMdMenu(); guard(fn)(); } }, label);
  const m = el("div", { class: "md-menu", role: "menu" },
    item(L("Renommer"), () => renameModel(name)), item(L("Dupliquer"), () => dupModel(name)), item(L("Supprimer"), () => deleteModel(name), "danger"));
  btn.closest(".md-card").append(m);
  btn.setAttribute("aria-expanded", "true");
  mdMenu = { el: m, btn };
  m.firstChild.focus();
}
document.addEventListener("pointerdown", (e) => { if (mdMenu && !e.target.closest(".md-menu, .md-more")) closeMdMenu(); });

// Aperçus des cartes : demandés l'un après l'autre, gardés par style le temps de la session.
const MD = { cache: new Map(), req: 0 };
async function renderModels() {
  const req = ++MD.req;
  closeMdMenu();
  const names = Object.keys(S.presets);
  const jobs = [];
  const cards = names.map((name) => {
    const item = sampleItem(modelEx(S.presets[name]));
    const st = modelStyle(S.presets[name], item);
    const img = el("img", { alt: "" });
    jobs.push([img, styleSend(st, item)]);
    const more = el("button", { type: "button", class: "md-more", "aria-label": L`Autres actions pour « ${name} »`, "aria-haspopup": "menu", "aria-expanded": "false" }, "⋯");
    more.addEventListener("click", () => toggleMdMenu(more, name));
    return el("article", { class: "md-card" },
      el("button", { type: "button", class: "md-pv", "aria-label": L`Modifier le modèle « ${name} »`, onclick: () => openModel(name) }, img),
      el("b", { title: name }, name),
      el("small", {}, presetChips(st).join(" · ")),
      el("div", { class: "md-bt" }, el("button", { type: "button", onclick: () => openModel(name) }, L("Modifier")), more));
  });
  $("#md-grid").replaceChildren(
    ...(names.length ? [] : [el("p", { class: "muted md-empty" }, L("Aucun modèle pour l'instant. Créez-en un ici, ou depuis la fiche d'un titre (« Enregistrer » au-dessus des retouches)."))]),
    ...cards,
    el("button", { type: "button", class: "md-card md-add", onclick: guard(newModel) }, el("span", { "aria-hidden": "true" }, "+"), L("Nouveau modèle")));
  for (const [img, style] of jobs) {
    const key = JSON.stringify(style);
    let url = MD.cache.get(key);
    if (!url) {
      try {
        const r = await api("/api/preview", { json: { source: SAMPLE_SRC, style } });
        url = URL.createObjectURL(await r.blob());
      } catch (e) { img.classList.add("err"); continue; }
      MD.cache.set(key, url);
      if (MD.cache.size > 80) { const [k, u] = MD.cache.entries().next().value; MD.cache.delete(k); URL.revokeObjectURL(u); }
    }
    if (req !== MD.req) return;
    img.src = url;
  }
}

// Fiche d'une série ou d'une saison : la série d'abord, puis ses saisons ; un clic ouvre la fiche, celle qui est
// ouverte est encadrée (maquette du 9 décembre 2026). Les saisons ne sont plus dans la grille : on y vient d'ici.
const famLabel = (st, kind) => { const s = STATUS[st] || ""; return kind ? `${kind} · ${s}` : s[0]?.toUpperCase() + s.slice(1); };
function famItem(x, kind) {
  return el("button", { type: "button", class: "fam", "data-id": x.id, "aria-current": String(x.id === S.item?.id),
    onclick: () => x.id !== S.item?.id && openDrawer(x.id) },
    el("img", { alt: "", loading: "lazy", src: `/api/emby-image/${x.id}?w=120`, onerror: (e) => e.target.classList.add("noimg") }),
    el("span", { class: "fam-t" }, el("b", {}, x.name),
      el("span", { class: "fam-s" }, el("span", { class: "dot st-" + x.status, "aria-hidden": "true" }), famLabel(x.status, kind))));
}
async function renderFamily(d) {
  const box = $("#d-family");
  const sid = d.type === "Series" ? d.id : isSeason(d) ? d.parent_id : null;
  if (!sid) { box.hidden = true; return box.replaceChildren(); }
  const [series, seasons] = await Promise.all([d.id === sid ? d : api("/api/items/" + sid), api(`/api/items/${sid}/seasons`)]);
  if (S.item?.id !== d.id) return;  // une autre fiche a été ouverte entre-temps
  if (!seasons.length) { box.hidden = true; return box.replaceChildren(); }
  box.replaceChildren(famItem({ id: series.id, name: series.display, status: series.status }, L("Série")),
    el("span", { class: "fam-sep", "aria-hidden": "true" }), ...seasons.map((x) => famItem(x)));
  box.hidden = false;
  box.querySelector('[aria-current="true"]')?.scrollIntoView({ block: "nearest", inline: "nearest" });
}

// application
// Statut du titre et boutons qui en dépendent (ignorer ou non, retour à l'affiche d'origine).
function updateActions() {
  const d = S.item;
  const st = STATUS[d.status];
  const fam = document.querySelector(`#d-family .fam[data-id="${d.id}"]`);  // même statut dans la rangée série et saisons
  if (fam) fam.querySelector(".fam-s").replaceChildren(el("span", { class: "dot st-" + d.status, "aria-hidden": "true" }),
    famLabel(d.status, d.type === "Series" ? L("Série") : ""));
  $("#d-status").className = "chip st-" + d.status;
  $("#d-status").replaceChildren(el("span", { class: "dot" }), st[0].toUpperCase() + st.slice(1));
  $("#a-ignore").textContent = d.status === "ignored" ? L("Ne plus ignorer") : L("Ignorer");
  $("#a-original").hidden = !d.applied_count;
  $("#a-group").hidden = d.type !== "Series";
  // Une collection n'a pas de dossier : son affiche part toujours par l'API d'Emby.
  const box = d.type === "BoxSet", m = $("#a-mode");
  if (box !== m.disabled) m.value = box ? "api" : "";
  m.disabled = box;
}
async function refreshItem() {
  const d = await api("/api/items/" + S.item.id);
  Object.assign(S.item, { status: d.status, applied_count: d.applied_count });
  updateActions();
}

// --- série et saisons d'un coup ----------------------------------------------------
// Même source et même style que la série ; chaque saison reçoit son numéro (réglages retenus pour les saisons).
const G = { rows: [], req: 0 };
function groupStyle(row) {
  const raw = $("#raw").checked;
  if (row.type === "Series") return raw ? null : styleSend();
  const saved = store.get("postero.style.season")?.season;
  const layer = { ...defaultStyle({ type: "Season", display: "" }).season, ...saved, enabled: $("#g-num").checked, number: row.idx ?? null };
  if (raw) return layer.enabled ? { season: layer } : null;
  const st = { ...styleSend(), season: layer };
  if (layer.enabled) {  // titre (ou logo) de la série au même endroit que le numéro : il passe au-dessus, comme dans la fiche d'une saison
    const shift = (Number(layer.size) || 110) + 40;
    const lift = (o) => o.position === layer.position && Number(o.offset || 0) === Number(layer.offset || 0)
      ? { ...o, offset: Number(o.offset || 0) + (layer.position === "top" ? shift : -shift) } : o;
    st.texts = [lift(st.texts[0]), ...st.texts.slice(1)];
    st.logo = lift(st.logo);
  }
  return st;
}
async function groupPreviews() {
  const n = ++G.req;
  for (const row of G.rows) {
    if (n !== G.req) return;
    const st = groupStyle(row);
    const img = row.fig.querySelector("img");
    if (!st) { img.src = ext(S.thumb); continue; }
    const r = await api("/api/preview", { json: { source: S.source, style: st } });
    const url = URL.createObjectURL(await r.blob());
    if (n === G.req) img.src = url;
  }
}
$("#a-group").addEventListener("click", guard(async () => {
  if (!S.source) throw new Error(L("Choisissez d'abord une affiche (et ses retouches) pour la série"));
  const seasons = await api(`/api/items/${S.item.id}/seasons`);
  G.rows = [{ id: S.item.id, type: "Series", display: S.item.display, status: S.item.status },
    ...seasons.map((x) => ({ ...x, type: "Season" }))];
  $("#g-title").textContent = nt(seasons.length, "{name} : série et {n} saison", "{name} : série et {n} saisons", { name: S.item.display });
  $("#g-grid").replaceChildren(...G.rows.map((row) => {
    const box = el("input", { type: "checkbox", checked: row.status !== "ignored" });
    box.addEventListener("change", groupCount);
    row.box = box;
    row.fig = el("figure", {}, el("img", { alt: "" }),
      el("figcaption", {}, el("label", { class: "toggle" }, box, row.type === "Series" ? L("Série") : row.name),
        el("span", { class: "chip st-" + row.status }, el("span", { class: "dot" }), STATUS[row.status])));
    return row.fig;
  }));
  $("#g-out").replaceChildren();
  groupCount();
  $("#group").showModal();
  await groupPreviews();
}));
function groupCount() {
  const n = G.rows.filter((r) => r.box.checked).length;
  $("#g-go").textContent = L`Enregistrer tout (${n})`;
  $("#g-go").disabled = $("#g-sim").disabled = !n;
}
$("#g-num").addEventListener("change", guard(groupPreviews));
$("#group").addEventListener("close", () => { G.req++; });
async function groupApply(dry) {
  const rows = G.rows.filter((r) => r.box.checked);
  if (!dry && !confirm(nt(rows.length, "Enregistrer {n} affiche (la série et ses saisons) ?\n\nLes anciennes affiches sont sauvegardées et chaque pose va au journal.",
    "Enregistrer {n} affiches (la série et ses saisons) ?\n\nLes anciennes affiches sont sauvegardées et chaque pose va au journal."))) return;
  $("#g-go").disabled = $("#g-sim").disabled = true;
  const out = [], errs = [];
  let real = 0;
  for (const [i, row] of rows.entries()) {
    $("#g-out").className = "msg";
    $("#g-out").replaceChildren(el("p", {}, L`${dry ? L("Simulation") : L("Enregistrement")} : ${i + 1} / ${rows.length}…`));
    const body = { item_id: row.id, source: S.source, style: groupStyle(row), dry_run: dry };
    if ($("#a-mode").value) body.mode = $("#a-mode").value;
    try {
      const r = await api("/api/apply", { json: body });
      if (r.dry_run) out.push(`${row.type === "Series" ? L("Série") : row.name} : ` + (planLines(r.plan).join(" ") || L("rien à écrire")));
      else real++;
    } catch (e) { errs.push(`${row.display} : ${e.message}`); }
  }
  groupCount();
  const kind = errs.length ? "err" : dry || !real ? "sim" : "ok";
  const head = real ? nt(real, "{n} affiche enregistrée.", "{n} affiches enregistrées.") : L("Simulation : rien n'a été écrit.");
  $("#g-out").className = "msg " + kind;
  $("#g-out").replaceChildren(...[head, ...out, ...errs].map((l) => el("p", {}, l)));
  if (real) { loadItems().catch(() => {}); refreshItem().catch(() => {}); toast(head, !errs.length); }
}
$("#g-sim").addEventListener("click", guard(() => groupApply(true)));
$("#g-go").addEventListener("click", guard(() => groupApply(false)));

// Résultat sous les boutons : une phrase, pas le détail technique (il reste dans le Journal).
const PHONE = window.matchMedia("(max-width: 759px)");
function showResult(kind, ...lines) {
  $("#a-out").className = "msg " + kind;
  $("#a-out").replaceChildren(...lines.map((l) => el("p", {}, l)));
  // Sur téléphone, les boutons sont en bas de l'écran, loin du message : il s'affiche aussi en bulle.
  if (PHONE.matches && kind) toast(lines.join(" "), kind !== "err");
}

function planLines(plan) {
  const out = [];
  if (plan.file) {
    out.push(L`Fichier : ${plan.file}` + (plan.dir_exists ? "" : L(" — dossier introuvable pour Postero")));
    if (plan.conflicts?.length) out.push(L`${plan.conflicts.length} fichier(s) existant(s) remplacé(s), sauvegardé(s) avant.`);
  }
  if (plan.api) out.push(L`${SRV} : l'image sera envoyée par l'API.`);
  return out;
}

async function doApply(dry) {
  if (!S.source) throw new Error(L("Choisissez d'abord une affiche"));
  const body = { item_id: S.item.id, source: S.source, style: $("#raw").checked ? null : styleSend(), dry_run: dry };
  if ($("#a-mode").value) body.mode = $("#a-mode").value;
  showResult("", dry ? L("Simulation…") : L("Enregistrement…"));
  let r;
  try {
    r = await api("/api/apply", { json: body });
  } catch (e) {
    showResult("err", L`Erreur : ${e.message}`);
    return false;
  }
  if (r.dry_run) {
    showResult("sim", L("Simulation : rien n'a été écrit."), ...planLines(r.plan));
    return false;
  }
  showResult("ok", L("Enregistré."));
  loadItems().catch(() => {}); refreshItem().catch(() => {});
  return true;
}
async function confirmWrite() {
  const cfg = await api("/api/settings");
  return !cfg.dry_run || confirm(L("Le mode simulation est activé dans les réglages. Écrire quand même ?"));
}
$("#a-sim").addEventListener("click", guard(() => doApply(true)));
$("#a-go").addEventListener("click", guard(async () => {
  if (await confirmWrite()) await doApply(false);
}));
// Enregistrer et passer au suivant : enchaîner les titres sans revenir à la grille.
$("#a-go-next").addEventListener("click", guard(async () => {
  const next = NB.next, name = S.item.display;
  if (!next || !(await confirmWrite())) return;
  if (!(await doApply(false))) return; // erreur : on reste sur le titre pour la voir
  toast(L`${name} : enregistré`, true);
  goNeighbor("next");
}));
$("#a-ignore").addEventListener("click", guard(async () => {
  if (S.item.status === "ignored") {
    await api(`/api/items/${S.item.id}/decision`, { json: { status: "todo" } });
    toast(L("Ce titre n'est plus ignoré"), true);
    await refreshItem();
    await loadItems();
    return;
  }
  await api(`/api/items/${S.item.id}/decision`, { json: { status: "ignored" } });
  toast(L("Titre ignoré : retrouvez-le avec le statut « Ignorés »"), true);
  closeDrawer(); await loadItems();
}));
$("#a-original").addEventListener("click", guard(async () => {
  const n = S.item.applied_count;
  if (!confirm(n > 1 ? L("Revenir à l'affiche d'avant Postero ? Les {n} affiches posées pour ce titre seront retirées et les images d'origine remises en place.", { n })
    : L("Revenir à l'affiche d'avant Postero ? L'affiche posée pour ce titre sera retirée et les images d'origine remises en place."))) return;
  const r = await api(`/api/items/${S.item.id}/restore-original`, { method: "POST" });
  toast(r.restored > 1 ? L`${r.restored} opérations annulées : affiche d'origine remise` : L("Affiche d'origine remise"), true);
  await loadItems();
  await openDrawer(S.item.id, false);
}));

// --- import -------------------------------------------------------------------
async function loadImportInfo() {
  const s = await api("/api/import/stats");
  $("#import-info").textContent = L`${s.count} fichier(s) indexé(s) dans ${s.dir}`;
}

// Dépôt de fichiers (glisser ou choisir) et réindexation du dossier.
async function uploadImports(list) {
  const files = [...list].filter((f) => f.type.startsWith("image/") || /\.(jpe?g|png|webp)$/i.test(f.name));
  if (!files.length) { toast(L("Aucune image JPEG, PNG ou WebP à ajouter")); return; }
  const fd = new FormData();
  for (const f of files) fd.append("files", f, f.name);
  $("#import-info").textContent = nt(files.length, "Envoi de {n} fichier…", "Envoi de {n} fichiers…");
  try {
    const r = await api("/api/import/upload", { method: "POST", body: fd });
    const bad = r.refused.map((x) => `${x.name} (${x.reason})`).join(", ");
    toast(nt(r.saved, "{n} affiche ajoutée", "{n} affiches ajoutées") + (bad ? L` ; refusé : ${bad}` : ""), !bad);
  } finally {
    await loadImportInfo();
    loadItems().catch(() => {});
  }
}
$("#files").addEventListener("change", (e) => { uploadImports(e.target.files).catch((x) => toast(x.message)); e.target.value = ""; });
const drop = $("#drop");
drop.addEventListener("dragover", (e) => { e.preventDefault(); drop.classList.add("over"); });
drop.addEventListener("dragleave", () => drop.classList.remove("over"));
drop.addEventListener("drop", (e) => {
  e.preventDefault(); drop.classList.remove("over");
  uploadImports(e.dataTransfer.files).catch((x) => toast(x.message));
});
$("#rescan").addEventListener("click", async () => {
  const r = await api("/api/import/rescan", { method: "POST" });
  toast(nt(r.count, "{n} fichier indexé", "{n} fichiers indexés"), true);
  await loadImportInfo();
  loadItems().catch(() => {});
});

// --- journal ------------------------------------------------------------------
// Une ligne par affiche posée : miniature d'avant → miniature d'après, titre (ouvre sa page), date, source, mode.
const SRC_LABEL = { tpdb: "ThePosterDB", tmdb: "TMDB", fanart: "Fanart.tv", import: L("Import"), manual: L("Image ajoutée"), get emby() { return L`Image ${SRV_DE} retouchée`; } };
const MODE_LABEL = { file: L("fichier à côté du média"), get api() { return L`envoyée à ${SRV}`; }, get both() { return L`fichier et envoi à ${SRV}`; } };
function histThumb(h, which) {
  const label = which === "before" ? L("Avant") : L("Après");
  if (!h.thumbs?.[which]) {
    const none = which === "before" && h.detail?.had_primary === 0 ? L("Aucune affiche") : L("Pas d'aperçu");
    return el("figure", { class: "h-img none" }, el("span", {}, none), el("figcaption", {}, label));
  }
  const fig = el("figure", { class: "h-img" },
    el("img", { src: `/api/history/${h.id}/thumb/${which}`, alt: `${label} : ${h.name}`, loading: "lazy",
      onerror: () => fig.replaceWith(histThumb({ ...h, thumbs: { ...h.thumbs, [which]: false } }, which)) }),
    el("figcaption", {}, label));
  return fig;
}
// --- couverture par bibliothèque (en tête du Journal) ------------------------------
const pct = (n, t) => t ? Math.round((100 * n) / t) : 0;
const nf = (n) => n.toLocaleString(LOCALE);
// Ouvre la Médiathèque avec ces filtres seulement (menu, tuiles de l'accueil et des Affiches, couverture du Journal).
// status : « todo », « done »… ou vide (tous) ; more : autres filtres (type, tag, nouveaux, badges, à reposer).
function goList(lib = "", status = "", missing = false, more = {}) {
  if (document.body.classList.contains("sheet-open")) closeSheet();
  if (typeof more.tag === "string") more = { ...more, tag: [more.tag] };
  Object.assign(F, { lib: lib ? [lib] : [], status: status && status !== "all" ? [status] : [], xstatus: false, missing, new: false, badges: false,
    notmdb: false, repose: false, tag: [], notag: [], q: "", type: "", page: 1, ...noFile() }, more);
  FX.open = ""; FX.added.clear();
  writeUrl(true);  // avant l'onglet : une mise à jour en attente recharge la page sur cette adresse
  setTab("items");
  $("#f-q").value = ""; $("#f-q-clear").hidden = true;
  document.querySelectorAll("#f-type button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.v === F.type)));
  markMenu();
  window.scrollTo(0, 0);
  pageGuard("tab-items", loadItems)();
}
// Couverture : un tableau, une ligne par bibliothèque, le total en pied ; chaque chiffre ouvre la liste.
function covRow(r, lib) {
  const done = pct(r.done, r.total);
  const num = (n, status, missing, title) => el("td", { class: n ? "" : "z" }, n
    ? el("button", { type: "button", class: "cov-n", title, onclick: () => goList(lib, status, missing) }, nf(n)) : "0");
  return el("tr", {},
    el("th", { scope: "row" }, lib || L("Toutes")),
    el("td", {}, nf(r.total)),
    el("td", { class: "cov-pb" }, el("span", {}, L`${done} %`),
      el("i", { role: "img", "aria-label": L`${done} % remplacés` }, el("b", { style: `width:${done}%` }))),
    num(r.done, "done", false, L("Affiche posée par Postero")),
    num(r.todo, "todo", false, L("Dont les titres qui ont une affiche importée")),
    num(r.redhead, "redhead", false, L("À traiter, une affiche importée correspond")),
    num(r.ignored, "ignored", false, L("Titres que vous avez choisi d'ignorer")),
    num(r.missing, "all", true, L`${SRV} n'a aucune affiche pour ces titres`));
}
const whenFull = (ts) => new Date(ts * 1000).toLocaleString(LOCALE, { dateStyle: "medium", timeStyle: "short" });
// « Aujourd'hui 18:42 », « Hier 22:14 », sinon la date.
function whenShort(ts) {
  const d = new Date(ts * 1000), t = d.toLocaleTimeString(LOCALE, { hour: "2-digit", minute: "2-digit" });
  const day = (x) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const diff = Math.round((day(new Date()) - day(d)) / 864e5);
  if (diff === 0) return L`Aujourd'hui ${t}`;
  if (diff === 1) return L`Hier ${t}`;
  if (diff === -1) return L`Demain ${t}`;
  return d.toLocaleDateString(LOCALE, { day: "numeric", month: "short", ...(d.getFullYear() !== new Date().getFullYear() ? { year: "numeric" } : {}) }) + " " + t;
}
const lowerDay = (t) => t.replace(/^(Aujourd'hui|Hier|Demain)/, (w) => w.toLowerCase());
const srcKind = (h) => h.source.split(":")[0];
// Couverture (carte des Statistiques) : une ligne par médiathèque, le total en pied ; chaque chiffre ouvre la liste.
async function loadCoverage() {
  const d = await api("/api/coverage");
  const th = (t, title) => el("th", { scope: "col", title }, t);
  $("#cov").replaceChildren(
    el("thead", {}, el("tr", {}, th(L("Médiathèque")), th(L("Titres")), el("th", { scope: "col", colspan: "2" }, L("Remplacés")),
      th(L("À traiter"), L("Dont les titres qui ont une affiche importée")), th(L("Importées"), L("À traiter, une affiche importée correspond")),
      th(L("Ignorés")), th(L("Sans affiche"), L`${SRV} n'a aucune affiche pour ces titres`))),
    el("tbody", {}, ...(d.libraries.length ? d.libraries.map((r) => covRow(r, r.library))
      : [el("tr", {}, el("td", { colspan: "8", class: "muted" }, L`Aucun scan ${SRV_DE} pour l'instant : lancez « Scanner ${SRV} » dans la liste des titres.`))])),
    ...(d.libraries.length > 1 ? [el("tfoot", {}, covRow(d.total, ""))] : []));
}

// --- journal global (maquette journal du 22 décembre 2026) -----------------------------------
// Tout ce que Postero a fait ou changé, par jour : affiches, tags, actions, scans, réglages. Filtres : type,
// qui (vous, scan auto, API), période, titre. Une opération en lot se déplie ; « Annuler » remet l'état d'avant
// (affiche sauvegardée, tags tels qu'ils étaient).
const JG = { rows: [], shown: 100, kind: "", open: new Set() };
const JG_ICON = {
  poster: ["M5 2h14v20H5zM5 16l4-4 3 3 3-3 4 4", [10, 7.5, 1.5]], tags: ["M3 12V4a1 1 0 0 1 1-1h8l9 9-9 9z", [7.5, 7.5, 1.5]],
  action: ["M12 3v12M7 10l5 5 5-5M5 21h14"], scan: ["M4 6v12c0 1.7 3.6 3 8 3s8-1.3 8-3V6M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3M4 6c0-1.7 3.6-3 8-3s8 1.3 8 3-3.6 3-8 3-8-1.3-8-3z"],
  settings: ["M12 2v3M12 19v3M2 12h3M19 12h3M4.9 4.9 7 7M17 17l2.1 2.1M4.9 19.1 7 17M17 7l2.1-2.1", [12, 12, 3.5]],
  activity: ["M12 3v12M7 10l5 5 5-5M4 21h16"],
  account: ["M4 21a8 8 0 0 1 16 0", [12, 8, 4]], title: ["M4 4h16v16H4zM4 9h16M9 4v16"],
  genres: ["M4 6h16M4 12h10M4 18h6"], collections: ["M3 7h18v13H3zM6 4h12"],
};
// Filtre « Médiathèque » du Journal : titres, genres et collections (retour du 23/12 : plus d'actions notées)
const JG_KINDS = { title: ["title", "genres", "collections"] };
const JG_BY = { get user() { return L("vous"); }, get scan() { return L("scan auto"); }, get anon() { return L("inconnu"); }, api: "API", mcp: "Claude (MCP)", radarr: "Radarr", sonarr: "Sonarr" };
const JG_SVC = { radarr: "Radarr", sonarr: "Sonarr", seerr: "Seerr", tmdb: "TMDB", fanart: "Fanart.tv", prowlarr: "Prowlarr",
  transmission: "Transmission", qbittorrent: "qBittorrent", rutorrent: "ruTorrent", sabnzbd: "SABnzbd", nzbget: "NZBGet",
  get emby() { return SRV; } };
const jgSvc = (s) => JG_SVC[s] || JG_SVC[String(s || "").replace(/-\d+$/, "")] || s || "";
// « **gras** » dans un texte traduit : le nom d'un titre ou d'un tag.
const rich = (s) => s.split(/\*\*(.+?)\*\*/).map((p, i) => (i % 2 ? el("b", {}, p) : p));
const plain = (s) => s.replace(/\*\*/g, "");
const dur = (s) => s < 60 ? L`${Math.round(s)} s` : L`${Math.floor(s / 60)} min ${Math.round(s % 60)} s`;
const listOf = (xs, n = 3) => xs.slice(0, n).join(", ") + (xs.length > n ? " " + nt(xs.length - n, "et {n} autre", "et {n} autres") : "");
// Section des Réglages d'un réglage : son titre, lu dans la page.
const setPart = (k) => document.querySelector(`#tab-settings [name="${CSS.escape(k)}"]`)?.closest(".set-card")?.querySelector("h3")?.textContent?.trim();
const TAG_STATE = { get done() { return null; }, get same() { return L("déjà là"); }, get missing() { return L("hors Radarr et Sonarr"); } };

/** Titre, ligne de détail et panneau dépliable d'une entrée (ou d'un groupe d'affiches posées). */
function jgText(e) {
  const d = e.detail || {};
  if (e.group) {
    const names = e.group.map((h) => h.name);
    return { title: nt(names.length, "{n} affiche posée", "{n} affiches posées"), sub: listOf(names),
      more: () => el("ul", { class: "jg-items" }, ...e.group.map((h) => el("li", {},
        el("button", { type: "button", class: "jg-link", onclick: () => openMedia(h.item_id) }, h.name),
        el("span", { class: "muted" }, SRC_LABEL[srcKind(h)] || srcKind(h)),
        h.undone ? el("span", { class: "muted" }, L("restaurée")) : ""))) };
  }
  if (e.kind === "poster") {
    return { title: L`Affiche posée sur **${e.name}**`, sub: [SRC_LABEL[srcKind(e)] || srcKind(e), MODE_LABEL[e.mode] || e.mode].join(" · "),
      more: () => el("div", { class: "jg-pair" }, el("div", { class: "h-pair" }, histThumb({ ...e, id: e.hid }, "before"),
        el("span", { class: "h-arrow", "aria-hidden": "true" }, "→"), histThumb({ ...e, id: e.hid }, "after")),
        el("button", { type: "button", class: "jg-link", onclick: () => openMedia(e.item_id) }, L("Voir le titre"))) };
  }
  if (e.kind === "scan" && e.action === "analysis_one") {
    return { title: L`Fichiers relus : **${d.title || "?"}**`, sub: [nt(d.files || 0, "{n} fichier lu", "{n} fichiers lus"),
      d.errors ? nt(d.errors, "{n} erreur", "{n} erreurs") : ""].filter(Boolean).join(" · "),
      more: d.id ? () => el("button", { type: "button", class: "jg-link", onclick: () => openMedia(d.id) }, L("Voir le titre")) : undefined };
  }
  if (e.kind === "scan" && e.action === "analysis") {
    return { title: L("Analyse des fichiers terminée"), sub: [nt(d.probed || 0, "{n} fichier lu", "{n} fichiers lus"), d.files != null ? nt(d.files, "sur {n}", "sur {n}") : "",
      d.errors ? nt(d.errors, "{n} erreur", "{n} erreurs") : "", d.duration != null ? dur(d.duration) : ""].filter(Boolean).join(" · ") };
  }
  if (e.kind === "account") {
    const via = { oidc: "OIDC", local: L("compte local"), basic: L("en-tête Basic"), mcp: L("jeton Claude") }[d.via] || "";
    const T = {
      login: [L`Connexion de **${d.user || "?"}**`, [via, d.ip].filter(Boolean).join(" · ")],
      login_failed: [d.user ? L`Connexion refusée pour **${d.user}**` : L("Connexion refusée"), [via, d.ip].filter(Boolean).join(" · ")],
      login_locked: [L("Trop de connexions refusées : appareils inconnus freinés"), L`${d.fails} échecs en ${d.minutes} min`],
      logout: [L("Déconnexion"), d.user || ""],
      logout_all: [L("Déconnexion de tous les appareils"), ""],
      password: [L("Mot de passe changé"), d.ip || ""],
      password_failed: [d.for === "mcp" ? L("Jeton Claude refusé") : L("Changement de mot de passe refusé"),
        [L("mot de passe actuel incorrect"), d.ip].filter(Boolean).join(" · ")],
      rename: [L`Compte renommé en **${d.new}**`, d.old || ""],
      unlink: [L("Liaison OIDC retirée"), ""],
    }[e.action];
    if (T) return { title: T[0], sub: T[1] };
  }
  if (e.kind === "title") {
    const t = d.title || d.id || "";
    const T = {
      ignore: [L`**${t}** ignoré`, ""], unignore: [L`**${t}** de nouveau à traiter`, ""],
      tmdb: [d.reset ? L`**${t}** : correspondance TMDB d'origine remise` : L`**${t}** associé à TMDB ${d.tmdb}`, d.match || ""],
      manual_add: [L`Image ajoutée à **${t}**`, d.from || L("fichier envoyé")], manual_remove: [L`Image retirée de **${t}**`, ""],
      keep: [L`**${t}** : affiche actuelle gardée`, ""],
      reco_ignore: [d.rule ? L`**${t}** : recommandation ignorée` : L`**${t}** : recommandations ignorées`, d.type ? RECO_NAMES[d.type] || d.type : L("toutes")],
      reco_restore: [d.rule ? L`**${t}** : recommandation reprise` : L`**${t}** : recommandations reprises`, d.type ? RECO_NAMES[d.type] || d.type : L("toutes")],
    }[e.action];
    if (T) return { title: T[0], sub: T[1], more: d.id ? () => el("button", { type: "button", class: "jg-link", onclick: () => openMedia(d.id) }, L("Voir le titre")) : undefined };
  }
  if (e.kind === "scan") {
    if (e.action === "error") return { title: L("Scan en échec"), sub: d.error || "" };
    return { title: nt(d.total, "Scan terminé · {n} titre", "Scan terminé · {n} titres"),
      sub: [d.added ? nt(d.added, "{n} nouveau", "{n} nouveaux") : "", d.removed ? nt(d.removed, "{n} disparu", "{n} disparus") : "",
        d.duration != null ? dur(d.duration) : ""].filter(Boolean).join(", ") };
  }
  if (e.kind === "tags") {
    const svc = (d.services || []).map((s) => JG_SVC[s] || s).join(L(" et "));
    if (e.action === "apply") {
      const c = d.counts || {}, items = d.items || [];
      const sub = [c.same ? (d.add ? nt(c.same, "{n} l'avait déjà", "{n} l'avaient déjà") : nt(c.same, "{n} ne l'avait pas", "{n} ne l'avaient pas")) : "",
        c.missing ? nt(c.missing, "{n} hors Radarr et Sonarr", "{n} hors Radarr et Sonarr") : ""].filter(Boolean).join(" · ");
      const total = (c.done || 0) + (c.same || 0) + (c.missing || 0);
      return { title: (d.add ? L`**+ ${d.label}** sur ${nt(c.done, "{n} titre", "{n} titres")}` : L`**− ${d.label}** sur ${nt(c.done, "{n} titre", "{n} titres")}`),
        sub, more: () => el("table", { class: "jg-tab" }, el("tbody", {}, ...items.slice(0, 50).map(([name, service, st]) => el("tr", {},
          el("th", { scope: "row" }, name), el("td", { class: "muted" }, JG_SVC[service] || ""),
          el("td", { class: "jg-st " + (st === "done" ? "jg-ok" : "muted") }, st === "done" ? (d.add ? L("ajouté") : L("retiré")) : TAG_STATE[st]))),
          ...(total > 50 ? [el("tr", {}, el("td", { colspan: "3", class: "muted" }, nt(total - 50, "… et {n} autre", "… et {n} autres")))] : []))) };
    }
    if (e.action === "platform") {
      const ch = d.changes || [];
      return { title: L("Tags de plateforme : ") + ch.map((c) => L`${c.op === "+" ? "+\u00a0" : "−\u00a0"}**${c.tag}** sur ${fmtN(c.count)}`).join(", "),
        sub: L("d'après la dispo en streaming"),
        more: () => el("table", { class: "jg-tab" }, el("tbody", {}, ...ch.map((c) => el("tr", {},
          el("th", { scope: "row", class: "jg-nw" }, `${c.op === "+" ? "+" : "−"}\u00a0${c.tag}`), el("td", { class: "muted" }, JG_SVC[c.service] || c.service),
          el("td", {}, listOf(c.titles || [], 8)))))) };
    }
    if (e.action === "rename") return { title: L`Tag **${d.old}** renommé en **${d.new}**`, sub: [svc, nt(d.count || 0, "{n} titre", "{n} titres")].filter(Boolean).join(" · ") };
    if (e.action === "delete") return { title: L`Tag **${d.label}** supprimé`, sub: [svc, nt(d.count || 0, "retiré de {n} titre", "retiré de {n} titres")].filter(Boolean).join(" · ") };
    return { title: L`Tag **${d.label}** créé`, sub: L("Radarr et Sonarr") };
  }
  if (e.kind === "settings") {
    if (e.action === "preset") {
      const T = { added: L`Modèle de style **${d.name}** enregistré`, changed: L`Modèle de style **${d.name}** modifié`,
        removed: L`Modèle de style **${d.name}** supprimé`, renamed: L`Modèle de style **${d.old}** renommé en **${d.name}**` };
      return { title: T[d.state] || T.changed, sub: "" };
    }
    if (e.action === "mcp") {
      const T = { token: L("Accès Claude : nouveau jeton"), revoked: L("Accès Claude : jeton retiré"),
        write: d.write ? L("Accès Claude : écriture permise") : L("Accès Claude : lecture seule") };
      return { title: T[d.state] || "MCP", sub: d.state === "token" ? (d.write ? L("lecture et écriture") : L("lecture seule")) : "" };
    }
    if (e.action === "connection") {
      const n = d.name || JG_SVC[d.service] || d.service;
      const title = { added: L`Connexion **${n}** ajoutée`, removed: L`Connexion **${n}** retirée` }[d.state] || L`Connexion **${n}** modifiée`;
      return { title, sub: d.url || "" };
    }
    const keys = d.keys || [];
    return { title: nt(keys.length, "{n} réglage modifié", "{n} réglages modifiés"), sub: [...new Set(keys.map(setPart).filter(Boolean))].join(", ") };
  }
  if (e.kind === "activity") {
    const t = d.title && d.title !== "*" ? d.title : "";
    // Le titre ouvre sa fiche (retour du 27 décembre 2026 : « repris » ne s'ouvrait pas)
    const more = d.item ? () => el("button", { type: "button", class: "jg-link", onclick: () => openMedia(d.item) }, L("Voir le titre"))
      : d.arr_id && d.instance ? () => el("button", { type: "button", class: "jg-link", onclick: () => guard(openTitle)({ instance: d.instance, arr_id: d.arr_id }) }, L("Voir la fiche"))
        : undefined;
    const T = {
      pause: () => ({ title: t ? L`**${t}** mis en pause` : L("Téléchargements en pause"), sub: "", more }),
      resume: () => ({ title: t ? L`**${t}** repris` : L("Téléchargements repris"), sub: "", more }),
      remove: () => ({ title: L`**${d.title}** retiré de la file`, sub: [d.by, d.blocklist ? L("mis en liste noire") : ""].filter(Boolean).join(" · "), more }),
      force: () => ({ title: L`**${d.title}** envoyé sans attendre`, sub: d.by || "", more }),
      move: () => ({ title: d.error ? L`Déplacement de **${d.title}** en échec` : d.done === false ? L`**${d.title}** : déplacement en cours` : L`**${d.title}** déplacé`,
        sub: [d.by, d.to, d.error].filter(Boolean).join(" · "), more }),
      tags: () => ({ title: L`Tags de **${d.title}** modifiés`, sub: [d.by, (d.to || []).join(", ") || L("aucun tag")].filter(Boolean).join(" · "), more }),
      seed: () => ({ title: L("Limites de partage modifiées"), sub: [d.client || "", d.ratio != null ? L`ratio ${d.ratio}` : L("sans limite de ratio"),
        d.idle != null ? L`${d.idle} min sans envoi` : L("sans limite de durée")].filter(Boolean).join(" · ") }),
      search: () => ({ title: L("Recherche lancée"), sub: [d.instance === "*" ? L("tous les manquants") : jgSvc(d.instance),
        d.season != null ? L`saison ${d.season}` : "", d.episodes ? nt(d.episodes, "{n} épisode", "{n} épisodes") : ""].filter(Boolean).join(" · ") }),
      request: () => ({ title: { approve: L("Demande acceptée"), decline: L("Demande refusée") }[d.answer] || L("Demande supprimée"), sub: "Seerr" }),
      unblock: () => ({ title: L("Retirée de la liste noire"), sub: jgSvc(d.instance) }),
      add: () => ({ title: L`**${d.title}** ajouté`, sub: [jgSvc(d.instance), d.search ? L("recherche lancée") : ""].filter(Boolean).join(" · "),
        more: d.arr_id && d.instance ? () => el("button", { type: "button", class: "jg-link", onclick: () => guard(openTitle)({ instance: d.instance, arr_id: d.arr_id }) }, L("Voir la fiche")) : undefined }),
      ask: () => ({ title: L`**${d.title || "TMDB " + d.tmdb}** demandé`, sub: ["Seerr", d.seasons === "all" ? L("toutes les saisons")
        : Array.isArray(d.seasons) ? seasonsText(d.seasons) : ""].filter(Boolean).join(" · "),
      more: d.tmdb ? () => el("button", { type: "button", class: "jg-link", onclick: () => guard(openTitle)({ kind: d.kind === "tv" ? "series" : "movie", tmdb: d.tmdb }) }, L("Voir la fiche")) : undefined }),
      // action refusée par un service (retour du 26 décembre 2026) : ce qu'elle visait, le service, son code et son message
      failed: () => ({ title: d.what ? L`Refusé : **${d.what}**` : L`Action refusée par ${d.service}`,
        sub: [`${d.service} ${d.code}`, d.message].filter(Boolean).join(" · ") }),
      grab: () => ({ title: L("Version envoyée au téléchargement"), sub: [jgSvc(d.instance), d.release].filter(Boolean).join(" · ") }),
      monitor: () => ({ title: d.on ? L("Suivi activé") : L("Suivi désactivé"), sub: [d.part, jgSvc(d.instance)].filter(Boolean).join(" · ") }),
      import: () => ({ title: L`**${d.title}** importé à la main`, sub: [d.by, nt(d.files || 0, "{n} fichier", "{n} fichiers")].filter(Boolean).join(" · ") }),
      // ce que Radarr et Sonarr font eux-mêmes (relevé de leur historique) ; « Par » : Radarr ou Sonarr
      arr: () => ({ title: ({ imported: L`**${d.title}** importé`, grabbed: L`**${d.title}** récupéré`, failed: L`Échec : **${d.title}**`,
        deleted: L`**${d.title}** supprimé`, renamed: L`**${d.title}** renommé`, ignored: L`**${d.title}** ignoré` })[d.event] || `**${d.title}**`,
      sub: [d.by && d.by !== JG_BY[e.actor] ? d.by : "", d.release, d.reason].filter(Boolean).join(" · "),
      more: d.item ? () => el("button", { type: "button", class: "jg-link", onclick: () => openMedia(d.item) }, L("Voir le titre"))
        : d.arr_id && d.instance ? () => el("button", { type: "button", class: "jg-link", onclick: () => guard(openTitle)({ instance: d.instance, arr_id: d.arr_id }) }, L("Voir la fiche"))
          : undefined }),
    }[e.action];
    if (T) return T();
  }
  if (e.kind === "genres" && e.action === "ignore") return { title: L`Doublon **${d.src}** → **${d.dst}** ignoré`, sub: L("Réglages › Genres") };
  if (e.kind === "genres") {
    const f = d.failed || [];
    // Erreurs : le titre et le message du serveur, dépliables (retour du 23/12 : « 1 erreur… je ne peux pas voir lequel »)
    return { title: L`Genre **${d.src}** fusionné dans **${d.dst}**`, sub: [nt(d.count || 0, "{n} titre", "{n} titres"), f.length ? nt(f.length, "{n} erreur", "{n} erreurs") : ""].filter(Boolean).join(" · "),
      more: f.length ? () => el("table", { class: "jg-tab" }, el("tbody", {}, ...f.slice(0, 50).map(([name, err]) => el("tr", {},
        el("th", { scope: "row" }, name), el("td", { class: "jg-st" }, err))))) : undefined };
  }
  if (e.kind === "collections") {
    const add = d.added || [], rm = d.removed || [];
    return { title: L`Collection **${d.title}** modifiée`, sub: [add.length ? L`+ ${listOf(add, 3)}` : "", rm.length ? L`− ${listOf(rm, 3)}` : ""].filter(Boolean).join(" · ") };
  }
  if (e.action === "restore_all") return { title: L("Affiches d'origine remises"), sub: [d.library || L("Toutes les médiathèques"), nt(d.count || 0, "{n} titre", "{n} titres")].join(" · ") };
  if (e.action === "delete_media") {
    const items = d.items || [], fail = d.failed || [];
    const what = (w, nums) => w === "seasons" ? seasonsText(nums) : w === "film" ? L("film") : L("série entière");
    return { title: d.count ? nt(d.count, "{n} titre supprimé", "{n} titres supprimés") : L("Suppression en échec"),
      sub: [d.bytes ? L`${size(d.bytes)} libérés` : "", d.seerr ? L("demandes Seerr retirées") : "", fail.length ? nt(fail.length, "{n} erreur", "{n} erreurs") : ""].filter(Boolean).join(" · "),
      more: () => el("table", { class: "jg-tab" }, el("tbody", {}, ...items.slice(0, 50).map(([name, w, nums, svc]) => el("tr", {},
        el("th", { scope: "row" }, name), el("td", { class: "muted" }, what(w, nums)), el("td", { class: "muted" }, svc))),
        ...fail.slice(0, 50).map(([name, err]) => el("tr", {}, el("th", { scope: "row" }, name), el("td", { colspan: "2", class: "jg-st" }, err))))) };
  }
  // Fichiers effacés sans retirer le titre (retour du 26 décembre 2026)
  if (e.action === "delete_files") {
    const eps = d.episodes || [], fail = d.failed || [];
    const what = d.what === "film" ? L("fichier du film") : d.what === "episodes" ? listOf(eps, 4) : d.what === "seasons" ? seasonsText(d.seasons || []) : L("toute la série");
    return { title: L`Fichiers de **${d.name}** supprimés`,
      sub: [what, d.bytes ? L`${size(d.bytes)} libérés` : "", d.services, d.search ? L("recherche lancée") : "",
        fail.length ? fail.join(" · ") : ""].filter(Boolean).join(" · ") };
  }
  if (e.action === "import_rescan") return { title: L("Dossier d'import relu"), sub: nt(d.count || 0, "{n} affiche", "{n} affiches") };
  if (e.action === "import_upload") return { title: nt(d.saved || 0, "{n} affiche importée", "{n} affiches importées"),
    sub: [(d.refused || []).length ? nt(d.refused.length, "{n} refusée", "{n} refusées") + " : " + listOf(d.refused) : "", nt(d.count || 0, "{n} au total", "{n} au total")].filter(Boolean).join(" · ") };
  if (e.action === "prune") return { title: L("Sauvegardes nettoyées"), sub: [nt(d.files || 0, "{n} fichier", "{n} fichiers"), L`${size(d.bytes || 0)} libérés`].join(" · ") };
  if (e.action === "orphans") return { title: L("Titres disparus nettoyés"), sub: [nt(d.count || 0, "{n} titre", "{n} titres"), L`${size(d.bytes || 0)} libérés`].join(" · ") };
  return { title: e.action, sub: "" };
}
// Affiches posées d'affilée (même source, même auteur, moins de 2 minutes d'écart) : une ligne dépliable.
function jgGroup(rows) {
  const out = [];
  for (const e of rows) {
    const prev = out[out.length - 1], head = prev?.group?.[0] || prev;
    if (e.kind === "poster" && head?.kind === "poster" && head.actor === e.actor && srcKind(head) === srcKind(e)
      && Math.abs((prev.group ? prev.group[prev.group.length - 1] : prev).ts - e.ts) <= 120) {
      if (!prev.group) out[out.length - 1] = { ...prev, id: "g" + prev.id, group: [prev] };
      const g = out[out.length - 1];
      g.group.push(e);
      g.undone = g.group.every((h) => h.undone) ? g.undone || e.undone : null;
      g.can_undo = g.group.some((h) => h.can_undo);
    } else out.push(e);
  }
  return out;
}
function jgMatch(e, q) {
  if (!q) return true;
  const d = e.detail || {};
  const hay = [e.name, d.label, d.old, d.new, d.title, d.release, ...(e.group || []).map((h) => h.name), ...(d.items || []).map((x) => x[0]),
    ...(d.changes || []).flatMap((c) => [c.tag, ...(c.titles || [])])];
  return hay.some((t) => t && t.toLocaleLowerCase(LOCALE).includes(q));
}
async function jgUndo(e, t) {
  if (!confirm(L`Annuler « ${plain(t.title)} » ?`)) return;
  if (e.kind === "poster") {
    for (const h of e.group || [e]) if (h.can_undo) await api(`/api/history/${h.hid}/restore`, { method: "POST" });
  } else await api(`/api/journal/${e.id.slice(1)}/undo`, { method: "POST" });
  toast(e.kind === "poster" ? L("Affiche d'avant remise") : L("Annulé"), true);
  await loadJournal();
}
function jgRow(e) {
  const t = jgText(e), when = new Date(e.ts * 1000).toLocaleTimeString(LOCALE, { hour: "2-digit", minute: "2-digit" });
  const by = JG_BY[e.actor] || e.actor || "";
  const open = JG.open.has(e.id), [d, circle] = JG_ICON[e.kind] || JG_ICON.action;
  // Détail réduit à « Voir la fiche » / « Voir le titre » (retour du 26 décembre 2026) : pas de chevron, le nom du titre
  // ouvre directement sa fiche.
  const only = t.more?.(), link = only instanceof HTMLButtonElement && only.classList.contains("jg-link") ? only : null;
  if (link) {
    const parts = rich(t.title), i = parts.findIndex((x) => x instanceof HTMLElement);
    const name = (x) => el("button", { type: "button", class: "jg-name", title: link.textContent, onclick: () => link.click() }, x);
    if (i < 0) parts.splice(0, parts.length, name(t.title)); else parts[i] = name(parts[i]);
    t.more = undefined;
    t.title = "";
    t.parts = parts;
  }
  const title = t.parts ? el("div", { class: "jg-t" }, ...t.parts) : t.more
    ? el("button", { type: "button", class: "jg-t", "aria-expanded": String(open), onclick: () => {
      if (JG.open.has(e.id)) JG.open.delete(e.id); else JG.open.add(e.id);
      renderJournal();
    } }, ...rich(t.title))
    : el("div", { class: "jg-t" }, ...rich(t.title));
  const act = e.undone ? el("span", { class: "chip" }, e.kind === "poster" ? L("Restaurée") : L("Annulé"))
    : e.can_undo ? el("button", { type: "button", class: "jg-undo", onclick: guard(() => jgUndo(e, t)) }, L("Annuler")) : "";
  return el("li", { class: `jg-row k-${e.kind}` + (e.undone ? " undone" : "") },
    el("span", { class: "jg-time", title: whenFull(e.ts) }, when),
    el("span", { class: "jg-ic" }, strokeIcon(d, circle)),
    el("div", { class: "jg-main" }, title,
      el("div", { class: "jg-s muted" }, el("span", { class: "jg-m" }, when, t.sub || by ? " · " : ""), t.sub, el("span", { class: "jg-m" }, by ? (t.sub ? " · " : "") + by : ""))),
    el("span", { class: "jg-by muted" }, by),
    el("div", { class: "jg-act" }, act),
    open && t.more ? el("div", { class: "jg-more" }, t.more()) : "");
}
// « Aujourd'hui », « Hier », sinon la date.
function jgDay(ts) {
  const d = new Date(ts * 1000), day = (x) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const diff = Math.round((day(new Date()) - day(d)) / 864e5);
  return diff === 0 ? L("Aujourd'hui") : diff === 1 ? L("Hier")
    : d.toLocaleDateString(LOCALE, { weekday: "long", day: "numeric", month: "long", ...(d.getFullYear() !== new Date().getFullYear() ? { year: "numeric" } : {}) });
}
function renderJournal() {
  const q = $("#jg-q").value.trim().toLocaleLowerCase(LOCALE), by = $("#jg-by").value;
  const rows = jgGroup(JG.rows.filter((e) => (!JG.kind || (JG_KINDS[JG.kind] || [JG.kind]).includes(e.kind)) && (!by || e.actor === by))).filter((e) => jgMatch(e, q));
  if (!rows.length) {
    $("#jg-list").replaceChildren(el("p", { class: "empty muted" }, JG.rows.length ? L("Rien ne correspond.") : L("Rien sur cette période.")));
    $("#jg-more").hidden = true;
    return;
  }
  const days = [];
  for (const e of rows.slice(0, JG.shown)) {
    const k = jgDay(e.ts);
    if (days[days.length - 1]?.k !== k) days.push({ k, rows: [] });
    days[days.length - 1].rows.push(e);
  }
  $("#jg-list").replaceChildren(...days.flatMap((g) => [el("h3", { class: "jg-day" }, g.k), el("ul", { class: "jg-ul" }, ...g.rows.map(jgRow))]));
  const left = rows.length - JG.shown;
  $("#jg-more").hidden = left <= 0;
  $("#jg-more").textContent = nt(left, "{n} autre · Afficher plus", "{n} autres · Afficher plus");
}
async function loadJournal() {
  pageSkel($("#jg-list"), 8, "ux-sk-rows");
  JG.rows = await api("/api/journal?days=" + $("#jg-days").value);
  renderJournal();
}
function jgKind(v) {
  JG.kind = v; JG.shown = 100;
  $("#jg-kind").querySelectorAll("button").forEach((x) => x.setAttribute("aria-pressed", String(x.dataset.v === v)));
  /** @type {HTMLSelectElement} */ ($("#jg-kind-m")).value = v;
  jgFbSync();
}
$("#jg-kind-m").addEventListener("change", (ev) => { jgKind(/** @type {HTMLSelectElement} */ (ev.target).value); renderJournal(); });
$("#jg-kind").addEventListener("click", (ev) => {
  const b = ev.target.closest("button");
  if (b) { jgKind(b.dataset.v || ""); renderJournal(); }
});
$("#jg-more").addEventListener("click", () => { JG.shown += 100; renderJournal(); });
$("#jg-by").addEventListener("change", () => { JG.shown = 100; renderJournal(); jgFbSync(); });
$("#jg-days").addEventListener("change", () => { pageGuard("tab-history", loadJournal)(); jgFbSync(); });
// Téléphone : « 30 jours » ouvre la feuille des filtres (type, par, période) ; le chiffre compte les filtres posés.
function jgFbSync() {
  const d = /** @type {HTMLSelectElement} */ ($("#jg-days"));
  const n = (JG.kind ? 1 : 0) + (/** @type {HTMLSelectElement} */ ($("#jg-by")).value ? 1 : 0);
  $("#jg-fb-t").textContent = d.options[d.selectedIndex].text;
  $("#jg-fb .fl-n")?.remove();
  if (n) $("#jg-fb").append(el("span", { class: "fl-n" }, String(n)));
  $("#jg-fb").setAttribute("aria-label", L("Filtres") + " · " + d.options[d.selectedIndex].text + (n ? " · " + nt(n, "{n} filtre", "{n} filtres") : ""));
}
jgFbSync();
$("#jg-fb").addEventListener("click", () => flOpen(["#jg-kind-m", "#jg-by", "#jg-days"].map((s) => $(s)), $(".jg-bar")));
$("#jg-q").addEventListener("input", () => { JG.shown = 100; renderJournal(); });

// --- apparence : sombre, clair ou comme le système, retenu sur cet appareil ------
function applyTheme(t) {
  if (t === "light" || t === "dark") document.documentElement.dataset.theme = t;
  else delete document.documentElement.dataset.theme;
  // Barre d'état de l'iPhone et onglets d'Android : un choix explicite l'emporte sur celui du système.
  document.querySelectorAll('meta[name="theme-color"]').forEach((m) => {
    if (!m.dataset.media) m.dataset.media = m.media;
    m.media = t === "light" || t === "dark" ? (m.dataset.media.includes(t) ? "all" : "not all") : m.dataset.media;
  });
  syncThemeButtons();
}
// Bouton clair / sombre (bas du menu, barre du haut sur téléphone) : bascule vers l'autre mode et le retient.
const prefersLight = matchMedia("(prefers-color-scheme: light)");
const shownTheme = () => document.documentElement.dataset.theme || (prefersLight.matches ? "light" : "dark");
function syncThemeButtons() {
  const cur = shownTheme(), label = cur === "dark" ? L("Passer en mode clair") : L("Passer en mode sombre");
  document.querySelectorAll(".theme-toggle").forEach((b) => {
    b.dataset.cur = cur;
    b.dataset.tip = label;
    b.setAttribute("aria-label", label);
    const t = b.querySelector(".txt");
    if (t) t.textContent = cur === "dark" ? L("Mode clair") : L("Mode sombre");
  });
}
prefersLight.addEventListener("change", syncThemeButtons);
document.querySelectorAll(".theme-toggle").forEach((b) => b.addEventListener("click", () => {
  const t = shownTheme() === "dark" ? "light" : "dark";
  try { localStorage.setItem("postero.theme", t); } catch { /* stockage indisponible */ }
  $("#theme").value = t;
  syncSegs();
  applyTheme(t);
}));
{
  let t = "system";
  try { t = localStorage.getItem("postero.theme") || "system"; } catch { /* stockage indisponible */ }
  $("#theme").value = t;
  applyTheme(t);
  $("#theme").addEventListener("change", (e) => {
    try { localStorage.setItem("postero.theme", e.target.value); } catch { /* stockage indisponible */ }
    applyTheme(e.target.value);
  });
  $("#insp-layout").value = inspLayout();
  $("#insp-layout").addEventListener("change", (e) => { store.set("postero.inspLayout", e.target.value); applyInspLayout(); });
  applyInspLayout();
}

// --- sauvegardes : taille, nettoyage des anciennes ----------------------------
const mo = (n) => n < 1048576 ? Math.max(1, Math.round(n / 1024)) + " ko"
  : (n / 1048576).toLocaleString(LOCALE, { maximumFractionDigits: 1 }) + " Mo";
async function loadBackups() {
  const s = await api("/api/backups");
  $("#bk-info").textContent = s.files ? L`${s.files} fichier(s), ${mo(s.bytes)} dans data/backups.` : L("Aucune sauvegarde pour l'instant.");
  $("#sum-backups").textContent = s.files ? L`${mo(s.bytes)} d'anciennes affiches` : L("Aucune sauvegarde");
  loadOrphans().catch(() => {});
  loadRestoreAll().catch(() => {});
}

// Tâches de fond par bibliothèque (tout restaurer, appliquer en lot) : nombre de titres, simulation, progression.
// Mots simples seulement (titre, affiche, fichier, erreur, film…) : « {n} mot » et « {n} mots » sont des clés de traduction.
const plural = (n, w) => nt(n, `{n} ${w}`, `{n} ${w}s`);
function makeJob(p, url, doneText) {
  const J = { info: null, timer: null };
  J.show = (st) => {
    const on = st.running || st.finished;
    $(`#${p}-prog`).hidden = !on;
    if (!on) { $(`#${p}-err`).replaceChildren(); return; }
    $(`#${p}-bar`).max = st.total || 1; $(`#${p}-bar`).value = st.done;
    $(`#${p}-txt`).textContent = st.running ? L` ${st.done} / ${st.total} titres…`
      : L` Terminé : ${doneText(st.done - st.errors.length)}${st.errors.length ? L`, ${st.errors.length} en échec` : ""}.`;
    $(`#${p}-err`).replaceChildren(...st.errors.map((e) => el("li", {}, `${e.name} : ${e.message}`)));
  };
  J.load = async () => {
    const lib = $(`#${p}-lib`).value;
    const d = await api(url + "?library=" + encodeURIComponent(lib));
    J.info = d;
    $(`#${p}-lib`).replaceChildren(el("option", { value: "" }, L("Toutes")), ...d.libraries.map((l) => el("option", { value: l }, l)));
    $(`#${p}-lib`).value = d.libraries.includes(lib) ? lib : "";
    J.show(d.state);
    if (d.state.running) J.poll();
    return d;
  };
  J.poll = () => {
    clearTimeout(J.timer);
    J.timer = setTimeout(guard(async () => {
      const d = await api(url + "?library=" + encodeURIComponent($(`#${p}-lib`).value));
      J.show(d.state);
      if (d.state.running) J.poll();
      else { toast(L("Tâche terminée"), !d.state.errors.length); await J.refresh(); }
    }), 1000);
  };
  J.run = async (body) => {
    const r = await api(url, { json: { library: $(`#${p}-lib`).value, ...body } });
    if (!r.dry_run) { J.show({ running: true, total: r.titles, done: 0, errors: [] }); J.poll(); }
    return r;
  };
  return J;
}

// Tout restaurer par bibliothèque.
const RA = makeJob("ra", "/api/restore-all", (n) => nt(n, "{n} titre revenu à l'origine", "{n} titres revenus à l'origine"));
RA.refresh = async () => {
  const d = await RA.load();
  $("#ra-info").textContent = (d.titles
    ? L("{a} ({b}).", { a: nt(d.titles, "{n} titre concerné", "{n} titres concernés"),
      b: nt(d.entries, "{n} affiche posée à annuler", "{n} affiches posées à annuler") })
    : L("Aucune affiche posée par Postero dans cette médiathèque."))
    + (d.dry_run ? L(" Mode simulation activé : rien ne sera écrit.") : "");
  $("#ra-go").disabled = !d.titles || d.state.running;
};
const loadRestoreAll = () => RA.refresh();
$("#ra-lib").addEventListener("change", guard(loadRestoreAll));
$("#ra-go").addEventListener("click", guard(async () => {
  const d = RA.info;
  if (!d?.titles) return;
  const where = $("#ra-lib").value ? L`de « ${$("#ra-lib").value} »` : L("de toutes les médiathèques");
  if (!d.dry_run && !confirm(L`Revenir aux affiches d'avant Postero pour ${plural(d.titles, "titre")} ${where} ?\n\nLes affiches posées par Postero seront retirées (les sauvegardes d'origine sont remises).`)) return;
  $("#ra-go").disabled = true;
  const r = await RA.run({});
  if (r.dry_run) {
    $("#ra-go").disabled = false;
    $("#ra-info").textContent = L("Simulation : {a} ({b}) : ", { a: nt(r.titles, "{n} titre reviendrait à l'origine", "{n} titres reviendraient à l'origine"),
      b: nt(r.entries, "{n} affiche annulée", "{n} affiches annulées") })
      + r.names.join(", ") + (r.titles > r.names.length ? "…" : "") + L(". Rien n'a été écrit.");
  }
}));

// Appliquer en lot les affiches importées (onglet Import).
// --- Badges de qualité à refaire (choix du 13 décembre 2026) ------------------------------
// Un film dont la qualité a changé depuis la pose de son affiche (passé en 4K, en Dolby Vision…) : les badges
// écrits dans l'image ne sont plus les bons. Ceux posés depuis cette version se refont d'un clic (même image
// d'origine, même style) ; les plus anciens se refont à la main.
const BQ = (keys) => (keys || []).map((k) => ({ DV: "Dolby Vision", ATMOS: "Atmos" })[k] || k).join(" · ") || L("aucun badge");
const BD = { info: null, timer: null };
function showBadgesJob(st) {
  const on = st.running || st.finished;
  $("#bd-prog").hidden = !on;
  if (!on) { $("#bd-err").replaceChildren(); return; }
  $("#bd-pbar").max = st.total || 1; $("#bd-pbar").value = st.done;
  const ok = st.done - st.errors.length;
  $("#bd-txt").textContent = st.running ? L` ${st.done} / ${st.total} affiches…`
    : " " + L("Terminé : {what}{err}.", { what: nt(ok, "{n} affiche refaite", "{n} affiches refaites"), err: st.errors.length ? L`, ${st.errors.length} en échec` : "" });
  $("#bd-err").replaceChildren(...st.errors.map((e) => el("li", {}, `${e.name} : ${e.message}`)));
}
async function loadBadges() {
  if (!F.badges) { $("#badges-panel").hidden = true; clearTimeout(BD.timer); return; }
  const d = BD.info = await api("/api/badges");
  const n = d.redo.length, m = d.manual.length;
  $("#badges-panel").hidden = false;
  $("#bd-info").textContent = (n
    ? nt(n, "{n} affiche se refait d'un clic : même image d'origine, même style, badges d'après la qualité actuelle du film.",
      "{n} affiches se refont d'un clic : même image d'origine, même style, badges d'après la qualité actuelle du film.")
    : m ? L("Aucune affiche à refaire d'un clic.") : L("Aucun badge à refaire : toutes les affiches suivies sont à jour."))
    + (n && d.dry_run ? L(" Mode simulation activé : « Refaire » ne fera qu'une simulation.") : "");
  $("#bd-manual").hidden = !m;
  $("#bd-manual").textContent = nt(m, "{n} affiche posée avant le suivi des badges (style inconnu) : ", "{n} affiches posées avant le suivi des badges (style inconnu) : ")
    + L("à refaire à la main, depuis la fiche du film ou avec Remplir en lot.");
  $("#bd-go").textContent = n > 1 ? L`Refaire les ${n} affiches…` : L("Refaire l'affiche…");
  $("#bd-sim").hidden = $("#bd-go").hidden = !n && !d.state.running;
  $("#bd-go").disabled = $("#bd-sim").disabled = !n || d.state.running;
  showBadgesJob(d.state);
  if (d.state.running) pollBadges();
}
function pollBadges() {
  clearTimeout(BD.timer);
  BD.timer = setTimeout(guard(async () => {
    const d = await api("/api/badges");
    showBadgesJob(d.state);
    if (d.state.running) return pollBadges();
    toast(L("Badges refaits"), !d.state.errors.length);
    await loadItems();
  }), 1000);
}
function showBadgesPlan(r) {
  $("#bd-plan").replaceChildren(
    el("p", {}, L("Simulation : {what}. Rien n'a été écrit.", { what: nt(r.titles, "{n} affiche serait refaite", "{n} affiches seraient refaites") })),
    el("ul", { class: "ib-list" }, ...r.plan.map((x) => el("li", { class: x.error ? "err" : "" }, el("b", {}, x.name),
      ` : ${x.written} → ${x.wanted}`, x.target ? el("div", { class: "muted" }, "→ " + x.target) : "",
      x.error ? el("div", {}, L("Écriture impossible : ") + x.error) : ""))));
}
$("#bd-sim").addEventListener("click", guard(async () => showBadgesPlan(await api("/api/badges/redo", { json: { dry_run: true } }))));
$("#bd-go").addEventListener("click", guard(async () => {
  const n = BD.info?.redo.length;
  if (!n) return;
  if (!BD.info.dry_run && !confirm(L`Refaire ${plural(n, "affiche")} avec les badges d'après la qualité actuelle des films ?\n\nMême image d'origine et même style ; les affiches en place sont sauvegardées et chaque pose va au journal.`)) return;
  $("#bd-plan").replaceChildren();
  const r = await api("/api/badges/redo", { json: {} });
  if (r.dry_run) return showBadgesPlan(r);
  $("#bd-go").disabled = $("#bd-sim").disabled = true;
  showBadgesJob({ running: true, total: r.titles, done: 0, errors: [] });
  pollBadges();
}));
// Fiche d'un film signalé : ce qui change, et « Refaire cette affiche » si elle se refait d'un clic.
function showBadgesNotice(d) {
  const b = d.badges_redo, box = $("#d-badges");
  box.hidden = !b;
  if (!b) return box.replaceChildren();
  const was = b.redo ? b.written : b.was, now = b.redo ? b.wanted : b.now;
  const text = el("p", {}, el("b", {}, L("Badges à refaire. ")),
    L`Sur l'affiche : ${BQ(was)}. D'après le film aujourd'hui : ${BQ(now)}.`,
    b.redo ? "" : L(" Cette affiche a été posée avant le suivi des badges : posez-la de nouveau pour les mettre à jour."));
  if (!b.redo) return box.replaceChildren(text);
  const go = el("button", { type: "button", onclick: guard(async () => {
    go.disabled = true;
    try {
      const r = await api("/api/badges/redo", { json: { ids: [d.id] } });
      if (r.dry_run) return toast(L`Simulation : l'affiche serait refaite avec ${BQ(b.wanted)}. Rien n'a été écrit.`, true);
      toast(L("Affiche refaite avec ses nouveaux badges"), true);
      await openDrawer(d.id, false);
      pageGuard("tab-items", loadItems)();
    } finally { go.disabled = false; }
  }) }, L("Refaire cette affiche"));
  box.replaceChildren(text, go);
}

// --- Affiches à reposer (choix du 15 décembre 2026) ------------------------------------------
// Une affiche posée par Postero que le serveur a remplacée depuis (rafraîchissement des métadonnées, autre outil) :
// repérée au scan. Elle se repose d'un clic telle qu'elle était écrite, ou on garde celle du serveur.
const RP = { info: null, timer: null };
const day = (t) => t ? new Date(t * 1000).toLocaleDateString(LOCALE, { day: "numeric", month: "long" }) : "";
function showReposeJob(st) {
  const on = st.running || st.finished;
  $("#rp-prog").hidden = !on;
  if (!on) { $("#rp-err").replaceChildren(); return; }
  $("#rp-pbar").max = st.total || 1; $("#rp-pbar").value = st.done;
  const ok = st.done - st.errors.length;
  $("#rp-txt").textContent = st.running ? L` ${st.done} / ${st.total} affiches…`
    : " " + L("Terminé : {what}{err}.", { what: nt(ok, "{n} affiche reposée", "{n} affiches reposées"), err: st.errors.length ? L`, ${st.errors.length} en échec` : "" });
  $("#rp-err").replaceChildren(...st.errors.map((e) => el("li", {}, `${e.name} : ${e.message}`)));
}
async function loadRepose() {
  if (!F.repose) { $("#repose-panel").hidden = true; clearTimeout(RP.timer); return; }
  const d = RP.info = await api("/api/repose");
  const n = d.redo.length, m = d.manual.length;
  $("#repose-panel").hidden = false;
  $("#rp-info").textContent = (n
    ? nt(n, "{n} affiche de Postero remplacée par {srv} : elle se repose d'un clic, telle qu'elle était écrite.",
      "{n} affiches de Postero remplacées par {srv} : elles se reposent d'un clic, telles qu'elles étaient écrites.")
    : m ? L("Aucune affiche à reposer d'un clic.") : L`Aucune affiche à reposer : ${SRV} montre bien celles de Postero.`)
    + (n && d.dry_run ? L(" Mode simulation activé : « Reposer » ne fera qu'une simulation.") : "");
  $("#rp-manual").hidden = !m;
  $("#rp-manual").textContent = nt(m, "{n} affiche posée avant cette version, dont le fichier n'est plus là : ", "{n} affiches posées avant cette version, dont le fichier n'est plus là : ")
    + L("à reposer à la main, depuis la fiche du titre.");
  $("#rp-go").textContent = n > 1 ? L`Reposer les ${n} affiches…` : L("Reposer l'affiche…");
  $("#rp-sim").hidden = $("#rp-go").hidden = !n && !d.state.running;
  $("#rp-go").disabled = $("#rp-sim").disabled = !n || d.state.running;
  showReposeJob(d.state);
  if (d.state.running) pollRepose();
}
function pollRepose() {
  clearTimeout(RP.timer);
  RP.timer = setTimeout(guard(async () => {
    const d = await api("/api/repose");
    showReposeJob(d.state);
    if (d.state.running) return pollRepose();
    toast(L("Affiches reposées"), !d.state.errors.length);
    await loadItems();
  }), 1000);
}
function showReposePlan(r) {
  $("#rp-plan").replaceChildren(
    el("p", {}, L("Simulation : {what}. Rien n'a été écrit.", { what: nt(r.titles, "{n} affiche serait reposée", "{n} affiches seraient reposées") })),
    el("ul", { class: "ib-list" }, ...r.plan.map((x) => el("li", { class: x.error ? "err" : "" }, el("b", {}, x.name),
      x.target ? el("div", { class: "muted" }, "→ " + x.target) : "",
      x.error ? el("div", {}, L("Écriture impossible : ") + x.error) : ""))));
}
$("#rp-sim").addEventListener("click", guard(async () => showReposePlan(await api("/api/repose", { json: { dry_run: true } }))));
$("#rp-go").addEventListener("click", guard(async () => {
  const n = RP.info?.redo.length;
  if (!n) return;
  if (!RP.info.dry_run && !confirm(nt(n, "Reposer {n} affiche de Postero, telle qu'elle était écrite ?\n\nLes affiches en place sont sauvegardées et chaque pose va au journal.",
    "Reposer {n} affiches de Postero, telles qu'elles étaient écrites ?\n\nLes affiches en place sont sauvegardées et chaque pose va au journal."))) return;
  $("#rp-plan").replaceChildren();
  const r = await api("/api/repose", { json: {} });
  if (r.dry_run) return showReposePlan(r);
  $("#rp-go").disabled = $("#rp-sim").disabled = true;
  showReposeJob({ running: true, total: r.titles, done: 0, errors: [] });
  pollRepose();
}));
// Fiche d'un titre signalé : « Reposer cette affiche » (si elle se repose d'un clic) ou « Garder celle du serveur ».
function showReposeNotice(d) {
  const r = d.repose, box = $("#d-repose");
  box.hidden = !r;
  if (!r) return box.replaceChildren();
  const text = el("p", {}, el("b", {}, L("À reposer. ")),
    L`${SRV} a remplacé l'affiche posée par Postero${r.since ? L` (repéré le ${day(r.since)})` : ""}.`,
    r.redo ? "" : L(" L'affiche de Postero n'est plus gardée : posez-la de nouveau depuis les sources."));
  const busy = (fn) => guard(async (e) => {
    const b = e.currentTarget;
    b.disabled = true;
    try { await fn(); } finally { b.disabled = false; }
  });
  const go = el("button", { type: "button", class: "primary", onclick: busy(async () => {
    const res = await api("/api/repose", { json: { ids: [d.id] } });
    if (res.dry_run) return toast(L("Simulation : l'affiche de Postero serait reposée. Rien n'a été écrit."), true);
    toast(L("Affiche de Postero reposée"), true);
    await openDrawer(d.id, false);
    pageGuard("tab-items", loadItems)();
  }) }, L("Reposer cette affiche"));
  const keep = el("button", { type: "button", onclick: busy(async () => {
    await api(`/api/items/${d.id}/repose/keep`, { method: "POST" });
    toast(L`Affiche ${SRV_DE} gardée`, true);
    await openDrawer(d.id, false);
    pageGuard("tab-items", loadItems)();
  }) }, L`Garder celle ${SRV_DE}`);
  box.replaceChildren(text, ...(r.redo ? [go] : []), keep);
}

// Titres disparus d'Emby : journal, sauvegardes et images ajoutées qui ne servent plus.
// Un titre du même nom encore présent n'est pas coché d'office (il a peut-être changé d'identifiant dans Emby).
async function loadOrphans() {
  const d = await api("/api/orphans");
  const list = d.orphans || [];
  const when = (t) => t ? new Date(t * 1000).toLocaleDateString(LOCALE, { dateStyle: "medium" }) : "";
  $("#or-info").textContent = !d.scanned ? L`Lancez un scan ${SRV_DE} pour repérer les titres disparus.`
    : !list.length ? L`Aucun : tout ce que garde Postero correspond à un titre ${SRV_DE}.`
    : L`${list.length} titre(s) qui ne sont plus dans ${SRV} au dernier scan, ${mo(list.reduce((a, o) => a + o.bytes, 0))} au total.`;
  $("#or-list").replaceChildren(...list.map((o) => el("li", {},
    el("label", { class: "check" },
      el("input", { type: "checkbox", value: o.item_id, checked: !o.same_name }),
      el("span", {}, el("b", {}, o.name),
        el("small", { class: "muted" }, [
          o.last ? L`dernier changement le ${when(o.last)}` : "",
          o.entries ? L`${o.entries} entrée(s) du journal` : "",
          o.files ? L`${o.files} fichier(s), ${mo(o.bytes)}` : "",
        ].filter(Boolean).join(" · ")),
        o.same_name ? el("small", { class: "warn" }, L`Un titre du même nom est encore dans ${SRV} : peut-être le même, sous un autre identifiant. Ses sauvegardes permettent alors encore de revenir à l'affiche d'origine.`) : "")))));
  $("#or-del").hidden = !list.length;
}
$("#or-del").addEventListener("click", guard(async () => {
  const ids = [...document.querySelectorAll("#or-list input:checked")].map((i) => i.value);
  if (!ids.length) { toast(L("Cochez d'abord les titres à nettoyer")); return; }
  if (!confirm(L`Supprimer définitivement le journal, les sauvegardes et les images ajoutées de ${ids.length} titre(s) disparu(s) ${SRV_DE} ?`)) return;
  const r = await api("/api/orphans/delete", { json: { item_ids: ids } });
  toast(L`${r.removed} titre(s) nettoyé(s), ${mo(r.bytes)} libérés`, true);
  await loadBackups();
}));
$("#bk-prune").addEventListener("click", guard(async () => {
  const days = Number($("#bk-age").value);
  const p = (await api(`/api/backups?older_than_days=${days}`)).prunable;
  const age = $("#bk-age").selectedOptions[0].textContent;
  if (!p.files) { toast(L`Aucune sauvegarde de plus de ${age} à supprimer`, true); return; }
  if (!confirm(L`Supprimer ${p.files} sauvegarde(s) (${mo(p.bytes)}) liées à ${p.entries} entrée(s) du journal de plus de ${age} ?\n\nCes entrées ne pourront plus être restaurées une par une. « Revenir à l'origine » reste possible pour chaque titre.`)) return;
  const r = await api("/api/backups/prune", { json: { older_than_days: days } });
  toast(L`${r.files} sauvegarde(s) supprimée(s), ${mo(r.bytes)} libérés`, true);
  await loadBackups();
}));

// --- réglages -----------------------------------------------------------------
const form = $("#settings");
// Compte connecté : dans les Réglages, et en bas du menu sur ordinateur (avec la déconnexion).
// Il y a toujours une connexion : compte local (un seul, créé au premier démarrage) et/ou OIDC, qui peut lui être lié.
const VIA = { local: L("compte local"), oidc: "OIDC", basic: L("en-tête Basic") };
let isAdmin = false;  // compte administrateur (voir renderUpdateDot)
async function loadAccount() {
  const [m, a] = await Promise.all([api("/api/me"), api("/api/account")]);
  const wasAdmin = isAdmin;
  isAdmin = !!m.admin;
  if (isAdmin && !wasAdmin) guard(watchUpdate)();
  $("#account").hidden = false;
  $("#acc-lang").value = a.lang || "auto";
  syncSegs();
  $("#me").hidden = false;
  $('.set-toc [data-go="account"]').hidden = false;
  $('.set-menu [data-go="account"]').hidden = false;
  const via = m.via === "oidc" && a.linked_session ? L`OIDC, compte ${a.linked} lié` : VIA[m.via] || "";
  $("#account-who").textContent = m.user ? L`Connecté : ${m.user} (${via}).` : "";
  $("#sum-account").textContent = m.user ? `${m.user} · ${VIA[m.via] || ""}` : "";
  $("#me .avatar").textContent = (m.user || "?").trim()[0] || "?";
  $("#me-name").textContent = m.user || "";
  $("#me").dataset.tip = m.user || "";
  // Compte local : absent avec LOCAL_AUTH=off.
  const local = a.local && !!a.user;
  $("#acc-local").hidden = !local;
  $("#acc-pw-h").hidden = $("#acc-pw").hidden = $("#acc-reset").hidden = !local;
  if (!local) $("#acc-rename").hidden = true;
  if (local) {
    const d = a.created ? L` · créé le ${new Date(a.created * 1000).toLocaleDateString(LOCALE, { day: "numeric", month: "long", year: "numeric" })}` : "";
    $("#acc-local-tx").textContent = a.user + d;
    $("#acc-pw [name=username]").value = a.user;
  }
  // OIDC : réglé dans le compose ; la liaison au compte local se fait d'ici, depuis une session du compte local.
  $("#acc-oidc-h").hidden = $("#acc-oidc").hidden = $("#acc-oidc-note").hidden = !a.oidc;
  if (a.oidc) {
    $("#acc-oidc-name").textContent = a.oidc_name;
    const parts = [a.oidc_issuer, a.linked ? L`compte lié : ${a.linked}` : (local ? L("aucun compte lié") : "")].filter(Boolean);
    $("#acc-oidc-tx").textContent = parts.join(" · ");
    $("#acc-link").hidden = !local || !!a.linked || m.via !== "local";
    $("#acc-unlink").hidden = !a.linked;
    $("#acc-oidc-note").textContent = !local
      ? L("Seule connexion possible : le compte local est désactivé (LOCAL_AUTH=off).")
      : a.linked
        ? L`Le compte ${a.linked} chez ${a.oidc_name} ouvre une session de ${a.user}, même s'il n'est pas dans les utilisateurs autorisés.`
        : m.via === "local"
          ? L`En complément du compte local. Lier votre compte ${a.oidc_name} permet d'entrer avec lui sous le nom ${a.user}.`
          : L("En complément du compte local. Pour lier un compte OIDC, connectez-vous avec le compte local.");
  }
}
// Langue : enregistrée sur le serveur (tous les appareils), puis la page se recharge dans la nouvelle langue.
$("#acc-lang").addEventListener("change", guard(async (e) => {
  await api("/api/account/lang", { json: { lang: e.target.value } });
  location.reload();
}));
const accRes = new URLSearchParams(location.search).get("account");
if (accRes) {  // retour du fournisseur OIDC après une liaison : code fixe, jamais un texte venu de l'adresse
  const u = new URL(location.href);
  u.searchParams.delete("account");
  history.replaceState(history.state, "", u);
}
loadAccount().then(() => {
  if (!accRes) return;
  const msg = { linked: [L("Compte OIDC lié au compte local"), true], error: [L("La liaison OIDC a échoué : voir le journal du conteneur"), false],
    denied: [L("Connectez-vous avec le compte local pour lier un compte OIDC"), false] }[accRes];
  setTab("settings");
  openSub("account");
  if (msg) toast(msg[0], msg[1]);
}).catch(() => {});
$("#acc-rename-open").addEventListener("click", () => {
  const f = $("#acc-rename");
  f.hidden = false;
  f.user.value = $("#acc-pw [name=username]").value;
  f.user.focus();
  f.user.select();
});
$("#acc-rename-cancel").addEventListener("click", () => { $("#acc-rename").hidden = true; });
$("#acc-rename").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    const r = await api("/api/account/name", { json: { user: e.target.user.value } });
    $("#acc-rename").hidden = true;
    toast(L`Compte renommé : ${r.user}`, true);
    await loadAccount();
  } catch (err) { toast(err.message); }
});
$("#acc-pw").addEventListener("input", (e) => {
  const f = $("#acc-pw");
  if (e.target === f.password || e.target === f.confirm) f.confirm.setCustomValidity(f.confirm.value && f.confirm.value !== f.password.value ? L("Les deux mots de passe sont différents") : "");
});
$("#acc-pw").addEventListener("submit", async (e) => {
  e.preventDefault();
  const f = e.target;
  try {
    await api("/api/account/password", { json: { current: f.current.value, password: f.password.value, confirm: f.confirm.value } });
    f.reset();
    toast(L("Mot de passe changé. Les autres appareils sont déconnectés."), true);
    await loadAccount();
  } catch (err) { toast(err.message); }
});
$("#acc-link").addEventListener("click", () => { location.href = "/auth/oidc?" + new URLSearchParams({ link: "1", next: "/" }); });
$("#acc-unlink").addEventListener("click", async () => {
  if (!confirm(L("Délier le compte OIDC ? Les sessions qu'il a ouvertes sous le compte local seront fermées."))) return;
  await api("/api/account/unlink", { method: "POST" });
  toast(L("Compte OIDC délié"), true);
  await loadAccount();
});
$("#logout-all").addEventListener("click", async () => {
  if (!confirm(L("Fermer toutes les sessions, sur tous les appareils ? Il faudra se reconnecter partout."))) return;
  await api("/api/sessions/logout-all", { method: "POST" });
  location.href = "/auth/login";
});
async function loadSettings() {
  loadBackups().catch(() => {});
  loadAccount().catch(() => {});
  api("/api/analysis").then(renderAnInfo).catch(() => {});
  const s = await api("/api/settings");
  setServer(s.server_kind);
  DEL_ON = s.delete_allowed || [];
  for (const el_ of form.elements) {
    if (!el_.name) continue;
    if (el_.name === "path_map") el_.value = s.path_map.map((r) => `${r.emby}=${r.local}`).join("\n");
    else if (el_.name === "exclude_dirs") el_.value = (s.exclude_dirs || []).join("\n");
    else if (el_.type === "checkbox") el_.checked = !!s[el_.name];
    else if (el_.dataset.plat || el_.dataset.platTag || el_.id === "plat-q") continue;  // plateformes : renderPlatforms
    else if (el_.name.endsWith("_key") || el_.name.endsWith("_cookie") || el_.name.endsWith("_password") || el_.name === "notify_url") { el_.value = ""; el_.placeholder = s[el_.name + "_set"] ? L("déjà enregistrée (laisser vide pour la conserver)") : L("non renseignée"); }
    else el_.value = s[el_.name] ?? "";
  }
  renderLangs();
  renderPlatforms(s.streaming_tags || {}, s.streaming_extra || {});
  renderSizeTargets(s.size_targets);
  api("/api/score/settings").then(renderScoreSettings).catch(() => {});
  if (s.scan_cron) form.elements.scan_every.value = "cron";
  cronField();
  renderTagsets();
  recPreview();
  syncSegs();
  settingsSummaries(s);
  savedKind = s.server_kind;
  showScanInfo(s.scan);
  renderEmbyLibs().catch(() => {});
  loadConn().catch(() => {});
  const env = s.exclude_dirs_env || [];
  $("#exclude-env").hidden = !env.length;
  $("#exclude-env").textContent = env.length ? L`Toujours exclus par la variable EXCLUDE_DIRS du compose : ${env.join(" ; ")}` : "";
}
// État du scan : dernier passage, prochain passage automatique, dernière erreur du scan automatique.
let savedKind = "";  // serveur enregistré : c'est lui que le scan interroge
function showScanInfo(sc = {}) {
  const when = (t) => new Date(t * 1000).toLocaleString(LOCALE, { dateStyle: "medium", timeStyle: "short" });
  sc = sc || {};
  $("#scan-info").replaceChildren(
    sc.last ? L`Dernier scan : ${when(sc.last)}` : L("Aucun scan pour l'instant."),
    sc.next ? L` · prochain vers ${when(Math.max(sc.next, Date.now() / 1000))}` : "",
    ".",
    sc.auto_error ? el("span", { class: "err" }, L` Dernier scan automatique en échec (${when(sc.auto_error.at)}) : ${sc.auto_error.message}`) : "");
}
// Réglages > Emby : les médiathèques vues au dernier scan (choix E2 du 9 décembre 2026). Une médiathèque gérée
// a un interrupteur : coupée, Postero l'ignore partout (filtres, compteurs, lots, notifications).
const EMBY_KINDS = { movies: L("Films"), tvshows: L("Séries"), boxsets: L("Collections"), playlists: L("Listes de lecture"),
  homevideos: L("Vidéos personnelles"), music: L("Musique"), musicvideos: L("Clips"), photos: L("Photos"), books: L("Livres"),
  audiobooks: L("Livres audio"), livetv: L("TV en direct"), mixed: L("Mixte") };
const COUNT_WORDS = { Movie: "film", Series: "série", Season: "saison", BoxSet: "collection" };  // mots de plural()
async function renderEmbyLibs() {
  const box = $("#emby-libs");
  const libs = await api("/api/emby/libraries");
  // Interrupteurs touchés mais pas encore enregistrés : gardés quand la liste est relue (test, scan).
  const prev = new Map([...box.querySelectorAll("input[data-lib]")].map((x) => [x.dataset.lib, x.checked]));
  box.hidden = !libs.length;
  delete box.dataset.ready;
  if (!libs.length) return box.replaceChildren();
  const row = (l) => el("div", { class: "elib" + (l.managed ? "" : " off") },
    el("b", {}, l.name),
    l.managed ? el("input", { type: "checkbox", class: "sw", role: "switch", checked: prev.get(l.name) ?? l.enabled, "data-lib": l.name,
      "aria-label": L`Gérer ${l.name}`, title: l.enabled ? L("Gérée : la couper pour que Postero l'ignore") : L("Coupée : Postero l'ignore") })
      : el("span", { class: "st" }, L("Non gérée")),
    el("span", { class: "t" }, [...(l.kind == null ? [] : [EMBY_KINDS[l.kind] || (l.kind ? l.kind : L("Mixte"))]),
      ...(!l.managed ? [L("type non pris en charge")] : !l.scanned ? [L("pas encore scannée")]
        : Object.entries(l.counts).map(([t, n]) => plural(n, COUNT_WORDS[t])))].join(" · ")));
  const on = libs.filter((l) => l.managed), off = libs.filter((l) => !l.managed);
  // Bouton « Scanner » (demande du 11 décembre 2026) : après un test ou un enregistrement, scanner d'ici.
  const scanBtn = el("button", { type: "button", id: "libs-scan", class: "small", title: L`Relire les médiathèques et les titres ${SRV_DE}`,
    onclick: guard(async () => {
      if (savedKind && form.elements.server_kind.value !== savedKind)
        return toast(L`Enregistrez d'abord le choix de ${form.elements.server_kind.selectedOptions[0].textContent} : le scan interroge le serveur enregistré`);
      await runScan();
    }) }, scanLabel[0].cloneNode(true), L("Scanner"));
  box.replaceChildren(el("div", { class: "elibs-h" }, el("h4", {}, L`Médiathèques ${SRV_DE}`), scanBtn),
    el("p", { class: "muted sub" }, L("Coupez une médiathèque pour que Postero l'ignore.")),
    ...(off.length ? [el("p", { class: "egrp" }, L("Gérées"))] : []), ...on.map(row),
    ...(off.length ? [el("p", { class: "egrp" }, L("Non gérées")), ...off.map(row)] : []));
  box.dataset.ready = "";
}
form.addEventListener("submit", guard(async (e) => {
  e.preventDefault();
  const patch = {};
  for (const el_ of form.elements) {
    if (!el_.name) continue;
    if (el_.name === "path_map") {
      patch.path_map = el_.value.split("\n").map((l) => l.trim()).filter((l) => l.includes("=")).map((l) => {
        const i = l.indexOf("=");
        return { emby: l.slice(0, i).trim(), local: l.slice(i + 1).trim() };
      });
    } else patch[el_.name] = el_.type === "checkbox" ? el_.checked : el_.value;
  }
  Object.assign(patch, platformsPatch());
  patch.size_targets = sizeTargetsPatch();
  if ($("#sc-set").childElementCount) Object.assign(patch, scorePatch());
  if (form.elements.scan_every.value === "cron") {
    if (!/^\S+(\s+\S+){4}$/.test(String(patch.scan_cron).trim())) throw new Error(L("Planning cron : cinq champs attendus, ex. « 0 4 * * * »"));
    patch.scan_every = 0;
  } else patch.scan_cron = "";
  if ($("#emby-libs").dataset.ready !== undefined)  // liste lue : les médiathèques gérées coupées
    patch.skip_libraries = [...document.querySelectorAll("#emby-libs input[data-lib]")].filter((x) => !x.checked).map((x) => x.dataset.lib);
  await api("/api/settings", { method: "PUT", json: patch });
  for (const sec of /** @type {any[]} */ ([...document.querySelectorAll(".cx-seed[data-dirty]")])) { CX_SEED.data = await sec.save(); sec.remove(); }
  toast(L("Réglages enregistrés"), true);
  // Médiathèques coupées ou rétablies : la grille et les filtres suivent tout de suite.
  if (F.lib.some((l) => patch.skip_libraries?.includes(l))) setFilter("lib", F.lib.filter((l) => !patch.skip_libraries.includes(l))); else pageGuard("tab-items", loadItems)();
  await loadSettings();
}));
// Résultat d'un test (choix A du 8 décembre 2026) : une pastille verte « ✓ … » ou rouge « ✕ … · cause »
// à côté du bouton, une par service testé. Elle reste jusqu'au changement de partie.
const pill = (ok, label, detail) => el("span", { class: "test-pill " + (ok ? "ok" : "ko") }, `${ok ? "✓" : "✕"} ${label}`,
  ...(detail ? [el("small", {}, ` · ${detail}`)] : []));
function showTest(nodes, where = ".test-res") {
  for (const box of document.querySelectorAll(where)) box.replaceChildren(...nodes.map((n) => n.cloneNode(true)));
}
const testing = () => [el("span", { class: "test-pill busy" }, L("Test en cours…"))];
// Notification de test : avec les adresses tapées, ou celles enregistrées si le champ est vide.
$("#notify-test").addEventListener("click", guard(async () => {
  const where = "#notify-out, .set-head .test-res";
  showTest(testing(), where);
  const r = await api("/api/notify/test", { json: { urls: form.elements.notify_url.value } }).catch((e) => ({ ok: false, detail: e.message }));
  showTest([pill(r.ok, r.ok ? L("Notification envoyée") : L("Échec"), r.ok ? "" : r.detail)], where);
}));
// --- démarrage ----------------------------------------------------------------
(async () => {
  readUrl();
  // Accueil tout de suite (sans attendre les polices) : un clic dans le menu pendant le chargement n'est pas annulé.
  const list = !!listPart(location.search), page = list ? null : new URLSearchParams(location.search).get("tab");
  if (!list && !(page && hasPage(page))) setTab("home");  // une autre page : rouverte en fin de script (pageFromUrl)
  api("/api/settings").then((s) => { setServer(s.server_kind); DEL_ON = s.delete_allowed || []; }).catch(() => {});
  try {
    S.fonts = await api("/api/fonts"); await loadPresets();
  } catch (e) { toast(e.message); }
  if (list) { await pageGuard("tab-items", loadItems)(); guard(lotCheck)(); }
  const item = new URLSearchParams(location.search).get("item");
  if (item) {
    // Arrivée directe sur une fiche : la liste est placée juste avant dans l'historique,
    // pour que fermer la fiche (ou Précédent) revienne aux titres au lieu de quitter Postero.
    const full = location.href, u = new URLSearchParams(location.search);
    u.delete("item");
    history.replaceState(null, "", location.pathname + (u.toString() ? "?" + u : ""));
    history.pushState({ item }, "", full);
    guard(openDrawer)(item, false);
  }
})();

// Ordinateur : plus de panneau des filtres (refonte du 22 décembre 2026) ; ses anciens réglages sont oubliés.
try { for (const k of ["postero.sideMini", "postero.sideW"]) localStorage.removeItem(k); } catch { /* stockage indisponible */ }

// Menu replié en bandeau d'icônes (retour du 1er janvier 2027, maquettes A et B mêlées) : le choix est gardé ; replié,
// chaque entrée a sa bulle et un point signale ce qui attend (Activité, Santé, Réglages).
function sideFold(mini) {
  document.body.classList.toggle("side-mini", mini);
  const b = $("#side-fold"), label = mini ? L("Déplier le menu") : L("Réduire le menu");
  b.setAttribute("aria-label", label); b.setAttribute("aria-expanded", String(!mini));
}
try { sideFold(localStorage.getItem("postero.menu") === "mini"); } catch { /* stockage indisponible */ }
$("#side-fold").addEventListener("click", () => {
  const mini = !document.body.classList.contains("side-mini");
  sideFold(mini); hideTip();
  try { localStorage.setItem("postero.menu", mini ? "mini" : "full"); } catch { /* stockage indisponible */ }
});

// Bulle au survol (ou au clavier) des boutons sans texte du menu (thème, compte).
const tip = el("div", { id: "tip", role: "tooltip", hidden: true });
document.body.append(tip);
function hideTip() { tip.hidden = true; }
function showTip(target) {
  const mini = document.body.classList.contains("side-mini") && target.closest("#nav");
  if (!(mini || target.classList.contains("tip-always")) || !matchMedia("(min-width:1000px)").matches) return hideTip();
  const label = target.dataset.tip || target.querySelector(".lbl")?.textContent || target.getAttribute("aria-label");
  if (!label) return hideTip();
  const n = target.querySelector(".n")?.textContent;
  tip.replaceChildren(label, ...(n ? [el("span", { class: "n" }, n)] : []));
  const r = target.getBoundingClientRect();
  tip.style.left = r.right + 10 + "px";
  tip.style.top = r.top + r.height / 2 + "px";
  tip.hidden = false;
}
const tipTarget = (e) => e.target.closest?.(".side button, .side .me");
$(".side").addEventListener("pointerover", (e) => { const t = tipTarget(e); if (t) showTip(t); else hideTip(); });
$(".side").addEventListener("pointerleave", hideTip);
$(".side").addEventListener("focusin", (e) => { const t = tipTarget(e); if (t && t.matches(":focus-visible")) showTip(t); });
$(".side").addEventListener("focusout", hideTip);
$(".side-scroll").addEventListener("scroll", hideTip, { passive: true });

// Taille des vignettes de la grille.
const root = document.documentElement;
$("#f-tiles").value = root.dataset.tiles || "m";
$("#f-tiles").addEventListener("change", (e) => {
  root.dataset.tiles = e.target.value;
  try { localStorage.setItem("postero.tiles", e.target.value); } catch { /* stockage indisponible */ }
  syncCols();
});
{ let t; new ResizeObserver(() => { clearTimeout(t); t = setTimeout(syncCols, 150); }).observe($("#grid")); }

// Ordinateur : « Affichage » ouvre un petit menu, nombre par page et taille des vignettes en boutons.
// Les menus déroulants restent la seule source (la feuille des filtres s'en sert sur téléphone).
function renderViewPop() {
  const pop = $("#view-pop"), had = [...pop.querySelectorAll("button")].indexOf(document.activeElement);
  const seg = (sel, label, text, title) => el("div", { class: "seg", role: "group", "aria-label": label },
    ...[...sel.options].map((o) => el("button", { type: "button", "aria-pressed": String(o.value === sel.value), title: title(o),
      onclick: () => {
        if (sel.value !== o.value) { sel.value = o.value; sel.dispatchEvent(new Event("change")); }
        renderViewPop();
      } }, text(o))));
  $("#view-pop").replaceChildren(
    el("b", {}, L("Par page")),
    seg($("#f-limit"), L("Titres par page"), (o) => fmt(Number(o.value) * F.cols), (o) => L`${o.value} lignes de ${F.cols} vignettes`),
    el("b", {}, L("Vignettes")),
    seg($("#f-tiles"), L("Taille des vignettes"), (o) => o.textContent, () => ""),
    el("b", {}, L("Badges (deux au plus)")), badgePick());
  if (had >= 0) pop.querySelectorAll("button")[had]?.focus();  // le choix redessiné garde le focus
}
function openViewPop() {
  renderViewPop();
  $("#view-pop").hidden = false;
  $("#view-btn").setAttribute("aria-expanded", "true");
  $("#view-pop").querySelector('[aria-pressed="true"]')?.focus();
}
function closeViewPop(back = true) {
  if ($("#view-pop").hidden) return;
  $("#view-pop").hidden = true;
  $("#view-btn").setAttribute("aria-expanded", "false");
  if (back) $("#view-btn").focus();
}
$("#view-btn").addEventListener("click", () => ($("#view-pop").hidden ? openViewPop() : closeViewPop()));
$("#view-pop").addEventListener("keydown", (e) => { if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); closeViewPop(); } });
document.addEventListener("pointerdown", (e) => { if (!e.target.closest(".view-wrap")) closeViewPop(false); });

// --- réglages sur téléphone : une liste, chaque partie en sous-page ----------------
// La liste remplace le sommaire ; une ligne ouvre sa partie seule, avec « ‹ Réglages » et Enregistrer en haut.
// Import et Journal s'ouvrent de la même façon. Le retour du téléphone (geste ou bouton) revient à la liste.
// Sur ordinateur, la même mécanique : le sommaire à gauche ouvre une partie à la fois (choix P1 du 8 décembre 2026),
// avec son titre, Tester et Enregistrer en haut.
const tocBtns = [...document.querySelectorAll(".set-toc button")];
const FORM_SECS = ["set-conn", "set-emby", "set-score", "set-reco", "set-stream", "set-delete", "set-files", "set-write", "set-notify"];
const wide = matchMedia("(min-width:1000px)");
const SET_TEST = { "set-conn": [L("Tout tester"), "#cx-all"], "set-notify": [L("Envoyer un test"), "#notify-test"] };
let pcPart = "set-conn";
try { pcPart = localStorage.getItem("postero.setPart") || pcPart; if (pcPart === "set-look") pcPart = "account"; } catch { /* stockage indisponible */ }
function openSub(id, push = true) {
  const t = $("#tab-settings");
  document.querySelectorAll(".set-card.cur").forEach((c) => c.classList.remove("cur"));
  if (id && (!document.getElementById(id) || document.getElementById(id)?.hidden)) id = "set-conn";  // partie retirée (Radarr et Sonarr) ou masquée (Compte sans connexion)
  // Repris sur <body> : Safari sur iPhone ne réévalue pas toujours le :has() qui masquait la barre du site.
  document.body.toggleAttribute("data-setsub", !!id);
  if (!id) { delete t.dataset.sub; delete t.dataset.form; if (document.body.dataset.tab === "settings") pageUrl(); return; }
  t.dataset.sub = id;
  if (FORM_SECS.includes(id)) t.dataset.form = ""; else delete t.dataset.form;
  document.getElementById(id).classList.add("cur");
  const title = id === "set-news" ? L("Quoi de neuf") : $(`.set-menu [data-go="${id}"] b`).textContent;  // Quoi de neuf : sous-page d'À propos
  $("#sub-title").textContent = title;
  $("#sub-save").hidden = !FORM_SECS.includes(id) || id === "set-conn";  // Connexions : chaque bloc enregistre
  $("#sub-test").hidden = id !== "set-conn";  // téléphone : « Tout tester » en haut, à la place d'Enregistrer
  // En-tête de l'ordinateur
  $("#set-head-title").textContent = title;
  $("#set-head-save").hidden = !FORM_SECS.includes(id) || id === "set-conn";
  $("#set-head-add").hidden = id !== "set-conn";
  $("#set-head-test").hidden = !SET_TEST[id];
  if (SET_TEST[id]) $("#set-head-test").textContent = SET_TEST[id][0];
  showTest([]);
  showTest([], "#notify-out");
  const part = id === "set-news" ? "set-about" : id;
  tocBtns.forEach((b) => b.classList.toggle("on", b.dataset.go === part));
  if (wide.matches) { pcPart = part; try { localStorage.setItem("postero.setPart", part); } catch { /* stockage indisponible */ } }
  if (push) history.pushState({ sub: id }, "");
  if (document.body.dataset.tab === "settings") pageUrl();
  scrollTo(0, 0);
  onSubOpen(id);
}
$("#set-head-save").addEventListener("click", () => form.requestSubmit());
$("#set-head-test").addEventListener("click", () => { const t = SET_TEST[$("#tab-settings").dataset.sub]; if (t) $(t[1]).click(); });
// Passage du téléphone à l'ordinateur (fenêtre élargie) : une partie est toujours ouverte.
wide.addEventListener("change", () => { if (wide.matches && document.body.dataset.tab === "settings" && !$("#tab-settings").dataset.sub) openSub(pcPart, false); });
$(".set-menu").addEventListener("click", (e) => {
  const b = e.target.closest("button[data-go]");
  if (b) openSub(b.dataset.go);
});
document.querySelectorAll(".sub-back").forEach((b) => b.addEventListener("click", () => {
  if (history.state?.sub) return history.back();
  openSub(null, false);
}));
$("#sub-save").addEventListener("click", () => form.requestSubmit());
$("#sub-test").addEventListener("click", () => $("#cx-all").click());
addEventListener("popstate", () => {
  const sub = history.state?.sub, tab = document.body.dataset.tab;
  if (sub) {
    if (tab !== "settings") setTab("settings");
    openSub(sub, false);
    return;
  }
  if (tab === "settings") openSub(wide.matches ? pcPart : null, false);
});
// Résumé de chaque partie, sous son nom dans la liste.
const sum = (k, text) => { $("#sum-" + k).textContent = text; };
function settingsSummaries(s) {
  const every = { 0: L("scan à la main"), 1: L("scan toutes les heures"), 6: L("scan toutes les 6 h"), 12: L("scan toutes les 12 h"), 24: L("scan chaque jour"), 168: L("scan chaque semaine") };
  sum("emby", [(SERVERS[s.server_kind] || SERVERS.emby)[0], s.scan_cron ? L`scan planifié (${s.scan_cron})` : every[s.scan_every] || ""].filter(Boolean).join(" · "));
  const n = s.path_map.length, x = (s.exclude_dirs || []).length + (s.exclude_dirs_env || []).length;
  const plats = Object.keys(s.streaming_tags || {}).map((k) => PLATFORMS[k] || (s.streaming_extra || {})[k] || k);
  sum("stream", plats.length ? plats.join(", ") : L("aucun abonnement"));
  sum("delete", (s.delete_allowed || []).length ? nt(s.delete_allowed.length, "autorisée pour {n} service", "autorisée pour {n} services") : L("coupée"));
  sum("score", s.score_enabled ? L("calculé") : L("coupé"));
  sum("files", `${plural(n, "correspondance")} · ${nt(x, "{n} dossier exclu", "{n} dossiers exclus")}`);
  sum("write", { file: L("Fichier"), api: L`Envoi à ${SRV}`, both: L`Fichier et envoi à ${SRV}` }[s.write_mode] + (s.dry_run ? L(" · simulation") : ""));
  sum("notify", s.notify_url_set ? [s.notify_new && L("nouveaux titres"), s.notify_badges && L("badges à refaire"), s.notify_repose && L("affiches à reposer"), s.notify_errors && L("erreurs")].filter(Boolean).join(L(" et ")) || L("adresse enregistrée") : L("aucune adresse"));
}
// --- réglages : sommaire (ordinateur) -------------------------------------------
// Un clic ouvre la partie, seule, à droite.
$(".set-toc").addEventListener("click", (e) => {
  const b = e.target.closest("button[data-go]");
  if (b) openSub(b.dataset.go, false);
});

// --- téléphone et tablette : feuille de filtres, raccourcis, page en cours -------------
// Un seul exemplaire de chaque réglage de la liste. Le type : onglets sous la recherche sur petit écran,
// en tête du panneau des filtres sur ordinateur. Tri, nombre, taille et scan : dans la feuille sur petit
// écran, dans la barre au-dessus de la grille sur ordinateur.
const small = matchMedia("(max-width:999px)");
const sortLabel = $("#f-sort").closest("label");
function placeListControls() {
  if (small.matches) {
    $(".tools").prepend($("#list-title"));  // le statut en titre de la barre du haut
    $(".tools").append($("#f-type"));
    $(".sheet-more").before($("#fbar"));
    $(".list-opts").prepend(sortLabel);
    $("#slot-opts").append($(".list-opts"));
    $("#f-type").after($("#scan"));  // une action, pas un filtre (retour du 24 décembre 2026) : en icône au bout de la ligne, après les types
    $("#grid").before($("#pager-top"));  // pages en haut aussi, au-dessus des affiches (maquette 2 du 26 décembre 2026)
    closeViewPop(false);
    limitLabels();
  } else {
    // En tête : « Médiathèque » et la recherche ; dessous, le type et les filtres sur une ligne.
    $(".tools").prepend($("#list-title"));
    $(".fline").append($("#f-type"), $("#fbar"));
    limitLabels();
    // Scanner dans la barre du haut, avant la recherche ; dessous : Sélectionner, tri, Affichage à gauche, pages à droite
    // (maquette 2 du 26 décembre 2026).
    $(".tools label.search").before($("#scan"));
    $(".view-wrap").before(sortLabel);
    $(".view-wrap").before($(".list-opts"));
    $(".list-head").append($("#pager-top"));
    closeSheet();
  }
}
$("#slot-badges").append(badgePick());
small.addEventListener("change", () => { placeListControls(); showScanAgo(); if (!$("#tab-items").hidden) pageGuard("tab-items", loadItems)(); });  // pages : en ligne ou en bas
placeListControls();

function renderQuick(total) {
  // Téléphone (maquette lib2-m) : sous les onglets de type, les filtres actifs en boutons ; un appui ouvre la
  // feuille sur ce filtre. Le bouton Filtres porte le nombre de filtres actifs.
  const chips = [...document.querySelectorAll("#fbar .fx")].filter((g) => g.querySelector(".fx-v"))
    .map((g) => el("button", { type: "button", class: "q-chip", onclick: () => { openFx(g.dataset.k); openSheet(); } },
      g.querySelector(".fx-v").textContent, chev()));
  $("#quick").hidden = !chips.length;
  $("#quick").replaceChildren(...chips);
  const n = activeFilters();
  for (const c of document.querySelectorAll("#filters-open .count")) { c.hidden = !n; c.textContent = String(n); }
  // Le nombre affiché doit être un mot du nom lu (« (2 » ne l'est pas pour axe) : « Filtres : 2 actifs ».
  $("#filters-open").setAttribute("aria-label", n ? nt(n, "Filtres : {n} actif", "Filtres : {n} actifs") : L("Filtres"));
  $("#sheet-done").textContent = total ? nt(total, "Voir {n} titre", "Voir {n} titres") : L("Aucun titre");
}

// Feuille : bouton Filtres ou raccourci (qui mène à sa partie) ; fermée par « Voir les titres », le fond, Échap ou en la tirant vers le bas.
let sheetReturn = null, sheetFrom = "";
function openSheet() {
  sheetReturn = document.activeElement;
  // Sur iPhone, si la liste derrière raccourcit (filtre avec peu de titres) alors que la page était défilée,
  // la feuille et le fond remontent et laissent un vide en bas : la page garde sa hauteur tant que la feuille est ouverte.
  document.body.style.minHeight = document.documentElement.scrollHeight + "px";
  sheetFrom = location.search;
  document.body.classList.add("sheet-open");
  $("#sheet-bg").hidden = false;
  $("#filters").setAttribute("role", "dialog");
  $("#filters").setAttribute("aria-modal", "true");
  const target = FX.open && $(`#fbar .fx[data-k="${FX.open}"]`);
  const sheet = $("#filters");
  sheet.scrollTop = 0;
  if (target) requestAnimationFrame(() => { sheet.scrollTop = target.offsetTop - $(".sheet-head").offsetHeight - 6; });
  $("#sheet-done").focus({ preventScroll: true });
}
function closeSheet() {
  if (!document.body.classList.contains("sheet-open")) return;
  document.body.classList.remove("sheet-open");
  $("#sheet-bg").hidden = true;
  $("#filters").removeAttribute("role");
  $("#filters").removeAttribute("aria-modal");
  $("#filters").style.removeProperty("--drag");
  document.body.style.minHeight = "";
  if (location.search !== sheetFrom) window.scrollTo(0, 0);  // nouveaux filtres : la liste depuis le début
  if (itemsStale) pageGuard("tab-items", loadItems)();
  if (sheetReturn && small.matches) sheetReturn.focus({ preventScroll: true });
}
$("#filters-open").addEventListener("click", () => openSheet());
$("#sheet-done").addEventListener("click", closeSheet);
$("#sheet-bg").addEventListener("click", closeSheet);
addEventListener("keydown", (e) => { if (e.key === "Escape" && document.body.classList.contains("sheet-open")) closeSheet(); });
// Feuille ouverte : un glissé ne doit jamais faire défiler la liste derrière. Sur iPhone, ni overflow:hidden
// ni overscroll-behavior ne suffisent quand la feuille ne défile pas elle-même (elle tient sur l'écran) ou
// quand le doigt est sur le fond. On ne laisse passer que le défilement de la feuille, si elle en a.
document.addEventListener("touchmove", (e) => {
  if (!document.body.classList.contains("sheet-open")) return;
  const sheet = $("#filters");
  if (e.target.closest?.("#filters") && !e.target.closest(".sheet-head") && sheet.scrollHeight > sheet.clientHeight + 1) return;
  if (e.cancelable) e.preventDefault();
}, { passive: false });
$("#f-reset").addEventListener("click", resetFilters);
{
  const head = $(".sheet-head"), sheet = $("#filters");
  let y0 = null, dy = 0;
  head.addEventListener("pointerdown", (e) => {
    if (e.target.closest("button")) return;
    y0 = e.clientY; dy = 0;
    head.setPointerCapture(e.pointerId);
    document.body.classList.add("dragging");
  });
  head.addEventListener("pointermove", (e) => {
    if (y0 == null) return;
    dy = Math.max(0, e.clientY - y0);
    sheet.style.setProperty("--drag", dy + "px");
  });
  const end = () => {
    if (y0 == null) return;
    y0 = null;
    document.body.classList.remove("dragging");
    if (dy > 90) closeSheet(); else sheet.style.removeProperty("--drag");
  };
  head.addEventListener("pointerup", end);
  head.addEventListener("pointercancel", end);
}

// --- réglages : langues des affiches TMDB, dans l'ordre d'affichage --------------------
// La liste remplit le champ caché tmdb_languages (« null,fr,en ») enregistré avec le reste du formulaire.
const LANG_NAMES = { null: L("Sans texte"), fr: L("Français"), en: L("Anglais"), de: L("Allemand"), es: L("Espagnol"), it: L("Italien"),
  pt: L("Portugais"), nl: L("Néerlandais"), ja: L("Japonais"), ko: L("Coréen"), zh: L("Chinois"), ru: L("Russe"), pl: L("Polonais"),
  sv: L("Suédois"), da: L("Danois"), no: L("Norvégien"), fi: L("Finnois"), tr: L("Turc"), cs: L("Tchèque"), hu: L("Hongrois") };
const langInput = form.elements.tmdb_languages;
const svgIcon = svgPath;
const langCodes = () => langInput.value.split(",").filter(Boolean);
function setLangs(codes, focus) {
  langInput.value = codes.join(",");
  renderLangs();
  if (focus) (document.querySelector(focus) || $("#lang-pick")).focus();
}
function renderLangs() {
  const codes = langCodes();
  const name = (c) => LANG_NAMES[c] || c;
  const btn = (act, label, d, disabled, onclick) => el("button", { type: "button", "data-a": act, "aria-label": label, title: label, disabled, onclick }, svgIcon(d));
  $("#langs").replaceChildren(...codes.map((c, i) => el("li", {},
    el("span", {}, name(c)), el("small", {}, c === "null" ? "" : c),
    btn("up", L`Monter ${name(c)}`, "M12 19V5M6 11l6-6 6 6", i === 0, () => {
      const n = [...codes]; [n[i - 1], n[i]] = [n[i], n[i - 1]]; setLangs(n, `#langs li:nth-child(${i}) [data-a="${i > 1 ? "up" : "down"}"]`);
    }),
    btn("down", L`Descendre ${name(c)}`, "M12 5v14M6 13l6 6 6-6", i === codes.length - 1, () => {
      const n = [...codes]; [n[i + 1], n[i]] = [n[i], n[i + 1]]; setLangs(n, `#langs li:nth-child(${i + 2}) [data-a="${i + 2 < codes.length ? "down" : "up"}"]`);
    }),
    btn("rm", L`Retirer ${name(c)}`, "M6 6l12 12M18 6L6 18", codes.length === 1, () => setLangs(codes.filter((x) => x !== c))))));
  $("#lang-pick").replaceChildren(...Object.entries(LANG_NAMES).filter(([c]) => !codes.includes(c)).map(([c, n]) => el("option", { value: c }, n)));
  $("#lang-add").disabled = !$("#lang-pick").options.length;
}
$("#lang-add").addEventListener("click", () => { if ($("#lang-pick").value) setLangs([...langCodes(), $("#lang-pick").value], "#lang-pick"); });

// Réglages (maquettes du 8 décembre 2026) : un menu de peu de choix courts devient une rangée de boutons
// (data-seg="libellés courts|…" sur le <select>, qui reste la valeur du formulaire ; data-seg-note : le libellé
// complet du choix en petit dessous). Les menus longs ou qui dépendent d'Emby restent des menus.
function segmented(sel) {
  const note = sel.hasAttribute("data-seg-note") ? el("small", { class: "seg-note" }) : null;
  const sync = () => {
    btns.forEach((b, i) => { const on = sel.options[i].value === sel.value; b.classList.toggle("on", on); b.setAttribute("aria-checked", String(on)); });
    if (note) note.textContent = sel.selectedOptions[0]?.textContent || "";
  };
  const btns = [...sel.options].map((o, i) => el("button", { type: "button", role: "radio",
    onclick: () => { if (sel.value === o.value) return; sel.value = o.value; sel.dispatchEvent(new Event("change", { bubbles: true })); sync(); } }));
  // Libellés avec le nom du serveur (« API {S} ») : refaits quand il change.
  sel._segLabels = () => { const labels = sel.dataset.seg.split("|"); btns.forEach((b, i) => { b.textContent = (labels[i] || sel.options[i].textContent).replace("{S}", SRV); b.title = sel.options[i].textContent; }); sync(); };
  sel._segLabels();
  sel._segSync = sync;
  sel.addEventListener("change", sync);
  sel.classList.add("has-seg");
  sel.after(el("div", { class: "segset", role: "radiogroup" }, ...btns), ...(note ? [note] : []));
  sync();
}
function syncSegs() { document.querySelectorAll("select.has-seg").forEach((s) => s._segSync?.()); }
document.querySelectorAll("select[data-seg]").forEach(segmented);
// Type de serveur : les libellés suivent le choix tout de suite (enregistré avec le reste des réglages).
form.elements.server_kind.addEventListener("change", (e) => setServer(e.target.value, false));


// --- à propos et quoi de neuf (choix du 10 décembre 2026) ----------------------------------------------------------
// Le journal est livré avec l'application (/api/news). Ce qui a été vu (page Quoi de neuf) ou fermé (bandeau) est
// gardé sur le serveur, pour tous les appareils. La vérification d'une nouvelle version est faite par le serveur
// (/api/update-check), une fois par heure au plus. Les textes sont toujours posés avec textContent.
let NEWS = null, ABOUT = null, UPD = null, updBusy = false, lastForce = 0;
const NEWS_KIND = { new: [L("Nouveau"), "M12 5v14M5 12h14"], better: [L("Amélioré"), "M12 19V5M6 11l6-6 6 6"], fix: [L("Corrigé"), "M5 12l5 5 9-10"] };

// Règles d'affichage, sans DOM.
function changelogNews(n) {
  if (!n) return { banner: false, dot: false };
  return { banner: n.latest > Math.max(n.seen, n.dismissed), dot: n.latest > n.seen };
}
// commit : undefined = réponse attendue, null = non précisé (développement) ; offline : appareil hors ligne.
function aboutVersion({ commit, check, result, busy, online, offline }) {
  const v = { version: commit ? commit.slice(0, 7) : commit === null ? L("non précisée") : offline ? L("hors ligne") : "…",
    upToDate: false, checked: "", chip: null, update: null, button: false, busy: !!busy };
  if (!commit || !check || result?.state === "desactive" || result?.state === "developpement") return v;
  v.button = true;
  if (!online) { v.chip = L("Hors ligne"); return v; }
  if (!result) return v;
  if (result.state !== "ok") { v.chip = L("Vérification impossible"); return v; }
  v.upToDate = !!result.upToDate;
  v.checked = result.upToDate ? L`À jour · ${ago(result.checkedAt)}` : L`Vérifié ${ago(result.checkedAt)}`;
  if (!result.upToDate) v.update = result.latest.slice(0, 7);
  return v;
}
// Ligne « À propos » des Réglages : une nouvelle version, sinon Quoi de neuf non lu, sinon la version courte.
function aboutChip({ update, news, version }) {
  if (update) return { text: L("Mise à jour"), cls: "warn" };
  if (news) return { text: L("Quoi de neuf"), cls: "acc" };
  return version ? { text: L`Version ${version}`, cls: "grey" } : null;
}

const longDate = (iso) => new Date(iso + "T12:00:00").toLocaleDateString(LOCALE, { day: "numeric", month: "long", year: "numeric" });
// Téléphone, écrans compacts (maquette du 23 décembre 2026, choix de Guillaume) : une action en icône seule, ou en icône
// avec un libellé court dessous (short) ; le libellé entier reste le nom du bouton, et le texte affiché sur ordinateur.
const IC = {
  add: "M12 5v14M5 12h14", clean: "M3 6h18M8 6V4h8v2M6 6l1 14h10l1-14", pause: "M8 5v14M16 5v14", play: "M7 4l13 8-13 8z",
  search: "M11 4a7 7 0 1 0 0 14 7 7 0 0 0 0-14zM20 20l-4-4", list: "M4 6h16M4 12h16M4 18h10", pulse: "M3 12h4l3-8 4 16 3-8h4", filt: "M4 6h16M7 12h10M10 18h4",
  eye: "M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12zM12 9a3 3 0 1 0 0 6 3 3 0 0 0 0-6z",
  trash: "M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3",
  eyeOff: "M3 3l18 18M10.6 5.1A10 10 0 0 1 22 12a17 17 0 0 1-3 3.6M6.6 6.6A17 17 0 0 0 2 12s4 7 10 7a9.7 9.7 0 0 0 5.4-1.6",
  reload: "M20 11a8 8 0 1 0-2.3 5.7M20 5v6h-6",
};
/** @param {string} label @param {string} d @param {(e: Event) => any} onclick @param {{ short?: string, cls?: string, attrs?: object }} [o] */
function icAct(label, d, onclick, { short = "", cls = "small", attrs = {} } = {}) {
  return el("button", { type: "button", class: (cls ? cls + " " : "") + (short ? "ic-cap" : "ic-m"), onclick, ...attrs },
    svgPath(d), el("span", { class: "ic-l" }, label), short ? el("span", { class: "ic-s", "aria-hidden": "true" }, short) : "");
}
// Téléphone : une rangée de filtres tient sur une ligne qui défile ; un fondu à droite dit qu'il en reste.
/** @param {Element} x */
const hsEdge = (x) => x.classList.toggle("hs-more", x.scrollWidth - x.clientWidth - x.scrollLeft > 2);
const hsAll = () => { document.querySelectorAll("main .hscroll").forEach(hsEdge); hqSync(); };
document.addEventListener("scroll", (e) => { if (e.target instanceof Element && e.target.classList.contains("hscroll")) hsEdge(e.target); }, true);
let hsRaf = 0;
new MutationObserver(() => { cancelAnimationFrame(hsRaf); hsRaf = requestAnimationFrame(hsAll); }).observe($("main"), { childList: true, subtree: true });
addEventListener("resize", hsAll);
document.querySelectorAll('button[data-tab="settings"]').forEach((b) => b.append(el("span", { class: "nav-dot", hidden: true })));

function refreshNews() {
  const n = changelogNews(NEWS);
  $("#news-bar").hidden = !n.banner;
  $("#about-dot").hidden = !n.dot;
  $("#ab-news-new").hidden = !n.dot;
  $("#ab-news-date").textContent = NEWS ? L`Mise à jour du ${longDate(NEWS.date)}` : "";
  renderAboutChip();
}
function renderAboutChip() {
  const v = ABOUT && aboutVersion({ ...ABOUT, result: UPD, online: navigator.onLine });
  const c = aboutChip({ update: v?.update, news: changelogNews(NEWS).dot, version: v && ABOUT.commit ? v.version : "" });
  $("#about-chip").hidden = !c;
  if (c) { $("#about-chip").textContent = c.text; $("#about-chip").className = "pill " + c.cls; }
}
async function loadNews() { NEWS = await api("/api/news"); refreshNews(); }
async function markNews(patch) { NEWS = { ...NEWS, ...await api("/api/news", { json: patch }) }; refreshNews(); }

async function loadAbout() {
  try {
    ABOUT = await api("/api/about");
    try { localStorage.setItem("postero.commit", ABOUT.commit || ""); } catch { /* stockage indisponible */ }
  } catch {
    // Hors ligne ou serveur injoignable : la dernière version connue, sinon « hors ligne ».
    let known = null;
    try { known = localStorage.getItem("postero.commit"); } catch { /* stockage indisponible */ }
    ABOUT = { commit: known || undefined, offline: true, check: false, sources: [], repo: "magicgg91/postero-app", developer: "magicgg91" };
  }
  renderAbout();
  if (ABOUT.check && ABOUT.commit && !ABOUT.offline) await checkUpdate(false);
}
async function checkUpdate(force) {
  if (!navigator.onLine) return renderAbout();
  updBusy = true; renderAbout();
  try { UPD = await api("/api/update-check" + (force ? "?force=1" : "")); } catch { UPD = { state: "indisponible" }; }
  updBusy = false; renderAbout(); renderUpdateDot();
}
// Point sur Réglages (barre du téléphone, bas du menu sur ordinateur) : une nouvelle version existe. Pour
// l'administrateur seulement (isAdmin, lu dans /api/me) ; il reste jusqu'à l'installation (rien à fermer) ;
// « Quoi de neuf » n'en met pas.
function renderUpdateDot() {
  const on = isAdmin && UPD?.state === "ok" && !UPD.upToDate;
  document.querySelectorAll('button[data-tab="settings"]').forEach((b) => {
    b.querySelector(".nav-dot").hidden = !on;
    if (on) b.setAttribute("aria-label", L("Réglages, mise à jour disponible"));
    else if (b.classList.contains("nav-settings")) b.setAttribute("aria-label", L("Réglages"));
    else b.removeAttribute("aria-label");
  });
}
// Au chargement puis toutes les heures : le serveur garde la réponse de GitHub une heure (une demande au plus).
async function watchUpdate() {
  if (!isAdmin || !navigator.onLine) return;
  try { UPD = await api("/api/update-check"); } catch { return; }
  renderUpdateDot();
  if (ABOUT) renderAbout();
}
setInterval(() => guard(watchUpdate)(), 60 * 60_000);
function renderAbout() {
  if (!ABOUT) return;
  const v = aboutVersion({ ...ABOUT, result: UPD, busy: updBusy, online: navigator.onLine });
  const gh = `https://github.com/${ABOUT.repo}`;
  const a = $("#ab-commit");
  a.hidden = !ABOUT.commit;
  if (ABOUT.commit) { a.textContent = v.version; a.href = `${gh}/commit/${ABOUT.commit}`; a.setAttribute("aria-label", L`Version ${v.version}, voir sur GitHub`); }
  $("#ab-nocommit").textContent = ABOUT.commit ? "" : v.version;
  $("#ab-state").textContent = v.checked;
  const btn = $("#ab-check");
  btn.hidden = !v.button;
  btn.classList.toggle("busy", v.busy);
  btn.disabled = v.busy || !navigator.onLine;
  const row = $("#ab-chip-row");
  row.replaceChildren(...(v.update ? [el("a", { class: "pill warn", href: `${gh}/commit/${UPD.latest}`, target: "_blank", rel: "noopener noreferrer" }, L`⚠ Nouvelle version : ${v.update}`)]
    : v.chip ? [el("span", { class: "pill grey" }, v.chip)] : []));
  row.hidden = !row.childElementCount;
  const dev = $("#ab-dev");
  dev.href = `https://github.com/${ABOUT.developer}`;
  dev.setAttribute("aria-label", L`Développeur : ${ABOUT.developer} sur GitHub`);
  dev.querySelector("span").textContent = ABOUT.developer;
  $("#ab-repo").href = gh;
  const src = ABOUT.sources || [];
  document.querySelectorAll("#ab-credits [data-src]").forEach((d) => (d.hidden = !src.includes(d.dataset.src)));
  $("#ab-credits").hidden = !src.length;
  renderAboutChip();
  if ($("#tab-settings").dataset.sub === "set-news") renderNewsUpcoming();
}

function kindChip(kind) {
  const [word, d] = NEWS_KIND[kind];
  return el("span", { class: "kind k-" + kind }, svgPath(d), word);
}
// Un bloc par mise à jour, même le même jour ; seulement sa date en tête (demande de Guillaume du 10 décembre 2026, comme Popote).
function newsEntry(e, mine) {
  return el("section", { class: "nw-ver" },
    el("div", { class: "nw-vh" }, el("b", {}, longDate(e.date)), mine ? el("span", { class: "you" }, L("Votre version")) : ""),
    el("ul", {}, e.items.map((it) => el("li", {}, kindChip(it.kind), el("span", {}, it.text)))));
}
function renderNewsUpcoming() {
  const up = UPD?.state === "ok" && !UPD.upToDate ? UPD.upcoming || [] : [];
  const box = $("#nw-next");
  box.hidden = !up.length;
  box.replaceChildren(...(up.length ? [
    el("div", { class: "nw-h" }, el("b", {}, L("Prochaine version"))),
    ...up.map((e) => newsEntry(e, false)),
    el("p", { class: "nw-how muted" }, L("Pour l'installer : "), el("code", {}, "docker compose pull"), " puis ", el("code", {}, "docker compose up -d"),
      L(" (image construite soi-même : "), el("code", {}, "git pull"), " puis ", el("code", {}, "docker compose up -d --build"), ")."),
  ] : []));
}
function renderNews() {
  if (!NEWS) return;
  renderNewsUpcoming();
  $("#nw-list").replaceChildren(...NEWS.entries.map((e) => newsEntry(e, e.version === NEWS.latest)));
}
function onSubOpen(id) {
  $(".sub-head .sub-back").lastChild.textContent = id === "set-news" ? L("À propos") : L("Réglages");
  if (id === "set-conn") connOpened();
  $("#set-head-back").hidden = id !== "set-news";
  if (id === "set-about") renderAbout();
  if (id === "set-models") guard(renderModels)();
  if (id === "set-tags") guard(loadTags)();
  if (id === "set-genres") guard(loadGenres)();
  if (id === "set-mcp") guard(loadMcp)();
  if (id === "set-blocklist") guard(loadBlocklist)();
  if (id === "set-files") guard(loadImportInfo)();  // affiches importées (l'ancienne page Import)
  if (id === "set-news" && NEWS) {
    renderNews();
    if (NEWS.latest > NEWS.seen) guard(markNews)({ seen: NEWS.latest });  // la page est lue : bandeau et pastilles s'en vont
  }
}
function openNews() {
  setTab("settings");
  if (!wide.matches) openSub("set-about");
  openSub("set-news");
}
$("#ab-news").addEventListener("click", () => openSub("set-news"));
$("#set-head-back").addEventListener("click", () => openSub("set-about", false));
$("#news-open").addEventListener("click", openNews);
$("#news-close").addEventListener("click", () => guard(markNews)({ dismissed: NEWS.latest }));
$("#ab-check").addEventListener("click", () => {
  if (Date.now() - lastForce < 60000) return checkUpdate(false);  // une fois par minute au plus
  lastForce = Date.now();
  guard(checkUpdate)(true);
});
addEventListener("online", () => { renderAbout(); refreshNews(); });
addEventListener("offline", renderAbout);
guard(loadNews)();
guard(loadSaved)();

// --- affiches en lot (maquette du 24 décembre 2026) --------------------------------------------------------------------
// Depuis la sélection de la Médiathèque (bouton « Affiches ») : une feuille (source, langue, largeur minimale, affiche
// choisie, modèle). TMDB, Fanart.tv ou les deux : l'analyse tourne sur le serveur, puis la revue (page « Affiches en
// lot », hors du menu) montre pour chaque titre l'affiche actuelle et la proposée, à cocher avant de poser.
// « Importées » pose telles quelles les affiches déposées (Réglages › Fichiers et chemins). ThePosterDB n'est jamais
// interrogé en lot. (Avant : une page « Remplir en lot » qui choisissait aussi les titres ; la Médiathèque le fait mieux.)
const LQ = { engine: "tmdb", language: "settings", min: 1000, pick: "rating", preset: "", ...(store.get("postero.lot") || {}),
  ids: /** @type {string[]} */ ([]), opts: /** @type {any} */ (null), imp: /** @type {any} */ (null), req: 0, pv: 0, back: "", poll: 0 };
const lqStatus = () => [["todo", L("À traiter")], ["missing", L`Sans affiche dans ${SRV}`], ["all", L("Tous")]];
const LQ_ENGINES = [["tmdb", "TMDB"], ["fanart", "Fanart.tv"], ["both", L("Les deux")], ["import", L("Importées")]];
const LQ_LANGS = [["settings", L("Réglages")], ["null", L("Sans texte")], ["fr", L("Français")], ["en", L("Anglais")]];
const LQ_MINS = [[0, L("Aucune")], [1000, "1000 px"], [1500, "1500 px"], [2000, "2000 px"]];
const LQ_PICKS = [["rating", L("La mieux notée")], ["similar", L("La plus proche de l'actuelle")]];
const langName = (c) => LANG_NAMES[c] || String(c).toUpperCase();
const saveLq = () => store.set("postero.lot", { engine: LQ.engine, language: LQ.language, min: LQ.min, pick: LQ.pick, preset: LQ.preset });

function lotStyle(row, name) {
  const p = S.presets[name];
  if (!name || !p) return null;
  const st = styleIn(presetOut(p), row);
  st.season = isSeason(row) && st.season.enabled ? { ...st.season, number: row.idx ?? null } : { enabled: false };
  st.logo = { ...st.logo, ref: row.logo || "", enabled: !!(st.logo.enabled && row.logo), mono: st.logo.mono_on ? st.logo.mono_color : "" };
  st.badges = { ...st.badges, items: qualityBadges(row, st.badges) };
  return st;
}
const presetLogo = (name) => !!S.presets[name]?.logo?.enabled;
const presetBadges = (name) => !!S.presets[name]?.badges?.enabled;

function engineOk(k) {
  const o = LQ.opts || {}, boxes = o.fanart_collections === false;
  if (k === "import") return true;
  if (k === "tmdb") return !!o.tmdb;
  if (k === "fanart") return !!o.fanart && !boxes;
  return !!o.tmdb && !!o.fanart && !boxes;
}
function engineWhy(k) {
  const o = LQ.opts || {};
  if (k === "import") return "";
  if (k !== "tmdb" && o.fanart_collections === false) return L("Pas de collections");
  if ((k === "tmdb" || k === "both") && !o.tmdb) return L("TMDB coupé ou sans clé");
  if ((k === "fanart" || k === "both") && !o.fanart) return L("Sans clé Fanart.tv");
  return "";
}
function lqPill(label, n, on, pick, dis = false, title = "") {
  return el("button", { type: "button", class: "lq-pill" + (on ? " on" : ""), disabled: dis, title: title || false,
    "aria-pressed": on ? "true" : "false", onclick: pick }, label, n == null ? "" : el("span", { class: "lq-pn" }, fmt(n)));
}
/** Un choix de la feuille : son intitulé, puis une barre de boutons. */
function lqSeg(key, list, label, ok = (_k) => true, why = (_k) => "") {
  const id = "lq-h-" + key;
  return [el("h3", { class: "lq-h", id }, label),
    el("div", { class: "seg lq-seg", role: "group", "aria-labelledby": id }, ...list.map(([k, l]) => {
      const w = why(k);
      return el("button", { type: "button", "aria-pressed": String(LQ[key] === k), disabled: !ok(k), title: w || false,
        "aria-label": w ? `${l}, ${w}` : false, onclick: () => { LQ[key] = k; saveLq(); renderLotDlg(); if (key === "engine") guard(lqImport)(); } }, l);
    }))];
}

// Bouton « Affiches » de la sélection : la feuille, avec les compteurs de la sélection.
async function openLotDlg() {
  LQ.ids = [...SEL.ids];
  LQ.imp = null;
  $("#lot-plan").replaceChildren();
  $("#lot-dlg-h").textContent = nt(LQ.ids.length, "Affiches pour {n} titre", "Affiches pour {n} titres");
  const n = ++LQ.req;
  LQ.opts = await api("/api/lot/options", { json: { ids: LQ.ids, status: "all" } });
  if (n !== LQ.req) return;
  renderLotDlg();
  /** @type {HTMLDialogElement} */ ($("#lot-dlg")).showModal();
  await lqImport();
}
// Source « Importées » : ce qui serait posé pour la sélection (une simulation, rien n'est écrit).
async function lqImport() {
  if (LQ.engine !== "import" || LQ.imp) return renderLotDlg();
  LQ.imp = await api("/api/import/batch", { json: { ids: LQ.ids, dry_run: true } });
  renderLotDlg();
}
function renderLotDlg() {
  const o = LQ.opts;
  if (!o) return;
  if (!engineOk(LQ.engine)) LQ.engine = ["tmdb", "both", "fanart"].find(engineOk) || "import";
  if (LQ.preset && !S.presets[LQ.preset]) LQ.preset = "";
  const imp = LQ.engine === "import";
  const langs = String(o.languages || "").split(",").map(langName).join(", ");
  const body = [...lqSeg("engine", LQ_ENGINES, L("Source"), engineOk, engineWhy),
    el("p", { class: "lq-note" }, imp ? L("Vos fichiers déposés (Réglages › Fichiers et chemins), posés tels quels.")
      : L("ThePosterDB n'est jamais interrogé en lot."))];
  if (!imp) {
    const names = Object.keys(S.presets);
    const sel = /** @type {HTMLSelectElement} */ (el("select", { id: "lq-preset", "aria-labelledby": "lq-h-preset" },
      el("option", { value: "" }, L("Aucun : telle quelle")), ...names.map((x) => el("option", { value: x }, x))));
    sel.value = LQ.preset;
    sel.addEventListener("change", () => { LQ.preset = sel.value; saveLq(); lqPreview(); });
    body.push(...lqSeg("language", LQ_LANGS, L("Langue"), undefined, (k) => (k === "settings" ? langs : "")),
      ...lqSeg("min", LQ_MINS, L("Largeur minimale"), undefined, (k) => (k && LQ.engine !== "tmdb" && k > 1000 ? L("Écarte Fanart.tv (1000 px)") : "")),
      ...lqSeg("pick", LQ_PICKS, L("Affiche choisie")),
      el("h3", { class: "lq-h", id: "lq-h-preset" }, L("Modèle")),
      el("div", { class: "lq-model" }, el("img", { id: "lq-pv", alt: "", hidden: true }), sel),
      el("p", { class: "lq-note" }, L("Le texte reprend le nom de chaque titre. Les modèles s'enregistrent depuis la fiche d'un titre.")));
  }
  $("#lot-dlg-body").replaceChildren(...body);
  if (!imp) lqPreview();
  const go = /** @type {HTMLButtonElement} */ ($("#lot-go")), sim = $("#lot-sim");
  sim.hidden = !imp || !!o.dry_run;  // en mode simulation, le bouton principal simule déjà
  if (imp) {
    const d = LQ.imp;
    go.textContent = LQ.opts?.dry_run ? L("Simuler la pose") : d ? L`Poser ${plural(d.titles, "affiche")}…` : L("Poser…");
    go.disabled = /** @type {HTMLButtonElement} */ (sim).disabled = !d?.titles;
    $("#lot-sum").replaceChildren(!d ? L("Recherche des affiches importées…") : d.titles
      ? el("span", {}, el("b", {}, nt(d.titles, "{n} affiche importée", "{n} affiches importées")), L(" à poser"),
        d.skipped.length ? nt(d.skipped.length, " · {n} à choisir dans sa fiche (plusieurs possibles)", " · {n} à choisir dans leur fiche (plusieurs possibles)") : "")
      : L("Aucun titre de la sélection n'a d'affiche importée à poser."));
    return;
  }
  const n = o.counts.all || 0;
  const secs = n * (LQ.engine === "both" ? 0.7 : 0.35);
  const dur = secs < 60 ? L("moins d'une minute") : L`environ ${Math.round(secs / 60)} min`;
  go.textContent = L("Lancer l'analyse");
  go.disabled = !n || !engineOk(LQ.engine);
  $("#lot-sum").replaceChildren(el("b", {}, plural(n, "titre")), ` · ${dur} · `, L("rien n'est écrit avant votre validation"));
}
// Aperçu du modèle sur le premier titre de la sélection qui a une affiche.
let lqPvTimer;
function lqPreview() {
  clearTimeout(lqPvTimer);
  lqPvTimer = setTimeout(guard(async () => {
    const r = LQ.opts?.sample?.[0], img = /** @type {HTMLImageElement | null} */ ($("#lq-pv")), n = ++LQ.pv;
    if (!img) return;
    img.hidden = !r;
    if (!r) return;
    img.alt = LQ.preset ? L`Aperçu du modèle sur ${r.display}` : r.display;
    if (!LQ.preset) { img.src = `/api/emby-image/${r.id}?w=200`; return; }
    const res = await api("/api/preview", { json: { source: { kind: "emby", ref: r.id }, style: lotStyle(r, LQ.preset) } });
    const url = URL.createObjectURL(await res.blob());
    if (LQ.pv === n && img.isConnected) img.src = url;
  }), 150);
}
$("#lot-dlg-x").addEventListener("click", () => /** @type {HTMLDialogElement} */ ($("#lot-dlg")).close());
$("#lot-dlg").addEventListener("click", (e) => { if (e.target === e.currentTarget) /** @type {HTMLDialogElement} */ (e.currentTarget).close(); });
$("#lot-go").addEventListener("click", guard(async () => (LQ.engine === "import" ? lqImportGo(false) : startLot())));
$("#lot-sim").addEventListener("click", guard(() => lqImportGo(true)));

// « Importées » : simulation (liste de ce qui serait posé) ou pose en tâche de fond, suivie jusqu'au bout.
async function lqImportGo(dry) {
  const d = LQ.imp;
  if (!d?.titles) return;
  if (!dry && !LQ.opts?.dry_run && !confirm(nt(d.titles, "Poser telle quelle {n} affiche importée ?\n\nLes anciennes affiches sont sauvegardées et chaque pose va au journal.",
    "Poser telles quelles {n} affiches importées ?\n\nLes anciennes affiches sont sauvegardées et chaque pose va au journal."))) return;
  const r = await api("/api/import/batch", { json: { ids: LQ.ids, dry_run: dry ? true : null } });
  if (r.dry_run) { showBatchPlan(r, $("#lot-plan")); return; }
  /** @type {HTMLDialogElement} */ ($("#lot-dlg")).close();
  toast(nt(r.titles, "Pose de {n} affiche importée…", "Pose de {n} affiches importées…"), true);
  setSel(false);
  const poll = guard(async () => {
    const st = (await api("/api/import/batch")).state;
    if (st.running) { LQ.poll = setTimeout(poll, 1000); return; }
    const ok = st.done - st.errors.length;
    toast(nt(ok, "{n} affiche posée", "{n} affiches posées") + (st.errors.length ? L` ; ${st.errors.length} en échec` : ""), !st.errors.length);
    loadItems().catch(() => {});
  });
  clearTimeout(LQ.poll);
  LQ.poll = setTimeout(poll, 800);
}
function showBatchPlan(r, box) {
  const rows = r.plan.map((x) => el("li", { class: x.error ? "err" : "" }, el("b", {}, x.name), " ← ", el("code", {}, x.file),
    x.target ? el("div", { class: "muted" }, "→ " + x.target) : "", x.error ? el("div", {}, L("Écriture impossible : ") + x.error) : ""));
  const skip = r.skipped.map((x) => el("li", {}, el("b", {}, x.name), L` : ${x.count} affiches possibles (${x.files.join(", ")})`));
  box.replaceChildren(
    el("p", {}, L("Simulation ({mode}) : {what}. Rien n'a été écrit.", { mode: { file: L("fichier"), api: L("API {srv}"), both: L("fichier et API") }[r.mode] || r.mode,
      what: nt(r.titles, "{n} affiche serait posée", "{n} affiches seraient posées") })),
    el("ul", { class: "ib-list" }, ...rows),
    ...(skip.length ? [el("p", {}, L("Laissés de côté, à choisir dans la fiche :")), el("ul", { class: "ib-list" }, ...skip)] : []));
}

// --- revue ---
const LR = { rows: [], by: {}, posted: new Set(), filter: "all", shown: 48, params: null, poll: 0, applying: false, cache: new Map(), queue: [], busy: 0 };
const SRC_SHORT = { tmdb: "TMDB", fanart: "Fanart.tv" };
const cand = (r) => r.cands[r.i] || null;

async function startLot() {
  const body = { type: "Movie", libraries: [], status: "all", engine: LQ.engine, language: LQ.language,
    min_width: LQ.min, pick: LQ.pick, logo: presetLogo(LQ.preset), badges: presetBadges(LQ.preset), preset: LQ.preset, ids: LQ.ids };
  await api("/api/lot/analyse", { json: body });
  /** @type {HTMLDialogElement} */ ($("#lot-dlg")).close();
  LR.rows = []; LR.by = {}; LR.posted = new Set(); LR.filter = "all"; LR.shown = 48;
  $("#lr-out").replaceChildren(); $("#lr-out").className = "msg lr-out";
  setSel(false);
  openLotReview();
}
// Bandeau en tête de la Médiathèque (maquette du 24 décembre 2026) : l'analyse ou la pose en cours, puis l'analyse
// terminée tant que sa revue n'a pas été ouverte (une fois par analyse, sur l'appareil). « Voir » ouvre la revue.
const lotSeenKey = "postero.lot-seen";
const lotSeen = (s) => { try { localStorage.setItem(lotSeenKey, String(s.analyse.started || "")); } catch (_) { /* rien */ } };
function lotBanner(s) {
  let ban = $("#lot-ban");
  if (!ban) {
    ban = el("div", { id: "lot-ban", class: "lot-ban", role: "status", hidden: true });
    $("#tab-items .tools").after(ban);
  }
  const a = s.analyse, w = s.apply;
  let seen = "";
  try { seen = localStorage.getItem(lotSeenKey) || ""; } catch (_) { /* rien */ }
  const fresh = !a.running && !w.running && s.count > 0 && String(a.started || "") !== seen;
  ban.hidden = !(a.running || w.running || fresh);
  if (ban.hidden) return;
  const job = a.running ? a : w.running ? w : null;
  const view = el("button", { type: "button", class: "small", onclick: openLotReview }, L("Voir"));
  ban.replaceChildren(el("span", { class: "lot-ban-t" }, job ? (a.running ? L("Affiches en lot : analyse") : L("Affiches en lot : pose"))
    : L`Affiches en lot : ${nt(s.count, "{n} titre analysé", "{n} titres analysés")}`),
  job ? el("progress", { max: job.total || 1, value: job.done, "aria-label": L("Avancement") }) : "",
  job ? el("b", {}, `${fmt(job.done)} / ${fmt(job.total)}`) : "", view,
  job ? "" : el("button", { type: "button", class: "icon-btn small", "aria-label": L("Masquer"), title: L("Masquer"),
    onclick: () => { lotSeen(s); ban.hidden = true; } }, strokeIcon("M6 6l12 12M18 6L6 18")));
}
let lotTimer = 0;
async function lotCheck() {
  clearTimeout(lotTimer);
  const s = await api("/api/lot?since=999999");
  lotBanner(s);
  if ((s.analyse.running || s.apply.running) && document.body.dataset.tab === "items") lotTimer = setTimeout(guard(lotCheck), 2000);
}
// La revue : une page hors du menu ; « ‹ Médiathèque » ramène à la liste telle qu'on l'a quittée (filtres compris).
function openLotReview() {
  if (document.body.dataset.tab === "items") LQ.back = location.search;
  setTab("lot");
}
function leaveLot() {
  const back = LQ.back && LQ.back.includes("status=") ? LQ.back : "?status=all";
  history.replaceState(null, "", location.pathname + back);
  listSearch = "";
  showRoute();
  window.scrollTo(0, 0);
}
$("#lr-back").addEventListener("click", leaveLot);
$("#lr-empty-go").addEventListener("click", leaveLot);

async function loadLot() {
  window.scrollTo(0, 0);
  const s = await api("/api/lot?since=999999");
  const any = s.analyse.running || s.apply.running || s.count > 0;
  $("#lot-review").hidden = !any;
  $("#lr-empty").hidden = any;
  if (!any) return;
  LR.rows = []; LR.by = {};
  await pollLot();
}

async function pollLot() {
  clearTimeout(LR.poll);
  const s = await api("/api/lot?since=" + LR.rows.length);
  LR.params = s.params; LR.dry = s.dry_run;
  for (const r of s.rows) {
    if (LR.by[r.id]) continue;
    r.i = 0; r.checked = r.cands.length > 0; r.model = true;
    LR.by[r.id] = r; LR.rows.push(r);
  }
  LR.posted = new Set(s.posted);
  const a = s.analyse, w = s.apply;
  const prog = $("#lr-prog");
  if (a.running) {
    prog.hidden = false;
    $("#lr-prog-txt").textContent = L`Analyse : ${fmt(a.done)} / ${fmt(a.total)}`;
    $("#lr-prog-bar").max = a.total || 1; $("#lr-prog-bar").value = a.done;
  } else if (w.running) {
    prog.hidden = false;
    $("#lr-prog-txt").textContent = L`Pose : ${fmt(w.done)} / ${fmt(w.total)}`;
    $("#lr-prog-bar").max = w.total || 1; $("#lr-prog-bar").value = w.done;
  } else prog.hidden = true;
  if (LR.applying && !w.running) {
    LR.applying = false;
    const ok = w.done - w.errors.length;
    const out = $("#lr-out");
    out.className = "msg lr-out " + (w.errors.length ? "err" : "ok");
    out.replaceChildren(el("p", {}, nt(ok, "{n} affiche posée.", "{n} affiches posées.") + (w.errors.length ? L(" {e} :", { e: plural(w.errors.length, "erreur") }) : L(" Les anciennes sont sauvegardées, chaque pose est au journal."))),
      ...w.errors.slice(0, 20).map((e) => el("p", {}, `${e.name} : ${e.message}`)));
    toast(nt(ok, "{n} affiche posée", "{n} affiches posées"), !w.errors.length);
    loadItems().catch(() => {});
  }
  if (w.running) LR.applying = true;
  renderReview();
  if ((a.running || w.running) && document.body.dataset.tab === "lot") LR.poll = setTimeout(guard(pollLot), 900);
  if (document.body.dataset.tab === "lot" && !a.running && s.count) lotSeen(s);  // la revue complète a été vue
  lotBanner(s);
}

function lrMatch(r, f) {
  const c = cand(r);
  if (!c) return false;
  if (f === "all") return true;
  if (f === "tmdb" || f === "fanart") return c.source === f;
  if (f === "small") return (c.width || 0) < 1000;
  return c.lang === f;
}
function renderReview() {
  const p = LR.params || {};
  const preset = p.preset && S.presets[p.preset] ? p.preset : "";
  LR.preset = preset;
  const eng = { tmdb: "TMDB", fanart: "Fanart.tv", both: L("TMDB et Fanart.tv") }[p.engine] || "";
  const lang = p.language === "settings" ? L("langue des Réglages") : langName(p.language);
  const what = p.ids?.length ? [nt(p.ids.length, "{n} titre de la Médiathèque", "{n} titres de la Médiathèque")]
    : [(p.libraries || []).join(", ") || L("Toutes les médiathèques"), KINDS[p.type], (lqStatus().find(([k]) => k === p.status) || [, ""])[1]];
  $("#lr-sub").textContent = [...what, eng, lang, preset ? L`modèle « ${preset} »` : L("sans modèle")].filter(Boolean).join(" · ");
  const withC = LR.rows.filter((r) => r.cands.length);
  const chips = [["all", L("Toutes")], ["tmdb", "TMDB"], ["fanart", "Fanart.tv"], ["null", L("Sans texte")], ["fr", L("Français")], ["en", L("Anglais")], ["small", L("Petites")]];
  const counts = Object.fromEntries(chips.map(([k]) => [k, withC.filter((r) => lrMatch(r, k)).length]));
  if (LR.filter !== "all" && !counts[LR.filter]) LR.filter = "all";
  const vis = withC.filter((r) => lrMatch(r, LR.filter));
  const allOn = vis.filter((r) => !LR.posted.has(r.id)).every((r) => r.checked);
  $("#lr-chips").replaceChildren(...chips.filter(([k]) => k === "all" || counts[k]).map(([k, l]) =>
    lqPill(l, counts[k], LR.filter === k, () => { LR.filter = k; LR.shown = 48; renderReview(); })),
  el("span", { class: "lr-sp" }), vis.length ? el("button", { type: "button", class: "linkish", onclick: () => {
    vis.forEach((r) => { if (!LR.posted.has(r.id)) r.checked = !allOn; }); renderReview();
  } }, allOn ? L("Tout décocher") : L("Tout cocher")) : "");
  const box = $("#lr-tiles");
  const shown = vis.slice(0, LR.shown);
  // Une tuile inchangée est gardée telle quelle (et son aperçu) : l'analyse en cours relit la liste souvent.
  box.replaceChildren(...shown.map((r) => {
    const sig = [r.i, r.checked, r.model, LR.posted.has(r.id), LR.preset].join("|");
    if (!r.el || r.sig !== sig) { r.el = lrTile(r); r.sig = sig; }
    return r.el;
  }));
  $("#lr-more").hidden = vis.length <= LR.shown;
  $("#lr-more").textContent = L`Afficher plus (${fmt(vis.length - LR.shown)})`;
  const none = LR.rows.filter((r) => !r.cands.length);
  $("#lr-none").hidden = !none.length;
  if (none.length) {
    const names = none.slice(0, 8).map((r) => r.display).join(", ") + (none.length > 8 ? "…" : ".");
    $("#lr-none").replaceChildren(el("b", {}, nt(none.length, "{n} titre sans proposition", "{n} titres sans proposition")),
      nt(none.length, " : {names} Il reste à traiter dans sa fiche.", " : {names} Ils restent à traiter dans leur fiche.", { names }));
  }
  if (!LR.rows.length && !$("#lr-prog").hidden) box.replaceChildren(el("p", { class: "muted" }, L("Recherche en cours…")));
  lrCount();
}
$("#lr-more").addEventListener("click", () => { LR.shown += 48; renderReview(); });

function lrCount() {
  const todo = LR.rows.filter((r) => r.cands.length && !LR.posted.has(r.id));
  const n = todo.filter((r) => r.checked).length;
  $("#lr-count").textContent = nt(n, "{n} cochée", "{n} cochées");
  $("#lr-note").textContent = L` sur ${fmt(todo.length)}` + (LR.dry ? L(" · simulation activée dans les Réglages") : "");
  $("#lr-go").textContent = LR.dry ? L`Simuler la pose (${fmt(n)})` : L`Poser ${plural(n, "affiche")}…`;
  const busy = !$("#lr-prog").hidden;
  $("#lr-go").disabled = $("#lr-sim").disabled = !n || busy;
}

function lrTile(r) {
  const posted = LR.posted.has(r.id);
  const c = cand(r);
  const box = el("input", { type: "checkbox", checked: r.checked && !posted, disabled: posted, "aria-label": L`Poser une affiche pour ${r.display}` });
  box.addEventListener("change", () => { r.checked = box.checked; r.sig = null; t.classList.toggle("off", !box.checked); lrCount(); });
  const cur = r.has_primary ? el("img", { alt: "", loading: "lazy", src: `/api/emby-image/${r.id}?w=300` }) : el("div", { class: "lr-empty" }, L("Aucune affiche"));
  const img = el("img", { alt: "" });
  const small = (c.width || 0) < 1000;
  const fig = el("figure", { class: "lr-new" }, el("div", { class: "lr-ph" }, img, small ? el("span", { class: "lr-warn" }, `${c.width} px`) : ""),
    el("figcaption", {}, posted ? L("Posée") : L("Proposée")));
  const tags = el("div", { class: "lr-tags" }, el("span", { class: "lr-tg lr-" + c.source }, SRC_SHORT[c.source]),
    el("span", { class: "lr-tg" }, langName(c.lang)), el("span", { class: "lr-tg" + (small ? " lr-w" : "") }, L`${c.width} × ${c.height}`),
    c.sim !== undefined ? el("span", { class: "lr-tg", title: L`Ressemblance avec l'affiche actuelle : ${c.sim} %` }, L`${c.sim} %`) : "");
  const info = el("div", { class: "lr-inf" }, tags);
  if (LR.preset) {
    const mb = el("input", { type: "checkbox", checked: r.model, disabled: posted });
    mb.addEventListener("change", () => { r.model = mb.checked; r.sig = null; lrImage(r, img); });
    info.append(el("label", { class: "lr-mod" }, mb, L`Modèle : ${LR.preset}`));
  }
  const nav = el("div", { class: "lr-nav" },
    el("button", { type: "button", "aria-label": L("Affiche précédente"), disabled: r.cands.length < 2 || posted, onclick: () => lrStep(r, -1) }, "‹"),
    el("span", {}, `${r.i + 1} / ${r.cands.length}`),
    el("button", { type: "button", "aria-label": L("Affiche suivante"), disabled: r.cands.length < 2 || posted, onclick: () => lrStep(r, 1) }, "›"));
  const year = r.type === "Movie" || r.type === "Series" ? r.year : null;
  const t = el("div", { class: "lr-tile" + (r.checked && !posted ? "" : " off") + (posted ? " posted" : "") },
    el("label", { class: "lr-th" }, box, el("b", {}, r.display, year ? el("span", {}, ` ${year}`) : "")),
    el("div", { class: "lr-pair" }, el("figure", {}, el("div", { class: "lr-ph" }, cur), el("figcaption", {}, L("Actuelle"))), fig),
    info, nav);
  lrImage(r, img);
  return t;
}
function lrStep(r, d) {
  r.i = (r.i + d + r.cands.length) % r.cands.length;
  renderReview();
}
// Proposée : la miniature du moteur, ou rendue avec le modèle (aperçus en file, trois à la fois, gardés).
function lrImage(r, img) {
  const c = cand(r);
  const st = r.model ? lotStyle(r, LR.preset) : null;
  if (!st) { img.src = ext(c.thumb); return; }
  const key = c.ref + "|" + JSON.stringify(st);
  if (LR.cache.has(key)) { img.src = LR.cache.get(key); return; }
  img.removeAttribute("src");
  img.dataset.key = key;
  LR.queue.push({ key, img, thumb: c.thumb, body: { source: { kind: c.source, ref: c.ref }, style: st } });
  setTimeout(lrPump);  // après l'ajout de la tuile à la page
}
function lrPump() {
  while (LR.busy < 3 && LR.queue.length) {
    const job = LR.queue.shift();
    if (!job.img.isConnected || job.img.dataset.key !== job.key) continue;
    if (LR.cache.has(job.key)) { job.img.src = LR.cache.get(job.key); continue; }
    LR.busy++;
    api("/api/lot/preview", { json: job.body }).then((res) => res.blob()).then((b) => {
      const url = URL.createObjectURL(b);
      LR.cache.set(job.key, url);
      if (job.img.dataset.key === job.key) job.img.src = url;
    }).catch(() => { if (job.img.dataset.key === job.key) job.img.src = ext(job.thumb); })  // aperçu impossible : la miniature seule
      .finally(() => { LR.busy--; lrPump(); });
  }
}

function lrItems() {
  return LR.rows.filter((r) => r.checked && r.cands.length && !LR.posted.has(r.id)).map((r) => {
    const c = cand(r);
    return { id: r.id, source: { kind: c.source, ref: c.ref }, style: r.model ? lotStyle(r, LR.preset) : null };
  });
}
async function lotApply(dry) {
  const items = lrItems();
  if (!items.length) return;
  const real = !dry && !LR.dry;
  if (real && !confirm(L`Poser ${plural(items.length, "affiche")} ?\n\nLes anciennes affiches sont sauvegardées et chaque pose va au journal.`)) return;
  const r = await api("/api/lot/apply", { json: { items, dry_run: dry ? true : null } });
  const out = $("#lr-out");
  if (r.dry_run) {
    out.className = "msg lr-out sim";
    out.replaceChildren(el("p", {}, L("Simulation : {what} ({mode}). Rien n'a été écrit.", { what: nt(r.titles, "{n} affiche serait posée", "{n} affiches seraient posées"), mode: MODE_LABEL[r.mode] || r.mode })),
      ...r.plan.slice(0, 30).map((x) => el("p", {}, `${x.name} → ${x.error || x.target || SRV}`)),
      r.plan.length > 30 ? el("p", {}, L`… et ${fmt(r.plan.length - 30)} autres.`) : "");
    out.scrollIntoView({ block: "nearest", behavior: "smooth" });
    return;
  }
  LR.applying = true;
  out.replaceChildren();
  await pollLot();
}
$("#lr-sim").addEventListener("click", guard(() => lotApply(true)));
$("#lr-go").addEventListener("click", guard(() => lotApply(false)));

// Page « hors ligne » quand le serveur ne répond pas (rien d'autre n'est gardé, voir /sw.js). Le navigateur
// n'accepte un service worker qu'en HTTPS ou sur localhost : ailleurs, rien ne se passe.
if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => {});

// Nouvelle version de Postero pendant que la page est ouverte (onglet ou appli laissés ouverts des jours) : la page
// compare son empreinte (le ?v= de ce script) à celle du serveur, au retour sur l'onglet (au plus toutes les 5 min)
// et toutes les heures. Ça marche aussi sans service worker (accès en http sur le réseau local). Si elle a changé,
// la page se recharge : tout de suite sur un écran calme, sinon au prochain changement d'écran (setTab), à la
// fermeture de la fiche, ou quand l'onglet passe en arrière-plan sur un écran calme. Jamais pendant une saisie.
// Nom distinct de checkUpdate (À propos) : deux déclarations du même nom, la seconde remplaçait la première.
async function checkReload() {
  UPDATE.last = Date.now();
  if (UPDATE.ready || !UPDATE.version) return;
  try {
    const r = await fetch("/api/health", { cache: "no-store" });
    const v = r.ok ? (await r.json()).version : null;
    if (v && v !== UPDATE.version) { UPDATE.ready = true; reloadIfQuiet(); }
  } catch (_) { /* serveur injoignable : on réessaiera */ }
}
// Écran calme : la grille des titres (son état est dans l'adresse : filtres, recherche, page), sans fiche, fenêtre,
// feuille de filtres ni champ en cours de saisie (la recherche exceptée).
function quietScreen() {
  const a = document.activeElement;
  return document.body.dataset.tab === "items" && $("#drawer").hidden && !document.querySelector("dialog[open]")
    && !document.body.classList.contains("sheet-open")
    && !(a instanceof HTMLElement && a.matches("input:not([type=search]), textarea, select, [contenteditable]"));
}
function reloadIfQuiet() {
  if (UPDATE.ready && quietScreen()) reloadForUpdate("items");
}
// Rechargement : la page rouvre ensuite le même écran (seule la grille garde son état dans l'adresse).
function reloadForUpdate(tab) {
  try { sessionStorage.setItem(AFTER_UPDATE, tab); } catch (_) { /* rien */ }
  location.reload();
}
document.addEventListener("visibilitychange", () => {
  if (document.hidden) reloadIfQuiet();
  else if (Date.now() - UPDATE.last > 5 * 60_000) checkReload();
});
setInterval(checkReload, 60 * 60_000);
{
  let tab = null;
  try { tab = sessionStorage.getItem(AFTER_UPDATE); sessionStorage.removeItem(AFTER_UPDATE); } catch (_) { /* rien */ }
  if (tab && tab !== "items" && hasPage(tab)) setTab(tab);
}

// Secours (Réglages › À propos) : efface les caches de Postero et son service worker, puis recharge. Les réglages
// gardés sur l'appareil (localStorage) restent.
$("#ab-clear").addEventListener("click", guard(async () => {
  if ("caches" in window) {
    const keys = await caches.keys();
    await Promise.all(keys.filter((k) => k.startsWith("postero-")).map((k) => caches.delete(k)));
  }
  if ("serviceWorker" in navigator) {
    for (const reg of await navigator.serviceWorker.getRegistrations()) await reg.unregister();
  }
  reloadForUpdate(document.body.dataset.tab || "items");
}));

// Lien d'évitement : va à la fiche ouverte, sinon à la première vignette, sinon au contenu de la page.
$(".skip").addEventListener("click", (e) => {
  e.preventDefault();
  const to = !$("#drawer").hidden ? $("#d-title") : !$("#tab-items").hidden && $("#grid .tile") || $("#contenu");
  to.focus();
  to.scrollIntoView({ block: "nearest" });
});

// --- accueil (maquette 2 du 22 décembre 2026) -------------------------------------------
// Tuiles groupées par thème : un nombre, une ligne de détail, parfois une courbe des 12 derniers mois ;
// chaque tuile ouvre la liste filtrée. Dessous : les affiches par statut et les dernières affiches posées.
// Les compteurs du menu (Films, Séries, Collections, À remplacer) viennent de la même réponse.
const SVGNS = "http://www.w3.org/2000/svg";
function spark(values) {
  const w = 120, h = 32, max = Math.max(...values), min = Math.min(...values), span = max - min || 1;
  const pts = values.map((v, i) => `${((i / Math.max(1, values.length - 1)) * w).toFixed(1)},${(h - 3 - ((v - min) / span) * (h - 6)).toFixed(1)}`);
  const svg = document.createElementNS(SVGNS, "svg");
  svg.setAttribute("viewBox", `0 0 ${w} ${h}`); svg.setAttribute("class", "spark"); svg.setAttribute("aria-hidden", "true");
  svg.setAttribute("preserveAspectRatio", "none");
  const line = document.createElementNS(SVGNS, "polyline");
  line.setAttribute("points", pts.join(" "));
  svg.append(line);
  return svg;
}
function homeTile({ label, n, text = "", detail = "", values = null, go, tone = "" }) {
  return el("button", { type: "button", class: "h-tile" + (tone ? " " + tone : ""), onclick: go },
    el("span", { class: "h-lbl" }, label),
    el("b", { class: "h-n" }, text || fmt(n)),
    detail ? el("span", { class: "h-det" }, detail) : "",
    values && values.some((v) => v !== values[0]) ? spark(values) : "");
}
function renderMenuCounts(h) {
  const total = (h.types.Movie || 0) + (h.types.Series || 0);
  $('#nav [data-list="lib"] .n').textContent = total ? fmt(total) : "";
  $('#nav [data-tab="collections"]').hidden = !h.types.BoxSet;
  $('#nav [data-tab="reco"]').hidden = !h.score;
  if ("tabbar" in h) { TB.pages = h.tabbar; TB.home = true; renderTabbar(); }
  // Tags : l'entrée n'apparaît qu'avec Radarr ou Sonarr ; le nombre est celui des titres sans aucun tag.
}
async function refreshMenuCounts() { renderMenuCounts(await api("/api/home")); }
// --- accueil personnalisable (maquette edit, décisions de Guillaume du 22 décembre 2026) --------------------------
// Groupes de tuiles renommables, tuiles déplaçables dans un groupe et d'un groupe à l'autre, deux tailles (normale,
// large), retrait, « Revenir au défaut ». La disposition est gardée par le serveur ; sans elle, celle par défaut.
// Les tuiles d'une fonction absente (Radarr et Sonarr, abonnements, filtre supprimé) n'apparaissent pas ; celles
// qui ne s'affichent qu'avec un nombre (À reposer, Badges à refaire…) sont cachées à zéro, sauf en modification.
const homeDefault = () => ({ groups: /** @type {[string, string[]][]} */ ([
  [L("Médiathèque"), ["movies", "series", "boxsets", "new"]],
  [L("Stockage"), ["size", "rec"]],
  [L("À faire"), ["todo", "repose", "badges", "missing"]],
  [L("Affiches"), ["posted", "cover", "ignored"]],
  [L("Tags"), ["notag", "delete", "arr"]],
  [L("Qualité"), ["score:avg"]],
  [L("Détails"), ["score:types", "score:reco", "score:low", "score:high", "status", "libs", "recent"]],
]).map(([name, ids]) => ({ name, tiles: ids.map((id) => (id === "recent" ? { id, w: 4 } : { id })) })) });
// Largeur d'une tuile en colonnes, sur une grille de 4 (retour du 28 décembre 2026 : « je veux pouvoir définir en
// largeur de 1/2/3/4 tuiles ») ; sans choix : 1 pour un chiffre, 2 pour une liste. Anciennes tailles : « l » large
// (2, toute la ligne pour une liste), « n » normale.
function hW(t, d) {
  if (t.w >= 1 && t.w <= 4) return t.w;
  const list = d?.kind === "list";
  return t.size === "l" ? (list ? 4 : 2) : (list ? 2 : 1);
}
const homeLayout = () => HOME.edit ? HOME.draft : (HOME.h?.layout || homeDefault());
// Catalogue : kind (num : chiffres, chart : graphiques, filter : mes filtres, list : listes), libellé, rendu
// (null : indisponible ; zero : nombre nul, caché hors modification).
// Évolutions des tuiles (retour du 28 décembre 2026 : « 7 j par défaut, et laisser le choix dans la personnalisation
// pour les tuiles qui en ont besoin ») : période gardée dans la disposition (days), 7 jours sans choix.
const H_PERIODS = /** @type {[number, string][]} */ ([[7, "7 jours"], [30, "30 jours"], [90, "3 mois"], [365, "12 mois"]]);
const hDays = (t) => (t && t.days) || 7;
const hPer = (days) => L((H_PERIODS.find(([v]) => v === days) || H_PERIODS[0])[1]);
/** Ajouts par jour (365 jours, aujourd'hui en dernier) et total actuel : nombre ajouté sur la période et courbe du total. */
function hEvo(daily, total, days) {
  const last = (daily || []).slice(-days), recent = last.reduce((a, b) => a + b, 0);
  let n = total - recent;
  return { recent, values: [n, ...last.map((x) => (n += x))] };
}
function homeTiles() {
  const h = HOME.h, st = h.status, posters = st.todo + st.redhead + st.done + st.ignored, dy = h.daily || {};
  const plus = (n, days) => nt(n, "+{n} en {p}", "+{n} en {p}", { p: hPer(days) });
  const cover = pct(st.done, posters - st.ignored);
  const evoTitles = (type, days) => hEvo(dy[type], h.types[type] || 0, days);
  /** @type {Record<string, {kind: string, label: string, render: (t?: any) => any, zero?: boolean, period?: boolean}>} */
  const T = {
    movies: { kind: "num", label: L("Films"), period: true, render: (t) => { const e = evoTitles("Movie", hDays(t));
      return homeTile({ label: L("Films"), n: h.types.Movie, detail: plus(e.recent, hDays(t)), values: e.values, go: () => goList("", "all", false, { type: "Movie" }) }); } },
    // Séries : épisodes ajoutés sur la période (fichiers vus par l'analyse), sinon le nombre de saisons
    series: { kind: "num", label: L("Séries"), period: true, render: (t) => {
      const days = hDays(t), eps = dy.episodes_total ? hEvo(dy.episodes, dy.episodes_total, days) : null, e = eps || evoTitles("Series", days);
      return homeTile({ label: L("Séries"), n: h.types.Series, values: e.values, go: () => goList("", "all", false, { type: "Series" }),
        detail: eps ? nt(eps.recent, "+{n} épisode en {p}", "+{n} épisodes en {p}", { p: hPer(days) }) : nt(h.types.Season, "{n} saison", "{n} saisons") }); } },
    boxsets: { kind: "num", label: L("Collections"), zero: !h.types.BoxSet, render: () => homeTile({ label: L("Collections"), n: h.types.BoxSet,
      go: () => setTab("collections") }) },
    new: { kind: "num", label: L("Nouveaux"), zero: !h.new, render: () => homeTile({ label: L("Nouveaux"), n: h.new,
      detail: nt(h.new_days, "ajoutés depuis {n} jour", "ajoutés depuis {n} jours"), go: () => goList("", "all", false, { new: true }) }) },
    size: { kind: "num", label: L("Taille totale"), render: () => homeTile({ label: L("Taille totale"), n: 0, text: size(h.size.size),
      detail: h.size.known < h.size.total ? L`taille connue pour ${fmt(h.size.known)} titres sur ${fmt(h.size.total)}` : nt(h.size.total, "{n} titre", "{n} titres"),
      go: () => setTab("stats") }) },
    rec: { kind: "num", label: L("Place récupérable"), render: () => h.rec ? homeTile({ label: L("Place récupérable"), n: 0, text: size(h.rec.size), tone: "accent",
      detail: nt(h.rec.n, "{n} titre", "{n} titres"), go: () => (SAVED.builtin[0] ? applySaved(SAVED.builtin[0]) : setTab("items")) }) : null },
    todo: { kind: "num", label: L("À remplacer"), render: () => homeTile({ label: L("À remplacer"), n: st.todo + st.redhead, tone: "accent",
      detail: st.redhead ? nt(st.redhead, "dont {n} importée", "dont {n} importées") : "", go: () => goList("", "todo") }) },
    repose: { kind: "num", label: L("À reposer"), zero: !h.repose, render: () => homeTile({ label: L("À reposer"), n: h.repose, tone: "warn",
      detail: L("Affiche remplacée par le serveur"), go: () => goList("", "all", false, { repose: true }) }) },
    badges: { kind: "num", label: L("Badges à refaire"), zero: !h.badges, render: () => homeTile({ label: L("Badges à refaire"), n: h.badges, tone: "warn",
      detail: L("La qualité du film a changé"), go: () => goList("", "all", false, { badges: true }) }) },
    missing: { kind: "num", label: L("Sans affiche"), zero: !h.missing, render: () => homeTile({ label: L("Sans affiche"), n: h.missing,
      detail: L`Aucune affiche dans ${SRV}`, go: () => goList("", "all", true) }) },
    posted: { kind: "num", label: L("Affiches posées"), period: true, render: (t) => { const e = hEvo(dy.posted, dy.posted_total || 0, hDays(t));
      return homeTile({ label: L("Affiches posées"), n: st.done, detail: plus(e.recent, hDays(t)), values: e.values, go: () => goList("", "done") }); } },
    cover: { kind: "num", label: L("Couverture"), render: () => homeTile({ label: L("Couverture"), n: cover, text: L`${cover} %`,
      detail: L("des titres à traiter ont leur affiche"), go: () => setTab("stats") }) },
    ignored: { kind: "num", label: L("Ignorés"), zero: !st.ignored, render: () => homeTile({ label: L("Ignorés"), n: st.ignored, go: () => goList("", "ignored") }) },
    notag: { kind: "num", label: L("Sans tag"), render: () => h.tags ? homeTile({ label: L("Sans tag"), n: h.tags.none.count,
      detail: h.tags.none.count ? L`${size(h.tags.none.size)} sur le disque` : L("Tous les titres ont un tag"), go: () => goList("", "all", false, { tag: NO_TAG }) }) : null },
    delete: { kind: "num", label: L("À supprimer"), render: () => h.tags?.delete ? homeTile({ label: L("À supprimer"), n: h.tags.delete.count, tone: "warn",
      detail: L`Tag delete · ${size(h.tags.delete.size)}`, go: () => goList("", "all", false, { tag: "delete" }) }) : null },
    arr: { kind: "num", label: L("Radarr et Sonarr"), render: () => h.tags ? homeTile({ label: L("Radarr et Sonarr"), n: h.tags.total.count,
      detail: L`Titres suivis · ${size(h.tags.total.size)}`, go: () => openTagSettings() }) : null },
    status: { kind: "list", label: L("Affiches par statut"), render: () => homeStatus(h) },
    libs: { kind: "list", label: L("Médiathèques"), render: () => el("section", { class: "h-card", "aria-labelledby": "h-lib" }, el("h3", { id: "h-lib" }, L("Médiathèques")),
      el("ul", { class: "h-libs" }, ...h.libraries.map((x) => el("li", {},
        el("button", { type: "button", class: "link", onclick: () => goList(x.name, "all") }, x.name), el("span", { class: "muted" }, fmt(x.count)))))) },
    recent: { kind: "list", label: L("Dernières affiches posées"), render: () => homeRecent(h) },
    "score:avg": { kind: "num", label: L("Score moyen"), render: () => h.score?.scored ? homeTile({ label: L("Score moyen"), n: h.score.avg,
      text: L`${h.score.avg} / 100`, go: () => setTab("stats") }) : null },  // sans le nombre de titres notés (retour du 28 décembre 2026)
    "score:types": { kind: "list", label: L("Score moyen par type"), render: () => h.score?.scored ? homeScoreTypes(h.score) : null },
    "score:reco": { kind: "list", label: L("À améliorer"), render: () => h.score?.scored ? homeScoreReco(h.score) : null },
    "score:low": { kind: "list", label: L("Plus bas scores"), render: () => h.score?.scored ? homeScoreList(L("Plus bas scores"), h.score.lowest, "low") : null },
    "score:high": { kind: "list", label: L("Plus hauts scores"), render: () => h.score?.scored ? homeScoreList(L("Plus hauts scores"), h.score.highest, "high") : null },
  };
  for (const [key, title, vocab] of ST_RINGS) {
    T["ring:" + key] = { kind: "chart", label: L(title), render: () => homeRing(key, title, vocab) };
  }
  for (const ev of ST_EVO) T["evo:" + ev.id] = { kind: "evo", label: L(ev.label), period: true, render: (t) => homeEvo(ev, hDays(t)) };
  for (const f of SAVED.list) {
    const c = HOME.filters[f.id];
    T["filter:" + f.id] = { kind: "filter", label: f.name, render: () => homeTile({ label: f.name, n: c ? c.n : 0, text: c ? "" : "…",
      detail: c?.size ? size(c.size) : "", go: () => applySaved(f) }) };
  }
  return T;
}
// Évolution (carte du 28 décembre 2026) : dernière valeur et courbe sur la période de la tuile (7 jours sans choix),
// tous les titres ; ouvre l'indicateur dans les Statistiques. Proposées dans « Ajouter », jamais par défaut.
function homeEvo(ev, days = 7) {
  const go = () => { ST.evo = ev.id; localStorage.setItem("postero.st-evo", ev.id); setTab("stats"); };
  if (!HOME.stats) return homeTile({ label: L(ev.label), n: 0, text: "…", go });
  if (ev.bars) {  // flux par jour (affiches posées) : somme et courbe des jours de la période
    const fl = HOME.stats.flows?.[ev.bars] || {}, now = new Date();
    const vals = Array.from({ length: days }, (_, i) => fl[stYmd(new Date(now.getFullYear(), now.getMonth(), now.getDate() - (days - 1 - i)))] || 0);
    return homeTile({ label: L(ev.label), n: vals.reduce((a, b) => a + b, 0), values: vals, go });
  }
  const s = stEvoSum(HOME.stats, ev, "n", Date.now() / 1000 - days * 86400, days);
  return homeTile({ label: L(ev.label), n: 0, text: s.text, values: s.values, go });
}
// Tuiles du score de qualité : chaque ligne ouvre la Médiathèque filtrée ou la fiche du titre.
function homeScoreTypes(sc) {
  const row = (label, n, type) => n == null ? "" : el("li", {}, el("button", { type: "button", class: "link", onclick: () => goList("", "all", false, { type }) }, label),
    scorePill(n));
  return el("section", { class: "h-card", "aria-labelledby": "h-sct" }, el("h3", { id: "h-sct" }, L("Score moyen par type")),
    el("ul", { class: "h-libs" }, row(L("Films"), sc.movies, "Movie"), row(L("Séries"), sc.series, "Series")));
}
function homeScoreReco(sc) {
  const rows = Object.entries(sc.reco).filter(([, n]) => n);
  return el("section", { class: "h-card", "aria-labelledby": "h-scr" }, el("h3", { id: "h-scr" }, L("À améliorer"),
    " ", el("span", { class: "muted" }, nt(sc.to_improve, "{n} titre", "{n} titres"))),
    rows.length ? el("ul", { class: "h-libs" }, ...rows.map(([k, n]) => el("li", {},
      el("button", { type: "button", class: "link", onclick: () => rcOpen(k) }, RECO_NAMES[k] || k),
      el("span", { class: "muted" }, fmt(n))))) : el("p", { class: "muted" }, L("Aucune recommandation.")));
}
function homeScoreList(title, rows, id) {
  return el("section", { class: "h-card", "aria-labelledby": "h-sc-" + id }, el("h3", { id: "h-sc-" + id }, title),
    el("ul", { class: "h-libs" }, ...rows.map((r) => el("li", {},
      el("button", { type: "button", class: "link", onclick: () => openMedia(r.id) }, el("span", {}, r.name, r.year ? el("span", { class: "muted" }, ` ${r.year}`) : "")),
      scorePill(r.score)))));
}
function homeStatus(h) {
  const st = h.status, posters = st.todo + st.redhead + st.done + st.ignored;
  // Affiches par statut : une barre segmentée, sa légende donne les nombres (la couleur n'est jamais seule).
  const parts = [["todo", L("À traiter"), st.todo], ["redhead", L("Importée"), st.redhead], ["done", L("Remplacés"), st.done], ["ignored", L("Ignorés"), st.ignored]]
    .filter(([, , n]) => n);
  const bar = el("div", { class: "h-bar", role: "img", "aria-label": parts.map(([, l, n]) => `${l} ${fmt(n)}`).join(", ") },
    ...parts.map(([k, l, n]) => el("i", { class: "st-" + k, style: `flex:${n}`, title: `${l} : ${fmt(n)}` })));
  const legend = el("ul", { class: "h-legend" }, ...parts.map(([k, l, n]) =>
    el("li", {}, el("button", { type: "button", class: "link", onclick: () => goList("", k) },
      el("span", { class: "dot st-" + k, "aria-hidden": "true" }), l, " ", el("b", {}, fmt(n)), el("span", { class: "muted" }, ` · ${pct(n, posters)} %`)))));
  return el("section", { class: "h-card", "aria-labelledby": "h-st" }, el("h3", { id: "h-st" }, L("Affiches par statut")), bar, legend);
}
function homeRecent(h) {
  const recent = h.recent.length ? el("ul", { class: "h-recent" }, ...h.recent.map((r) => el("li", {},
    el("button", { type: "button", onclick: () => openMedia(r.item_id) },
      el("img", { src: `/api/history/${r.id}/thumb/after`, alt: "", loading: "lazy", onerror: (e) => e.target.replaceWith(el("span", { class: "noimg" })) }),
      el("span", { class: "t" }, r.name), el("span", { class: "muted" }, whenShort(r.ts))))))
    : el("p", { class: "muted" }, L("Aucune affiche posée pour l'instant."));
  return el("section", { class: "h-card", "aria-labelledby": "h-rec" }, el("h3", { id: "h-rec" }, L("Dernières affiches posées")), recent);
}
// Anneau des Statistiques (tous les titres, par taille) : un clic ouvre les Statistiques.
function homeRing(key, title, vocab) {
  const o = HOME.stats, list = o?.rings?.[key] || [];
  if (!o) return homeTile({ label: L(title), n: 0, text: "…", go: () => setTab("stats") });
  if (!list.length || list.every((s) => s.key === "?" || s.key === "none")) return null;
  const keep = ST.f;
  ST.f = {};
  const slices = stSlices(list, key === "library" ? o.libraries : vocab, ST_ORDINAL.has(key));
  const svg = /** @type {Element} */ (donut(slices, L(title), key).cloneNode(true));  // sans les clics des Statistiques
  ST.f = keep;
  svg.setAttribute("aria-hidden", "true"); svg.removeAttribute("role");
  return el("button", { type: "button", class: "h-tile h-ring", onclick: () => setTab("stats") }, el("span", { class: "h-lbl" }, L(title)),
    el("span", { class: "h-ring-b" }, svg, el("ul", { class: "h-ring-l" }, ...slices.slice(0, 4).map((s) => el("li", {},
      el("i", { style: `background:${s.color}`, "aria-hidden": "true" }), el("span", {}, stLabel(s.key, key)), el("b", {}, pctTxt(s.pct)))))));
}
async function loadHome() {
  pageSkel($("#home-groups"), 6, "ux-sk-tiles");
  const h = await api("/api/home");
  renderMenuCounts(h);
  HOME.h = h;
  $("#home-sub").textContent = h.last_scan ? L`Dernier scan ${lowerDay(ago(h.last_scan))}` : L("Aucun scan pour l'instant");
  renderHome();
  homeData();
}
// Données des tuiles qui en demandent plus : anneaux (une lecture des Statistiques), mes filtres (nombre, taille).
async function homeData() {
  const ids = homeLayout().groups.flatMap((g) => g.tiles.map((t) => t.id));
  const jobs = [];
  if (ids.some((id) => id.startsWith("ring:") || id.startsWith("evo:")) || (HOME.edit && HOME.addOpen)) {
    jobs.push(api("/api/stats?kind=all&by=count&filters=%7B%7D").then((o) => { HOME.stats = o; }));
  }
  for (const f of SAVED.list) {
    if (!ids.includes("filter:" + f.id) && !(HOME.edit && HOME.addOpen)) continue;
    const q = new URLSearchParams(f.query);
    q.set("limit", "1");
    jobs.push(api("/api/items?" + q).then((d) => { HOME.filters[f.id] = { n: d.total, size: d.size || 0 }; }));
  }
  if (!jobs.length) return;
  await Promise.allSettled(jobs);
  if (document.body.dataset.tab === "home") renderHome();
}
function renderHome() {
  if (!HOME.h) return;
  const T = homeTiles(), layout = homeLayout(), edit = HOME.edit, rows = edit && matchMedia("(max-width:600px)").matches;
  $("#tab-home").classList.toggle("home-edit", edit);
  $("#home-title").textContent = edit ? L("Modifier l'accueil") : L("Accueil");
  $("#home-act").replaceChildren(...(edit ? [
    el("button", { type: "button", id: "home-add-btn", onclick: () => homeAddPanel(true) }, L("Ajouter une tuile")),
    el("button", { type: "button", id: "home-cancel", onclick: () => homeEdit(false) }, L("Annuler")),
    el("button", { type: "button", class: "primary", onclick: guard(homeSave) }, L("Terminer")),
  ] : [el("button", { type: "button", onclick: () => homeEdit(true) }, L("Modifier"))]));
  $("#home-sub").hidden = edit;
  const groups = layout.groups.map((g, gi) => {
    const tiles = g.tiles.flatMap((t, ti) => {
      const d = T[t.id];
      if (!d) return [];
      if (!edit) {
        if (d.zero) return [];
        const node = d.render(t);
        if (!node) return [];
        node.classList.add("h-w" + hW(t, d));
        return [node];
      }
      const node = d.render(t);
      if (!node) return [];
      return [homeEdTile(d, t, gi, ti, node, rows)];
    });
    if (!edit && !tiles.length) return "";
    const head = edit ? homeGroupHead(g, gi) : g.name ? el("h3", {}, g.name) : "";
    const sec = (h, list, cls = "") => el("section", { class: "h-group" + cls, "data-g": String(gi), "aria-label": g.name || L("Sans titre") }, h,
      el("div", { class: "h-tiles" + (rows ? " h-rows" : "") }, ...list));
    // Chaque groupe : une grille de 4 colonnes, la même en modification et à l'affichage (retour du 28 décembre 2026 :
    // « les tailles ne sont pas claires et pas respectées »).
    return sec(head, tiles);
  });
  $("#home-groups").replaceChildren(...groups, edit ? el("div", { class: "h-ed-foot" },
    el("button", { type: "button", class: "h-add-tile", onclick: () => homeAddPanel(true) }, "+ " + L("Ajouter une tuile")),
    el("button", { type: "button", onclick: () => { HOME.draft.groups.push({ name: L("Nouveau groupe"), tiles: [] }); renderHome(); } }, L("Ajouter un groupe")),
    el("button", { type: "button", onclick: () => { HOME.draft = homeDefault(); HOME.reset = true; renderHome(); } }, L("Revenir au défaut"))) : "");
  if (HOME.addOpen) homeAddPanel(true, false);
}
// Statistiques : tuiles de valeurs (retour du 23/12, choix « réduites et filtrées ») : seulement ce que les graphiques
// ne montrent pas, calculées sur les titres retenus (type et filtres). Un clic filtre la page quand un filtre existe,
// sinon ouvre la Médiathèque avec les mêmes filtres.
function renderStatsTiles(o) {
  const t = o.tiles, box = $("#st-home");
  if (!t) { box.replaceChildren(); return; }
  const kind = (k) => () => { ST.kind = k; pageGuard("tab-stats", loadStats)(); };
  const tiles = [
    ST.kind !== "Series" && t.types.Movie ? homeTile({ label: L("Films"), n: t.types.Movie, go: kind("Movie") }) : "",
    ST.kind !== "Movie" && t.types.Series ? homeTile({ label: L("Séries"), n: t.types.Series, go: kind("Series") }) : "",
    t.size.known ? homeTile({ label: L("Taille totale"), n: 0, text: size(t.size.size),
      detail: t.size.known < t.size.total ? L`taille connue pour ${fmt(t.size.known)} titres sur ${fmt(t.size.total)}` : nt(t.size.total, "{n} titre", "{n} titres"),
      go: () => stGoList() }) : "",
    t.rec ? homeTile({ label: L("Place récupérable"), n: 0, text: size(t.rec.size), tone: "accent", detail: nt(t.rec.n, "{n} titre", "{n} titres"),
      go: () => stGoList("all", false, { plat: ST.f.platform ? undefined : t.rec.plat, notag: t.rec.notag }) }) : "",
    homeTile({ label: L("À remplacer"), n: t.todo, tone: "accent", go: () => stGoList("todo") }),
    t.missing ? homeTile({ label: L("Sans affiche"), n: t.missing, detail: L`Aucune affiche dans ${SRV}`, go: () => stGoList("all", true) }) : "",
    t.notag ? homeTile({ label: L("Sans tag"), n: t.notag.count, detail: t.notag.count ? L`${size(t.notag.size)} sur le disque` : "",
      go: () => stToggle("tag", NO_TAG) }) : "",
    t.score ? homeTile({ label: L("Score moyen"), n: t.score.avg, text: L`${t.score.avg} / 100`,
      detail: t.score.scored < t.score.total ? L`${fmt(t.score.scored)} titres notés sur ${fmt(t.score.total)}` : nt(t.score.scored, "{n} titre noté", "{n} titres notés"),
      go: () => stGoList() }) : ""].filter(Boolean);
  const g = el("div", { class: "h-tiles st-tiles" }, ...tiles);
  box.replaceChildren(g);
  ST_RO.disconnect();
  ST_RO.observe(g);
  stTilesCols(g);
}
// Tuiles des Statistiques (choix B du 27 décembre 2026) : autant par ligne que la largeur le permet (150 px au moins),
// puis des lignes égales (8 tuiles : 8, ou 4 + 4, plutôt que 7 + 1 ou 5 + 3)
const ST_RO = new ResizeObserver((es) => es.forEach((e) => stTilesCols(/** @type {HTMLElement} */ (e.target))));
function stTilesCols(/** @type {HTMLElement} */ g) {
  const n = g.children.length, w = g.clientWidth;
  if (!n || !w) return;
  const fit = Math.max(1, Math.floor((w + 12) / (150 + 12))), rows = Math.ceil(n / Math.min(n, fit));
  const cols = String(Math.ceil(n / rows));
  if (g.style.getPropertyValue("--st-cols") !== cols) g.style.setProperty("--st-cols", cols);
}
// Tuile en modification : poignée (glisser, ou flèches du clavier), taille N / L, retrait. Sur téléphone, une ligne.
function homeEdTile(d, t, gi, ti, node, rows) {
  const handle = el("button", { type: "button", class: "h-handle", "aria-label": L`Déplacer ${d.label}`, title: L`Déplacer ${d.label}`,
    onpointerdown: (e) => homeDrag(e), onkeydown: (e) => homeKey(e, gi, ti) });
  handle.append(svgShapes([6, 12, 18].flatMap((cy) => [9, 15].map((cx) => /** @type {[string, Record<string, number>]} */ (["circle", { cx, cy, r: 1.6 }])))));
  const w = hW(t, d);
  const sizes = el("span", { class: "seg h-size", role: "group", "aria-label": L`Largeur de ${d.label}` },
    ...[1, 2, 3, 4].map((v) => { const name = nt(v, "{n} tuile de large", "{n} tuiles de large");
      return el("button", { type: "button", "aria-pressed": String(w === v), "aria-label": name, title: name,
        onclick: () => { t.w = v; delete t.size; renderHome(); } }, String(v)); }));
  // Période de l'évolution, pour les tuiles qui en ont une (7 jours sans choix : rien n'est gardé)
  const per = d.period ? el("select", { class: "h-per", "aria-label": L`Période de ${d.label}`, title: L`Période de ${d.label}`,
    onchange: (e) => { const v = Number(e.target.value); if (v === 7) delete t.days; else t.days = v; renderHome(); } },
    ...H_PERIODS.map(([v, txt]) => el("option", { value: String(v), selected: hDays(t) === v }, L(txt)))) : "";
  const rm = el("button", { type: "button", class: "h-rm", "aria-label": L`Retirer ${d.label}`, title: L`Retirer ${d.label}`,
    onclick: () => { HOME.draft.groups[gi].tiles.splice(ti, 1); renderHome(); $("#home-groups .h-handle")?.focus(); } }, "×");
  node.setAttribute("inert", "");
  node.classList.add("h-inner");
  const value = node.querySelector(".h-n")?.textContent || "";
  return el("div", { class: "h-ed h-w" + w + (rows ? " h-row" : ""), "data-id": t.id },
    ...(rows ? [handle, el("span", { class: "h-row-l" }, d.label), per || el("span", { class: "h-row-v" }, value), sizes, rm]
      : [node, el("span", { class: "h-ed-bar" }, handle, per, sizes, rm)]));
}
function homeGroupHead(g, gi) {
  const name = el("button", { type: "button", class: "h-gname", title: L("Renommer le groupe"), onclick: (e) => {
    const input = el("input", { value: g.name, maxlength: "40", "aria-label": L("Nom du groupe"), class: "h-gname-in" });
    const done = () => { g.name = input.value.trim(); renderHome(); };
    input.addEventListener("keydown", (ev) => { if (ev.key === "Enter") { ev.preventDefault(); done(); } if (ev.key === "Escape") renderHome(); });
    input.addEventListener("blur", done);
    e.currentTarget.replaceWith(input);
    input.focus(); input.select();
  } }, g.name || L("Sans titre"), el("span", { class: "h-pen", "aria-hidden": "true" }, " ✎"));
  // Tout groupe se retire, avec ses tuiles (retour du 28 décembre 2026 : « je dois pouvoir tous les supprimer ») ;
  // elles reviennent dans « Ajouter une tuile ».
  return el("div", { class: "h-ghead" }, name, el("button", { type: "button", class: "link", onclick: () => { HOME.draft.groups.splice(gi, 1); renderHome(); } },
    L("Retirer le groupe")));
}
// Ordre lu dans la page après un glisser : les tuiles absentes de la page (indisponibles) restent en fin de groupe.
function homeFromDom() {
  const old = HOME.draft.groups, byId = new Map(old.flatMap((g) => g.tiles.map((t) => [t.id, t])));
  const shown = new Set();
  const groups = [...document.querySelectorAll("#home-groups .h-group")].map((sec) => {
    const g = old[Number(/** @type {HTMLElement} */ (sec).dataset.g)];
    const tiles = [...sec.querySelectorAll(".h-ed")].map((x) => { const id = /** @type {HTMLElement} */ (x).dataset.id; shown.add(id); return byId.get(id); });
    return { name: g.name, tiles, old: g.tiles };
  });
  HOME.draft.groups = groups.map((g) => ({ name: g.name, tiles: [...g.tiles, ...g.old.filter((t) => !shown.has(t.id))] }));
}
// Glisser par la poignée (souris ou doigt) : la tuile suit le pointeur et prend sa place à la volée.
function homeDrag(e) {
  if (e.button > 0) return;
  e.preventDefault();
  const src = e.currentTarget.closest(".h-ed");
  src.classList.add("dragging");
  const move = (ev) => {
    const under = document.elementFromPoint(ev.clientX, ev.clientY);
    const over = under?.closest(".h-ed");
    if (over && over !== src) {
      const r = over.getBoundingClientRect(), list = over.parentNode;
      const after = over.classList.contains("h-row") ? ev.clientY > r.top + r.height / 2 : ev.clientX > r.left + r.width / 2;
      list.insertBefore(src, after ? over.nextSibling : over);
    } else if (!over) {
      const tiles = under?.closest(".h-group")?.querySelector(".h-tiles");
      if (tiles && src.parentNode !== tiles) tiles.append(src);
    }
  };
  const up = () => {
    document.removeEventListener("pointermove", move);
    src.classList.remove("dragging");
    homeFromDom();
    renderHome();
    /** @type {HTMLElement} */ ($(`#home-groups .h-ed[data-id="${src.dataset.id}"] .h-handle`))?.focus();
  };
  document.addEventListener("pointermove", move);
  document.addEventListener("pointerup", up, { once: true });
}
// Clavier : flèches haut et gauche avancent la tuile, bas et droite la reculent, d'un groupe à l'autre aux bords.
function homeKey(e, gi, ti) {
  const back = e.key === "ArrowUp" || e.key === "ArrowLeft", fwd = e.key === "ArrowDown" || e.key === "ArrowRight";
  if (!back && !fwd) return;
  e.preventDefault();
  const gs = HOME.draft.groups, [t] = gs[gi].tiles.splice(ti, 1);
  let g = gi, i = ti + (fwd ? 1 : -1);
  if (i < 0 && gi > 0) { g = gi - 1; i = gs[g].tiles.length; }
  else if (i > gs[gi].tiles.length && gi < gs.length - 1) { g = gi + 1; i = 0; }
  i = Math.max(0, Math.min(i, gs[g].tiles.length));
  gs[g].tiles.splice(i, 0, t);
  renderHome();
  /** @type {HTMLElement} */ ($(`#home-groups .h-ed[data-id="${t.id}"] .h-handle`))?.focus();
  $("#home-live").textContent = L`${homeTiles()[t.id]?.label || t.id} : place ${i + 1} sur ${gs[g].tiles.length}, groupe ${gs[g].name || L("Sans titre")}`;
}
function homeEdit(on) {
  HOME.draft = on ? JSON.parse(JSON.stringify(HOME.h.layout || homeDefault())) : null;
  HOME.edit = on;
  HOME.reset = false;
  HOME.addOpen = false;
  $("#home-add").hidden = true;
  renderHome();
  if (on) homeData();
  $("#home-act button")?.focus();
}
async function homeSave() {
  const r = HOME.reset && JSON.stringify(HOME.draft) === JSON.stringify(homeDefault())
    ? await api("/api/home/layout", { method: "DELETE" })
    : await api("/api/home/layout", { method: "PUT", json: { groups: HOME.draft.groups } });
  HOME.h.layout = r.layout;
  homeEdit(false);
  toast(L("Accueil enregistré"), true);
}
// Panneau « Ajouter une tuile » : les tuiles absentes de l'accueil, par sorte, avec une recherche. Une tuile
// ajoutée va à la fin du dernier groupe.
function homeAddPanel(open, focus = true) {
  const box = $("#home-add");
  if (!open) {
    HOME.addOpen = false; box.hidden = true;
    /** @type {HTMLElement} */ ([...document.querySelectorAll("#home-add-btn, .h-add-tile")].find((b) => /** @type {HTMLElement} */ (b).offsetParent))?.focus();
    return;
  }
  const first = !HOME.addOpen;
  HOME.addOpen = true;
  if (first) homeData();
  const T = homeTiles(), have = new Set(HOME.draft.groups.flatMap((g) => g.tiles.map((t) => t.id)));
  const q = HOME.q.trim().toLocaleLowerCase(LOCALE);
  const kinds = [["num", L("Chiffres")], ["chart", L("Graphiques")], ["evo", L("Évolution")], ["filter", L("Mes filtres")], ["list", L("Listes")]];
  const add = (id) => {
    if (!HOME.draft.groups.length) HOME.draft.groups.push({ name: "", tiles: [] });
    HOME.draft.groups[HOME.draft.groups.length - 1].tiles.push(id === "recent" ? { id, w: 4 } : { id });
    renderHome();
    $("#home-add-q").focus();
  };
  const sections = kinds.map(([k, title]) => {
    const items = Object.entries(T).filter(([id, d]) => d.kind === k && !have.has(id) && d.render() !== null
      && (!q || d.label.toLocaleLowerCase(LOCALE).includes(q)));
    return items.length ? el("section", { class: "ha-sec" }, el("h4", {}, title), el("ul", {}, ...items.map(([id, d]) => el("li", {},
      el("button", { type: "button", class: "ha-item", onclick: () => add(id) }, el("span", {}, d.label), el("span", { class: "ha-plus", "aria-hidden": "true" }, "+"),
        el("span", { class: "sr-only" }, L(" : ajouter"))))))) : "";
  }).filter(Boolean);
  const search = $("#home-add-q");
  box.hidden = false;
  $("#home-add-list").replaceChildren(...(sections.length ? sections : [el("p", { class: "muted" }, q ? L("Aucune tuile pour cette recherche.") : L("Toutes les tuiles sont sur l'accueil."))]));
  if (first && focus) search.focus();
}
$("#home-add-q").addEventListener("input", (e) => { HOME.q = e.target.value; homeAddPanel(true, false); });
$("#home-add-close").addEventListener("click", () => homeAddPanel(false));
$("#home-add").addEventListener("keydown", (e) => { if (e.key === "Escape") homeAddPanel(false); });
if (document.body.dataset.tab !== "home") refreshMenuCounts().catch(() => {});  // sinon l'accueil les lit

// --- fiche d'un média (maquette 3 du 22 décembre 2026) --------------------------------------
// Tout sur une page : bandeau, affiche, titre, qualité, statut, puis Fichier, Affiche (et saisons) et Historique.
// « Changer l'affiche » ouvre l'éditeur ; le fermer ramène à la fiche (entrée d'historique « media »).
const MF = { id: null, d: /** @type {any} */ (null), opener: null, nav: false, path: "", open: /** @type {Set<string>} */ (new Set()),
  parts: /** @type {any} */ (null), seq: 0 };  // seq : la dernière fiche demandée (une réponse plus ancienne est ignorée)
const mfDur = (sec) => { const mn = Math.round(sec / 60); return mn >= 60 ? L`${Math.floor(mn / 60)} h ${String(mn % 60).padStart(2, "0")}` : L`${mn} min`; };
const mfRate = (b) => (b / 1e6).toLocaleString(LOCALE, { maximumFractionDigits: 1 }) + L(" Mb/s");
const mfLangs = (codes) => (codes || []).map(audioLang).join(", ");
const mfSeason = (n) => n == null ? L("Autres fichiers") : n === 0 ? L("Spéciaux") : L`Saison ${n}`;
// Autres valeurs d'une série : « 4K · 10 ép. » (puces), « 4K : saison 3 » quand elles tiennent dans une saison (tuiles).
function mfOther(d, key) {
  const o = d.media?.summary?.[key + "_other"] || [];
  return o.map(([v, n]) => {
    const ss = (d.media.seasons || []).filter((x) => x[key] === v);
    const hdr = key === "res" && ss.length === 1 && ss[0].hdr && ss[0].hdr !== "SDR" ? " " + ss[0].hdr : "";
    const lab = v + hdr;
    return d.type === "Series" && ss.length === 1 && ss[0].count === n && ss[0].season != null ? L`${lab} : saison ${ss[0].season}` : `${lab} · ${nt(n, "{n} ép.", "{n} ép.")}`;
  });
}
function mfChips(d) {
  const sm = d.media?.summary;
  if (!sm) return quality(d).map((k) => el("span", { class: "chip" }, ({ DV: "Dolby Vision", ATMOS: "Atmos" })[k] || k));
  const ch = (t, c = "") => el("span", { class: "chip " + c }, t);
  const ep = (k) => (sm[k + "_other"] || []).map(([v, n]) => ch(`${v} · ${nt(n, "{n} ép.", "{n} ép.")}`));
  return [sm.res ? ch(sm.res, "acc") : "", ...ep("res"), sm.hdr && sm.hdr !== "SDR" ? ch(sm.hdr) : "",
    ...(sm.hdr_other || []).filter(([v]) => v !== "SDR").map(([v, n]) => ch(`${v} · ${nt(n, "{n} ép.", "{n} ép.")}`)),
    sm.vcodec ? ch(sm.vcodec) : "", sm.acodec ? ch(sm.acodec) : "", sm.version ? ch(sm.version) : "",
    sm.over ? ch(d.type === "Series" ? nt(sm.over, "{n} trop gros", "{n} trop gros") : L("Trop gros"), "warn")
      : sm.judged ? ch(L("Dans la cible"), "ok") : ""];
}
function mfTiles(d) {
  const sm = d.media?.summary, box = $("#mf-tiles"), series = d.type === "Series";
  box.hidden = !sm;
  if (!sm) return box.replaceChildren();
  const tile = (k, v, sub, cls = "") => el("div", { class: "mf-tile" }, el("small", {}, k), el("b", { class: cls }, v || "—"), sub ? el("span", {}, sub) : "");
  const rate = sm.bitrate?.length ? (sm.bitrate[0] === sm.bitrate[1] || !series ? mfRate(sm.bitrate[1]) : L`${mfRate(sm.bitrate[0])} à ${mfRate(sm.bitrate[1])}`) : "";
  const fitSub = sm.over ? L`+${size(sm.excess)}` : !series && d.media.files[0]?.target ? L`cible ${size(d.media.files[0].target)}` : "";
  box.replaceChildren(
    tile(L("Résolution"), sm.res, [series && sm.hdr === "SDR" ? "" : sm.hdr, ...mfOther(d, "res")].filter(Boolean).join(" · ")),
    tile(L("Vidéo"), sm.vcodec, [rate, ...mfOther(d, "vcodec")].filter(Boolean).join(" · ")),
    tile(L("Audio"), sm.acodec, mfOther(d, "acodec").join(" · ")),
    tile(L("Langues"), sm.version ? stLabel(sm.version) : "", mfLangs(sm.langs)),
    tile(L("Sous-titres"), sm.subs.length ? sm.subs.map((c) => c.toUpperCase()).join(", ") : sm.from_server ? "" : L("Aucun"), mfLangs(sm.subs)),
    // « 15 / 28 » : fichiers présents sur épisodes connus de Sonarr, sans les spéciaux (retour du 1er janvier 2027)
    series ? tile(L("Épisodes"), (() => { const c = mfCount(MF.parts?.episodes && MF.id === d.id ? MF.parts : null, null); return c ? `${fmt(c[0])} / ${fmt(c[1])}` : fmt(d.media.files.length); })(),
      sm.duration ? mfDur(sm.duration) : "")
      : tile(L("Durée"), sm.duration ? mfDur(sm.duration) : ""),
    tile(L("Taille"), sm.size ? size(sm.size) : "", d.media.files.length > 1 ? nt(d.media.files.length, "{n} fichier", "{n} fichiers") : ""),
    tile(L("Taille attendue"), sm.over ? (series ? nt(sm.over, "{n} trop gros", "{n} trop gros") : L("Trop gros")) : sm.judged ? L("Dans la cible") : L("Non réglée"),
      fitSub, sm.over ? "warn" : sm.judged ? "ok" : "muted"));
}
// Score de qualité (règles de MyMediaLibrary) : le total, une barre par partie (vidéo, audio, langues, taille),
// les saisons d'une série et les recommandations du titre.
const SCORE_PARTS = /** @type {[string, string, string[]][]} */ ([["video", "Vidéo", ["res", "vcodec", "hdr"]], ["audio", "Audio", ["acodec", "ch"]],
  ["languages", "Langues", ["langs"]], ["size", "Taille", ["size"]]]);
const pts = (v) => (Math.round(v * 10) / 10).toLocaleString(LOCALE);
function mfScore(d) {
  const sc = d.score, box = $("#mf-score");
  box.hidden = !sc;
  if (!sc) return $("#mf-score-b").replaceChildren();
  // Anneau du total et tuiles des parties (maquettes du 27 décembre 2026) : sur ordinateur l'anneau puis les quatre
  // tuiles en ligne, avec leur détail ; sur téléphone le total dans un petit cercle en haut à droite et les tuiles
  // sans détail, deux par ligne. La barre d'une tuile est verte quand la partie a tous ses points.
  const ring = (cls, inner) => el("span", { class: cls + " lv" + sc.level, role: "img", "aria-label": L`Score de qualité : ${sc.score} sur 100` },
    svgRing(sc.score), ...inner);
  const part = ([k, name, subs]) => {
    const [v, max] = sc.parts[k], r = max ? v / max : 0;
    // Détail avec les valeurs (retour du 28 décembre 2026) : « 1080p 20 · H.264 10 · SDR 0 », téléphone compris
    const det = subs.flatMap((s, j) => [j ? " · " : "", el("b", {}, scVal(sc.keys?.[s] ?? "unknown")), " " + pts(sc.detail[s])]);
    return el("li", { class: r >= 0.999 ? "full" : r < 0.55 ? "low" : "" }, el("span", { class: "qt-n" }, L(name)),
      el("b", { class: "qt-v" }, pts(v), el("span", {}, L` / ${max}`)), el("small", { class: "qt-d" }, ...det),
      el("span", { class: "qt-bar", "aria-hidden": "true" }, el("i", { style: `width:${Math.round(r * 100)}%` })));
  };
  $("#mf-score-b").replaceChildren(
    ring("qs-mini", [el("b", { "aria-hidden": "true" }, String(sc.score))]),
    el("div", { class: "qs-top" }, ring("qs-ring", [el("b", { "aria-hidden": "true" }, String(sc.score)), el("small", { "aria-hidden": "true" }, L(" / 100"))]),
      el("ul", { class: "qs-tiles" }, ...SCORE_PARTS.map(part))),
    mfSeasonScores(d),
    el("div", { class: "qs-side" },
      sc.recs.length ? el("ul", { class: "qs-recs", "aria-label": L("Recommandations") }, ...sc.recs.map((r) => mfReco(d, r, true)))
        : el("p", { class: "muted" }, L("Aucune recommandation.")),
      (sc.ignored || []).length ? el("details", { class: "qs-ign" }, el("summary", {}, nt(sc.ignored.length, "{n} recommandation ignorée", "{n} recommandations ignorées")),
        el("ul", { class: "qs-recs" }, ...sc.ignored.map((r) => mfReco(d, r, false)))) : ""));
}
// Cercle de progression (anneau du score) : le remplissage suit le score sur 100
const svgRing = (v) => {
  const NS = "http://www.w3.org/2000/svg", svg = document.createElementNS(NS, "svg");
  svg.setAttribute("viewBox", "0 0 36 36"); svg.setAttribute("aria-hidden", "true");
  for (const [cls, dash] of [["tr", ""], ["fg", `${Math.max(0, Math.min(100, v))} 100`]]) {
    const c = document.createElementNS(NS, "circle");
    for (const [k, x] of Object.entries({ cx: "18", cy: "18", r: "15", class: cls, pathLength: "100" })) c.setAttribute(k, x);
    if (dash) c.setAttribute("stroke-dasharray", dash);
    svg.append(c);
  }
  return svg;
};
// « Je suis au courant, j'ignore » (retour du 23/12) : la recommandation sort des comptes, se reprend ici ou dans
// Recommandations › Ignorées.
function mfReco(d, r, on) {
  const go = guard(async () => {
    await api("/api/recommendations/ignore", { json: { id: d.id, rule: r.rule, on } });
    const fresh = await api("/api/items/" + d.id);
    d.score = fresh.score; mfScore(d);
    if (!$("#tab-reco").hidden) pageGuard("tab-reco", rcShow)();  // la page Recommandations derrière la fiche suit
  });
  // « Ignorer » en œil barré, « Reprendre » en œil ouvert, sans texte (retours du 27 décembre 2026)
  return el("li", {}, el("span", { class: "chip" }, RECO_NAMES[r.type] || r.type), el("span", { class: "rc-tx" }, r.text),
    on ? icAct(L("Ignorer"), IC.eyeOff, go, { cls: "rc-x", attrs: { "aria-label": L("Ignorer") + " : " + r.text, title: L("Ignorer") } })
      : icAct(L("Reprendre"), IC.eye, go, { cls: "rc-x rc-back", attrs: { "aria-label": L("Reprendre") + " : " + r.text, title: L("Reprendre") } }));
}
// Score par saison (maquette D du 23 décembre 2026) : barres ou colonnes au choix (gardé sur l'appareil), la saison la
// plus faible signalée ; le détail de chaque saison (parties du score) est dans « Saisons et épisodes ».
const SC_VIEWS = [["bars", "Barres", "M4 6h12M4 12h16M4 18h9"], ["cols", "Colonnes", "M6 20v-8M12 20V5M18 20v-9"]];
const scTech = (s) => [s.res, s.vcodec, s.ch, s.version ? stLabel(s.version) : ""].filter(Boolean).join(" · ");
function mfSeasonScores(d) {
  const sc = d.score, ss = sc.seasons.filter((s) => s.season != null);
  if (ss.length < 2) return "";
  const view = localStorage.getItem("postero.scview") === "cols" ? "cols" : "bars";
  const min = Math.min(...ss.map((s) => s.score)), max = Math.max(...ss.map((s) => s.score));
  const low = min < max ? ss.find((s) => s.score === min) : null;
  const sw = el("span", { class: "qs-vsw", role: "group", "aria-label": L("Vue") }, ...SC_VIEWS.map(([k, t, ic]) =>
    el("button", { type: "button", "aria-pressed": String(view === k), "aria-label": L(t), title: L(t),
      onclick: () => { localStorage.setItem("postero.scview", k); mfScore(d); } }, svgIcon(ic))));
  const body = view === "bars"
    ? el("ul", { class: "qs-sbars" }, ...ss.map((s) => el("li", { class: "lv" + scoreLevel(s.score) + (s === low ? " low" : "") },
      el("b", {}, L`S${s.season}`),
      el("span", { class: "qs-track", "aria-hidden": "true" }, el("i", { style: `width:${s.score}%` })),
      el("span", { class: "qs-sn", title: L`Score de qualité : ${s.score} sur 100` }, String(s.score)),
      el("small", {}, scTech(s), s === low ? el("span", { class: "qs-low" }, L("la plus faible")) : ""))))
    : el("div", { class: "qs-cols-w" },
      el("div", { class: "qs-cols", role: "list" },
        el("span", { class: "qs-avg", style: `bottom:${sc.score}%`, "aria-hidden": "true" }, el("span", {}, L`moyenne ${sc.score}`)),
        ...ss.map((s) => el("span", { class: "qs-col lv" + scoreLevel(s.score), role: "listitem", title: scTech(s),
          "aria-label": L`Saison ${s.season} : ${s.score} sur 100` },
          el("b", {}, String(s.score)), el("i", { style: `height:${s.score}%` })))),
      el("div", { class: "qs-cl", "aria-hidden": "true" }, ...ss.map((s) => el("span", {}, L`S${s.season}`))));
  // Téléphone : « Par saison » se replie, replié par défaut ; le score global reste affiché (27 décembre 2026)
  const fold = matchMedia("(max-width:759px)").matches, open = !fold || localStorage.getItem("postero.scseasons") === "1";
  const title = fold ? el("button", { type: "button", class: "qs-fold", "aria-expanded": String(open), "aria-controls": "qs-sbody",
    onclick: () => { localStorage.setItem("postero.scseasons", open ? "0" : "1"); mfScore(d); } },
  el("b", {}, L("Par saison")), svgIcon("m9 6 6 6-6 6")) : el("b", {}, L("Par saison"));
  if (fold) body.id = "qs-sbody";
  // Ordinateur : les barres sur deux colonnes, de haut en bas (S1 à S6, puis S7 à S11)
  if (view === "bars") body.style.setProperty("--r", String(Math.ceil(ss.length / 2)));
  return el("div", { class: "qs-seasons" + (open ? "" : " shut") },
    el("div", { class: "qs-sh" }, title, el("span", {}, view === "bars" || !open ? el("small", {}, L`moyenne ${sc.score}`) : "", open ? sw : "")),
    open ? body : "");
}
// Saisons et épisodes (série) ou fichiers (film en plusieurs fichiers) : une ligne par saison, dépliable en épisodes.
// Épisodes suivis, sortis et sans fichier d'après Sonarr (fiche, 27 décembre 2026) ; une saison (toutes sans les
// spéciaux si n est absent) : fichiers présents sur tous les épisodes connus, à venir et non suivis compris
// (retour du 1er janvier 2027).
const mfAired = (e) => !!e.date && Date.parse(e.date) <= Date.now();
const mfMissing = (P) => P ? P.episodes.filter((e) => e.monitored && !e.file && mfAired(e)) : [];
// Tous les épisodes pas encore sortis, suivis ou non, datés ou non ; les spéciaux seulement s'ils sont suivis
// (retour du 1er janvier 2027 : l'épisode 10 à venir n'apparaissait pas)
const mfSoon = (P) => P ? P.episodes.filter((e) => !e.file && !mfAired(e) && (e.season > 0 || e.monitored)) : [];
const mfCount = (P, /** @type {number | null | undefined} */ n) => {
  if (!P) return null;
  const eps = P.episodes.filter((e) => n == null ? e.season > 0 : e.season === n);
  return eps.length ? [eps.filter((e) => e.file).length, eps.length] : null;
};
const mfDay = (iso) => new Date(iso).toLocaleDateString(LOCALE, { day: "numeric", month: "long", year: "numeric" });
function mfFiles(d) {
  const m = d.media, sec = $("#mf-files"), series = d.type === "Series";
  const dl = series ? acTarget(d) : null;
  // Suivi (œil) et suppression du fichier (corbeille) par saison et par épisode (choix B du 26 décembre 2026)
  const P = series && dl && MF.parts?.episodes ? MF.parts : null;
  // Épisodes manquants (choix A du 27 décembre 2026) : suivis, sortis, sans fichier d'après Sonarr, chacun sur sa
  // ligne, une saison entière aussi.
  const missing = mfMissing(P), soon = mfSoon(P);
  const show = !!m && (series ? m.files.length > 0 || missing.length > 0 || soon.length > 0 : m.files.length > 1);
  sec.hidden = !show;
  if (!show) return $("#mf-files-body").replaceChildren();
  $("#mf-files-h").textContent = series ? L("Saisons et épisodes") : L("Fichiers");
  const fitCell = (f) => f.fit === "over" ? el("span", { class: "warn" }, L`+${size(f.excess)}`) : f.fit === "ok" ? el("span", { class: "ok" }, L("OK")) : "";
  // Recherche automatique (Radarr / Sonarr) et recherche manuelle (maquette 1 du 23 décembre 2026) pour
  // chaque saison et chaque épisode, quand Sonarr a le titre (27 décembre 2026)
  const find = (label, text, json) => el("button", { type: "button", class: "small mf-find" + (text ? "" : " ic"), title: label, "aria-label": label,
    onclick: guard(async (/** @type {Event} */ ev) => {
      const b = /** @type {HTMLButtonElement} */ (ev.currentTarget);
      await api("/api/activity/search", { json: { instance: dl[0], arr_id: dl[1], ...json } });
      toast(L`Recherche lancée : ${label}`, true); b.disabled = true;
    }) }, strokeIcon("m20 20-4.5-4.5", [11, 11, 6.5]), text ? el("span", { class: "mf-find-l" }, text) : "");
  const manual = (label, scope) => el("button", { type: "button", class: "mf-ic mf-man", title: L("Recherche manuelle"), "aria-label": label,
    onclick: guard(() => acReleases(dl[0], dl[1], d, scope)) }, svgPath("M4 6h16M4 12h16M4 18h10"));
  const epFind = (season, episode, id) => [id ? find(L`Chercher l'épisode ${episode}`, L("Chercher"), { episode_ids: [id] }) : "",
    manual(L`Recherche manuelle : épisode ${episode}`, { season, episode })];
  const sFind = (n, text) => [find(L`Chercher la ${mfSeason(n).toLowerCase()}`, text, { season: n }), manual(L`Recherche manuelle : ${mfSeason(n).toLowerCase()}`, { season: n })];
  const pEp = (f) => P?.episodes.find((e) => e.season === f.season && e.episode === f.episode);
  const icB = (label, path, onclick, cls = "") => el("button", { type: "button", class: "mf-ic " + cls, title: label, "aria-label": label, onclick }, svgPath(path));
  const eye = (on, label, go) => icB(on ? L`Ne plus suivre ${label}` : L`Suivre ${label}`, on ? IC.eye : IC.eyeOff, guard(go), on ? "on" : "off");
  const epEye = (f) => { const e = pEp(f); return e ? eye(e.monitored, L`l'épisode ${f.episode}`, () => mfMonitor(d, { episode: e }, !e.monitored)) : el("span", {}); };
  // Épisode manquant : son numéro, son titre et sa date de sortie, la recherche et le suivi (pas de fichier à effacer)
  // Épisode à venir (retour du 1er janvier 2027) : même ligne, « À venir » en gris et sa date ; la recherche reste,
  // un épisode sort parfois avant sa date.
  const missRow = (/** @type {any} */ e, nTech) => {
    const num = "E" + String(e.episode).padStart(2, "0"), up = !mfAired(e), when = e.date ? mfDay(e.date) : "";
    const st = () => up ? el("span", { class: "muted" }, L("À venir")) : el("span", { class: "warn" }, L("Manquant"));
    return el("li", { class: "mf-ep miss" + (up ? " soon" : "") }, el("span", { class: "mf-ep-n" }, num),
      el("span", { class: "mf-ep-f" }, e.title || "", el("span", { class: "mf-ep-d" }, (e.title ? " · " : "") + (!when ? L("date inconnue") : up ? L`sort le ${when}` : L`sorti le ${when}`))),
      ...Array.from({ length: nTech }, () => el("span", { class: "mf-ep-t" })),
      el("span", { class: "mf-ep-s" }), el("span", { class: "mf-ep-fit" }, st()),
      el("span", { class: "mf-ep-m" }, st(), " · " + (e.date ? new Date(e.date).toLocaleDateString(LOCALE, { day: "numeric", month: "short", year: "2-digit" }) : L("date inconnue"))),
      el("span", { class: "mf-acts" }, ...epFind(e.season, e.episode, e.id),
        eye(e.monitored, L`l'épisode ${e.episode}`, () => mfMonitor(d, { episode: e }, !e.monitored)), el("span", {})));
  };
  const epBin = (f) => { const e = pEp(f); return e?.file && d.can_delete ? icB(L`Supprimer le fichier de l'épisode ${f.episode}`, IC.trash, (ev) => mfBin(d, ev.currentTarget, { eps: [e] }), "bin") : el("span", {}); };
  const sEye = (x) => { const ps = P?.seasons.find((y) => y.season === x.season); return ps ? eye(ps.monitored, mfSeason(x.season).toLowerCase(), () => mfMonitor(d, { season: x.season }, !ps.monitored)) : el("span", {}); };
  const sBin = (x) => { const eps = (P?.episodes || []).filter((e) => e.season === x.season && e.file);
    return eps.length && d.can_delete ? icB(L`Supprimer les fichiers de la ${mfSeason(x.season).toLowerCase()}`, IC.trash, (ev) => mfBin(d, ev.currentTarget, { season: x.season, eps }), "bin") : el("span", {}); };
  // Codec audio et canaux ensemble (« E-AC3 5.1 ») : les canaux comptent dans la note Audio (23 décembre 2026).
  const aud = (x) => [x.acodec, x.ch].filter(Boolean).join(" ");
  // Un épisode a quelque chose à montrer dans la colonne de ce qui diffère de la saison (ou n'est pas encore analysé)
  const mfOdd = (f, season) => !f.analysed || f.res !== season.res || f.vcodec !== season.vcodec || aud(f) !== aud(season);
  // Saison dépliée (maquette du 24 décembre 2026) : sur téléphone, l'épisode tient sur une ligne ; la ligne de la saison
  // donne déjà sa résolution et son audio, l'épisode ne les répète que s'ils diffèrent (en orange).
  const fileRow = (f, season = null) => {
    const name = f.path.slice(f.path.lastIndexOf("/") + 1);
    // Épisode d'une saison (choix B du 27 décembre 2026) : la résolution et les codecs, donnés par la ligne de la saison,
    // ne s'affichent que s'ils en diffèrent, dans une seule colonne ; le nom du fichier prend la place.
    const odd = season && f.analysed ? [f.res !== season.res ? f.res : "", f.vcodec !== season.vcodec ? f.vcodec : "", aud(f) !== aud(season) ? aud(f) : ""].filter(Boolean) : [];
    const tech = !f.analysed ? [f.error ? L("Illisible") : L("Pas encore analysé")]
      : season ? [el("span", { class: "warn" }, odd.join(" · ")), f.duration ? mfDur(f.duration) : ""] : [f.res, f.vcodec, aud(f), f.duration ? mfDur(f.duration) : ""];
    const diff = season && f.analysed ? [f.res !== season.res ? f.res : "", aud(f) !== aud(season) ? aud(f) : ""].filter(Boolean) : null;
    const meta = diff ? [...diff.flatMap((t) => [el("span", { class: "warn" }, t), " · "]), f.duration ? mfDur(f.duration) : ""]
      : [(f.analysed ? [f.res, aud(f), f.duration ? mfDur(f.duration) : ""] : tech).filter(Boolean).join(" · ")];
    if (diff && !f.duration && diff.length) meta.splice(-2, 1);
    // Le numéro ouvre le détail de l'analyse du fichier (maquette A du 25 décembre 2026) : visible sur tous les écrans,
    // le nom du fichier étant caché sur téléphone.
    const num = f.episode != null ? "E" + String(f.episode).padStart(2, "0") : String(m.files.indexOf(f) + 1);
    return el("li", { class: "mf-ep" }, el("button", { type: "button", class: "mf-ep-n", title: L("Détail de l'analyse"),
        "aria-label": `${num} · ` + L`Détail de l'analyse de ${name}`, onclick: guard(() => openAnalysis(f.path)) }, num),
      el("span", { class: "mf-ep-f", title: f.path }, name),
      ...tech.map((t) => el("span", { class: "mf-ep-t" }, t || "")),
      el("span", { class: "mf-ep-s" }, f.size ? size(f.size) : ""), el("span", { class: "mf-ep-fit" }, fitCell(f)),
      el("span", { class: "mf-ep-m" }, ...meta, f.fit === "over" ? [" · ", fitCell(f)] : ""),
      dl ? el("span", { class: "mf-acts" }, ...(f.season != null && f.episode != null ? epFind(f.season, f.episode, pEp(f)?.id) : []),
        P ? epEye(f) : "", P ? epBin(f) : "") : "");
  };
  if (!series) {
    $("#mf-unfold").hidden = true;
    return $("#mf-files-body").replaceChildren(el("ul", { class: "mf-eps" }, ...m.files.map((f) => fileRow(f))));
  }
  // Téléphone, une seule saison (maquette B du 24 décembre 2026) : ses épisodes directement, sans ligne de saison ;
  // le titre la nomme, la recherche manuelle est en icône à côté.
  // Saisons : celles des fichiers, et celles dont tous les épisodes manquent
  const seasons = [...m.seasons];
  for (const n of new Set([...missing, ...soon].map((e) => e.season))) {
    if (!seasons.some((x) => x.season === n)) seasons.push({ season: n, files: 0, size: 0, res: "", vcodec: "", acodec: "", ch: "", version: "", judged: false, over: 0, none: true, soon: !missing.some((e) => e.season === n) });
  }
  seasons.sort((a, b) => (a.season ?? 0) - (b.season ?? 0));
  const missOf = (n) => [...missing, ...soon].filter((e) => e.season === n);
  // Épisodes d'une saison dans l'ordre, les manquants à leur place (retour du 28 décembre 2026)
  const epRows = (files, miss, rowF, rowM) => [...files.map((f) => [f.episode ?? Infinity, rowF(f)]), ...miss.map((e) => [e.episode ?? Infinity, rowM(e)])]
    .sort((a, b) => a[0] - b[0]).map((r) => r[1]);
  // « 9 / 11 ép. » : fichiers présents sur épisodes connus de Sonarr ; sans Sonarr, les fichiers seuls
  const epCount = (x) => { const c = mfCount(P, x.season); return c ? L`${c[0]} / ${c[1]} ép.` : nt(x.files, "{n} ép.", "{n} ép."); };
  const phoneOne = seasons.length === 1 && matchMedia("(max-width:759px)").matches;
  $("#mf-files .mf-files-head").querySelectorAll(".mf-find, .mf-ic").forEach((b) => b.remove());
  if (phoneOne) {
    const x = seasons[0];
    $("#mf-unfold").hidden = true;
    if (x.season != null) $("#mf-files-h").textContent = L`Épisodes · ${mfSeason(x.season)}`;
    if (dl && x.season != null) $("#mf-files-h").after(...sFind(x.season, ""));
    if (P && x.season != null) $("#mf-files-h").parentElement?.append(sEye(x), sBin(x));
    const fit = x.over ? el("span", { class: "warn" }, nt(x.over, "{n} trop gros", "{n} trop gros")) : "";
    return $("#mf-files-body").replaceChildren(
      el("p", { class: "mf-s1 muted" }, [epCount(x), x.size ? size(x.size) : ""].filter(Boolean).join(" · "), fit ? [" · ", fit] : ""),
      el("ul", { class: "mf-eps mf-eps1" + (dl ? " dl" : "") }, ...epRows(m.files, missOf(x.season), (f) => fileRow(f), (e) => missRow(e, 4))));
  }
  const keys = seasons.map((x) => String(x.season));
  const all = keys.every((k) => MF.open.has(k));
  $("#mf-unfold").hidden = seasons.length < 2;
  // En icône (maquette du 24 décembre 2026) : deux flèches qui s'écartent pour déplier, qui se rejoignent pour replier
  const ul = all ? L("Tout replier") : L("Tout déplier");
  $("#mf-unfold").replaceChildren(strokeIcon(all ? "M7 4l5 5 5-5M7 20l5-5 5 5" : "M7 9l5-5 5 5M7 15l5 5 5-5"));
  $("#mf-unfold").setAttribute("aria-label", ul); $("#mf-unfold").title = ul;
  $("#mf-unfold").onclick = () => { for (const k of keys) { if (all) MF.open.delete(k); else MF.open.add(k); } mfFiles(d); };
  $("#mf-files-body").replaceChildren(...seasons.map((x) => {
    const k = String(x.season), open = MF.open.has(k), id = "mf-s-" + (x.season ?? "x");
    // « Dans la cible » n'est plus dit, seul ce qui ne va pas (27 décembre 2026)
    const fit = x.soon ? el("span", { class: "muted" }, L("À venir")) : x.none ? el("span", { class: "warn" }, L("Manquante")) : x.over ? el("span", { class: "warn" }, nt(x.over, "{n} trop gros", "{n} trop gros")) : "";
    const cells = [x.res, x.vcodec, aud(x), x.version ? stLabel(x.version) : ""];
    // Score de la saison et ses parties (celles qui perdent beaucoup de points en orange)
    // Une ligne par saison (choix A du 27 décembre 2026) : la note seule, son détail est dans « Par saison » du score
    const ssc = (d.score?.seasons || []).find((s) => s.season === x.season && s.season != null);
    const scored = ssc ? [el("span", { class: "mf-sscore" }, scorePill(ssc.score)),
      el("span", { class: "mf-stech" }, cells.filter(Boolean).join(" · "))] : cells.map((c) => el("span", { class: "mf-ep-t" }, c || ""));
    const head = el("button", { type: "button", class: "mf-srow" + (ssc ? " sc" : ""), "aria-expanded": String(open), "aria-controls": id,
        onclick: () => { if (open) MF.open.delete(k); else MF.open.add(k); mfFiles(d); } },
        el("span", { class: "mf-chev", "aria-hidden": "true" }, open ? "▾" : "▸"),
        el("span", { class: "mf-sname" }, el("b", {}, mfSeason(x.season)), el("span", { class: "muted" }, " · " + epCount(x))),
        ...scored, el("span", { class: "mf-ep-s" }, x.size ? size(x.size) : ""), el("span", { class: "mf-sfit" }, fit),
        el("span", { class: "mf-ep-m" }, [...cells, x.size ? size(x.size).replace(" ", "\u00a0") : ""].filter(Boolean).join(" · "), fit ? [cells.some(Boolean) || x.size ? " · " : "", fit.cloneNode(true)] : ""));
    return el("div", { class: "mf-season" + (open ? " open" : "") },
      dl && x.season != null ? el("div", { class: "mf-shead" }, head, ...sFind(x.season, ""),
        P ? sEye(x) : "", P ? sBin(x) : "") : head,
      open ? el("ul", { class: "mf-eps sd" + (dl ? " dl" : "") + (m.files.some((f) => f.season === x.season && mfOdd(f, x)) ? "" : " nd"), id }, ...epRows(m.files.filter((f) => f.season === x.season), missOf(x.season), (f) => fileRow(f, x), (e) => missRow(e, 2))) : "");
  }));
}
// Suivi d'une saison (avec ses épisodes) ou d'un épisode, par Sonarr ; la fiche se met à jour sur place.
async function mfMonitor(d, /** @type {{season?: number, episode?: any}} */ w, on) {
  const P = MF.parts, ep = w.episode, label = ep ? `S${String(ep.season).padStart(2, "0")}E${String(ep.episode).padStart(2, "0")}` : mfSeason(w.season ?? 0);
  await api("/api/activity/monitor", { json: { instance: P.instance, arr_id: P.arr_id, on, label,
    ...(ep ? { episode_ids: [ep.id] } : { season: w.season }) } });
  if (ep) ep.monitored = on;
  else { P.seasons.forEach((x) => { if (x.season === w.season) x.monitored = on; }); P.episodes.forEach((e) => { if (e.season === w.season) e.monitored = on; }); }
  toast(on ? L`${label} est suivi` : L`${label} n'est plus suivi`, true);
  mfFiles(d);
}
// Corbeille d'une saison ou d'un épisode : petite confirmation sur place (choix B du 26 décembre 2026) ; le fichier part
// par Radarr / Sonarr (leur corbeille le garde), le titre reste.
function mfBin(d, btn, /** @type {{season?: number, eps: any[]}} */ w) {
  document.querySelector(".delf-pop")?.remove();
  const one = w.season == null, e0 = w.eps[0];
  const bytes = [...new Map(w.eps.map((e) => [e.file, e.size])).values()].reduce((a, b) => a + b, 0);
  const id = "delf-h", search = el("input", { type: "checkbox" });
  const close = () => { pop.remove(); btn.focus(); };
  const go = el("button", { type: "button", class: "danger-fill small", onclick: guard(async () => {
    go.disabled = true;
    try { await delFiles(d, one ? { episodes: [[e0.season, e0.episode]] } : { seasons: [w.season] }, search.checked); } finally { pop.remove(); }
  }) }, L("Supprimer"));
  const pop = el("div", { class: "delf-pop", role: "dialog", "aria-labelledby": id,
    onkeydown: (/** @type {KeyboardEvent} */ ev) => { if (ev.key === "Escape") { ev.stopPropagation(); ev.preventDefault(); close(); } } },
    el("p", { class: "delf-h", id }, one ? L`Supprimer le fichier de l'épisode ${e0.episode} ?` : L`Supprimer les fichiers de la ${mfSeason(w.season ?? 0).toLowerCase()} ?`),
    el("p", { class: "muted delf-s" }, [one ? e0.title : nt(w.eps.length, "{n} fichier", "{n} fichiers"), size(bytes)].filter(Boolean).join(" · ")),
    el("label", { class: "check delf-again" }, search, " ", L("Chercher une autre version ensuite")),
    el("div", { class: "delf-bt" }, el("button", { type: "button", class: "small", onclick: close }, L("Annuler")), go));
  (btn.closest("dialog") || document.body).append(pop);
  const r = btn.getBoundingClientRect(), w0 = Math.min(300, innerWidth - 16);
  pop.style.width = w0 + "px";
  pop.style.left = Math.max(8, Math.min(innerWidth - w0 - 8, r.right - w0)) + "px";
  const h = pop.offsetHeight;
  pop.style.top = (r.bottom + 6 + h > innerHeight - 8 ? Math.max(8, r.top - h - 6) : r.bottom + 6) + "px";
  go.focus();
  setTimeout(() => document.addEventListener("pointerdown", function out(ev) {
    if (!pop.isConnected) return document.removeEventListener("pointerdown", out, true);
    if (!pop.contains(/** @type {Node} */ (ev.target))) { pop.remove(); document.removeEventListener("pointerdown", out, true); }
  }, true));
}
// Efface des fichiers sans retirer le titre, puis recharge la fiche et la Médiathèque.
async function delFiles(d, /** @type {{seasons?: number[], episodes?: number[][]}} */ what, search) {
  const r = await api("/api/delete/files", { method: "POST", json: { item: d.id, seasons: what.seasons || [], episodes: what.episodes || [], search } });
  toast([r.bytes ? L`${size(r.bytes)} libérés` : L("Fichiers supprimés"), r.search ? L("recherche lancée") : "",
    r.failed.length ? nt(r.failed.length, "{n} erreur (voir le Journal)", "{n} erreurs (voir le Journal)") : ""].filter(Boolean).join(" · "), !r.failed.length);
  if (MF.id === d.id) guard(openMedia)(d.id, false);
  pageGuard("tab-items", loadItems)();
}
// « Relire » (retour du 23 décembre 2026) : relit les fichiers de ce seul titre, après un remplacement ou pour vérifier
// une valeur, sans attendre l'analyse de toute la médiathèque.
// Téléphone (retour du 29 décembre 2026) : « Changer » sous l'affiche, les tags à sa place sous le titre, plutôt
// qu'une rangée entière pour chacun.
const mfNarrow = matchMedia("(max-width:759px)");
const mfEditPlace = () => {
  const b = $("#mf-edit"), n = mfNarrow.matches;
  if (n) { $("#mf-pcol").append(b); $(".mf-id").append($("#mf-tagbox")); } else { $(".mf-actions").prepend(b); $(".mf-head").append($("#mf-tagbox")); }
  $("#mf-edit-l").textContent = n ? L("Changer") : L("Changer l'affiche");
};
mfNarrow.addEventListener("change", mfEditPlace);
mfEditPlace();
async function mfReread(b) {
  b.disabled = true; b.textContent = L("Lecture…");
  try {
    const r = await api(`/api/items/${MF.id}/reanalyse`, { method: "POST" });
    toast(r.errors ? nt(r.errors, "{n} fichier illisible", "{n} fichiers illisibles") + " : " + r.last_errors.join(" ; ")
      : nt(r.files, "{n} fichier relu", "{n} fichiers relus"), !r.errors);
    await openMedia(MF.id, false, MF.nav);
  } finally { b.disabled = false; b.textContent = L("Relire"); }
}
$("#mf-reread").addEventListener("click", guard(() => mfReread(/** @type {HTMLButtonElement} */ ($("#mf-reread")))));

// Détail de l'analyse (maquette A du 25 décembre 2026) : un fichier, ses valeurs brutes à côté des valeurs retenues, ses
// pistes, ce que dit son nom ; ce que voit le serveur multimédia, en orange, quand il voit autre chose (choix du 25/12).
const AD = { path: "", text: "" };
const adDlg = /** @type {HTMLDialogElement} */ ($("#ad-dlg"));
const adDate = (t, time = false) => t ? new Date(t * 1000).toLocaleString(LOCALE, time ? { dateStyle: "short", timeStyle: "short" } : { dateStyle: "short" }) : "";
const adLangs = (codes) => (codes || []).map(audioLang).join(", ");
async function openAnalysis(path) {
  AD.path = path;
  const d = await api(`/api/items/${MF.id}/file?` + new URLSearchParams({ path }));
  if (!adDlg.open) $("#ad-body").scrollTop = 0;  // relu fenêtre ouverte : la même place ; sinon, depuis le haut
  adRender(d);
  if (!adDlg.open) adDlg.showModal();
}
function adRender(d) {
  $("#ad-sub").textContent = d.name;
  const srv = d.server || {}, diff = new Set(d.diffs || []), txt = [d.name];
  const sees = (what) => L`${d.server_name} voit : ${what}`;
  const srvRes = srv.w && srv.h ? `${srv.res} (${srv.w} × ${srv.h})` : srv.res;
  // Une ligne : nom, valeur brute, valeur retenue ; en orange avec ce que voit le serveur quand il voit autre chose
  const row = (label, raw, val, k = "", seen = "") => {
    if (!raw && !val) return [];
    txt.push(`${L(label)} : ${[raw, val].filter(Boolean).join(" → ")}${diff.has(k) ? " (" + sees(seen) + ")" : ""}`);
    return [el("dt", {}, L(label)), el("dd", {}, raw || ""), el("dd", { class: "r" + (diff.has(k) ? " w" : "") }, val || ""),
      diff.has(k) ? el("dd", { class: "ad-srv" }, sees(seen)) : ""];
  };
  // body est une fonction : le titre de la section entre dans le texte copié avant ses lignes (retour du 26 décembre 2026)
  const sec = (title, body) => { txt.push("", title); return el("section", { class: "ad-sec" }, el("h3", {}, title), ...body()); };
  const src = d.analysed ? (d.at ? L`Analyse des fichiers, le ${adDate(d.at, true)}` : L("Analyse des fichiers"))
    : d.error ? L`Illisible : ${d.error}` : L("Pas encore analysé");
  const file = [d.size ? size(d.size) : "", d.mtime ? L`modifié le ${adDate(d.mtime)}` : ""].filter(Boolean).join(" · ");
  txt.push(src, file);
  const parts = [el("p", { class: "ad-src" }, el("span", {}, src), file ? el("span", {}, file) : "")];
  if (d.analysed) {
    const mbps = d.bitrate ? L`${(d.bitrate / 1e6).toLocaleString(LOCALE, { maximumFractionDigits: 1 })} Mb/s` : "";
    parts.push(sec(L("Vidéo"), () => [el("dl", { class: "ad-dl" },
      ...row("Image", d.w && d.h ? `${d.w} × ${d.h}` : "", d.res, "res", srvRes),
      ...row("Codec", [d.vraw, d.vprofile].filter(Boolean).join(" · "), d.vcodec, "vcodec", srv.vcodec),
      ...row("HDR", [d.transfer, d.primaries].filter(Boolean).join(" · "), d.hdr, "hdr", srv.hdr),
      ...row("Débit", mbps, ""), ...row("Durée", d.duration ? mfDur(d.duration) : "", ""))]));
    parts.push(sec(L("Audio"), () => {
    const aud = d.audio?.length
      ? el("table", { class: "ad-t" }, el("thead", {}, el("tr", {}, ...["Piste", "Langue", "Codec", "Canaux", ""].map((h) => el("th", {}, h ? L(h) : "")))),
        el("tbody", {}, ...d.audio.map((a, i) => {
          const extra = [a.default ? L("par défaut") : "", a.atmos ? "Atmos" : ""].filter(Boolean).join(" · ");
          txt.push(`${i + 1}. ${[a.lang ? audioLang(a.lang) : L("Inconnue"), a.codec, a.ch, extra].filter(Boolean).join(" · ")}`);
          return el("tr", {}, el("td", {}, String(i + 1)), el("td", {}, a.lang ? audioLang(a.lang) : L("Inconnue")), el("td", {}, a.codec || ""),
            el("td", {}, a.ch || ""), el("td", { class: "muted" }, extra));
        })))
      : el("dl", { class: "ad-dl" }, ...row("Codec", "", [d.acodec, d.ch].filter(Boolean).join(" ")), ...row("Langues", "", adLangs(d.langs)));
    const audSrv = [diff.has("acodec") || diff.has("ch") ? [srv.acodec, srv.ch].filter(Boolean).join(" ") : "",
      diff.has("langs") ? adLangs(srv.langs) : ""].filter(Boolean).join(" · ");
    if (audSrv) txt.push(sees(audSrv));
    return [aud, audSrv ? el("p", { class: "ad-srv" }, sees(audSrv)) : ""];
    }));
    const subs = d.subtitles ? d.subtitles.map((x) => (x.lang ? audioLang(x.lang) : L("Inconnue")) + (x.forced ? " " + L("(forcés)") : ""))
      : (d.subs || []).map(audioLang);
    parts.push(sec(L("Sous-titres"), () => { txt.push(subs.join(", ") || L("Aucun"));
      return [subs.length ? el("div", { class: "ad-chips" }, ...subs.map((x) => el("span", { class: "ad-chip" }, x))) : el("p", { class: "muted" }, L("Aucun"))]; }));
  }
  // Ce que dit le nom : coché quand l'analyse dit la même chose, en orange avec la valeur de l'analyse sinon
  const mine = { res: d.res, vcodec: d.vcodec, hdr: d.hdr, version: d.version, acodec: d.acodec, ch: d.ch, atmos: d.atmos ? "Atmos" : L("sans Atmos") };
  const hints = (d.hints || []).map((h) => h.same === false ? `${h.text} (${L`analyse : ${mine[h.key] || "?"}`})` : h.text);
  parts.push(sec(L("Nom du fichier"), () => { txt.push(hints.join(", ") || "—");
    return [hints.length ? el("div", { class: "ad-chips" }, ...(d.hints || []).map((h, i) =>
      el("span", { class: "ad-chip" + (h.same === true ? " ok" : h.same === false ? " no" : "") }, hints[i])))
      : el("p", { class: "muted" }, "—")]; }));
  AD.text = txt.filter((x, i, a) => x !== "" || a[i - 1] !== "").join("\n").trim();
  $("#ad-body").replaceChildren(...parts);
}
$("#ad-x").addEventListener("click", () => adDlg.close());
// Clic à côté d'une fenêtre : elle se ferme, pour toutes les fenêtres (retours du 26 décembre 2026, Journal puis
// Rechercher), comme Échap (événement « cancel »). Le clic doit commencer et finir hors du cadre, pour qu'une sélection de texte qui déborde ne la ferme pas.
{
  const out = (e) => { const d = e.target; if (!(d instanceof HTMLDialogElement) || !d.open) return null;
    const r = d.getBoundingClientRect(); return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom ? d : null; };
  /** @type {HTMLDialogElement|null} */
  let down = null;
  document.addEventListener("pointerdown", (e) => { down = out(e); });
  document.addEventListener("click", (e) => { const d = out(e); if (d && d === down && d.dispatchEvent(new Event("cancel", { cancelable: true }))) d.close(); down = null; });
}
$("#ad-copy").addEventListener("click", async () => {
  try { await navigator.clipboard.writeText(AD.text); toast(L("Détail copié"), true); }
  catch { const r = document.createRange(); r.selectNodeContents($("#ad-body")); getSelection()?.removeAllRanges(); getSelection()?.addRange(r); }
});
// Relire depuis la fenêtre : le fichier a pu être remplacé (autre nom) ; alors la fenêtre se ferme sur la fiche relue
$("#ad-reread").addEventListener("click", guard(async () => {
  await mfReread(/** @type {HTMLButtonElement} */ ($("#ad-reread")));
  try { await openAnalysis(AD.path); } catch { adDlg.close(); }
}));
$("#mf-detail").addEventListener("click", guard(() => openAnalysis($("#mf-detail").dataset.path || "")));
// Copier (retour du 24 décembre 2026 : « copie quoi ? ») : une icône au bout de chaque ligne, le dossier ou le chemin
// complet du fichier ; sans presse-papiers, le texte est sélectionné.
function mfCopyBtn(text, label, done, code) {
  return el("button", { type: "button", class: "mf-cp", title: label, "aria-label": label, onclick: async () => {
    try { await navigator.clipboard.writeText(text); toast(done, true); }
    catch { const r = document.createRange(); r.selectNodeContents(code); getSelection()?.removeAllRanges(); getSelection()?.addRange(r); }
  } }, strokeIcon("M9 9h11v11H9zM5 15H4V4h11v1"));
}
// nav : ouverte depuis la Médiathèque (grille ou tableau) : titres précédent et suivant de la liste filtrée.
// Ouverte d'ailleurs (Journal, Accueil, retour arrière), sans navigation ; un passage au voisin la garde.
async function openMedia(id, push = true, nav = false) {
  const seq = ++MF.seq;
  const d = await api("/api/items/" + id);
  if (seq !== MF.seq) return;  // une autre fiche a été demandée entre-temps
  const dlg = /** @type {HTMLDialogElement} */ ($("#media"));
  // Même fiche rechargée (après une suppression, un suivi) : elle reste là où l'on était (retour du 27 décembre 2026)
  const keepY = dlg.open && MF.id === id ? dlg.scrollTop : null;
  if (MF.id !== id) MF.open.clear();
  MF.id = id; MF.parts = null;
  dlg.classList.remove("mf-min"); $("#mf-mini").hidden = true; $("#mf-mini").replaceChildren();
  if (!dlg.open) { MF.opener = document.activeElement; MF.nav = nav; }
  MFN.ready = guard(mfNeighbors)(id);
  const img = `/api/emby-image/${d.id}?w=400`;
  $("#mf-bg").src = ext(img); $("#mf-poster").src = ext(img); $("#mf-poster").alt = L`Affiche actuelle : ${d.display}`;
  $("#mf-title").textContent = d.display;
  document.title = `${d.display} · Postero`;
  const m = d.media, sum = m?.summary, series = d.type === "Series";
  const added = d.added ? new Date(d.added).toLocaleDateString(LOCALE, { dateStyle: "long" }) : "";
  const nSeasons = (m?.seasons || []).filter((x) => x.season != null).length;
  $("#mf-meta").textContent = [d.year, KIND[d.type] && KIND[d.type][0].toUpperCase() + KIND[d.type].slice(1), d.library,
    series && nSeasons ? nt(nSeasons, "{n} saison", "{n} saisons") : "", series && m?.files.length ? nt(m.files.length, "{n} épisode", "{n} épisodes") : "",
    !series && sum?.duration ? mfDur(sum.duration) : "", added ? L`ajouté le ${added}` : ""].filter(Boolean).join(" · ");
  $("#mf-tags").replaceChildren(
    el("span", { class: "chip st st-" + d.status }, el("span", { class: "dot", "aria-hidden": "true" }), STATUS[d.status][0].toUpperCase() + STATUS[d.status].slice(1)),
    d.new ? el("span", { class: "chip" }, L("Nouveau")) : "",
    !d.has_primary ? el("span", { class: "chip" }, L("Sans affiche")) : "",
    d.repose ? el("span", { class: "chip warn" }, L("Affiche à reposer")) : "",  // bloc Affiche retiré (maquette A, 27 décembre 2026)
    d.badges_redo ? el("span", { class: "chip warn" }, L("Badges à refaire")) : "");
  $("#mf-chips").replaceChildren(...mfChips(d));
  const tm = { Movie: "movie", Series: "tv", BoxSet: "collection" }[d.type];
  $("#mf-tmdb").hidden = !(d.tmdb && tm);
  if (d.tmdb && tm) $("#mf-tmdb").href = `https://www.themoviedb.org/${tm}/${d.tmdb}`;
  const ln = d.links || {};
  $("#mf-srv").hidden = !ln.server;
  if (ln.server) { $("#mf-srv").href = ln.server.url; $("#mf-srv").textContent = ln.server.name; }
  // Titre présent sur plusieurs serveurs (« Emby », « Emby 4K ») : un lien pour chacun
  document.querySelectorAll(".mf-srv-x").forEach((x) => x.remove());
  $("#mf-srv").after(...(ln.servers || []).slice(1).map((sv) => el("a", { class: "btn mf-srv-x", href: sv.url, target: "_blank", rel: "noopener noreferrer" }, sv.name)));
  $("#mf-seerr").hidden = !ln.seerr;
  if (ln.seerr) $("#mf-seerr").href = ln.seerr;
  // Fichier (film : le fichier ; série : son dossier) en pleine largeur
  const one = !series && m?.files.length === 1 ? m.files[0].path : "", path = one || d.path || "";
  const t = d.target || {};
  $("#mf-pathbar").hidden = !path && !t.dir && !t.api_only;
  // Dossier et nom du fichier sur deux lignes (retour du 23 décembre 2026) ; une série : son dossier seul.
  const isFile = !!one || (!series && d.type === "Movie" && /\.\w{2,4}$/.test(path));
  const cut = isFile ? path.lastIndexOf("/") + 1 : path.length;
  const dir = el("code", { class: "mf-dir" }, path.slice(0, cut)), file = el("code", {}, el("b", {}, path.slice(cut)));
  $("#mf-path").replaceChildren(
    el("dt", { class: "mf-path-k" }, L("Dossier")), el("dd", {}, dir, mfCopyBtn(path.slice(0, cut), L("Copier le dossier"), L("Dossier copié"), dir)),
    ...(isFile ? [el("dt", { class: "mf-path-k" }, L("Fichier")),
      el("dd", {}, file, mfCopyBtn(path, L("Copier le chemin du fichier"), L("Chemin du fichier copié"), file))] : []),
    ...mfPosterRow(d, path.slice(0, cut).replace(/\/$/, "")));
  if (!path) [...$("#mf-path").children].slice(0, 2).forEach((x) => x.remove());  // sans fichier : l'affiche seule
  MF.path = path;
  $("#mf-reread").hidden = !path || !(d.type === "Movie" || d.type === "Series");
  $("#mf-reread").setAttribute("aria-label", L`Relire les fichiers de ${d.display}`);
  $("#mf-detail").hidden = !one;
  $("#mf-detail").dataset.path = one;
  $("#mf-detail").setAttribute("aria-label", L`Détail de l'analyse de ${d.display}`);
  // Identifiant du titre dans chaque serveur qui l'a (« ID Emby 391949 »), pour le retrouver dans le serveur
  $("#mf-ids").replaceChildren(...(ln.ids || []).map((x) => el("span", { class: "mf-id" },
    el("span", { class: "mf-path-k" }, L`ID ${x.name}`), " ", el("code", {}, x.id))));
  mfTiles(d);
  mfScore(d);
  mfFiles(d);
  $("#mf-seasons").hidden = true;
  renderMediaTags(d);
  $("#mf-hist").replaceChildren();
  mfHistSync();
  if (!dlg.open) dlg.showModal();
  if (keepY == null) $("#mf-title").focus();
  else { if (!dlg.contains(document.activeElement)) $("#mf-title").focus({ preventScroll: true }); dlg.scrollTop = keepY; }
  if (push) history.pushState({ media: id }, "", location.href);
  else if (history.state?.media && history.state.media !== id) history.replaceState({ ...history.state, media: id }, "", location.href);
  // Suivi et fichiers par saison et par épisode, d'après Radarr / Sonarr (retour du 26 décembre 2026)
  const pa = d.arr?.all?.[0];
  if (pa) {
    api(`/api/activity/parts?instance=${encodeURIComponent(pa[0])}&arr_id=${pa[1]}`).then((p) => {
      if (MF.id !== id) return;
      MF.parts = { ...p, instance: pa[0], arr_id: pa[1] };
      if (d.type === "Series") { mfFiles(d); mfTiles(d); }
      const fb = $("#mf-follow"), t = acTarget(d);
      if (fb && t) fb.replaceWith(mfFollowBtn(d, t[0], t[1]));
      if (keepY != null) dlg.scrollTop = keepY;
    }).catch(() => { if (MF.id === id) $("#mf-follow")?.classList.remove("mf-wait"); });
  }
  if (d.type === "Series") {
    api(`/api/items/${id}/seasons`).then((ss) => {
      if (MF.id !== id || !ss.length) return;
      $("#mf-seasons").replaceChildren(el("h4", {}, nt(ss.length, "{n} saison", "{n} saisons")),
        el("ul", { class: "mf-seasons" }, ...ss.map((x) => el("li", {}, el("button", { type: "button", class: "link", onclick: () => mediaEdit(x.id) },
          el("span", { class: "dot st-" + x.status, "aria-hidden": "true" }), x.name, el("span", { class: "sr-only" }, `, ${STATUS[x.status]}`))))));
      $("#mf-seasons").hidden = false;
      mfHistSync();
    }).catch(() => {});
  }
  // Résumé : demandé au serveur une fois par titre (retour du 2 janvier 2027) ; pas d'encart s'il n'y en a pas
  const ov = MF_OV.get(id);
  $("#mf-ov").textContent = ov || ""; $("#mf-ovc").hidden = !ov;
  if (ov == null) {
    api(`/api/items/${encodeURIComponent(id)}/overview`).then((r) => {
      MF_OV.set(id, r.overview);
      if (MF.id === id) { $("#mf-ov").textContent = r.overview; $("#mf-ovc").hidden = !r.overview; }
    }).catch(() => {});
  }
  api("/api/history?item=" + encodeURIComponent(id)).then((rows) => {
    if (MF.id !== id) return;
    $("#mf-hist").replaceChildren(...(rows.length ? rows.slice(0, 20).map((h) => el("li", { class: h.restored ? "restored" : "" },
      el("span", { class: "muted", title: whenFull(h.ts) }, whenShort(h.ts)), " ",
      SRC_LABEL[h.source.split(":")[0]] || h.source.split(":")[0], h.restored ? el("span", { class: "chip" }, L("Restaurée")) : ""))
      : []));
    mfHistSync();
  }).catch(() => {});
}
/** Résumés déjà demandés, par titre. @type {Map<string, string>} */
const MF_OV = new Map();
// Historique vide : pas d'encart (retour du 2 janvier 2027), sauf pour les saisons d'une série, qui y sont aussi
function mfHistSync() {
  /** @type {HTMLElement} */ ($("#mf-hist").closest("section")).hidden = !$("#mf-hist").children.length && $("#mf-seasons").hidden;
}
// Ligne « Affiche » de l'encart des fichiers (maquette A du 27 décembre 2026, à la place du bloc Affiche) : son nom
// quand elle est dans le dossier du titre, sinon son chemin entier. Son état (à reposer, badges à refaire) : sous le titre.
function mfPosterRow(d, dir) {
  const t = d.target || {}, full = t.dir ? `${t.dir}/${t.file}` : "";
  if (!full && !t.api_only && !t.error) return [];
  const code = el("code", {}, el("b", {}, t.dir === dir ? t.file : full));
  return [el("dt", { class: "mf-path-k" }, L("Affiche")), el("dd", {},
    t.api_only ? el("span", { class: "muted" }, L`Envoyée à ${SRV}`) : full ? code : el("span", { class: "muted" }, t.error),
    full ? mfCopyBtn(full, L("Copier le chemin de l'affiche"), L("Chemin de l'affiche copié"), code) : "")];
}
// Voisins dans la liste filtrée de la Médiathèque (même requête que l'éditeur d'affiche) ; une réponse lente d'un
// titre quitté entre-temps est ignorée.
const MFN = { prev: null, next: null, req: 0, ready: /** @type {Promise<any> | null} */ (null) };
async function mfNeighbors(id) {
  const req = ++MFN.req;
  MFN.prev = MFN.next = null;
  $("#mf-nav").hidden = !MF.nav;
  if (!MF.nav) return;
  for (const k of ["prev", "next"]) $("#mf-" + k).disabled = true;
  const d = await api(`/api/items/${id}/neighbors?` + listParams());
  if (req !== MFN.req) return;
  Object.assign(MFN, { prev: d.prev, next: d.next });
  for (const k of ["prev", "next"]) {
    const n = d[k], b = $("#mf-" + k);
    b.disabled = !n;
    b.title = n ? `${k === "prev" ? L("Précédent") : L("Suivant")} : ${n.display}${n.year ? ` (${n.year})` : ""} (${k === "prev" ? "←" : "→"})` : "";
  }
  $("#mf-pos").textContent = d.total > 1 ? `${fmt(d.position)} / ${fmt(d.total)}` : "";
}
function mfGo(k) {
  const n = MFN[k];
  if (!n) return;
  const back = document.activeElement?.id === "mf-" + k;  // le focus reste sur la flèche, sinon sur le titre
  guard(async () => {
    await openMedia(n.id, false);
    $("#media").scrollTop = 0;
    await MFN.ready;
    if (back && !$("#mf-" + k).disabled) $("#mf-" + k).focus();
  })();
}
$("#mf-prev").addEventListener("click", () => mfGo("prev"));
$("#mf-next").addEventListener("click", () => mfGo("next"));
$("#media").addEventListener("keydown", (e) => {
  if (e.altKey || e.ctrlKey || e.metaKey || e.shiftKey || !MF.nav) return;
  if (e.target.closest("input, select, textarea, [contenteditable]")) return;
  if (e.key === "ArrowLeft") { e.preventDefault(); mfGo("prev"); }
  if (e.key === "ArrowRight") { e.preventDefault(); mfGo("next"); }
});
// Une seule fermeture : un clic sur le fond passe par deux gestionnaires, et deux retours en arrière quittaient la page
// (retour du 26 décembre 2026 : fermer une fiche ouverte depuis les Demandes ramenait à la Médiathèque).
let mfClosing = false;
function closeMedia() {
  if (mfClosing || !$("#media").open) return;
  if (!(history.state?.media || history.state?.mtitle)) { $("#media").close(); return; }
  mfClosing = true;
  addEventListener("popstate", () => { mfClosing = false; }, { once: true });
  history.back();
}
// Éditeur de l'affiche : la fiche se ferme, l'éditeur prend sa place ; le fermer revient à la fiche.
function mediaEdit(id) {
  $("#media").close();
  guard(openDrawer)(id);
}
$("#mf-close").addEventListener("click", closeMedia);
$("#mf-edit").addEventListener("click", () => mediaEdit(MF.id));
$("#media").addEventListener("cancel", (e) => { e.preventDefault(); closeMedia(); });
$("#media").addEventListener("click", (e) => { if (e.target === e.currentTarget) closeMedia(); });  // clic sur le fond
$("#media").addEventListener("close", () => {
  docTitle();
  const o = MF.opener;
  if ($("#drawer").hidden && o && o.isConnected) o.focus({ preventScroll: true });
});

// --- Tags Radarr et Sonarr (étape 2, cadrage du 22 décembre 2026) ------------------------------------------
const TAGS = { names: /** @type {string[]} */ ([]) };
const NO_TAG = "__none__";
const size = (b) => !b ? L("0 Go") : b >= 1e12 ? (b / 1e12).toLocaleString(LOCALE, { maximumFractionDigits: 1 }) + L(" To")
  : b >= 1e9 ? (b / 1e9).toLocaleString(LOCALE, { maximumFractionDigits: 1 }) + L(" Go") : mo(b);
// Noms des tags proposés à la saisie (fiche, sélection) ; le menu et le filtre n'apparaissent qu'avec un service.
function setTagNames(names) {
  TAGS.names = names;
  $("#tag-names").replaceChildren(...names.map((n) => el("option", { value: n })));
}
// Sélection de la Médiathèque : un clic coche une vignette ; la barre du bas ajoute ou retire un tag en lot.
function selPut(id, on) {
  if (on) { SEL.ids.add(id); SEL.sizes.set(id, SEL.page.get(id)?.size || 0); } else { SEL.ids.delete(id); SEL.sizes.delete(id); }
}
function toggleSel(id, t) {
  selPut(id, !SEL.ids.has(id));
  t.setAttribute("aria-pressed", String(SEL.ids.has(id)));
  selBar();
}
function selBar() {
  $("#selbar").hidden = !SEL.on;
  const n = SEL.ids.size, total = [...SEL.sizes.values()].reduce((a, b) => a + b, 0);
  $("#sel-n").textContent = nt(n, "{n} sélectionné", "{n} sélectionnés");
  $("#sel-size").textContent = total ? " · " + size(total) : "";
  $("#sel-all").hidden = !lastTotal || n >= lastTotal;
  $("#sel-all").textContent = wide.matches ? L`Tout le filtre (${fmt(lastTotal)})` : L`Tout (${fmt(lastTotal)})`;
  $("#sel-tags").hidden = !SEL.arr;
  $("#sel-del").hidden = !SEL.arr || !DEL_ON.length;
  for (const b of [$("#sel-tags"), $("#sel-posters"), $("#sel-del")]) b.disabled = !n;
  if (!n || !SEL.on) closeSelPop();
  else if (!$("#sel-pop").hidden) spRender();
}
// « Tout le filtre » : tous les titres du filtre en cours, toutes pages confondues.
$("#sel-all").addEventListener("click", guard(async () => {
  const d = await api("/api/items?" + listParams({ ids: 1 }));
  for (const [id, sz] of d.ids) { SEL.ids.add(id); SEL.sizes.set(id, sz || 0); }
  for (const t of document.querySelectorAll("#grid .tile")) t.setAttribute("aria-pressed", String(SEL.ids.has(t.dataset.id)));
  for (const b of document.querySelectorAll("#ltable .rsel")) { b.checked = true; b.closest("tr").classList.add("on"); }
  selBar();
}));
function setSel(on, focus = true) {
  SEL.on = on;
  SEL.ids.clear();
  SEL.sizes.clear();
  for (const b of document.querySelectorAll("#ltable .rsel")) { b.checked = false; b.closest("tr").classList.remove("on"); }
  document.body.classList.toggle("selecting", on);
  for (const b of [$("#sel-start"), $("#sel-open")]) b.setAttribute("aria-pressed", String(on));
  for (const t of document.querySelectorAll("#grid .tile")) {
    if (on) t.setAttribute("aria-pressed", "false"); else t.removeAttribute("aria-pressed");
  }
  selBar();
  const btn = $("#sel-start").offsetParent ? $("#sel-start") : $("#sel-open");
  if (focus && !on) btn.focus();
}
$("#sel-start").addEventListener("click", () => setSel(!SEL.on));
$("#sel-open").addEventListener("click", () => setSel(!SEL.on));
$("#sel-cancel").addEventListener("click", () => setSel(false));
// Tags en lot : Ajouter ou Retirer, un tag (proposés : ceux de Radarr et Sonarr), aperçu, puis Appliquer.
const SP = { add: true, pv: 0, timer: 0 };
function spRender() {
  $("#sp-title").textContent = L`Tags sur ${plural(SEL.ids.size, "titre")}`;
  for (const b of document.querySelectorAll("#sp-mode button")) b.setAttribute("aria-pressed", String((b.dataset.v === "add") === SP.add));
  const cur = $("#sel-tag").value.trim();
  const prop = TAGS.names.filter((n) => n !== cur).slice(0, 6);
  $("#sp-prop").replaceChildren(...(prop.length ? [el("span", { class: "muted" }, L("Proposés :")), ...prop.map((n) =>
    el("button", { type: "button", class: "chip tag" + (n === "delete" ? " del" : ""), onclick: () => { $("#sel-tag").value = n; spRender(); } }, n))] : []));
  spPreview();
}
function spPreview() {
  clearTimeout(SP.timer);
  const label = $("#sel-tag").value.trim(), n = ++SP.pv;
  $("#sel-apply").disabled = !label;
  if (!label) { $("#sp-pv").replaceChildren(); $("#sp-note").hidden = true; return; }
  SP.timer = setTimeout(async () => {
    let r;
    try { r = await api("/api/tags/preview", { json: { items: [...SEL.ids], label, add: SP.add } }); }
    catch (e) { if (n === SP.pv) $("#sp-pv").replaceChildren(el("span", { class: "err" }, String(e.message || e))); return; }
    if (n !== SP.pv) return;
    const ch = Object.values(r.change).reduce((a, b) => a + b, 0);
    const head = [el("b", {}, (SP.add ? "+ " : "− ") + r.label), " ", L`sur ${plural(ch, "titre")}`];
    if (r.same) head.push(" · ", SP.add ? nt(r.same, "{n} l'a déjà", "{n} l'ont déjà") : nt(r.same, "{n} ne l'a pas", "{n} ne l'ont pas"));
    if (r.missing) head.push(" · ", L`${r.missing} hors de Radarr et Sonarr`);
    const per = Object.entries(r.change).map(([s, k]) => `${s === "radarr" ? "Radarr" : "Sonarr"} ${fmt(k)}`).join(" · ");
    $("#sp-pv").replaceChildren(el("div", {}, ...head), per ? el("div", { class: "muted" }, per) : "");
    $("#sp-note").hidden = !r.platform;
    $("#sel-apply").disabled = !ch;
  }, 250);
}
function openSelPop() {
  SP.add = true;
  $("#sel-tag").value = "";
  $("#sel-pop").hidden = false;
  $("#sel-tags").setAttribute("aria-expanded", "true");
  spRender();
  $("#sel-tag").focus();
}
function closeSelPop(back = false) {
  if ($("#sel-pop").hidden) return;
  $("#sel-pop").hidden = true;
  $("#sel-tags").setAttribute("aria-expanded", "false");
  if (back) $("#sel-tags").focus();
}
$("#sel-tags").addEventListener("click", () => ($("#sel-pop").hidden ? openSelPop() : closeSelPop()));
$("#sp-close").addEventListener("click", () => closeSelPop(true));
$("#sel-pop").addEventListener("keydown", (e) => { if (e.key === "Escape") { e.stopPropagation(); closeSelPop(true); } });
$("#sp-mode").addEventListener("click", (e) => {
  const b = e.target.closest("button[data-v]");
  if (b) { SP.add = b.dataset.v === "add"; spRender(); }
});
$("#sel-tag").addEventListener("input", spRender);
$("#sel-tag").addEventListener("keydown", (e) => { if (e.key === "Enter" && !$("#sel-apply").disabled) $("#sel-apply").click(); });
$("#sel-apply").addEventListener("click", guard(async () => {
  const label = $("#sel-tag").value.trim(), add = SP.add;
  if (!label) return;
  const r = await api("/api/tags/apply", { method: "POST", json: { items: [...SEL.ids], label, add } });
  toast((add ? L`Tag ${label} ajouté à ${r.done} titre(s)` : L`Tag ${label} retiré de ${r.done} titre(s)`)
    + (r.missing ? L` · ${r.missing} hors de Radarr et Sonarr` : ""), true);
  setSel(false);
  pageGuard("tab-items", loadItems)();
}));
// Supprimer la sélection : récapitulatif d'abord (titres protégés et instances coupées écartés).
$("#sel-del").addEventListener("click", () => guard(openDelete)([...SEL.ids], null, "sel"));
// Affiches en lot : la page Remplir en lot, avec la sélection pour titres.
$("#sel-posters").addEventListener("click", guard(openLotDlg));

// --- Suppression de médias (maquette validée le 22 décembre 2026) ---------------------------------------------------
// Instances où la suppression est autorisée (Réglages › Suppression) : sans elles, pas de bouton « Supprimer ».
let DEL_ON = /** @type {string[]} */ ([]);
const DEL = { items: /** @type {string[]} */ ([]), series: "", from: "", pv: /** @type {any} */ (null), seq: 0,
  files: false, sel: /** @type {Set<string>} */ (new Set()), open: /** @type {Set<number>} */ (new Set()) };
const seasonsText = (nums) => nums.length === 1 ? L`saison ${nums[0]}`
  : L`saisons ${nums.slice(0, -1).join(", ")}` + L(" et ") + nums[nums.length - 1];
/** Ouvre le récapitulatif : items (sélection) ou une série de la fiche (choix des saisons). */
async function openDelete(items, series, from) {
  Object.assign(DEL, { items, series: series || "", from, pv: null });
  // Fiche : « Fichiers seulement » d'abord, quand Radarr / Sonarr a donné les fichiers du titre
  const P = from === "fiche" && MF.parts && MF.d?.id === items[0] ? MF.parts : null;
  $("#del-mode").hidden = !P;
  if (P) {
    $("#del-mode-all").textContent = L`Retirer de ${P.kind === "radarr" ? "Radarr" : "Sonarr"}`;
    /** @type {HTMLInputElement} */ ($("#del-mode input[value=files]")).checked = true;
    DEL.sel = new Set(); DEL.open = new Set();
    return delMode();
  }
  DEL.files = false; $("#del-again").hidden = true; /** @type {HTMLInputElement} */ ($("#del-search")).checked = false;  // décochée par défaut (28 décembre 2026)
  const pick = $("#del-pick");
  pick.hidden = !series;
  pick.replaceChildren(pick.firstElementChild);
  if (series) {
    const ss = await api(`/api/delete/seasons/${encodeURIComponent(series)}`);
    const total = ss.reduce((a, x) => a + x.size, 0);
    const box = (v, label, sz, on) => el("label", {}, el("input", { type: "checkbox", value: v, checked: on }),
      el("span", {}, label), el("small", {}, sz ? size(sz) : ""));
    pick.append(box("all", L("Série entière"), total, true), ...ss.map((x) => box(String(x.season),
      x.season ? L`Saison ${x.season}` : L("Spéciaux"), x.size, false)));
  }
  const dlg = /** @type {HTMLDialogElement} */ ($("#del-dlg"));
  if (!dlg.open) dlg.showModal();
  await delPreview();
}
// Choix A : « Fichiers seulement » (film : son fichier ; série : série, saisons, épisodes en arbre) ou « Retirer de… ».
async function delMode() {
  DEL.files = /** @type {HTMLInputElement} */ ($("#del-mode input:checked")).value === "files";
  $("#del-again").hidden = !DEL.files;
  const dlg = /** @type {HTMLDialogElement} */ ($("#del-dlg"));
  const pick = $("#del-pick");
  pick.replaceChildren(pick.firstElementChild);
  $("#del-rows").replaceChildren(); $("#del-skip").replaceChildren();
  if (!DEL.files) {
    DEL.from = "fiche";
    pick.hidden = !DEL.series;
    if (DEL.series) {
      const ss = await api(`/api/delete/seasons/${encodeURIComponent(DEL.series)}`);
      const total = ss.reduce((a, x) => a + x.size, 0);
      const box = (v, label, sz, on) => el("label", {}, el("input", { type: "checkbox", value: v, checked: on }), el("span", {}, label), el("small", {}, sz ? size(sz) : ""));
      pick.append(box("all", L("Série entière"), total, true), ...ss.map((x) => box(String(x.season), x.season ? L`Saison ${x.season}` : L("Spéciaux"), x.size, false)));
    }
    if (!dlg.open) dlg.showModal();
    return delPreview();
  }
  const P = MF.parts;
  $("#del-title").textContent = MF.d?.display || "";
  if (P.kind === "radarr") {
    pick.hidden = true;
    const bytes = P.files.reduce((a, f) => a + f.size, 0);
    $("#del-sub").textContent = [...P.files.map((f) => f.name.slice(f.name.lastIndexOf("/") + 1)), bytes ? size(bytes) : ""].filter(Boolean).join(" · ");
    const go = /** @type {HTMLButtonElement} */ ($("#del-go"));
    go.textContent = P.files.length > 1 ? nt(P.files.length, "Supprimer {n} fichier", "Supprimer {n} fichiers") + " · " + size(bytes) : L`Supprimer le fichier · ${size(bytes)}`;
    go.disabled = !P.files.length;
    if (!dlg.open) dlg.showModal();
    return;
  }
  pick.hidden = false;
  $("#del-sub").textContent = "";
  delTree();
  if (!dlg.open) dlg.showModal();
}
$("#del-mode").addEventListener("change", guard(delMode));
// Arbre de la série : épisodes qui ont un fichier, par saison ; une saison se déplie (chevron).
const delEps = () => MF.parts.episodes.filter((/** @type {any} */ e) => e.file);
const delKey = (/** @type {any} */ e) => `${e.season}:${e.episode}`;
function delTree() {
  const pick = $("#del-pick"), eps = delEps(), bySeason = new Map();
  for (const e of eps) { if (!bySeason.has(e.season)) bySeason.set(e.season, []); bySeason.get(e.season).push(e); }
  const sz = (list) => size([...new Map(list.map((e) => [e.file, e.size])).values()].reduce((a, b) => a + b, 0));
  const box = (v, label, list, extra = {}) => el("label", extra, el("input", { type: "checkbox", value: v }), el("span", {}, label), el("small", {}, sz(list)));
  pick.replaceChildren(pick.firstElementChild, box("all", L("Série entière"), eps),
    ...[...bySeason].flatMap(([n, list]) => {
      const open = DEL.open.has(n), id = `del-s-${n}`, name = n ? L`Saison ${n}` : L("Spéciaux");
      const chev = el("button", { type: "button", class: "del-chev", "aria-expanded": String(open), "aria-controls": id,
        "aria-label": open ? L`Replier ${name}` : L`Déplier ${name}`, title: open ? L`Replier ${name}` : L`Déplier ${name}`,
        onclick: () => { if (open) DEL.open.delete(n); else DEL.open.add(n); delTree(); } }, open ? "▾" : "▸");
      return [el("div", { class: "del-srow" }, chev, box("s:" + n, name, list)),
        el("div", { class: "del-eps", id, hidden: !open }, ...list.map((e) => box("e:" + delKey(e), [`E${String(e.episode).padStart(2, "0")}`, e.title].filter(Boolean).join(" · "), [e], { class: "del-ep" })))];
    }));
  delSync();
}
// Cases d'après la sélection (épisodes) : une saison cochée si tous ses épisodes le sont, à moitié sinon.
function delSync() {
  const eps = delEps(), sel = DEL.sel;
  for (const b of /** @type {NodeListOf<HTMLInputElement>} */ ($("#del-pick").querySelectorAll("input"))) {
    const list = b.value === "all" ? eps : b.value.startsWith("s:") ? eps.filter((e) => e.season === Number(b.value.slice(2))) : eps.filter((e) => "e:" + delKey(e) === b.value);
    const n = list.filter((e) => sel.has(delKey(e))).length;
    b.checked = n > 0 && n === list.length; b.indeterminate = n > 0 && n < list.length;
  }
  const chosen = eps.filter((e) => sel.has(delKey(e))), files = new Map(chosen.map((e) => [e.file, e.size]));
  const bytes = [...files.values()].reduce((a, b) => a + b, 0), go = /** @type {HTMLButtonElement} */ ($("#del-go"));
  go.textContent = files.size === 1 ? L`Supprimer le fichier · ${size(bytes)}` : nt(files.size, "Supprimer {n} fichier", "Supprimer {n} fichiers") + (files.size ? " · " + size(bytes) : "");
  go.disabled = !files.size;
}
// Ce que la sélection demande au serveur : tout, des saisons entières, des épisodes.
function delFilesBody() {
  const eps = delEps(), sel = DEL.sel;
  if (eps.every((e) => sel.has(delKey(e)))) return {};
  const seasons = [...new Set(eps.map((e) => e.season))].filter((n) => eps.filter((e) => e.season === n).every((e) => sel.has(delKey(e))));
  return { seasons, episodes: eps.filter((e) => sel.has(delKey(e)) && !seasons.includes(e.season)).map((e) => [e.season, e.episode]) };
}
// Série : « Série entière » et les saisons s'excluent ; rien de coché, rien à supprimer.
$("#del-pick").addEventListener("change", (e) => {
  const t = /** @type {HTMLInputElement} */ (e.target);
  if (DEL.files) {
    const eps = delEps(), list = t.value === "all" ? eps : t.value.startsWith("s:") ? eps.filter((x) => x.season === Number(t.value.slice(2))) : eps.filter((x) => "e:" + delKey(x) === t.value);
    for (const x of list) { if (t.checked) DEL.sel.add(delKey(x)); else DEL.sel.delete(delKey(x)); }
    return delSync();
  }
  const boxes = [...$("#del-pick").querySelectorAll("input")];
  if (t.value === "all" && t.checked) boxes.forEach((b) => { if (b !== t) b.checked = false; });
  else if (t.checked) boxes[0].checked = false;
  guard(delPreview)();
});
function delBody() {
  if (!DEL.series) return { items: DEL.items, seasons: {} };
  const on = [...$("#del-pick").querySelectorAll("input:checked")].map((b) => b.value);
  if (on.includes("all")) return { items: [DEL.series], seasons: {} };
  return { items: [], seasons: on.length ? { [DEL.series]: on.map(Number) } : {} };
}
async function delPreview() {
  const seq = ++DEL.seq, body = delBody();
  $("#del-go").disabled = true;
  const p = !body.items.length && !Object.keys(body.seasons).length ? { rows: [], size: 0, per: {}, seerr: false, protected: [], blocked: [], missing: [] }
    : await api("/api/delete/preview", { method: "POST", json: body });
  if (seq !== DEL.seq) return;
  DEL.pv = p;
  const n = p.rows.length, r0 = p.rows[0];
  // Fiche d'une série : son nom en titre, les cases font le récapitulatif
  $("#del-title").textContent = DEL.series ? MF.d?.display || "" : nt(n, "Supprimer {n} titre", "Supprimer {n} titres");
  $("#del-sub").textContent = n ? [L`${size(p.size)} libérés`, ...Object.entries(p.per).map(([k, v]) => `${k} ${fmtN(v)}`),
    p.seerr ? L("demandes Seerr retirées") : ""].filter(Boolean).join(" · ") : "";
  const what = (r) => r.seasons ? seasonsText(r.seasons) : r.type === "Movie" ? L("film") : L("série entière");
  $("#del-rows").replaceChildren(...(DEL.series ? [] : p.rows).slice(0, 100).map((r) => el("div", { class: "del-row" },
    el("span", { class: "nm" }, r.name, el("span", { class: "what" }, " · " + what(r))),
    el("span", { class: "svc" }, r.names.join(", ")), el("span", { class: "sz" }, size(r.size)))),
    ...(n > 100 ? [el("div", { class: "del-row muted" }, nt(n - 100, "… et {n} autre", "… et {n} autres"))] : []));
  const skip = [];
  if (p.protected.length) {
    const tags = [...new Set(p.protected.flatMap((x) => x.tags))];
    skip.push(el("p", {}, ...tags.map((t) => el("span", { class: "chip inc" }, t)),
      nt(p.protected.length, "{n} titre protégé écarté", "{n} titres protégés écartés"), el("span", { class: "names" }, listOf(p.protected.map((x) => x.name)))));
  }
  if (p.blocked.length) {
    const svcs = [...new Set(p.blocked.flatMap((x) => x.services))].join(", ");
    skip.push(el("p", {}, nt(p.blocked.length, "{n} titre écarté", "{n} titres écartés"), L`: suppression coupée pour ${svcs}`,
      el("button", { type: "button", class: "link", onclick: () => { $("#del-dlg").close(); closeMedia(); setTab("settings"); openSub("set-delete"); } }, L("Réglages"))));
  }
  if (p.missing.length) skip.push(el("p", {}, nt(p.missing.length, "{n} titre hors de Radarr et Sonarr", "{n} titres hors de Radarr et Sonarr"),
    el("span", { class: "names" }, listOf(p.missing.map((x) => x.name)))));
  $("#del-skip").replaceChildren(...skip);
  $("#del-go").textContent = !DEL.series ? nt(n, "Supprimer {n} titre", "Supprimer {n} titres")
    : r0?.seasons ? nt(r0.seasons.length, "Supprimer {n} saison", "Supprimer {n} saisons") + " · " + size(p.size)
    : L`Supprimer la série · ${size(p.size)}`;
  $("#del-go").disabled = !n;
}
$("#del-cancel").addEventListener("click", () => $("#del-dlg").close());
$("#del-go").addEventListener("click", guard(async () => {
  const b = /** @type {HTMLButtonElement} */ ($("#del-go"));
  if (DEL.files) {
    b.disabled = true;
    try { await delFiles(MF.d, MF.parts.kind === "radarr" ? {} : delFilesBody(), /** @type {HTMLInputElement} */ ($("#del-search")).checked); }
    finally { b.disabled = false; }
    return $("#del-dlg").close();
  }
  b.disabled = true;
  try {
    const r = await api("/api/delete", { method: "POST", json: delBody() });
    toast([nt(r.done, "{n} titre supprimé", "{n} titres supprimés"), r.bytes ? L`${size(r.bytes)} libérés` : "",
      r.failed.length ? nt(r.failed.length, "{n} erreur (voir le Journal)", "{n} erreurs (voir le Journal)") : ""].filter(Boolean).join(" · "), !r.failed.length);
  } finally { b.disabled = false; }
  $("#del-dlg").close();
  if (DEL.from === "sel") setSel(false);
  if (DEL.from === "fiche") {
    const whole = !delBody().seasons[DEL.series];
    if (whole) closeMedia(); else guard(openMedia)(MF.id, false);
  }
  pageGuard("tab-items", loadItems)();
  refreshMenuCounts().catch(() => {});
}));
$("#mf-del").addEventListener("click", () => {
  const d = MF.d;
  if (d) guard(openDelete)([d.id], d.type === "Series" ? d.id : "", "fiche");
});
// Réglages › Suppression : un interrupteur par instance de Radarr et de Sonarr, et Seerr (coupés par défaut).
function renderDelSvcs() {
  const input = form.elements.delete_allowed, on = new Set(String(input.value || "").split(",").filter(Boolean));
  const svcs = [...(CONN.arr || []).map((a) => [a.id, a.name]), ...(CONN.seerr?.set ? [["seerr", "Seerr"]] : [])];
  $("#del-svcs").replaceChildren(...(svcs.length ? svcs.map(([id, name]) => el("li", {}, el("label", { class: "check" },
    el("input", { type: "checkbox", class: "sw", role: "switch", checked: on.has(id), onchange: (e) => {
      if (e.target.checked) on.add(id); else on.delete(id);
      input.value = [...on].join(",");
    } }), " ", name))) : [el("li", { class: "muted" }, L("Radarr, Sonarr ou Seerr à connecter d'abord."))]));
}

// Fiche d'un titre : ses tags (un clic sur ✕ le retire), un champ pour en ajouter, le lien vers Radarr ou Sonarr.
function renderMediaTags(d) {
  const a = d.arr;
  acFiche(d);
  if (MF.d?.id !== d.id) tagForm(false);
  MF.d = d;
  $("#mf-del").hidden = !d.can_delete;
  $("#mf-tagbox").hidden = !a;
  $("#mf-arr").hidden = !a?.url;
  document.querySelectorAll(".mf-arr-x").forEach((x) => x.remove());
  if (!a) return;
  $("#mf-arr").href = a.url;
  $("#mf-arr").className = "btn";
  $("#mf-arr").textContent = a.name;
  // Titre présent dans plusieurs instances (« Sonarr », « Sonarr 4K ») : un lien pour chacune
  $("#mf-arr").after(...(a.pages || []).slice(1).map((pg) => el("a", { class: "btn mf-arr-x", href: pg.url, target: "_blank", rel: "noopener noreferrer" }, pg.name)));
  $("#mf-taglist").replaceChildren(...(a.tags.length ? a.tags.map((t) => el("span", { class: "chip tag" }, t,
    el("button", { type: "button", class: "x", "aria-label": L`Retirer le tag ${t}`, title: L`Retirer le tag ${t}`,
      onclick: guard(() => mediaTag(d.id, t, false)) }, "✕"))) : []));
}
/** Ouvre ou ferme le champ d'ajout d'un tag (bouton « + » du coin des tags). @param {boolean} open */
function tagForm(open) {
  $("#mf-tagadd").hidden = !open;
  $("#mf-tagplus").setAttribute("aria-expanded", String(open));
  if (open) $("#mf-tagin").focus();
}
$("#mf-tagplus").addEventListener("click", () => tagForm($("#mf-tagadd").hidden));
// Le champ reste ouvert pour enchaîner les tags ; un clic hors du coin des tags ou Échap le ferme (23 décembre 2026).
document.addEventListener("pointerdown", (e) => {
  if (!$("#mf-tagadd").hidden && !$("#mf-tagbox").contains(/** @type {Node} */ (e.target))) tagForm(false);
});
$("#mf-tagin").addEventListener("keydown", (e) => {
  if (/** @type {KeyboardEvent} */ (e).key !== "Escape") return;
  e.preventDefault(); e.stopPropagation();
  tagForm(false); $("#mf-tagplus").focus();
});
async function mediaTag(id, label, add) {
  await api("/api/tags/apply", { method: "POST", json: { items: [id], label, add } });
  const d = await api("/api/items/" + id);
  if (MF.id !== id) return;
  renderMediaTags(d);
  ($("#mf-tagadd").hidden ? $("#mf-tagplus") : $("#mf-tagin")).focus();
}
$("#mf-tagadd").addEventListener("submit", guard(async (e) => {
  e.preventDefault();
  const v = $("#mf-tagin").value.trim();
  if (!v) return;
  await mediaTag(MF.id, v, true);
  $("#mf-tagin").value = "";
}));

// Page Tags (maquette tags2 validée le 22 décembre 2026) : la liste des tags de Radarr et Sonarr, leurs titres et
// leur taille ; « Voir dans la Médiathèque », renommer, supprimer, « Nouveau tag ». La pose en masse se fait depuis la
// sélection de la Médiathèque. Un tag de plateforme (icône) est posé et retiré par le scan.
/** Icône en traits (24 × 24) : d est le tracé, circle un rond [cx, cy, r]. @param {string} d @param {number[]} [circle] */
function strokeIcon(d, circle) {
  const svg = document.createElementNS(SVGNS, "svg");
  svg.setAttribute("viewBox", "0 0 24 24"); svg.setAttribute("aria-hidden", "true"); svg.setAttribute("class", "ico");
  const p = document.createElementNS(SVGNS, "path");
  p.setAttribute("d", d);
  svg.append(p);
  if (circle) {
    const c = document.createElementNS(SVGNS, "circle");
    c.setAttribute("cx", String(circle[0])); c.setAttribute("cy", String(circle[1])); c.setAttribute("r", String(circle[2]));
    svg.append(c);
  }
  return svg;
}
const ICO_STREAM = () => strokeIcon("M16.2 7.8a6 6 0 0 1 0 8.4M7.8 16.2a6 6 0 0 1 0-8.4M19 5a10 10 0 0 1 0 14M5 19A10 10 0 0 1 5 5", [12, 12, 2]);
const ICO_EDIT = () => strokeIcon("M17 3a2.85 2.85 0 0 1 4 4L7.5 20.5 2 22l1.5-5.5z");
const ICO_DEL = () => strokeIcon("M18 6 6 18M6 6l12 12");
const ICO_LIB = () => strokeIcon("M4 4h7v7H4zM13 4h7v7h-7zM4 13h7v7H4zM13 13h7v7h-7z");
// Puce d'un tag : marquée s'il est protégé (Réglages › Suppression).
function tagChip(label, o) {
  const cls = o.protected?.includes(label) ? " t-exc" : "";
  return el("span", { class: "tchip" + cls }, label);
}
const autoChip = (name) => el("span", { class: "tchip auto", title: L("Tag de plateforme : posé et retiré par le scan d'après la dispo en streaming") }, ICO_STREAM(), name);
const TG = { edit: "" };
async function loadTags() {
  const o = await api("/api/tags");
  renderTags(o);
}
function renderTags(o) {
  const on = Object.values(o.services).some(Boolean);
  const s = o.sync || {};
  $("#tags-sub").textContent = !on ? L("Radarr et Sonarr ne sont pas configurés.")
    : o.running ? L("Lecture de Radarr et Sonarr en cours…")
    : [L("Radarr et Sonarr"), nt(o.tags.length, "{n} tag", "{n} tags"), s.at ? L`relus ${lowerDay(ago(s.at))}` : L("pas encore relus")].join(" · ");
  $("#tags-sync").disabled = !on || o.running;
  if (!on) {
    $("#tags-body").replaceChildren(el("p", { class: "muted" }, L("Renseignez l'adresse et la clé de Radarr ou de Sonarr dans les Réglages."), " ",
      el("button", { type: "button", class: "link", onclick: () => guard(openConn)("radarr") }, L("Ouvrir les réglages"))));
    return;
  }
  const rename = (t) => guard(async (e) => {
    e.preventDefault();
    const v = /** @type {HTMLInputElement} */ (e.target.elements.label).value.trim();
    TG.edit = "";
    if (!v || v === t.label) return renderTags(o);
    const r = await api(`/api/tags/${encodeURIComponent(t.label)}`, { method: "PUT", json: { label: v } });
    toast(L`Tag ${t.label} renommé en ${r.label}`, true);
    renderTags(r);
  });
  const remove = (t) => guard(async () => {
    const msg = [L`Supprimer le tag ${t.label} dans Radarr et Sonarr ?`,
      t.count ? L`Il est retiré de ${nt(t.count, "{n} titre", "{n} titres")}.` : "",
      t.auto ? L`Le scan le reposera tant que ${t.auto} est cochée dans Réglages › Streaming.` : ""].filter(Boolean).join(" ");
    if (!confirm(msg)) return;
    const r = await api(`/api/tags/${encodeURIComponent(t.label)}`, { method: "DELETE" });
    toast(L`Tag ${r.label} supprimé`, true);
    renderTags(r);
  });
  const row = (t) => {
    const editing = TG.edit === t.label;
    const name = editing
      ? el("form", { class: "tg-ren", onsubmit: rename(t) },
        el("input", { name: "label", value: t.label, maxlength: 40, required: true, autocomplete: "off", spellcheck: "false",
          "aria-label": L`Nouveau nom du tag ${t.label}`, onkeydown: (e) => { if (e.key === "Escape") { e.stopPropagation(); TG.edit = ""; renderTags(o); } } }),
        el("button", { type: "submit", class: "small primary" }, L("Renommer")),
        el("button", { type: "button", class: "small", onclick: () => { TG.edit = ""; renderTags(o); } }, L("Annuler")))
      : el("span", { class: "tg-name" }, tagChip(t.label, o), t.auto ? autoChip(t.auto) : "");
    return el("tr", {},
      el("th", { scope: "row" }, name),
      el("td", { class: "num" }, fmt(t.count)),
      el("td", { class: "num" }, t.count ? size(t.size) : "—"),
      el("td", { class: "tg-act" }, el("div", { class: "tg-acts" },
        t.count ? el("button", { type: "button", class: "tg-btn", title: L("Voir dans la Médiathèque"), "aria-label": L`Voir ${t.label} dans la Médiathèque`,
          onclick: () => goList("", "all", false, { tag: t.label }) }, ICO_LIB()) : "",
        el("button", { type: "button", class: "tg-btn", title: L("Renommer"), "aria-label": L`Renommer ${t.label}`,
          onclick: () => { TG.edit = t.label; renderTags(o); $("#tags-body .tg-ren input")?.focus(); } }, ICO_EDIT()),
        el("button", { type: "button", class: "tg-btn danger", title: L("Supprimer"), "aria-label": L`Supprimer ${t.label}`, onclick: remove(t) }, ICO_DEL()))));
  };
  const table = el("table", { class: "tags-table" },
    el("thead", {}, el("tr", {}, el("th", { scope: "col" }, L("Tag")), el("th", { scope: "col", class: "num" }, L("Titres")),
      el("th", { scope: "col", class: "num" }, L("Taille")), el("th", { scope: "col" }, el("span", { class: "sr-only" }, L("Actions"))))),
    el("tbody", {}, ...o.tags.map(row)));
  const note = s.error ? el("p", { class: "tags-note err" }, s.error) : "";
  $("#tags-body").replaceChildren(o.tags.length ? el("div", { class: "tags-wrap" }, table) : el("p", { class: "muted" }, L("Aucun tag.")), note);
  if (o.running) setTimeout(() => { if ($("#tab-settings").dataset.sub === "set-tags") guard(loadTags)(); }, 3000);
}
function openTagSettings() {
  if (document.body.dataset.tab !== "settings") setTab("settings");
  openSub("set-tags");
}
$("#tags-sync").addEventListener("click", guard(async () => renderTags(await api("/api/tags/sync", { method: "POST" }))));

// Réglages > Streaming : une ligne par plateforme, une case « abonné » et le tag posé (son nom par défaut). Les 7 de
// départ, celles déjà ajoutées, puis toutes celles que TMDB connaît pour le pays, avec une recherche (carte du
// 28 décembre 2026) ; les cochées d'abord.
const PLATFORMS = { netflix: "Netflix", prime: "Prime Video", disney: "Disney+", apple: "Apple TV+", canal: "Canal+", paramount: "Paramount+", max: "Max" };
const PLAT = { map: /** @type {Record<string, string>} */ ({}), extra: /** @type {Record<string, string>} */ ({}),
  cat: /** @type {any[] | null} */ (null), country: "", seq: 0 };
/** Tag proposé pour une plateforme ajoutée : son nom en minuscules et tirets. @param {string} name */
const platTag = (name) => fold(name).replace(/\+/g, "plus").replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 40);
function renderPlatforms(map, extra = {}) {
  PLAT.map = { ...map }; PLAT.extra = { ...extra };
  platDraw();
  guard(platLoad)();
}
/** Catalogue des plateformes du pays choisi (relu par le serveur chaque semaine). */
async function platLoad() {
  const country = /** @type {HTMLSelectElement} */ (form.elements.namedItem("streaming_country")).value || "FR";
  if (PLAT.cat && PLAT.country === country) return;
  const n = ++PLAT.seq, d = await api(`/api/streaming/providers?country=${country}`);
  if (n !== PLAT.seq) return;
  Object.assign(PLAT, platState());
  PLAT.cat = d.items; PLAT.country = country;
  platDraw();
}
function platDraw() {
  const rows = new Map(Object.entries(PLATFORMS));
  for (const [k, name] of Object.entries(PLAT.extra)) if (!rows.has(k)) rows.set(k, name);
  for (const x of PLAT.cat || []) if (!rows.has(x.key)) rows.set(x.key, x.name);
  const all = [...rows].sort((a, b) => Number(b[0] in PLAT.map) - Number(a[0] in PLAT.map));
  const q = /** @type {HTMLInputElement} */ ($("#plat-q"));
  $("#plats").replaceChildren(...all.map(([k, name]) => {
    const tag = el("input", { "data-plat-tag": k, value: PLAT.map[k] || (k in PLATFORMS ? k : platTag(name)), maxlength: 40,
      "aria-label": L`Tag posé pour ${name}`, autocomplete: "off", hidden: !(k in PLAT.map) });
    return el("li", { "data-name": fold(name) },
      el("label", { class: "check" }, el("input", { type: "checkbox", class: "sw", role: "switch", "data-plat": k, "data-plat-name": name,
        checked: k in PLAT.map, onchange: (e) => { tag.hidden = !e.currentTarget.checked; } }), " ", name), tag);
  }));
  platFilter(q.value);
}
/** @param {string} v */
function platFilter(v) {
  const q = fold(v.trim());
  for (const li of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("#plats > li"))) li.hidden = !!q && !li.dataset.name.includes(q);
}
/** Plateformes cochées et leur tag, telles qu'à l'écran. */
function platState() {
  const map = {}, extra = {};
  for (const c of /** @type {NodeListOf<HTMLInputElement>} */ (document.querySelectorAll("#plats input[data-plat]"))) {
    const k = c.dataset.plat;
    if (!c.checked) continue;
    map[k] = /** @type {HTMLInputElement} */ ($(`#plats input[data-plat-tag="${k}"]`)).value.trim() || (k in PLATFORMS ? k : platTag(c.dataset.platName));
    if (!(k in PLATFORMS)) extra[k] = c.dataset.platName;
  }
  return { map, extra };
}
$("#plat-q").addEventListener("input", (e) => platFilter(/** @type {HTMLInputElement} */ (e.target).value));
form.elements.namedItem("streaming_country")?.addEventListener("change", () => guard(platLoad)());
// Réglages › Analyse des fichiers : taille attendue d'un fichier par résolution et codec, pour un film et pour un
// épisode (demande du 22 décembre 2026). Au-delà : « Trop gros » dans la Médiathèque. Case vide : pas de limite.
const SZT_RES = ["4K", "1080p", "720p", "SD"], SZT_CODECS = ["H.264", "H.265", "AV1"];
function renderSizeTargets(map) {
  const table = (kind, title) => el("table", { class: "szt-t" },
    el("caption", {}, title),
    el("thead", {}, el("tr", {}, el("th", { scope: "col" }, el("span", { class: "sr-only" }, L("Résolution"))),
      ...SZT_CODECS.map((c) => el("th", { scope: "col" }, c)))),
    el("tbody", {}, ...SZT_RES.map((r) => el("tr", {}, el("th", { scope: "row" }, r),
      ...SZT_CODECS.map((c) => el("td", {}, el("input", { type: "number", inputmode: "decimal", min: "0.1", max: "1000", step: "0.1",
        "data-st": `${kind}|${r}|${c}`, value: map?.[kind]?.[`${r}|${c}`] ?? "", placeholder: "–",
        "aria-label": L`${title}, ${r} ${c} (Go)` })))))));
  $("#szt").replaceChildren(table("movie", L("Film")), table("episode", L("Épisode de série")));
}
// --- Réglages › Score de qualité et Recommandations -------------------------------------------------------------
// Réglages › Score de qualité (retour du 28 décembre 2026) : préréglages des poids, barre des parties, barème replié par
// partie (une ligne par critère, une pastille par valeur) ; le calcul ne change pas.
const SC_TNAME = { res: "Résolution", vcodec: "Codec vidéo", hdr: "HDR", acodec: "Codec audio", ch: "Canaux", langs: "Langues", size: "Taille" };
const SC_VAL = { unknown: "Inconnu", old: "Ancien", atmos: "Atmos", ok: "Cohérente", over: "Trop grande", under: "Trop petite" };
const scVal = (k) => SC_VAL[k] ? L(SC_VAL[k]) : k;
const SC_WEIGHTS = { video: "Vidéo", audio: "Audio", languages: "Langues", size: "Taille" };
const SC_COL = { video: "#8b5cf6", audio: "#22c55e", languages: "#eab308", size: "#38bdf8" };
const SC_PRESETS = /** @type {Record<string, [string, number[]?]>} */ ({ bal: ["Équilibré", [50, 20, 15, 15]], img: ["Image d'abord", [65, 15, 10, 10]],
  snd: ["Son d'abord", [35, 40, 15, 10]], lang: ["Langues d'abord", [35, 15, 40, 10]], own: ["Personnalisé"] });
const SC_RULES = /** @type {Record<string, [string, string?]>} */ ({
  very_low_score: ["Score très faible, sous", "points"], low_score: ["Score faible, sous", "points"],
  old_codec_hd: ["Ancien codec vidéo en 720p, 1080p ou 4K"], poor_audio_channels_hd: ["Audio mono ou stéréo en 1080p ou 4K"],
  large_720p: ["Film 720p lourd, au-delà de", "Go"], very_large_720p: ["Film 720p excessivement lourd, au-delà de", "Go"],
  large_1080p: ["Film 1080p lourd, au-delà de", "Go"], very_large_1080p: ["Film 1080p excessivement lourd, au-delà de", "Go"],
  large_4k: ["Film 4K lourd, au-delà de", "Go"], very_large_4k: ["Film 4K excessivement lourd, au-delà de", "Go"],
  old_codec_large: ["Film avec un ancien codec, au-delà de", "Go"], high_bitrate_1080p: ["Débit élevé en 1080p, au-delà de", "Mb/s"],
  high_bitrate_4k: ["Débit élevé en 4K, au-delà de", "Mb/s"], no_french_audio: ["Aucune piste audio française"],
  vo_without_french_subs: ["VO sans sous-titres français"], lang_check: ["Langue à vérifier : le nom du fichier annonce du français, la piste non"],
  season_res: ["Saison dans une autre résolution que la série"], season_vcodec: ["Saison dans un autre codec vidéo que la série"],
  season_ch: ["Saison avec d'autres canaux audio que la série"], season_langs: ["Saison dans d'autres langues audio que la série"],
  season_low_score: ["Saison au score plus bas que les autres, d'au moins", "points"],
  season_large: ["Saison plus lourde que les autres, au moins", "fois la moyenne"] });
let SC = null;  // réponse de /api/score/settings (valeurs par défaut, bornes, règles créées, titres touchés)
const scNum = (attrs, value, label) => el("input", { type: "number", inputmode: "decimal", step: "any", value: String(value), "aria-label": label, ...attrs });
function renderScoreSettings(d) {
  SC = d; RR.custom = structuredClone(d.custom);
  scRender(d.points); rrRender(d.rules);
}
function scRender(points) {
  const d = SC, bar = el("div", { class: "sc-bar", "aria-hidden": "true" });
  const preset = el("div", { class: "seg sc-pre", role: "group", "aria-label": L("Préréglage") });
  const w = (k) => /** @type {HTMLInputElement} */ ($(`#sc-set [data-scw=${k}]`));
  const sync = () => {
    const v = Object.keys(SC_WEIGHTS).map((k) => Number(w(k).value) || 0);
    bar.replaceChildren(...Object.keys(SC_WEIGHTS).map((k, i) => el("i", { style: `flex:${v[i]};background:${SC_COL[k]}` })));
    rqPress(preset, Object.keys(SC_PRESETS).find((p) => SC_PRESETS[p][1]?.every((x, i) => x === v[i])) || "own");
  };
  preset.append(...Object.entries(SC_PRESETS).map(([k, [name, v]]) => el("button", { type: "button", "data-v": k, onclick: () => {
    if (v) Object.keys(SC_WEIGHTS).forEach((p, i) => { w(p).value = String(v[i]); }); else w("video").focus();
    sync();
  } }, L(name))));
  const weights = el("div", { class: "sc-w" }, ...Object.entries(SC_WEIGHTS).map(([k, name]) => el("label", {},
    el("b", {}, el("i", { style: `background:${SC_COL[k]}` }), L(name)), scNum({ min: "0", max: "100", "data-scw": k, oninput: sync }, points.weights[k], L`Poids : ${L(name)}`))));
  const parts = SCORE_PARTS.map(([k, name, tables]) => el("details", { class: "sc-det" },
    el("summary", {}, el("i", { style: `background:${SC_COL[k]}` }), L(name), el("span", { class: "muted" }, tables.length > 1 ? tables.map((t) => L(SC_TNAME[t])).join(" · ")
      : nt(Object.keys(d.default_points[tables[0]]).length, "{n} valeur", "{n} valeurs"))),
    ...tables.map((t) => el("div", { class: "sc-row" }, el("span", { class: "muted" }, L(SC_TNAME[t])), el("div", { class: "sc-ch" },
      ...Object.keys(d.default_points[t]).map((v) => el("label", {}, scVal(v),
        scNum({ min: "0", max: "100", "data-scp": `${t}|${v}` }, points[t][v], L`${L(SC_TNAME[t])}, ${scVal(v)} (points)`))))))));
  $("#sc-set").replaceChildren(
    el("h4", { class: "sub-h" }, L("Préréglage")), preset,
    el("h4", { class: "sub-h" }, L("Poids des parties")), bar, weights,
    el("h4", { class: "sub-h" }, L("Barème (points par valeur)")), ...parts,
    el("div", { class: "row-acts" }, el("button", { type: "button", onclick: () => scRender(SC.default_points) }, L("Valeurs par défaut"))));
  sync();
}
// Réglages › Recommandations (retour du 28 décembre 2026) : les règles prédéfinies (activer, seuil, gravité) et celles
// créées ici, à un ou plusieurs critères ; un tableau groupé par type sur ordinateur, des cartes sur téléphone. Créer,
// modifier ou supprimer une règle l'enregistre tout de suite ; le reste, avec « Enregistrer ».
const RR = { f: "", custom: /** @type {any[]} */ ([]) };
const RR_SEV = ["Faible", "Moyenne", "Forte"];
const RR_F = { res: "Résolution", vcodec: "Codec vidéo", hdr: "HDR", acodec: "Codec audio", ch: "Canaux audio", version: "Version",
  lang: "Langues audio", sub: "Sous-titres", size: "Taille", bitrate: "Débit", score: "Score" };
const RR_OP = { is: "est", not: "n'est pas", has: "avec", lacks: "sans", gt: "plus de", lt: "moins de", gte: "au moins" };
const RR_UNIT = { size: "Go", bitrate: "Mb/s", score: "points" }, RR_DEF = { size: 20, bitrate: 25, score: 50 };
const rrVal = (f, v) => f === "lang" || f === "sub" ? audioLang(v) : scVal(v);
const rrCrit = (r) => r.crit.map((c) => `${L(RR_F[c.f])} ${L(RR_OP[c.op])} ${RR_UNIT[c.f] ? `${c.v} ${L(RR_UNIT[c.f])}` : rrVal(c.f, c.v)}`).join(r.mode === "any" ? L(" ou ") : " · ");
const rrName = (id) => SC_RULES[id] ? L(SC_RULES[id][0]) : SC?.custom.find((r) => r.id === id)?.text || id;
const rrSev = (v, label, on) => el("label", { class: "rr-sev lv" + v }, el("i"), el("select", { "aria-label": L`Gravité : ${label}`,
  onchange: (e) => { e.target.parentElement.className = "rr-sev lv" + e.target.value; on(Number(e.target.value)); } },
...RR_SEV.map((n, i) => el("option", { value: String(i + 1), selected: i + 1 === v }, L(n)))));
function rrRender(rules) {
  const d = SC, rows = [], types = Object.keys(RECO_NAMES).filter((t) => t !== "none");
  const link = (id) => el("button", { type: "button", class: "link rr-n", onclick: () => { RC.rule = id; RC.ign = false; rcOpen(); } }, nt(d.counts[id] || 0, "{n} titre", "{n} titres"));
  const sw = (attrs, on, label, set = (_) => {}) => el("input", { type: "checkbox", class: "sw", role: "switch", checked: on, "aria-label": label, ...attrs,
    onchange: (e) => { e.target.closest(".rr-row").classList.toggle("off", !e.target.checked); set(e.target.checked); } });
  const row = (t, on, ...cells) => el("div", { class: "rr-row" + (on ? "" : " off"), "data-t": t }, ...cells);
  const ib = (title, label, d, onclick) => el("button", { type: "button", class: "rr-ib", title, "aria-label": label, onclick }, svgPath(d));
  for (const t of types) {
    rows.push(el("div", { class: "rr-g", "data-t": t }, RECO_NAMES[t]));
    for (const id of Object.keys(d.meta).filter((x) => d.meta[x].type === t)) {
      const [label, unit] = SC_RULES[id] || [id], p = d.meta[id].params[0], r = rules[id];
      rows.push(row(t, r.on, sw({ "data-scr": id }, r.on, L(label)),
        el("span", { class: "rr-tx" }, L(label), p ? scNum({ min: String(d.limits[p][0]), max: String(d.limits[p][1]), "data-scr-p": `${id}|${p}` }, r[p], L`${L(label)} (${L(unit || "")})`) : "",
          unit ? el("span", { class: "muted" }, L(unit)) : ""),
        el("span", { "data-scr-s": id, "data-v": r.sev }, rrSev(r.sev, L(label), (v) => { /** @type {HTMLElement} */ ($(`#rr-set [data-scr-s=${id}]`)).dataset.v = String(v); })),
        link(id), el("span")));
    }
  }
  if (RR.custom.length) rows.push(el("div", { class: "rr-g", "data-t": "mine" }, L("Mes règles")));
  for (const r of RR.custom) {
    rows.push(row("mine", r.on, sw({}, r.on, r.text, (on) => { r.on = on; }),
      el("span", { class: "rr-tx" }, el("span", {}, r.text, " ", el("span", { class: "rr-mine" }, L("Ma règle"))), el("small", { class: "muted" }, rrCrit(r))),
      rrSev(r.sev, r.text, (v) => { r.sev = v; }), link(r.id),
      el("span", { class: "rr-ac" }, ib(L("Modifier"), L`Modifier : ${r.text}`, "M4 20h4L19 9l-4-4L4 16zM14 6l4 4", () => rrDlg(r)),
        ib(L("Supprimer"), L`Supprimer : ${r.text}`, IC.trash, guard(async () => {
          if (await acConfirm(L`Supprimer la règle « ${r.text} » ?`, "", L("Supprimer"))) await rrSave(RR.custom.filter((x) => x !== r));
        })))));
  }
  const count = (t) => rows.filter((x) => x.classList.contains("rr-row") && (!t || x.dataset.t === t)).length;
  const flt = el("div", { class: "rr-flt", role: "group", "aria-label": L("Type") }, ...[["", L("Toutes")], ...types.map((t) => [t, RECO_NAMES[t]]), ["mine", L("Mes règles")]]
    .filter(([t]) => t !== "mine" || RR.custom.length).map(([t, name]) => el("button", { type: "button", class: "ac-fb", "data-v": t, onclick: () => { RR.f = t; filter(); } },
      name, " ", el("span", { class: "n" }, fmt(count(t))))));
  const filter = () => { for (const x of rows) x.hidden = !!RR.f && x.dataset.t !== RR.f; rqPress(flt, RR.f); };
  $("#rr-set").replaceChildren(el("div", { class: "rr-top" }, flt, el("button", { type: "button", class: "primary", onclick: () => rrDlg() }, svgPath(IC.add), L("Créer une règle"))),
    el("div", { class: "rr-list" }, el("div", { class: "rr-row rr-hd", "aria-hidden": "true" }, el("span"), el("span", {}, L("Règle")), el("span", {}, L("Gravité")), el("span", {}, L("Touche")), el("span")), ...rows),
    el("div", { class: "row-acts" }, el("button", { type: "button", onclick: () => rrRender(SC.default_rules) }, L("Valeurs par défaut"))));
  if (RR.f === "mine" && !RR.custom.length) RR.f = "";
  filter();
}
// Règles prédéfinies telles qu'elles sont à l'écran (pas encore enregistrées) : gardées quand une règle créée est enregistrée.
function rrRules() {
  const rules = {};
  for (const i of document.querySelectorAll("#rr-set [data-scr]")) rules[i.dataset.scr] = { on: i.checked };
  for (const i of document.querySelectorAll("#rr-set [data-scr-p]")) { const [id, p] = i.dataset.scrP.split("|"); rules[id][p] = i.value; }
  for (const i of document.querySelectorAll("#rr-set [data-scr-s]")) rules[i.dataset.scrS].sev = Number(i.dataset.v);
  return rules;
}
async function rrSave(list) {
  const rules = rrRules();
  await api("/api/settings", { method: "PUT", json: { score_custom: list } });
  const d = await api("/api/score/settings");
  Object.assign(SC, { custom: d.custom, counts: d.counts });
  RR.custom = structuredClone(d.custom);
  rrRender(rules);
  toast(L("Règle enregistrée"), true);
}
// « Créer une règle » : texte, critères (tous ou au moins un), type, gravité, films ou séries ; l'aperçu compte les titres
// touchés aujourd'hui.
function rrDlg(r0 = null) {
  const r = r0 ? structuredClone(r0) : { text: "", mode: "all", crit: [{ f: "res", op: "is", v: "1080p" }], type: "quality", sev: 2, kind: "all", on: true };
  let tm = 0, seq = 0;
  const pv = el("p", { class: "rr-prev", role: "status" });
  const prev = () => { clearTimeout(tm); tm = setTimeout(async () => {
    const s = ++seq, p = await api("/api/score/preview", { json: { ...r, text: r.text.trim() || "-" } }).catch(() => null);
    if (s === seq && p) pv.replaceChildren(nt(p.count, "Touche {n} titre aujourd'hui", "Touche {n} titres aujourd'hui"),
      p.names.length ? el("small", { class: "muted" }, p.names.join(", ") + (p.count > p.names.length ? `, +${p.count - p.names.length}` : "")) : "");
  }, 250); };
  const seg = (vals, cur, set, label) => { const box = el("div", { class: "seg", role: "group", "aria-label": label }, ...vals.map(([v, t]) =>
    el("button", { type: "button", "data-v": v, "aria-pressed": String(v === cur), onclick: () => { rqPress(box, v); set(v); } }, t))); return box; };
  const opt = (v, t, cur) => el("option", { value: String(v), selected: String(v) === String(cur) }, t);
  const list = el("div", { class: "rr-cr" });
  const draw = () => { list.replaceChildren(...r.crit.flatMap((c, i) => {
    const { ops, values } = SC.crit[c.f];
    const val = typeof values[0] === "number" ? el("span", { class: "rr-num" }, scNum({ min: String(values[0]), max: String(values[1]),
      oninput: (e) => { c.v = Number(e.target.value); prev(); } }, c.v, L("Valeur")), el("span", { class: "muted" }, L(RR_UNIT[c.f])))
      : el("select", { "aria-label": L("Valeur"), onchange: (e) => { c.v = e.target.value; prev(); } }, ...values.map((v) => opt(v, rrVal(c.f, v), c.v)));
    return [i ? el("span", { class: "rr-and" }, r.mode === "any" ? L("ou") : L("et")) : "", el("div", {},
      el("select", { "aria-label": L("Critère"), onchange: (e) => {
        const f = e.target.value, x = SC.crit[f];
        r.crit[i] = { f, op: x.ops[0], v: typeof x.values[0] === "number" ? RR_DEF[f] : x.values[0] }; draw(); prev();
      } }, ...Object.keys(SC.crit).map((f) => opt(f, L(RR_F[f]), c.f))),
      el("select", { "aria-label": L("Condition"), onchange: (e) => { c.op = e.target.value; prev(); } }, ...ops.map((o) => opt(o, L(RR_OP[o]), c.op))),
      val, el("button", { type: "button", class: "icon-btn", "aria-label": L("Retirer ce critère"), title: L("Retirer ce critère"), disabled: r.crit.length < 2,
        onclick: () => { r.crit.splice(i, 1); draw(); prev(); } }, svgPath("M6 6l12 12M18 6L6 18")))];
  })); };
  draw(); prev();
  acOpen(r0 ? L("Modifier la règle") : L("Créer une règle"), "", [
    el("label", { class: "rr-f" }, L("Texte affiché"), el("input", { value: r.text, maxlength: "140", oninput: (e) => { r.text = e.target.value; } })),
    el("div", { class: "rr-mode" }, el("span", {}, L("Le titre remplit")), seg([["all", L("tous les critères")], ["any", L("au moins un")]], r.mode, (v) => { r.mode = v; draw(); prev(); }, L("Le titre remplit"))),
    list,
    el("button", { type: "button", class: "small rr-add", onclick: () => { r.crit.push({ f: "size", op: "gt", v: 20 }); draw(); prev(); } }, svgPath(IC.add), L("Ajouter un critère")),
    el("div", { class: "rr-two" },
      el("label", { class: "rr-f" }, L("Type"), el("select", { onchange: (e) => { r.type = e.target.value; } },
        ...Object.keys(RECO_NAMES).filter((t) => t !== "none").map((t) => opt(t, RECO_NAMES[t], r.type)))),
      el("div", { class: "rr-f" }, L("Gravité"), seg(RR_SEV.map((n, i) => [String(i + 1), L(n)]), String(r.sev), (v) => { r.sev = Number(v); }, L("Gravité"))),
      el("div", { class: "rr-f" }, L("S'applique à"), seg([["all", L("Tout")], ["Movie", L("Films")], ["Series", L("Séries")]], r.kind, (v) => { r.kind = v; prev(); }, L("S'applique à")))),
    pv], [el("button", { type: "button", onclick: acClose }, L("Annuler")),
    el("button", { type: "button", class: "primary", onclick: guard(async () => {
      if (!r.text.trim()) throw new Error(L("Texte affiché : à remplir"));
      await rrSave(r0 ? RR.custom.map((x) => x === r0 ? r : x) : [...RR.custom, r]);
      acClose();
    }) }, r0 ? L("Enregistrer") : L("Créer la règle"))]);
}
function scorePatch() {
  const points = { weights: {} };
  for (const i of document.querySelectorAll("#sc-set [data-scw]")) points.weights[i.dataset.scw] = i.value;
  for (const i of document.querySelectorAll("#sc-set [data-scp]")) {
    const [t, k] = i.dataset.scp.split("|");
    (points[t] ??= {})[k] = i.value;
  }
  return { score_points: points, score_rules: rrRules(), score_custom: RR.custom };
}
function sizeTargetsPatch() {
  const out = { movie: {}, episode: {} };
  for (const i of document.querySelectorAll("#szt input[data-st]")) {
    const [kind, r, c] = i.dataset.st.split("|");
    if (i.value.trim()) out[kind][`${r}|${c}`] = Number(i.value.replace(",", "."));
  }
  return out;
}
function platformsPatch() {
  const { map, extra } = platState();
  return { streaming_tags: map, streaming_extra: extra };
}

// --- Réglages › Connexions (maquette cx2 validée le 22 décembre 2026) ---------------------------------------------
// Les services ajoutés seulement, par groupe (un groupe vide n'est pas affiché) : état, « Tester » ; un clic sur la
// ligne (ou son chevron, au clavier) déplie son bloc, qui a « Supprimer » (pas de menu « ⋯ » : demande du 23 décembre 2026). « Ajouter un service » ouvre la liste de tous les services ; Radarr et Sonarr peuvent avoir plusieurs
// instances, chacune avec son nom (« Sonarr 4K »). Le bloc de configuration se déplie sous la ligne du service (une
// page sur téléphone). TMDB, Fanart.tv, Seerr et ThePosterDB gardent leurs champs dans le formulaire des Réglages ;
// une instance de Radarr ou de Sonarr s'enregistre à part (nom, adresse, clé). ThePosterDB n'est testé que sur clic
// de son « Tester » (une requête légère, jamais par « Tout tester » : accord du 23 décembre 2026).
const ARR_KINDS = { radarr: "Radarr", sonarr: "Sonarr" };
// Serveurs multimédia ajoutés à côté du principal (« emby ») : leurs titres sont lus au scan, rapprochés de ceux
// déjà connus ; une affiche posée l'est sur chaque serveur qui a le titre.
const SRV_KINDS = { emby: "Emby", jellyfin: "Jellyfin", plex: "Plex" };
const INST_KINDS = { ...ARR_KINDS, ...SRV_KINDS };
/** @type {Record<string, {name: string, use: string, keys?: string[], forget?: boolean, test?: boolean, tag?: string}>} */
const CX = {
  emby: { get name() { return SRV; }, use: L("Titres, affiches, scan"), keys: ["emby_url", "emby_key"] },
  seerr: { name: "Seerr", use: L("Demandes, dispo en streaming après TMDB"), keys: ["seerr_url", "seerr_key"], forget: true, tag: L("demandes, streaming") },
  prowlarr: { name: "Prowlarr", use: L("Indexeurs, santé"), keys: ["prowlarr_url", "prowlarr_key"], forget: true, tag: L("indexeurs") },
  transmission: { name: "Transmission", use: L("File de téléchargement, partage"), keys: ["transmission_url", "transmission_user", "transmission_password"],
    forget: true, tag: L("téléchargement") },
  qbittorrent: { name: "qBittorrent", use: L("File de téléchargement, partage"), keys: ["qbittorrent_url", "qbittorrent_user", "qbittorrent_password"],
    forget: true, tag: L("téléchargement") },
  rutorrent: { name: "ruTorrent", use: L("File de téléchargement"), keys: ["rutorrent_url", "rutorrent_user", "rutorrent_password"],
    forget: true, tag: L("téléchargement") },
  sabnzbd: { name: "SABnzbd", use: L("File de téléchargement"), keys: ["sabnzbd_url", "sabnzbd_key"], forget: true, tag: L("newsgroup") },
  nzbget: { name: "NZBGet", use: L("File de téléchargement"), keys: ["nzbget_url", "nzbget_user", "nzbget_password"], forget: true, tag: L("newsgroup") },
  tmdb: { name: "TMDB", use: L("Affiches, dispo en streaming"), keys: ["tmdb_key"], forget: true, tag: L("affiches, streaming") },
  fanart: { name: "Fanart.tv", use: L("Affiches"), keys: ["fanart_key"], forget: true, tag: L("affiches") },
  tpdb: { name: "ThePosterDB", use: L("Affiches, à l'ouverture d'un titre"), forget: true, tag: L("affiches") },
};
// Liste « Ajouter un service » : par groupe ; soon : pas encore branché.
const CX_PICK = /** @type {[string, [string, string, boolean?][]][]} */ ([
  [L("Serveur multimédia"), [["srv:emby", "Emby"], ["srv:jellyfin", "Jellyfin"], ["srv:plex", "Plex"]]],
  [L("Gestion des médias"), [["radarr", "Radarr"], ["sonarr", "Sonarr"], ["seerr", "Seerr"], ["prowlarr", "Prowlarr"]]],
  [L("Téléchargement"), [["transmission", "Transmission"], ["qbittorrent", "qBittorrent"], ["rutorrent", "ruTorrent"],
    ["sabnzbd", "SABnzbd"], ["nzbget", "NZBGet"]]],
  [L("Sources et données"), [["tmdb", "TMDB"], ["fanart", "Fanart.tv"], ["tpdb", "ThePosterDB"]]],
]);
const ARR_TAG = { radarr: L("films"), sonarr: L("séries") };
/** @type {Record<string, any>} */
let CONN = {};
let cxSvc = "";  // service ou instance ouvert ; « new:sonarr » : instance en cours d'ajout
let cxFilled = "";  // instance dont les champs ont été remplis (les valeurs tapées restent ensuite)
const CX_SHOWN = new Set();  // services pas encore enregistrés, montrés le temps de les renseigner
const isArr = (k) => !!CONN[k]?.kind || k.startsWith("new:");  // une instance (Radarr, Sonarr, serveur ajouté)
const arrKind = (k) => (k.startsWith("new:") ? k.slice(4) : CONN[k]?.kind || "");
const isSrv = (k) => isArr(k) && !!SRV_KINDS[arrKind(k)];
/** @typedef {{name: string, use: string, app?: string, keys?: string[], forget?: boolean, test?: boolean, tag?: string, arr?: boolean}} CxDef */
/** Description d'une ligne : un service fixe (CX) ou une instance de Radarr ou de Sonarr. @returns {CxDef} */
function cxDef(k) {
  if (CX[k]) return CX[k];
  const kind = arrKind(k), app = INST_KINDS[kind] || kind;
  const name = k.startsWith("new:") ? ($("#cxa-name").value.trim() || L`Nouveau ${app}`) : CONN[k]?.name || app;
  return { name, app, use: SRV_KINDS[kind] ? L("Titres, affiches, scan") : kind === "radarr" ? L("Films : tags, taille, lien depuis la fiche")
    : L("Séries : tags, taille, lien depuis la fiche"), forget: !k.startsWith("new:"), arr: true };
}
const hm = (t) => new Date(t * 1000).toLocaleTimeString(LOCALE, { hour: "2-digit", minute: "2-digit" });
const cxWhen = (t) => new Date(t * 1000).toLocaleString(LOCALE, { dateStyle: "medium", timeStyle: "short" });
// État d'un service : couleur de la pastille (ok, ko, info, off), texte, et ✓ ou ✕ s'il vient d'un test.
function cxState(k) {
  const c = CONN[k] || {};
  if (c.busy) return { tone: "info", text: L("Test en cours…") };
  if (k.startsWith("new:")) return c.last ? { tone: c.last.ok ? "ok" : "ko", text: c.last.detail, mark: true } : { tone: "off", text: L("Nouveau") };
  if (k === "tpdb") {
    if (!c.enabled) return { tone: "off", text: L("Source coupée") };
    if (c.paused) return { tone: "ko", text: L`En pause jusqu'à ${hm(c.paused)}`, mark: true };
    if (c.last) return { tone: c.last.ok ? "ok" : "ko", text: c.last.detail, mark: true };
    return { tone: "ok", text: c.cookie ? L("Activée, avec cookie") : L("Activée, sans cookie") };
  }
  const off = (k === "tmdb" || k === "fanart") && c.set && !c.enabled ? L(" · source coupée") : "";
  if (c.last) return { tone: c.last.ok ? "ok" : "ko", text: c.last.detail + off, mark: true };
  if (!c.set) return { tone: "off", text: L("Non connecté") };
  if (c.error) return { tone: "ko", text: c.error, mark: true };  // serveur ajouté : échec de son dernier scan
  if (c.read) return { tone: "ok", text: nt(c.count, "{n} titre", "{n} titres") + " · " + L`lu ${ago(c.read)}` + off };
  if (isSrv(k)) return { tone: "info", text: L("Lu au prochain scan") };
  return { tone: "info", text: L("Pas encore testé") + off };
}
const cxMark = (st) => (st.mark ? (st.tone === "ok" ? "✓ " : "✕ ") : "");
// Un service est « ajouté » : renseigné (ou activé, pour ThePosterDB), ou en train de l'être.
function cxAdded(k) {
  if (k === "emby" || CX_SHOWN.has(k) || k === cxSvc) return true;
  const c = CONN[k] || {};
  return k === "tpdb" ? !!c.enabled : !!(c.set || c.url);
}
/** Lignes de chaque groupe, dans l'ordre. */
function cxGroups() {
  const arr = (CONN.arr || []).map((a) => a.id), srv = (CONN.servers || []).map((a) => a.id);
  const adding = cxSvc.startsWith("new:") && !isSrv(cxSvc) ? [cxSvc] : [];
  const addingSrv = cxSvc.startsWith("new:") && isSrv(cxSvc) ? [cxSvc] : [];
  return /** @type {[string, string[]][]} */ ([[L("Serveur multimédia"), ["emby", ...srv, ...addingSrv]],
    [L("Gestion des médias"), [...arr, ...adding, "seerr", "prowlarr"].filter(cxAdded)],
    [L("Téléchargement"), ["transmission", "qbittorrent", "rutorrent", "sabnzbd", "nzbget"].filter(cxAdded)],
    [L("Sources et données"), ["tmdb", "fanart", "tpdb"].filter(cxAdded)]]).filter(([, ks]) => ks.length);
}
function cxRow(k) {
  const d = cxDef(k), c = CONN[k] || {}, st = cxState(k), set = c.set || !!c.last || k === "tpdb";
  const isNew = k.startsWith("new:");
  return el("div", { class: "cx-row" + (k === cxSvc ? " on" : ""), "data-k": k },
    el("span", { class: "cx-dot " + st.tone, "aria-hidden": "true" }),
    el("span", { class: "cx-name" }, el("b", {}, d.name, d.app && d.app !== d.name && !isNew ? el("small", {}, " · " + d.app) : "", isNew ? el("small", {}, " · " + L("nouveau")) : "")),
    el("span", { class: "cx-url" }, c.url || ""),
    el("span", { class: "cx-st " + st.tone }, cxMark(st) + st.text),
    el("span", { class: "cx-btns" },
      ...(d.test === false || !set || isNew ? [] : [el("button", { type: "button", class: "small cx-tbtn", "data-cx-test": k, "aria-label": L`Tester ${d.name}`, disabled: !!c.busy }, L("Tester"))]),
      el("button", { type: "button", class: "small cx-edit", "data-cx-toggle": k, "aria-expanded": String(k === cxSvc),
        "aria-controls": "cx-ed", "aria-label": `${L("Modifier")} ${d.name}` }, el("span", { class: "cx-etx" }, L("Modifier")), svgIcon("M9 6l6 6-6 6"))));
}
// Bloc de configuration : un seul, déplié sous la ligne du service ouvert (toute la largeur). Toujours dans la
// page, même replié, pour que ses champs restent dans le formulaire des Réglages.
const CX_ED = $("#cx-ed");
function renderConn() {
  $(".cx").append(CX_ED);
  const groups = cxGroups();
  $("#cx-list").replaceChildren(...groups.map(([g, ks]) => {
    const real = ks.filter((k) => !k.startsWith("new:")), ok = real.filter((k) => cxState(k).tone === "ok").length;
    return el("div", { class: "cx-grp" }, el("h4", {}, g, el("span", { class: "n" }, `${ok} / ${real.length}`)), ...ks.map(cxRow));
  }));
  const row = cxSvc && $(`.cx-row[data-k="${cxSvc}"]`);
  if (row) row.after(CX_ED);
  CX_ED.hidden = !row;
  const all = groups.flatMap(([, ks]) => ks).filter((k) => !k.startsWith("new:"));
  const ko = all.filter((k) => cxState(k).tone === "ko").map((k) => cxDef(k).name);
  const ok = all.filter((k) => cxState(k).tone === "ok").length;
  sum("conn", ko.length ? L`En échec : ${ko.join(", ")}` : nt(ok, "{n} service connecté", "{n} services connectés"));
  if (row) renderCxEd();
}
function renderCxEd() {
  if (!cxSvc) return;
  const k = cxSvc, d = cxDef(k), c = CONN[k] || {}, st = cxState(k), arr = isArr(k), isNew = k.startsWith("new:");
  document.querySelectorAll(".cx-f").forEach((f) => (f.hidden = f.dataset.svc !== (arr ? "arr" : k)));
  if (arr && cxFilled !== k) {  // champs remplis à l'ouverture seulement : les valeurs tapées restent
    cxFilled = k;
    const kind = arrKind(k), app = INST_KINDS[kind];
    const n = [...(CONN.arr || []), ...(CONN.servers || [])].filter((a) => a.kind === kind).length
      + (SRV_KINDS[kind] && form.elements.server_kind.value === kind ? 1 : 0);
    $("#cxa-name").value = isNew ? (n ? `${app} ${n + 1}` : app) : c.name || app;
    $("#cxa-url").value = isNew ? "" : c.url || "";
    $("#cxa-url").placeholder = { radarr: "http://radarr:7878", sonarr: "http://sonarr:8989", emby: "http://emby:8096",
      jellyfin: "http://jellyfin:8096", plex: "http://plex:32400" }[kind] || "";
    $("#cxa-key").value = "";
    $("#cxa-key").placeholder = !isNew && c.set ? L("déjà enregistrée (laisser vide pour la conserver)")
      : kind === "plex" ? "X-Plex-Token" : SRV_KINDS[kind] ? "" : "Settings › General › API Key";    const b = $(`.cx-row[data-k="${k}"] .cx-name b`);
    if (isNew && b) b.firstChild.textContent = cxDef(k).name;  // nom proposé, aussi sur la ligne
  }
  $("#cx-ed-title").textContent = isNew ? L`Nouveau ${INST_KINDS[arrKind(k)]}` : d.name;
  $("#cx-ed-state").replaceChildren(el("span", { class: "test-pill " + (st.tone === "ok" || st.tone === "ko" ? st.tone : "busy") }, cxMark(st) + st.text));
  $("#cx-ed-use").textContent = d.use;
  cxSeed(k);
  $("#cx-test").hidden = d.test === false;
  $("#cx-test").disabled = !!c.busy;
  $("#cx-save").hidden = arr;
  $("#cx-arr-save").hidden = !arr;
  $("#cx-arr-save").textContent = isNew ? L("Ajouter") : L("Enregistrer");
  $("#cx-cancel").hidden = !isNew && !CX_SHOWN.has(k);
  $("#cx-forget").hidden = !d.forget || (!arr && k !== "tpdb" && !c.set) || (k === "tpdb" && !c.enabled);
  $("#cx-forget").textContent = L`Supprimer ${d.name}`;
  $("#cx-last").replaceChildren(...[
    c.last && !isNew && L`Dernier test : ${ago(c.last.at)}`,
    c.read && L`Dernière lecture réussie : ${cxWhen(c.read)}`].filter(Boolean).map((t) => el("span", {}, t)));
}
// Partage (demande du 26 décembre 2026) : limites du client dans son bloc de Réglages › Connexions, enregistrées
// par son bouton Enregistrer. Transmission et qBittorrent ; ruTorrent les règle chez lui, SABnzbd et NZBGet n'en ont pas.
const CX_SEED = { data: /** @type {any} */ (null), busy: false };
function cxSeed(k) {
  const box = $(`.cx-f[data-svc="${k}"]`);
  if (!box || box.querySelector(".cx-seed") || !["transmission", "qbittorrent"].includes(k) || !CONN[k]?.set) return;
  if (!CX_SEED.data) {
    if (CX_SEED.busy) return;
    CX_SEED.busy = true;
    api("/api/activity/seed").then((d) => { CX_SEED.data = d; }, () => { CX_SEED.data = { limits: [] }; })
      .finally(() => { CX_SEED.busy = false; if (cxSvc === k) cxSeed(k); });
    return;
  }
  const lim = CX_SEED.data.limits.find((l) => l.client === k);
  if (!lim?.editable) return;
  const sec = el("section", { class: "cx-seed", "data-client": k, "aria-labelledby": `cx-seed-${k}` }, el("h5", { id: `cx-seed-${k}` }, L("Partage")));
  const pair = (label, on, val, attrs) => {
    const box_ = el("input", { type: "checkbox", checked: on }), num = el("input", { type: "number", value: String(val), "aria-label": label, disabled: !on, ...attrs });
    box_.addEventListener("change", () => { num.disabled = !box_.checked; sec.dataset.dirty = "1"; });
    num.addEventListener("input", () => { sec.dataset.dirty = "1"; });
    sec.append(el("span", { class: "cx-seed-r" }, el("label", { class: "check" }, box_, " ", label), num));
    return [box_, num];
  };
  const [ron, r] = pair(L("Ratio maximal"), lim.ratio_on, lim.ratio || 2, { min: "0.1", max: "100", step: "0.1", inputmode: "decimal", "data-seed": "ratio" });
  const [ion, i] = lim.idle_ok ? pair(L("Minutes sans envoi avant l'arrêt"), lim.idle_on, lim.idle || 30, { min: "1", max: "525600", step: "1", inputmode: "numeric", "data-seed": "idle" }) : [null, null];
  const v = (x) => Number(/** @type {HTMLInputElement} */ (x).value.replace(",", "."));
  sec.save = () => api("/api/activity/seed", { method: "PUT", json: { client: k, ratio: /** @type {HTMLInputElement} */ (ron).checked ? v(r) : null,
    idle: ion && /** @type {HTMLInputElement} */ (ion).checked ? Math.round(v(i)) : null } });
  box.append(sec);
}
// Dernière lecture des connexions : ouvrir Connexions juste après l'ouverture des Réglages reprend celle-ci, et la
// liste des services d'Activité n'est relue que si les connexions ont changé (audit de performance du 27 décembre 2026).
let CONN_P = /** @type {Promise<void> | null} */ (null), CONN_AT = 0, CONN_SIG = "";
const recentConn = () => (CONN_P && Date.now() - CONN_AT < 3000 ? CONN_P : loadConn());
function loadConn() {
  CONN_AT = Date.now();
  return (CONN_P = loadConnNow());
}
async function loadConnNow() {
  const busy = Object.fromEntries(Object.entries(CONN).filter(([, v]) => v?.busy));
  const keep = Object.fromEntries(Object.entries(CONN).filter(([k]) => k.startsWith("new:")));
  const got = await api("/api/connections"), sig = JSON.stringify(got);
  CONN = { ...got, ...keep };
  CX_SEED.data = null;
  document.querySelectorAll(".cx-seed:not([data-dirty])").forEach((x) => x.remove());
  for (const a of [...(CONN.arr || []), ...(CONN.servers || [])]) CONN[a.id] = a;
  for (const k of Object.keys(busy)) CONN[k] = { ...CONN[k], busy: true };
  if (cxSvc && !cxSvc.startsWith("new:") && !CONN[cxSvc]) cxSvc = "";  // instance supprimée
  renderConn();
  renderDelSvcs();
  if (CONN_SIG && sig !== CONN_SIG) guard(loadAcServices)();
  CONN_SIG = sig;
}
// Partie ouverte : la liste, avec le bloc du premier service en échec déplié (aucun sinon).
function connOpened() {
  const pick = () => cxGroups().flatMap(([, ks]) => ks).find((k) => cxState(k).tone === "ko") || "";
  cxSvc = cxSvc || pick();
  renderConn();
  recentConn().then(() => { if (!cxSvc && (cxSvc = pick())) renderConn(); }).catch(() => {});
}
/** Déplie le bloc d'un service (lien depuis une autre partie ou page : Sources, Scan, Tags…). Radarr ou Sonarr :
 * leur première instance, ou une nouvelle s'il n'y en a pas. */
function openConn(k, push = true) {
  if (document.body.dataset.tab !== "settings") setTab("settings");
  if ($("#tab-settings").dataset.sub !== "set-conn") openSub("set-conn", push && !wide.matches);
  if (ARR_KINDS[k] && !CONN[k]?.kind) k = (CONN.arr || []).find((a) => a.kind === k)?.id || "new:" + k;
  if (!isArr(k) && !CX[k]) return;
  if (CX[k] && !cxAdded(k)) CX_SHOWN.add(k);
  cxSvc = k;
  renderConn();
  $(`.cx-row[data-k="${k}"]`)?.scrollIntoView({ block: "nearest", behavior: push ? "smooth" : "auto" });
  if (k.startsWith("new:") || CX_SHOWN.has(k)) $(k.startsWith("new:") ? "#cxa-url" : `.cx-f[data-svc="${k}"] input:not([type=checkbox])`)?.focus();
}
/** Clic sur la ligne d'un service ou sur son bouton : déplie son bloc, ou le replie s'il est déjà ouvert. */
function toggleConn(k) {
  if (cxSvc.startsWith("new:") && k !== cxSvc) delete CONN[cxSvc];
  cxSvc = cxSvc === k ? "" : k;
  renderConn();
  if (cxSvc) $(`.cx-row[data-k="${k}"]`)?.scrollIntoView({ block: "nearest", behavior: "smooth" });
}
/** Ferme le bloc d'un service pas encore enregistré (instance nouvelle, service montré pour l'ajouter). */
function cxCancel() {
  if (cxSvc.startsWith("new:")) delete CONN[cxSvc];
  CX_SHOWN.delete(cxSvc);
  cxSvc = "";
  renderConn();
}
const arrTyped = () => ({ name: $("#cxa-name").value.trim(), url: $("#cxa-url").value.trim(), key: $("#cxa-key").value.trim() });
async function cxTest(k) {
  CONN[k] = { ...CONN[k], busy: true };
  renderConn();
  try {
    if (isArr(k)) {  // valeurs tapées si le bloc de l'instance est ouvert, sinon les enregistrées
      const typed = cxSvc === k ? arrTyped() : {};
      const r = await api(`/api/connections/test${k.startsWith("new:") ? "" : "?iid=" + encodeURIComponent(k)}`, { method: "POST", json: { kind: arrKind(k), ...typed } });
      CONN[k] = { ...CONN[k], last: { ...r, at: Date.now() / 1000 } };
    } else {
      const typed = Object.fromEntries((CX[k].keys || []).map((n) => [n, form.elements[n].value]));
      const kind = k === "emby" ? "&kind=" + encodeURIComponent(form.elements.server_kind.value) : "";
      const r = await api(`/api/settings/test?part=${k}${kind}`, { method: "POST", json: typed });
      CONN[k] = { ...CONN[k], last: { ...r[k], at: Date.now() / 1000 } };
      if (k === "emby" && r.emby?.ok) guard(renderEmbyLibs)();  // médiathèques lues pendant le test
    }
  } catch (e) { CONN[k] = { ...CONN[k], last: { ok: false, detail: e.message, at: Date.now() / 1000 } }; }
  finally { delete CONN[k].busy; renderConn(); }
}
/** Enregistre l'instance ouverte : ajout (nouvelle) ou modification. */
async function cxArrSave() {
  const k = cxSvc, t = arrTyped();
  if (k.startsWith("new:")) {
    const r = await api("/api/connections", { method: "POST", json: { kind: arrKind(k), ...t } });
    delete CONN[k];
    toast(L`${t.name || INST_KINDS[arrKind(k)]} ajouté`, true);
    cxSvc = "";
    CONN = { ...r };
    if (SRV_KINDS[arrKind(k)]) {  // serveur ajouté : ses titres lus tout de suite (le principal, s'il n'y en avait pas)
      if (r.id === "emby") await loadSettings();
      guard(runScan)().then(() => loadConn()).catch(() => {});
    }
  } else {
    CONN = { ...(await api(`/api/connections/${encodeURIComponent(k)}`, { method: "PUT", json: t })) };
    toast(L`${t.name || cxDef(k).name} enregistré`, true);
    cxSvc = "";
  }
  cxFilled = "";
  for (const a of [...(CONN.arr || []), ...(CONN.servers || [])]) CONN[a.id] = a;
  renderConn();
}
async function cxForget(k) {
  const d = cxDef(k);
  if (!confirm(k === "tpdb" ? L`Supprimer ${d.name} ? La source est coupée.` : L`Supprimer ${d.name} ? Son adresse et sa clé sont effacées de Postero.`)) return;
  if (k === "tpdb") await api("/api/settings", { method: "PUT", json: { tpdb_enabled: false } });
  else await api(`/api/connections/${encodeURIComponent(k)}/forget`, { method: "POST" });
  toast(L`${d.name} supprimé`, true);
  if (isSrv(k)) refreshMenuCounts().catch(() => {});  // ses titres propres sont retirés
  CX_SHOWN.delete(k);
  if (cxSvc === k) cxSvc = "";
  await loadSettings();
}
// Liste « Ajouter un service » : Radarr et Sonarr toujours (une instance de plus), les autres tant qu'ils ne sont pas
// ajoutés ; la recherche filtre par nom.
function renderCxPick() {
  const q = $("#cx-pick-q").value.trim().toLowerCase();
  $("#cx-pick-list").replaceChildren(...CX_PICK.map(([g, items]) => {
    const rows = items.filter(([, name]) => !q || name.toLowerCase().includes(q)).map(([k, name, soon]) => {
      const done = !ARR_KINDS[k] && !k.startsWith("srv:") && !soon && cxAdded(k);
      const tag = soon ? L("bientôt") : done ? L("déjà ajouté") : ARR_TAG[k] || CX[k]?.tag || (k.startsWith("srv:") ? L("titres, affiches") : "");
      const on = !soon && !done;
      return el("button", { type: "button", class: "cx-pk" + (on ? "" : " off"), disabled: !on, "data-pick": k },
        el("b", {}, name), el("span", { class: "cx-pk-tag" }, tag), on ? el("span", { class: "cx-pk-add", "aria-hidden": "true" }, "+") : "");
    });
    return rows.length ? el("div", { class: "cx-pk-grp", role: "group", "aria-label": g }, el("h4", {}, g), ...rows) : "";
  }).filter(Boolean));
}
function openCxPick() {
  $("#cx-pick-q").value = "";
  renderCxPick();
  $("#cx-pick").showModal();
  $("#cx-pick-q").focus();
}
$("#cx-pick-q").addEventListener("input", renderCxPick);
$("#cx-pick-close").addEventListener("click", () => $("#cx-pick").close());
$("#cx-pick").addEventListener("click", (e) => {
  if (e.target === e.currentTarget) return $("#cx-pick").close();  // clic hors du panneau
  const b = e.target.closest("[data-pick]:not([disabled])");
  if (!b) return;
  $("#cx-pick").close();
  const k = b.dataset.pick;
  if (cxSvc.startsWith("new:")) delete CONN[cxSvc];
  cxFilled = "";
  if (ARR_KINDS[k]) { cxSvc = ""; openConn("new:" + k); return; }
  if (k.startsWith("srv:")) {  // serveur multimédia : le principal s'il n'y en a pas encore, sinon un de plus
    const kind = k.slice(4);
    cxSvc = "";
    if (CONN.emby?.set) { openConn("new:" + kind); return; }
    form.elements.server_kind.value = kind;
    form.elements.server_kind.dispatchEvent(new Event("change", { bubbles: true }));
    openConn("emby");
    form.elements.emby_url.focus();
    return;
  }
  if (k === "tpdb") form.elements.tpdb_enabled.checked = true;
  openConn(k);
});
$("#set-head-add").addEventListener("click", openCxPick);
$("#cx-add").addEventListener("click", openCxPick);
document.addEventListener("click", (e) => {
  const b = /** @type {HTMLElement} */ (e.target).closest?.("[data-cx], [data-cx-test]");
  if (!(b instanceof HTMLElement)) return;
  if (b.dataset.cxTest) guard(cxTest)(b.dataset.cxTest);
  else if (b.dataset.cx) guard(openConn)(b.dataset.cx);
});
// Un clic n'importe où sur la ligne d'un service (hors « Tester ») déplie ou replie son bloc.
$("#cx-list").addEventListener("click", (e) => {
  const row = e.target.closest(".cx-row");
  if (!row || e.target.closest("button:not([data-cx-toggle]), a")) return;
  toggleConn(row.dataset.k);
});
$("#cx-test").addEventListener("click", () => { if (cxSvc) guard(cxTest)(cxSvc); });
$("#cx-arr-save").addEventListener("click", guard(cxArrSave));
$("#cx-cancel").addEventListener("click", cxCancel);
$(".cx-f[data-svc=arr]").addEventListener("keydown", (e) => {  // Entrée dans un champ : ajoute ou enregistre l'instance
  if (e.key === "Enter") { e.preventDefault(); guard(cxArrSave)(); }
});
$("#cxa-name").addEventListener("input", () => { if (cxSvc.startsWith("new:")) $(`.cx-row[data-k="${cxSvc}"] .cx-name b`).firstChild.textContent = cxDef(cxSvc).name; });
// Tout tester : les services renseignés, avec les valeurs enregistrées (sauf ThePosterDB, testé sur son seul clic).
$("#cx-all").addEventListener("click", guard(async () => {
  const ks = cxGroups().flatMap(([, ks]) => ks).filter((k) => !k.startsWith("new:") && k !== "tpdb" && CONN[k]?.set);  // ThePosterDB : sur son seul clic
  ks.forEach((k) => (CONN[k] = { ...CONN[k], busy: true }));
  renderConn();
  try { await api("/api/settings/test", { method: "POST" }); }
  finally { ks.forEach((k) => delete CONN[k].busy); await loadConn(); }
}));
$("#cx-forget").addEventListener("click", () => { if (cxSvc) guard(cxForget)(cxSvc); });

// --- Statistiques (étape 3a, reprise de MyMediaLibrary) ------------------------------------------------------------
// Anneaux : une couleur par valeur, toujours la même quel que soit le filtre (liste fixe par anneau ; médiathèques
// dans l'ordre du serveur). Au-delà de 7 valeurs : « Autres ». Inconnu et Aucune : gris.
// Filtres croisés (maquette statx du 22 décembre 2026) : un clic sur une part, une ligne de légende ou une barre
// ajoute la valeur au filtre (un second clic la retire) ; les autres graphiques sont recalculés sur les titres
// filtrés, le graphique filtré garde toutes ses valeurs, la choisie en avant. L'historique reste sur tout.
// more : cartes en barres (Genres, Tags) dépliées par « Voir plus ».
// Mesure choisie graphique par graphique (retour du 23/12) : en nombre de titres par défaut, gardée sur l'appareil.
const ST_BY = (() => { try { return JSON.parse(localStorage.getItem("postero.st-by") || "{}") || {}; } catch { return {}; } })();
const stBy = (key) => ST_BY[key] === "size" && ST.data?.sized ? "size" : "count";
const ST = { kind: "all", range: 365, evo: localStorage.getItem("postero.st-evo") || "lib", data: /** @type {any} */ (null), timer: 0, f: /** @type {Record<string, string[]>} */ ({}),
  more: /** @type {Set<string>} */ (new Set()) };
const ST_BARS_MAX = 6;  // lignes d'une carte en barres avant « Voir plus » (demande de Guillaume du 23 décembre 2026)
const ST_LEVELS = ["5", "4", "3", "2", "1"];  // niveaux du score : couleurs du vert au rouge (--lv), pas la palette des séries
const ST_RINGS = /** @type {[string, string, string[]][]} */ ([
  ["library", "Médiathèques", []],
  ["res", "Résolution", ["4K", "1080p", "720p", "SD"]],
  ["hdr", "HDR", ["Dolby Vision", "HDR10", "HLG", "HDR", "SDR"]],
  ["vcodec", "Codec vidéo", ["H.265", "H.264", "AV1", "MPEG-4", "VP9", "MPEG-2", "VC-1"]],
  ["acodec", "Codec audio", ["E-AC3", "AC3", "DTS", "DTS-HD MA", "TrueHD", "AAC", "FLAC"]],
  ["langs", "Langues audio", ["MULTI", "VF", "VO"]],
  ["platform", "Plateformes", ["Netflix", "Prime Video", "Disney+", "Apple TV+", "Canal+", "Paramount+", "Max"]],
  ["gb", "Taille par titre", ["lt5", "5-20", "20-50", "50-100", "gt100"]],
  ["fit", "Taille attendue", ["over", "ok"]],
  ["decade", "Décennie", ["2020", "2010", "2000", "1990", "1980", "1970", "old"]],
  ["note", "Note du public", ["8", "7", "6", "lt6"]],
  ["level", "Score de qualité", ST_LEVELS],
]);
const ST_ORDINAL = new Set(["res", "gb", "fit", "decade", "note", "level"]);
const ST_OPTIONAL = new Set(["hdr", "gb", "fit", "decade", "note", "level"]);  // carte cachée sans donnée
const ST_FNAMES = /** @type {Record<string, string>} */ ({ library: "Médiathèque", res: "Résolution", hdr: "HDR", vcodec: "Codec vidéo",
  acodec: "Codec audio", langs: "Langues audio", platform: "Plateforme", gb: "Taille", fit: "Taille attendue", decade: "Décennie",
  note: "Note", genre: "Genre", tag: "Tag", level: "Score", added: "Ajouté", posted: "Affiche posée" });
// Valeurs d'un graphique vers les filtres de la Médiathèque (« Voir dans la Médiathèque »).
const ST_TO_LIST = { res: "res", hdr: "hdr", vcodec: "vcodec", acodec: "acodec", langs: "version", gb: "gb", fit: "fit", decade: "year",
  note: "note", genre: "genre", tag: "tag", platform: "plat", level: "score" };
function stLabel(k, key = "") {
  if (k === "?") return L("Inconnu");
  if (key === "added" || key === "posted") {  // une barre de l'évolution : un jour ou un mois
    const d = new Date(`${k.length === 7 ? k + "-15" : k}T12:00:00`);
    return isNaN(+d) ? k : d.toLocaleDateString(LOCALE, k.length === 7 ? { month: "long", year: "numeric" } : { day: "numeric", month: "short", year: "numeric" });
  }
  if (key === "decade") return /^\d+$/.test(k) ? k : fileValue("year", k);
  if (key === "gb") return ({ lt5: L("< 5 Go"), "5-20": L("5 – 20 Go"), "20-50": L("20 – 50 Go"), "50-100": L("50 – 100 Go"), gt100: L("> 100 Go") })[k] ?? k;
  if (["fit", "note"].includes(key)) return fileValue(key, k);
  if (key === "level") return fileValue("score", k);
  if (key === "genre" && k === "none") return L("Sans genre");
  if (key === "tag" && k === NO_TAG) return L("sans tag");
  return ({ other: L("Autres"), none: L("Aucune"), VO: L("VO seule") })[k] ?? k;
}
// Taille : 0 pour des titres de taille inconnue (ni fichiers analysés, ni Radarr ou Sonarr), pas « 1 ko »
const stVal = (v, by) => by === "size" ? (v ? size(v) : "—") : nt(v, "{n} titre", "{n} titres");
// L'autre mesure d'une tranche, à côté de la mesure choisie (retour du 23/12 : le nombre de titres partout)
const stOther = (s, by) => s.n == null ? "" : by === "size" ? nt(s.n, "{n} titre", "{n} titres") : s.size ? size(s.size) : "";
// Bascule Titres | Taille dans l'en-tête d'un graphique
function stBySw(key, title) {
  if (!ST.data?.sized) return "";  // aucune taille connue : en nombre de titres seulement
  const by = stBy(key);
  return el("div", { class: "seg st-mini st-bysw", role: "group", "aria-label": L`Mesure : ${title}` }, ...[["count", "Titres"], ["size", "Taille"]].map(([v, t]) =>
    el("button", { type: "button", "aria-pressed": String(by === v),
      onclick: () => { if (v === "count") delete ST_BY[key]; else ST_BY[key] = v; localStorage.setItem("postero.st-by", JSON.stringify(ST_BY)); renderStats(); } }, L(t))));
}
// Tranches d'un anneau dans la mesure du graphique : le serveur donne pour chacune le nombre de titres et la taille.
function stMeasure(list, by) {
  const vals = list.map((s) => ({ ...s, value: by === "size" ? s.size || 0 : s.n ?? s.value })).filter((s) => s.value > 0);
  const total = vals.reduce((a, s) => a + s.value, 0) || 1;
  return vals.map((s) => ({ ...s, pct: s.value / total }));
}
const pctTxt = (p) => p > 0 && p < 0.005 ? "< 1 %" : (p * 100).toLocaleString(LOCALE, { maximumFractionDigits: 0 }) + " %";
const stOn = (key, v) => (ST.f[key] || []).includes(v);
function stToggle(key, v) {
  const next = toggleIn(ST.f[key] || [], v);
  if (next.length) ST.f[key] = next; else delete ST.f[key];
  pageGuard("tab-stats", loadStats)();
}
const stHint = () => L("Clic : ajouter au filtre");

/** Tranches d'un anneau avec leur couleur : valeurs connues, puis Autres (regroupées), puis Inconnu / Aucune. */
function stSlices(list, vocab, ordinal = false) {
  const out = [], rest = { key: "other", value: 0, pct: 0, n: 0, size: 0, color: "var(--s-other)", group: true };
  for (const s of list) {
    const i = vocab.indexOf(s.key);
    if (s.key === "?" || s.key === "none") out.push({ ...s, color: "var(--s-none)" });
    else if (vocab === ST_LEVELS) out.push({ ...s, color: `var(--lv${s.key})` });
    else if (i >= 0 && i < 7) out.push({ ...s, color: `var(--s${i + 1})` });
    else { rest.value += s.value; rest.pct += s.pct; rest.n += s.n || 0; rest.size += s.size || 0; }
  }
  if (rest.value) out.push(rest);
  const rank = (s) => s.color === "var(--s-none)" ? 2 : s.key === "other" ? 1 : 0;
  return out.sort((a, b) => rank(a) - rank(b) || (ordinal ? vocab.indexOf(a.key) - vocab.indexOf(b.key) : b.value - a.value));
}
function donut(slices, title, key, by = "count") {
  const NS = "http://www.w3.org/2000/svg", R = 40, C = 2 * Math.PI * R, GAP = slices.length > 1 ? 1.2 : 0;
  const svg = document.createElementNS(NS, "svg");
  svg.setAttribute("viewBox", "0 0 100 100");
  svg.setAttribute("class", "st-donut");
  svg.setAttribute("role", "img");
  svg.setAttribute("aria-label", title + " : " + slices.map((s) => `${stLabel(s.key, key)} ${pctTxt(s.pct)}`).join(", "));
  const filtered = !!ST.f[key];
  let at = 0;
  for (const s of slices) {
    const len = s.pct * C, c = document.createElementNS(NS, "circle");
    for (const [k, v] of Object.entries({ cx: 50, cy: 50, r: R, fill: "none", "stroke-width": 16, transform: "rotate(-90 50 50)",
      "stroke-dasharray": `${Math.max(len - GAP, 0.01)} ${C}`, "stroke-dashoffset": -at })) c.setAttribute(k, String(v));
    c.style.stroke = s.color;
    if (filtered && !stOn(key, s.key)) c.classList.add("off");
    if (!s.group) { c.classList.add("pick"); c.addEventListener("click", () => stToggle(key, s.key)); }
    const t = document.createElementNS(NS, "title");
    t.textContent = `${stLabel(s.key, key)} : ${[stVal(s.value, by), stOther(s, by)].filter(Boolean).join(" · ")} (${pctTxt(s.pct)})` + (s.group ? "" : "\n" + stHint());
    c.append(t);
    svg.append(c);
    at += len;
  }
  return svg;
}
// Puces des valeurs choisies d'un graphique, dans son en-tête : un clic retire la valeur.
const stHeadChips = (key) => el("div", { class: "st-hchips" }, ...(ST.f[key] || []).map((v) => el("button", { type: "button", class: "st-chip",
  "aria-label": L`Retirer le filtre ${stLabel(v, key)}`, onclick: () => stToggle(key, v) }, stLabel(v, key), el("span", { "aria-hidden": "true" }, " ×"))));
function stCard(key, title, vocab, o) {
  const by = stBy(key), list = stMeasure(o.rings[key] || [], by);
  // Carte facultative cachée tant qu'elle ne dit rien : vide, ou rien que des valeurs inconnues (sans note…).
  if (ST_OPTIONAL.has(key) && !ST.f[key] && list.every((s) => s.key === "?" || s.key === "none")) return "";
  const h = el("h3", { id: "st-h-" + key }, L(title));
  const card = el("section", { class: "st-card" + (ST.f[key] ? " st-on" : ""), "aria-labelledby": "st-h-" + key },
    el("div", { class: "st-card-head" }, h, stHeadChips(key), (o.rings[key] || []).length ? stBySw(key, L(title)) : ""));
  if (!list.length) {
    card.append(el("p", { class: "muted st-empty" }, key === "platform"
      ? L("Offres lues avec les tags de plateforme : Radarr ou Sonarr et TMDB (Réglages › Connexions et Streaming).")
      : L("Aucune donnée pour l'instant.")));
    return card;
  }
  const slices = stSlices(list, key === "library" ? o.libraries : vocab, ST_ORDINAL.has(key));
  if (key === "decade") {  // maquette 7 : la décennie en barres verticales, de la plus ancienne à la plus récente
    card.append(stVBars(slices.slice().reverse().map((s) => ({ label: stLabel(s.key, key), value: s.value,
      text: [stVal(s.value, by), stOther(s, by)].filter(Boolean).join(" · ") + ` (${pctTxt(s.pct)})`, short: by === "size" ? size(s.value) : fmt(s.value),
      color: s.color, on: stOn(key, s.key), pick: s.group ? null : () => stToggle(key, s.key) })), L(title)));
    return card;
  }
  card.append(el("div", { class: "st-body" }, donut(slices, L(title), key, by),
    el("table", { class: "st-leg" }, el("caption", { class: "sr-only" }, L(title)),
      el("tbody", {}, ...slices.map((s) => {
        const lab = [el("i", { style: `background:${s.color}`, "aria-hidden": "true" }), stLabel(s.key, key)];
        return el("tr", { class: stOn(key, s.key) ? "on" : "" },
          el("th", { scope: "row" }, s.group ? el("span", { class: "st-lab" }, ...lab)
            : el("button", { type: "button", class: "st-lab st-pick", "aria-pressed": String(stOn(key, s.key)), title: stHint(),
              onclick: () => stToggle(key, s.key) }, ...lab)),
          el("td", { class: "st-v", title: stOther(s, by) }, stVal(s.value, by)), el("td", {}, pctTxt(s.pct)));
      })))));
  return card;
}
// Barres : un titre a plusieurs tags ou genres, donc des barres et pas un anneau. Un clic ajoute au filtre.
function stBars(key, title, rows, chip) {
  if (!rows.length) return "";
  const metric = "count";  // titres et taille déjà affichés sur chaque ligne : pas de bascule (retour du 23/12)
  const last = (t) => t.label === NO_TAG || t.label === "none";
  rows = rows.slice().sort((a, b) => Number(last(a)) - Number(last(b)) || b[metric] - a[metric] || b.count - a.count);
  const max = Math.max(1, ...rows.map((t) => t[metric]));
  const row = (t) => {
    const none = t.label === NO_TAG || (key === "genre" && t.label === "none");
    const txt = [fmt(t.count), t.size ? size(t.size) : ""].filter(Boolean).join(" · ");
    return el("li", {}, el("button", { type: "button", class: "tb-row" + (stOn(key, t.label) ? " on" : ""), disabled: !t.count,
      "aria-pressed": String(stOn(key, t.label)), title: stHint(), onclick: () => stToggle(key, t.label) },
      none ? el("span", { class: "tb-none" }, stLabel(t.label, key)) : chip(t),
      el("span", { class: "tb-track", "aria-hidden": "true" }, el("span", { class: "tb-fill" + (none ? " none" : ""), style: `width:${(t[metric] / max * 100).toFixed(1)}%` })),
      el("span", { class: "tb-v" }, txt, el("span", { class: "sr-only" }, " ", t.count > 1 ? L("titres") : L("titre")))));
  };
  // 6 lignes, plus celles qui sont dans le filtre ; « Voir plus » montre le reste
  const open = ST.more.has(key), extra = rows.length - ST_BARS_MAX;
  const shown = open || extra <= 0 ? rows : rows.filter((t, i) => i < ST_BARS_MAX || stOn(key, t.label));
  const list = el("ul", { class: "tb-list", id: "st-list-" + key }, ...shown.map(row));
  const more = extra > 0 ? el("button", { type: "button", class: "link st-more", "aria-expanded": String(open), "aria-controls": "st-list-" + key,
    onclick: () => { if (open) ST.more.delete(key); else ST.more.add(key); renderStats(); } },
  open ? L("Voir moins") : L`Voir plus (${extra})`) : "";
  return el("section", { class: `st-card st-${key}` + (ST.f[key] ? " st-on" : ""), "aria-labelledby": "st-h-" + key },
    el("div", { class: "st-card-head" }, el("h3", { id: "st-h-" + key }, L(title)), stHeadChips(key)), list, more);
}
function stTags(o) {
  const b = o.tags;
  if (!b || (!b.tags.length && !b.none.count)) return "";
  return stBars("tag", "Tags", [...b.tags, { label: NO_TAG, ...b.none }], (t) => tagChip(t.label, b));
}
function stGenres(o) {
  const bars = o.genres?.bars || [];
  if (!ST.f.genre && bars.every((b) => b.label === "none")) return "";
  return stBars("genre", "Genres", bars, (t) => el("span", { class: "tb-lab" }, genreName(t.label)));
}
// Une valeur se retrouve dans la Médiathèque ? Toutes, « Inconnu » compris, sauf « Autres » des plateformes.
const stMappable = () => Object.entries(ST.f).every(([k, vals]) => k in ST_TO_LIST && vals.every((x) => !(k === "platform" && x !== "none" && !ST.data.plat_keys[x])));
function stGoList(status = "all", missing = false, extra = /** @type {Record<string, any>} */ ({})) {
  const more = /** @type {Record<string, any>} */ ({ type: ST.kind === "all" ? "" : ST.kind });
  for (const [k, vals] of Object.entries(ST.f)) {
    if (k === "library") more.lib = vals;
    else more[ST_TO_LIST[k]] = k === "platform" ? vals.map((x) => (x === "none" ? "none" : ST.data.plat_keys[x])) : vals;
  }
  for (const [k, v] of Object.entries(extra)) if (v !== undefined) more[k] = v;
  goList("", status, missing, more);
}
function stFilterBar(o) {
  const bar = $("#st-fbar"), on = Object.keys(ST.f).length > 0;
  bar.hidden = !on;
  if (!on) return bar.replaceChildren();
  const chips = Object.entries(ST.f).flatMap(([k, vals]) => vals.map((v) => el("button", { type: "button", class: "st-chip",
    "aria-label": L`Retirer le filtre ${L(ST_FNAMES[k])} : ${stLabel(v, k)}`, onclick: () => stToggle(k, v) },
    el("span", { class: "st-chip-k" }, L(ST_FNAMES[k]) + " : "), stLabel(v, k), el("span", { "aria-hidden": "true" }, " ×"))));
  bar.replaceChildren(el("div", { class: "st-chips" }, el("span", { class: "muted st-fl" }, L("Filtré sur")), ...chips,
    el("button", { type: "button", class: "link", onclick: () => { ST.f = {}; pageGuard("tab-stats", loadStats)(); } }, L("Tout effacer"))),
    stMappable() && o.titles ? el("button", { type: "button", class: "st-go", onclick: () => stGoList() },
      el("span", { class: "st-go-l" }, nt(o.titles, "Voir ce titre dans la Médiathèque", "Voir ces {n} titres dans la Médiathèque")),
      el("span", { class: "st-go-s" }, L("Voir les titres")), " ›") : "");
}
// --- Statistiques : évolution de la médiathèque (carte du 28 décembre 2026, décisions de Guillaume) -------------------
// Chaque relevé du jour garde des indicateurs (« ind ») : la grande courbe montre celui choisi, une petite courbe par
// indicateur dessous (un clic le choisit). Les relevés plus anciens n'en ont pas : leur courbe commence au premier qui
// les a. Titres/Taille et Films/Séries comme le reste de la page ; affiches posées et titres ajoutés en barres.
const stShare = (part, base, m) => part && base && base[m] ? part[m] / base[m] : null;
const stLine = (key, label, v, color, dash = false) => ({ key, label, v: v ?? null, color, dash });
const stShareOf = (k, base, label) => (d, m) => [stLine(k, L(label), stShare(d.ind?.[k], d.ind?.[base], m), "var(--s3)")];
const ST_RECO_COL = { quality: "var(--s1)", space: "var(--s2)", languages: "var(--s4)", series: "var(--s7)" };
/** @type {{id: string, label: string, unit: string, bars?: string, by?: boolean, sparse?: boolean, get?: (d: any, m: string, kind: string) => any[]}[]} */
const ST_EVO = [
  { id: "lib", label: "Médiathèque", unit: "m", by: true, get: (d, m) => [stLine("lib", L("Médiathèque"), d[m], "var(--s3)"),
    stLine("rec", L("Récupérable"), d.rec ? d.rec[m] : null, "var(--s1)", true)] },
  { id: "reco", label: "Recommandations", unit: "mc", by: true, sparse: true, get: (d, m) => {
    const r = d.ind?.reco;
    if (m === "size") return [stLine("t", L("Recommandations"), r?.size, "var(--s3)")];
    return [stLine("t", L("Total"), r?.count, "var(--s3)"), ...Object.entries(ST_RECO_COL).map(([k, c]) => stLine(k, RECO_NAMES[k] || k, r ? r.by?.[k] || 0 : null, c))];
  } },
  { id: "score", label: "Score moyen", unit: "score", get: (d) => [stLine("avg", L("Score moyen"), d.ind?.score?.avg, "var(--s3)")] },
  { id: "levels", label: "Niveaux du score", unit: "pct", get: (d) => {
    const s = d.ind?.score, n = s?.scored;
    return [["good", "Bons", "var(--lv5)"], ["mid", "Moyens", "var(--lv3)"], ["weak", "Faibles", "var(--lv1)"]].map(([k, l, c]) => stLine(k, L(l), n ? s[k] / n : null, c));
  } },
  { id: "uhd", label: "4K", unit: "pct", by: true, get: stShareOf("uhd", "known", "4K") },
  { id: "hdr", label: "HDR et Dolby Vision", unit: "pct", by: true, get: stShareOf("hdr", "known", "HDR et Dolby Vision") },
  { id: "hevc", label: "HEVC et AV1", unit: "pct", by: true, get: stShareOf("hevc", "known", "HEVC et AV1") },
  { id: "snd", label: "Atmos et multicanal", unit: "pct", by: true, get: stShareOf("snd", "sndk", "Atmos et multicanal") },
  { id: "vf", label: "VF et MULTI", unit: "pct", by: true, get: stShareOf("vf", "langk", "VF et MULTI") },
  { id: "frsub", label: "Sous-titres français", unit: "pct", by: true, get: stShareOf("frsub", "subk", "Sous-titres français") },
  { id: "over", label: "Trop gros", unit: "m", by: true, get: (d, m) => [stLine("over", L("Trop gros"), d.ind?.over?.[m], "var(--s3)")] },
  { id: "avg", label: "Taille moyenne", unit: "size", get: (d, m, kind) => [
    ...(kind !== "Series" ? [stLine("movie", L("Film"), d.ind?.avg?.movie, "var(--s1)")] : []),
    ...(kind !== "Movie" ? [stLine("episode", L("Épisode"), d.ind?.avg?.episode, "var(--s2)")] : [])] },
  { id: "todo", label: "Sans affiche choisie", unit: "n", get: (d) => [stLine("todo", L("Sans affiche choisie"), d.ind?.todo, "var(--s3)")] },
  { id: "missing", label: "Manquants", unit: "n", get: (d) => [stLine("missing", L("Manquants"), d.ind?.missing, "var(--s3)")] },
  { id: "posted", label: "Affiches posées", unit: "n", bars: "posted" },
  { id: "added", label: "Titres ajoutés", unit: "n", bars: "added" },
];
function stEvoFmt(unit, v, m) {
  if (v == null) return "—";
  if (unit === "pct") return pctTxt(v);
  if (unit === "score") return L`${fmt(v)} / 100`;
  if (unit === "size" || (m === "size" && (unit === "m" || unit === "mc"))) return size(v);
  return unit === "m" ? nt(v, "{n} titre", "{n} titres") : fmt(v);
}
// Courbes d'un indicateur : une par série qui a au moins une valeur sur la période (un type de recommandation toujours
// à zéro n'est pas tracé), dans l'ordre fixe de l'indicateur.
function stEvoSeries(o, ev, m, since) {
  const days = (o.history || []).filter((p) => p.ts >= since).map((p) => ({ ts: p.ts, s: ev.get(p[o.kind] || {}, m, o.kind) }))
    .filter((p) => p.s.some((x) => x.v != null));
  const first = days[0]?.s || [];
  return { ts: days.map((p) => p.ts), lines: first.map((x, i) => ({ ...x, vs: days.map((p) => p.s[i]?.v ?? null) })).filter((x, i) => x.vs.some((v) => v != null && (v !== 0 || !i || !ev.sparse))) };
}
const stYmd = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
// Barres : par jour sur 30 jours, par mois au-delà (12 mois, ou depuis la première valeur pour « Tout »).
function stEvoBuckets(o, ev, range = ST.range) {
  const fl = o.flows?.[ev.bars] || {}, now = new Date(), out = [];
  if (range === 30) {
    for (let i = 29; i >= 0; i--) {
      const d = new Date(now.getFullYear(), now.getMonth(), now.getDate() - i), k = stYmd(d);
      out.push({ key: k, label: String(d.getDate()), full: d.toLocaleDateString(LOCALE, { day: "numeric", month: "short" }), value: fl[k] || 0, tick: i % 5 === 0 });
    }
    return out;
  }
  const per = {};
  for (const [k, v] of Object.entries(fl)) per[k.slice(0, 7)] = (per[k.slice(0, 7)] || 0) + v;
  const ks = Object.keys(per).sort(), cur = now.getFullYear() * 12 + now.getMonth();
  const start = range ? cur - 11 : ks.length ? Math.max(cur - 119, Number(ks[0].slice(0, 4)) * 12 + Number(ks[0].slice(5, 7)) - 1) : cur;
  for (let i = start; i <= cur; i++) {
    const d = new Date(Math.floor(i / 12), i % 12, 1), k = stYmd(d).slice(0, 7), n = cur - start + 1;
    out.push({ key: k, label: d.toLocaleDateString(LOCALE, { month: "short" }).replace(".", ""), full: d.toLocaleDateString(LOCALE, { month: "long", year: "numeric" }),
      value: per[k] || 0, tick: n <= 12 || (cur - i) % Math.ceil(n / 12) === 0 });
  }
  return out;
}
// Retour du 28 décembre 2026 (iPhone) : une barre touchée montre son chiffre et filtre les autres graphiques de la
// page sur ce jour ou ce mois (titres ajoutés, ou affiches posées) ; touchée de nouveau, le filtre part.
function stEvoBars(bk, title, key) {
  const max = Math.max(1, ...bk.map((b) => b.value)), sel = ST.f[key] || [], filtered = bk.some((b) => sel.includes(b.key));
  return el("div", { class: "st-vb st-evo-vb", role: "group", "aria-label": title }, ...bk.map((b) => {
    const on = sel.includes(b.key), show = filtered ? on : b.value && b.value === max;
    return el("button", { type: "button", class: "st-vb-c", "aria-pressed": String(on), title: `${b.full} : ${fmt(b.value)}\n${stHint()}`, onclick: () => stToggle(key, b.key) },
      el("span", { class: "st-vb-v", "aria-hidden": "true" }, show ? fmt(b.value) : ""),
      el("span", { class: "st-vb-plot" }, el("span", { class: "st-vb-bar" + (filtered && !on ? " off" : ""), style: `height:${(b.value / max * 100).toFixed(1)}%;background:var(--s3)` })),
      el("span", { class: "st-vb-l", "aria-hidden": "true" }, b.tick || on ? b.label : "\u00a0"), el("span", { class: "sr-only" }, `${b.full} : ${fmt(b.value)}`));
  }));
}
function stHistory(o) {
  const body = $("#st-hist-body"), by = stBy("hist"), metric = by === "size" ? "size" : "n";
  const ev = ST_EVO.find((x) => x.id === ST.evo) || ST_EVO[0];
  $("#st-hist-h").textContent = ev.id === "lib" ? L("Historique") : L(ev.label);
  $("#st-hist-by").replaceChildren(ev.by ? stBySw("hist", L("Historique")) : "");
  const since = ST.range ? Date.now() / 1000 - ST.range * 86400 : 0;
  stEvoGrid(o, metric, since);
  if (ev.bars) {
    const bk = stEvoBuckets(o, ev), total = bk.reduce((a, b) => a + b.value, 0);
    body.replaceChildren(el("p", { class: "muted st-trend" }, L`${fmt(total)} sur la période`), stEvoBars(bk, L(ev.label), ev.bars),
      el("details", { class: "st-table" }, el("summary", {}, L("Valeurs")), el("table", {}, el("thead", {}, el("tr", {}, el("th", { scope: "col" }, L("Période")),
        el("th", { scope: "col", class: "num" }, L(ev.label)))), el("tbody", {}, ...bk.slice().reverse().map((b) => el("tr", {}, el("td", {}, b.full), el("td", { class: "num" }, fmt(b.value))))))));
    return;
  }
  const { ts, lines } = stEvoSeries(o, ev, metric, since);
  const fmtDay = (t) => new Date(t * 1000).toLocaleDateString(LOCALE, { day: "numeric", month: "short", year: ST.range === 30 ? undefined : "2-digit" });
  const val = (v) => stEvoFmt(ev.unit, v, metric);
  const main = lines[0];
  if (ts.length < 2 || !main) {
    body.replaceChildren(el("p", { class: "muted st-empty" }, ts.length && main ? L`${val(main.vs[0])} le ${fmtDay(ts[0])}. La courbe se remplit à chaque scan (un relevé par jour).`
      : L("La courbe se remplit à chaque scan (un relevé par jour).")));
    return;
  }
  const NS = "http://www.w3.org/2000/svg", W = 600, H = 150;
  const t0 = ts[0], t1 = ts[ts.length - 1], vs = lines.flatMap((l) => l.vs.filter((v) => v != null));
  let lo = Math.min(...vs), hi = Math.max(...vs);
  const pad = (hi - lo) * 0.15 || hi * 0.05 || 1;
  lo = Math.max(0, lo - pad); hi += pad;
  if (ev.unit === "pct") hi = Math.min(hi, 1);
  const x = (t) => (t - t0) / (t1 - t0 || 1) * W, y = (v) => H - (v - lo) / (hi - lo || 1) * H;
  const svg = document.createElementNS(NS, "svg");
  for (const [k, v] of Object.entries({ viewBox: `0 0 ${W} ${H}`, preserveAspectRatio: "none", class: "st-line", "aria-hidden": "true" })) svg.setAttribute(k, v);
  for (const g of [0.25, 0.5, 0.75]) {
    const l = document.createElementNS(NS, "line");
    for (const [k, v] of Object.entries({ x1: 0, x2: W, y1: H * g, y2: H * g, class: "st-grid" })) l.setAttribute(k, String(v));
    svg.append(l);
  }
  for (const ln of lines) {
    const path = document.createElementNS(NS, "path");
    path.setAttribute("d", ln.vs.map((v, i) => v == null ? "" : `${ln.vs.slice(0, i).some((u) => u != null) ? "L" : "M"}${x(ts[i]).toFixed(1)},${y(v).toFixed(1)}`).join(""));
    path.setAttribute("class", "st-path" + (ln.dash ? " st-path-rec" : ""));
    path.style.stroke = ln.color;
    svg.append(path);
  }
  const cross = el("div", { class: "st-cross", hidden: true }), tip = el("div", { class: "st-tip", hidden: true });
  const dots = lines.map((ln) => el("div", { class: "st-dot", hidden: true, style: `background:${ln.color}` }));
  const plot = el("div", { class: "st-plot" }, svg, cross, ...dots, tip);
  const hide = () => { cross.hidden = tip.hidden = true; dots.forEach((d) => { d.hidden = true; }); };
  const show = (e) => {
    const r = plot.getBoundingClientRect(), t = t0 + (e.clientX - r.left) / r.width * (t1 - t0);
    const i = ts.reduce((a, b, j) => Math.abs(b - t) < Math.abs(ts[a] - t) ? j : a, 0), px = x(ts[i]) / W * 100;
    cross.style.left = px + "%";
    lines.forEach((ln, j) => {
      const v = ln.vs[i];
      dots[j].hidden = v == null;
      if (v != null) { dots[j].style.left = px + "%"; dots[j].style.top = y(v) / H * 100 + "%"; }
    });
    tip.replaceChildren(el("div", {}, fmtDay(ts[i]) + (lines.length === 1 ? ` · ${val(lines[0].vs[i])}` : "")),
      ...(lines.length > 1 ? lines.map((ln) => el("div", { class: "st-tip-r" }, el("i", { style: `background:${ln.color}`, "aria-hidden": "true" }), `${ln.label} ${val(ln.vs[i])}`)) : []));
    tip.style.left = Math.min(Math.max(px, 15), 85) + "%";
    cross.hidden = tip.hidden = false;
  };
  plot.addEventListener("pointermove", show);
  plot.addEventListener("pointerdown", show);
  plot.addEventListener("pointerleave", hide);
  const axis = el("div", { class: "st-axis", "aria-hidden": "true" }, el("span", {}, fmtDay(t0)), el("span", {}, fmtDay(t1)));
  const firstI = main.vs.findIndex((v) => v != null), lastI = main.vs.length - 1 - main.vs.slice().reverse().findIndex((v) => v != null);
  const table = el("details", { class: "st-table" }, el("summary", {}, L("Valeurs")),
    el("table", {}, el("thead", {}, el("tr", {}, el("th", { scope: "col" }, L("Jour")), ...lines.map((ln) => el("th", { scope: "col", class: "num" }, ln.label)))),
      el("tbody", {}, ...ts.map((t, i) => el("tr", {}, el("td", {}, fmtDay(t)), ...lines.map((ln) => el("td", { class: "num" }, val(ln.vs[i]))))).reverse())));
  const legend = lines.length > 1 ? el("p", { class: "st-legend" }, ...lines.flatMap((ln) => [el("span", { class: "st-key" + (ln.dash ? " rec" : ""), style: `border-top-color:${ln.color}` }), ln.label])) : "";
  body.replaceChildren(el("p", { class: "muted st-trend" }, L`${val(main.vs[firstI])} le ${fmtDay(ts[firstI])} → ${val(main.vs[lastI])} le ${fmtDay(ts[lastI])}`), legend, plot, axis, table);
}
// Dernière valeur et petite courbe d'un indicateur (grille des Statistiques, tuiles de l'Accueil).
function stEvoSum(o, ev, m, since, range = ST.range) {
  if (ev.bars) {
    const bk = stEvoBuckets(o, ev, range);
    return { text: fmt(bk.reduce((a, b) => a + b.value, 0)), values: bk.map((b) => b.value) };
  }
  const main = stEvoSeries(o, ev, m, since).lines[0], vs = main ? main.vs.filter((v) => v != null) : [];
  return { text: vs.length ? stEvoFmt(ev.unit, vs[vs.length - 1], m) : "—", values: vs.length > 1 ? vs : null };
}
function stEvoGrid(o, metric, since) {
  $("#st-evo").replaceChildren(...ST_EVO.map((ev) => {
    const s = stEvoSum(o, ev, ev.by ? metric : "n", since), on = ev.id === (ST_EVO.find((x) => x.id === ST.evo) || ST_EVO[0]).id;
    return el("button", { type: "button", class: "st-evo-t", "aria-pressed": String(on), onclick: () => {
      ST.evo = ev.id; localStorage.setItem("postero.st-evo", ev.id); stHistory(o);
      $("#st-hist-h").scrollIntoView({ block: "nearest", behavior: "smooth" });
    } }, el("span", { class: "st-evo-l" }, L(ev.label)), el("b", { class: "st-evo-n" }, s.text),
      s.values && s.values.some((v) => v !== s.values[0]) ? spark(s.values) : el("span", { class: "st-evo-sp", "aria-hidden": "true" }));
  }));
}
// --- Statistiques, maquette 7 (validée le 23 décembre 2026) ----------------------------------------------------------
// Barres verticales (décennie, ajouts par mois) : valeur sur la plus haute, chaque barre lisible (title, texte caché).
function stVBars(bars, title) {
  const max = Math.max(1, ...bars.map((b) => b.value));
  const filtered = bars.some((b) => b.on);
  return el("div", { class: "st-vb", role: "group", "aria-label": title }, ...bars.map((b, i) => {
    const body = [el("span", { class: "st-vb-v", "aria-hidden": "true" }, b.value ? b.short ?? b.text.split(" (")[0] : ""),
      el("span", { class: "st-vb-plot" }, el("span", { class: "st-vb-bar" + (filtered && !b.on ? " off" : ""), style: `height:${(b.value / max * 100).toFixed(1)}%;background:${b.color}` })),
      el("span", { class: "st-vb-l", "aria-hidden": b.full ? "true" : null }, b.label), el("span", { class: "sr-only" }, `${b.full ?? ""} : ${b.text}`)];
    return b.pick ? el("button", { type: "button", class: "st-vb-c", "aria-pressed": String(!!b.on), title: `${b.label} : ${b.text}\n${stHint()}`, onclick: b.pick }, ...body)
      : el("div", { class: "st-vb-c", title: `${b.label} : ${b.text}` }, ...body);
  }));
}
// Barre empilée et sa légende (séries complètes, profil atteint, sous-titres)
function stStack(parts, title) {
  const total = parts.reduce((a, p) => a + p.n, 0) || 1;
  return [el("div", { class: "st-stk", role: "img", "aria-label": title + " : " + parts.map((p) => `${p.label} ${fmt(p.n)}`).join(", ") },
    ...parts.filter((p) => p.n).map((p) => el("i", { style: `flex:${p.n / total};background:${p.color}` }))),
  el("ul", { class: "st-lg" }, ...parts.map((p) => {
    const body = [el("i", { style: `background:${p.color}`, "aria-hidden": "true" }), p.label, " ", el("b", {}, fmt(p.n))];
    return el("li", {}, p.go && p.n ? el("button", { type: "button", class: "st-lg-b", onclick: p.go }, ...body) : body);
  }))];
}
// Barres horizontales (plus gros titres, débit par résolution)
function stHBars(rows, bars = true) {
  const max = Math.max(1, ...rows.map((r) => r.value));
  return el("ul", { class: "st-hb" + (bars ? "" : " nobar") }, ...rows.map((r) => el("li", { class: r.on ? "on" : "" },
    r.open ? el("button", { type: "button", class: "link st-hb-l", onclick: r.open, "aria-pressed": r.on == null ? null : String(r.on), title: r.hint || null }, r.label)
      : el("span", { class: "st-hb-l" }, r.label),
    bars ? el("span", { class: "st-hb-t", "aria-hidden": "true" }, el("span", { style: `width:${(r.value / max * 100).toFixed(1)}%;background:${r.color}` })) : "",
    el("b", {}, r.text))));
}
function stMoreCard(cls, title, sub, ...body) {
  const id = "st-h-" + cls.split(" ")[0];  // « st-added st-w2 » : un seul mot dans l'identifiant (audit A11Y-11)
  return el("section", { class: "st-card st-m " + cls, "aria-labelledby": id }, el("div", { class: "st-card-head" }, el("h3", { id }, title)),
    sub ? el("p", { class: "muted st-msub" }, sub) : "", ...body);
}
function stMore(o) {
  const m = o.more || {}, out = [];
  if (m.series) {
    const s = m.series;
    out.push(stMoreCard("st-series", L("Séries"), L("Selon Sonarr : épisodes sortis présents"),
      ...stStack([{ label: L("Complètes"), n: s.full || 0, color: "var(--s6)" }, { label: L("Incomplètes"), n: s.some || 0, color: "var(--s4)" },
        { label: L("Partielles"), n: s.gone || 0, color: "var(--s2)" }], L("Séries")),
      el("p", { class: "muted st-msub" }, L("Incomplètes : des épisodes manquent. Partielles : des saisons entières manquent."))));
  }
  if (m.profile) {
    const pr = m.profile, part = (label, x) => x ? [el("p", { class: "st-mlab" }, label),
      ...stStack([{ label: L("Atteint"), n: x.met || 0, color: "var(--s6)" }, { label: L("En dessous"), n: x.below || 0, color: "var(--s2)" }], label)] : [];
    out.push(stMoreCard("st-profile", L("Profil de qualité atteint"), L("Radarr et Sonarr : qualité voulue par le profil"),
      ...part(L("Films"), pr.films), ...part(L("Séries (épisodes, toute l'instance)"), pr.episodes)));
  }
  if (m.added) {
    const lab = (ym) => new Date(`${ym}-15T12:00:00`).toLocaleDateString(LOCALE, { month: innerWidth < 600 ? "narrow" : "short" });
    // Titres ou Taille (retour du 24 décembre 2026 : le choix des autres graphiques manquait ici)
    // Sur téléphone, 12 barres étroites : le nombre seul sur la barre, l'unité dans le sous-titre
    const by = stBy("added"), sz = by === "size", narrow = innerWidth < 600;
    const tera = Math.max(...m.added.map((a) => a.size || 0)) >= 1e12, unit = tera ? L("To") : L("Go");
    const num = (v) => (v / (tera ? 1e12 : 1e9)).toLocaleString(LOCALE, { maximumFractionDigits: tera ? 1 : 0 });
    const card = stMoreCard("st-added st-w2", L("Ajouts par mois"), !sz ? L("Titres ajoutés à la médiathèque, 12 derniers mois")
      : narrow ? L`Taille ajoutée à la médiathèque en ${unit}, 12 derniers mois` : L("Taille ajoutée à la médiathèque, 12 derniers mois"),
      stVBars(m.added.map((a) => {
        const v = sz ? a.size || 0 : a.n;
        const txt = sz ? (v ? size(v) : "—") : nt(a.n, "{n} titre", "{n} titres");
        return { label: lab(a.month), full: new Date(`${a.month}-15T12:00:00`).toLocaleDateString(LOCALE, { month: "long", year: "numeric" }), value: v,
          text: sz ? `${txt} (${nt(a.n, "{n} titre", "{n} titres")})` : txt,
          short: sz ? (v ? (narrow ? num(v) : size(v)) : "") : narrow && a.n >= 1000 ? a.n.toLocaleString(LOCALE, { notation: "compact", maximumFractionDigits: 1 }) : fmt(a.n), color: "var(--s1)",
          on: stOn("added", a.month), pick: () => stToggle("added", a.month) };
      }), L("Ajouts par mois")));
    card.querySelector(".st-card-head")?.append(stBySw("added", L("Ajouts par mois")));
    out.push(card);
  }
  if (m.biggest?.length) {
    out.push(stMoreCard("st-big", L("Plus gros titres"), L("Taille sur le disque"),
      stHBars(m.biggest.map((b) => ({ label: b.name, value: b.size, text: size(b.size), color: "var(--s1)", open: () => openMedia(b.id) })), false)));
  }
  if (m.bitrate?.length) {
    out.push(stMoreCard("st-rate", L("Débit moyen par résolution"), L("Films analysés"),
      stHBars(m.bitrate.map((b) => ({ label: b.res, value: b.kbps, text: L`${(b.kbps / 1000).toLocaleString(LOCALE, { maximumFractionDigits: 1 })} Mb/s`, color: "var(--s3)",
        open: () => stToggle("res", b.res), on: stOn("res", b.res), hint: stHint() })))));
  }
  if (m.frsub) {
    out.push(stMoreCard("st-frsub", L("Sous-titres français"), L("Titres en VO, sous-titres des fichiers analysés"),
      ...stStack([{ label: L("Avec"), n: m.frsub.with, color: "var(--s6)", go: () => stGoList("all", false, { version: ["VO"], sub: ["fr"] }) },
        { label: L("Sans"), n: m.frsub.without, color: "var(--s2)", go: () => stGoList("all", false, { version: ["VO"], sub: ["nofr"] }) }], L("Sous-titres français")),
      m.frsub.without ? el("button", { type: "button", class: "link st-mgo", onclick: () => stGoList("all", false, { version: ["VO"], sub: ["nofr"] }) },
        nt(m.frsub.without, "Voir le titre sans sous-titres français", "Voir les {n} titres sans sous-titres français")) : ""));
  }
  // Titres sans fiche technique (retour du 23/12) : la liste, chaque titre ouvre sa fiche
  const nt_ = o.notech || [];
  if (o.analysis_enabled && !o.analysis?.running && nt_.length) {
    out.push(stMoreCard("st-notech", nt(nt_.length, "{n} titre sans fiche technique", "{n} titres sans fiche technique"), "",
      el("p", { class: "muted st-msub" }, L("Fichiers introuvables par Postero : vérifiez la correspondance de chemins."), " ",
        el("button", { type: "button", class: "linkish", onclick: () => { setTab("settings"); openSub("set-files"); } }, L("Fichiers et chemins"))),
      el("ul", { class: "st-notech-l" }, ...nt_.slice(0, ST.more.has("notech") ? 200 : 8).map((r) => el("li", {},
        el("button", { type: "button", class: "linkish", onclick: () => openMedia(r.id) }, r.name),
        el("span", { class: "muted" }, [r.year, KIND[r.type] || ""].filter(Boolean).join(" · "))))),
      nt_.length > 8 ? el("button", { type: "button", class: "link st-more", onclick: () => { if (ST.more.has("notech")) ST.more.delete("notech"); else ST.more.add("notech"); stMore(o); } },
        ST.more.has("notech") ? L("Voir moins") : L`Voir plus (${nt_.length - 8})`) : ""));
  }
  $("#st-more").replaceChildren(...out);
}
function renderStats() {
  const o = ST.data;
  if (!o) return;
  for (const [id, v] of [["#st-kind", ST.kind], ["#st-range", String(ST.range)]])
    $(id).querySelectorAll("button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.v === v)));
  const filtered = Object.keys(ST.f).length > 0;
  $("#st-sub").textContent = filtered
    ? [L`${nt(o.titles, "{n} titre", "{n} titres")} sur ${fmtN(o.all_titles)}`, o.sized ? L`${size(o.size)} sur ${size(o.all_size)}` : ""].filter(Boolean).join(" · ")
    : [nt(o.titles, "{n} titre", "{n} titres"), o.sized ? size(o.size) : "", o.files ? nt(o.files, "{n} fichier", "{n} fichiers") : ""].filter(Boolean).join(" · ");
  stFilterBar(o);
  const a = o.analysis || {}, note = $("#st-note");
  const parts = [];
  if (a.running) parts.push(L`Analyse des fichiers en cours : ${fmt(a.progress?.done || 0)} / ${fmt(a.progress?.total || 0)}.`);
  else if (a.error) parts.push(el("span", { class: "err" }, L`Analyse des fichiers : ${a.error}`), " ");
  if (!o.analysis_enabled) parts.push(L("Sans analyse des fichiers, résolution, codecs et langues viennent {de}, pour les films seulement, et les tailles de Radarr et Sonarr."), " ",
    el("button", { type: "button", class: "link", onclick: () => { setTab("settings"); openSub("set-emby"); } }, L("Activer l'analyse")));
  note.replaceChildren(...parts);
  note.hidden = !parts.length;
  $("#st-rings").replaceChildren(...ST_RINGS.map(([k, t, v]) => stCard(k, t, v, o)));
  $("#st-bars").replaceChildren(stTags(o), stGenres(o));
  stMore(o);
  stHistory(o);
  clearTimeout(ST.timer);
  if (a.running) ST.timer = setTimeout(() => { if (document.body.dataset.tab === "stats") pageGuard("tab-stats", loadStats)(); }, 4000);
}
// Premier affichage (vidéo du 24 décembre 2026) : les cartes Historique et Couverture, fixes, s'affichaient seules,
// puis les tuiles arrivaient au-dessus et poussaient tout. Des tuiles grises tiennent la place jusqu'aux nombres.
async function loadStats() {
  if (!ST.data) {
    $("#tab-stats").classList.add("st-wait");
    $("#st-home").replaceChildren(el("div", { class: "h-tiles st-tiles", "aria-hidden": "true" },
      ...Array.from({ length: 8 }, () => el("div", { class: "h-tile skel" }))));
  }
  let d, h;
  try {
    [d, h] = await Promise.all([api(`/api/stats?kind=${ST.kind}&by=count&filters=${encodeURIComponent(JSON.stringify(ST.f))}`),
    api("/api/home").catch(() => null)]);
  } catch (e) { $("#tab-stats").classList.remove("st-wait"); $("#st-home").replaceChildren(); throw e; }
  if (h) HOME.h = h;
  ST.data = d;
  renderStatsTiles(d);
  renderStats();
  $("#tab-stats").classList.remove("st-wait");
}
// Tags en puces (Réglages › Suppression : tags protégés).
function renderTagsets() {
  for (const box of document.querySelectorAll(".tagset")) {
    const input = form.elements[box.dataset.for];
    const vals = input.value.split(",").map((v) => v.trim()).filter(Boolean);
    const set = (list) => { input.value = list.join(","); renderTagsets(); recPreview(); };
    const add = el("input", { list: "arr-tags", maxlength: 40, autocomplete: "off", placeholder: L("tag"), "aria-label": L("Tag à ajouter") });
    const push = () => {
      const v = add.value.trim().toLowerCase().replace(/\s+/g, "-");
      if (/^[a-z0-9][a-z0-9-]{0,39}$/.test(v) && !vals.includes(v)) set([...vals, v]);
      else add.value = "";
    };
    add.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); push(); } });
    const tone = "inc";
    box.replaceChildren(...vals.map((v) => el("span", { class: "chip " + tone }, v,
      el("button", { type: "button", class: "chip-x", "aria-label": L`Retirer ${v}`, title: L`Retirer ${v}`, onclick: () => set(vals.filter((x) => x !== v)) }, "×"))),
      el("span", { class: "tag-add" }, add, el("button", { type: "button", onclick: push }, L("Ajouter"))));
  }
}
// Réglages › Streaming : sources des offres ; tags connus pour la saisie des tags protégés.
let recTimer = 0;
function recPreview() {
  clearTimeout(recTimer);
  recTimer = setTimeout(guard(async () => {
    const o = await api("/api/streaming");
    $("#arr-tags").replaceChildren(...o.tags.map((t) => el("option", { value: t })));
    const src = o.sources;
    $("#stream-src").replaceChildren(L("Sources connectées : "), src.length ? src.join(", ") : L("aucune"), " · ",
      el("button", { type: "button", class: "link", "data-cx": src.includes("TMDB") ? "seerr" : "tmdb" }, L("Connexions")));
  }), 250);
}
function cronField() {
  const on = form.elements.scan_every.value === "cron";
  $("#cron-f").hidden = !on;
  form.elements.scan_cron.required = on;
}
form.elements.scan_every.addEventListener("change", cronField);

for (const [id, key] of [["#st-kind", "kind"], ["#st-range", "range"]]) {
  $(id).addEventListener("click", (e) => {
    const b = e.target.closest("button[data-v]");
    if (!b || b.disabled) return;
    if (key === "range") { ST.range = Number(b.dataset.v); renderStats(); return; }
    ST[key] = b.dataset.v;
    pageGuard("tab-stats", loadStats)();
  });
}

// Réglages › Scan et médiathèques : analyse des fichiers
function renderAnInfo(a) {
  const info = $("#an-info");
  $("#an-run").disabled = !!a.running || a.available === false;
  info.textContent = a.available === false ? L("ffprobe introuvable : il est livré dans l'image Docker de Postero")
    : a.running && a.progress?.phase === "list" ? L`Recherche des fichiers : ${fmt(a.progress.done || 0)} / ${fmt(a.progress.total || 0)} titres parcourus`
    : a.running ? L`Analyse en cours : ${fmt(a.progress?.done || 0)} / ${fmt(a.progress?.total || 0)} fichiers à relire`
    : a.error ? a.error
    : a.at ? [L`Dernière analyse ${lowerDay(ago(a.at))} : ${nt(a.files, "{n} fichier", "{n} fichiers")}`, L`${fmt(a.probed)} relus`,
      a.errors ? L`${fmt(a.errors)} illisibles` : "", a.missing ? nt(a.missing, "{n} titre sans dossier trouvé", "{n} titres sans dossier trouvé") : ""]
      .filter(Boolean).join(", ") + "."
    : L("Pas encore d'analyse.");
  if (a.running) setTimeout(() => { if (document.body.dataset.tab === "settings") api("/api/analysis").then(renderAnInfo).catch(() => {}); }, 3000);
}
$("#an-run").addEventListener("click", guard(async () => renderAnInfo(await api("/api/analysis", { method: "POST" }))));
document.addEventListener("click", (e) => {
  const b = e.target.closest("button[data-part]");
  if (b) openSub(b.dataset.part);
});

// --- Activité et Santé (reprise d'arr-mcp, décisions de Guillaume du 22 décembre 2026) -----------------------------
// Même fonctions que le serveur MCP (activity.py) : file de téléchargement, calendrier, manquants, demandes Seerr,
// santé ; et, depuis la fiche, recherche, recherche manuelle, suivi, diagnostic. Une action qui efface demande confirmation.
const AC_STATE = {
  downloading: ["téléchargement", "ok"], queued: ["en attente", "muted"], paused: ["en pause", "muted"],
  blocked: ["import bloqué", "warn"], failed: ["échec", "err"], importing: ["import en cours", "info"],
  seeding: ["en partage", "info"], done: ["terminé", "muted"],
};
// Tableau de la File : l'état en icône (retour du 26 décembre 2026), son nom au survol et pour les lecteurs d'écran.
const AC_STATE_IC = { downloading: "M12 4v12M6 10l6 6 6-6M5 20h14", queued: "M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zM12 7v5l3 2",
  paused: "M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zM10 9v6M14 9v6", blocked: "M12 3L2 20h20L12 3zM12 10v4M12 17v.5",
  failed: "M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zM9 9l6 6M15 9l-6 6", importing: "M4 12a8 8 0 0 1 14-5.3M20 12a8 8 0 0 1-14 5.3M18 3v4h-4M6 21v-4h4",
  seeding: "M12 20V8M6 14l6-6 6 6M5 4h14", done: "M5 12l5 5 9-10" };
const AC_EVENT = { grabbed: ["Récupéré", "muted"], imported: ["Importé", "ok"], failed: ["Échec", "err"], deleted: ["Supprimé", "muted"],
  renamed: ["Renommé", "muted"], ignored: ["Ignoré", "muted"] };
const acDlg = /** @type {HTMLDialogElement} */ ($("#ac-dlg"));
// iPhone : le clavier d'une fenêtre fait défiler la page derrière, qui restait décalée à la fermeture (retour du
// 26 décembre 2026 : « le bouton + fait sauter la page »). Chaque fenêtre remet la page où elle était.
{
  const open = HTMLDialogElement.prototype.showModal;
  HTMLDialogElement.prototype.showModal = function () {
    const y = scrollY;
    open.call(this);
    this.addEventListener("close", () => { if (Math.abs(scrollY - y) > 1) scrollTo(0, y); }, { once: true });
  };
}
const acSvcs = () => AC.svc || { arr: [], seerr: false, prowlarr: false, clients: [] };

async function loadAcServices() {
  try { AC.svc = await api("/api/activity/services"); } finally { if (!TB.svc) { TB.svc = true; requestAnimationFrame(renderTabbar); } }
  const s = acSvcs(), act = !!(s.arr.length || s.clients.length);
  /** @type {HTMLElement} */ ($('#nav [data-tab="activity"]')).hidden = !act;
  /** @type {HTMLElement} */ ($('#nav [data-tab="health"]')).hidden = !(act || s.prowlarr || s.seerr);
  /** @type {HTMLElement} */ ($('#nav [data-tab="search"]')).hidden = !(s.seerr || s.prowlarr);
  /** @type {HTMLElement} */ ($('#ac-tabs [data-v="requests"]')).hidden = !s.seerr;
  /** @type {HTMLElement} */ ($('#ac-tabs [data-v="cal"]')).hidden = !s.arr.length;
  /** @type {HTMLElement} */ ($('#nav [data-tab="missing"]')).hidden = !s.arr.length;
  if (act) acCount().catch(() => {});
}
// Nombre du menu : téléchargements en cours et imports bloqués.
async function acCount(q) {
  q = q || await api("/api/activity/queue");
  const n = q.items.filter((i) => ["downloading", "queued", "blocked", "failed", "importing"].includes(i.state)).length;
  $('#nav [data-tab="activity"] .n').textContent = n ? String(n) : "";
}
// Affiche : celle de la médiathèque, sinon celle que garde Radarr ou Sonarr (titre pas encore là), sinon l'initiale.
const acLetter = (it) => el("span", { class: "ac-po ac-po-none", "aria-hidden": "true" }, (it.title || "?").trim().charAt(0).toUpperCase());
const acPoster = (it, w = 80) => it.item || it.poster ? el("img", { class: "ac-po", src: it.item ? `/api/emby-image/${it.item}?w=${w}` : it.poster, alt: "", loading: "lazy",
  onerror: (e) => e.currentTarget.replaceWith(acLetter(it)) }) : acLetter(it);
const acEta = (s) => s == null ? "—" : s < 60 ? L("< 1 min") : s < 3600 ? L`${Math.round(s / 60)} min` : s < 86400 * 2
  ? L`${Math.floor(s / 3600)} h ${String(Math.round((s % 3600) / 60)).padStart(2, "0")}` : L`${Math.round(s / 86400)} jours`;
const acRate = (b) => (b ? size(b) + L("/s") : "");
const acDay = (iso) => new Date(iso).toLocaleDateString(LOCALE, { weekday: "short", day: "numeric", month: "short" });
const acAgo = (iso) => ago(new Date(iso).getTime() / 1000);
function acStateText(it) {
  if (it.delayed) return L("temporisé");
  const [t] = AC_STATE[it.state] || [it.state];
  const msg = it.messages?.[0] || "";
  if ((it.state === "blocked" || it.state === "failed") && msg) return `${L(t)} : ${msg}`;
  if (it.state === "seeding" && it.ratio != null) return `${L(t)} · ${L("ratio")} ${it.ratio.toLocaleString(LOCALE, { maximumFractionDigits: 1 })}`;
  return L(t);
}
function acDegraded(list) {
  const p = $("#ac-deg");
  p.hidden = !list?.length;
  if (list?.length) p.textContent = L`Sans réponse : ${list.map((d) => `${d.service} (${d.detail})`).join(", ")}`;
}

// Fenêtre d'action : titre, texte, contenu, boutons ; renvoie quand elle se ferme.
function acOpen(title, sub, body, buttons) {
  $("#ac-dlg-title").textContent = title;
  $("#ac-dlg-sub").textContent = sub || "";
  $("#ac-dlg-sub").hidden = !sub;
  $("#ac-dlg-body").replaceChildren(...(Array.isArray(body) ? body : [body]).filter(Boolean));
  const lone = buttons.length === 1 && buttons[0].textContent === L("Fermer");  // la croix du haut suffit
  $("#ac-dlg-bt").replaceChildren(...(lone ? [] : buttons));
  if (!acDlg.open) acDlg.showModal();
}
const acClose = () => acDlg.open && acDlg.close();
$("#ac-dlg-close").addEventListener("click", acClose);
/** Confirmation d'une action qui efface : renvoie true si la personne confirme. */
function acConfirm(title, sub, label, extra = null) {
  return new Promise((done) => {
    let ok = false;
    acOpen(title, sub, extra, [el("button", { type: "button", onclick: acClose }, L("Annuler")),
      el("button", { type: "button", class: "danger-fill", onclick: () => { ok = true; acClose(); } }, label)]);
    acDlg.addEventListener("close", () => done(ok), { once: true });
  });
}

function setAcSub(sub) {
  AC.sub = sub;
  AC.qsel = null;
  AC.fxOpen = "";
  document.querySelectorAll("#ac-tabs button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.v === sub)));
  $("#hd-nav").replaceChildren(); $("#hd-sub").textContent = "";
  $("#hd-title").textContent = sub === "missing" ? L("Manquants") : $(`#ac-tabs button[data-v="${CSS.escape(sub)}"]`)?.textContent || "";
  $("#ac-body").replaceChildren(el("p", { class: "muted" }, L("Chargement…")));
  $("#ac-act").replaceChildren();
  acBar([]);
  acDegraded([]);
  guard(loadActivity)();
  if (document.body.dataset.tab === "activity") pageUrl();
}
$("#ac-tabs").addEventListener("click", (e) => {
  const b = /** @type {HTMLElement} */ (e.target).closest("button[data-v]");
  if (b) setAcSub(/** @type {HTMLElement} */ (b).dataset.v);
});
async function loadActivity() {
  clearTimeout(AC.timer);
  if (!AC.svc) await loadAcServices();
  const sub = AC.sub;
  if (sub === "file") await loadQueue();
  else if (sub === "cal") await loadCal();
  else if (sub === "missing") await loadMissing();
  else if (sub === "requests") await loadRequests();
}
function acRefreshSoon() {
  clearTimeout(AC.timer);
  AC.timer = setTimeout(() => {
    if (document.body.dataset.tab === "activity" && AC.sub === "file" && !document.hidden && !acDlg.open && !popM) loadQueue().catch(() => {});
    else acRefreshSoon();
  }, 5000);
}

// Barre des filtres, sur la ligne des onglets : type (Tout, Films, Séries) puis les filtres de la vue.
const AC_KINDS = [["all", "Tout"], ["movie", "Films"], ["series", "Séries"]];
function acKindSeg(counts, onPick) {
  return el("div", { class: "seg ac-kind kseg", role: "group", "aria-label": L("Type") }, ...AC_KINDS.map(([k, t]) =>
    kindBtn(k, L(t), counts && counts[k] != null ? fmtN(counts[k]) : "", { "aria-pressed": String(AC.kind === k), onclick: () => { AC.kind = k; onPick(); } })));
}
const acBadge = (media) => el("span", { class: "ac-badge " + (media === "series" ? "s" : "f") }, media === "series" ? L("Série") : L("Film"));
// Téléphone (choix B du 24 décembre 2026) : les choix en segments restent sur la ligne, les autres filtres passent
// dans la feuille « Filtres » ; le chiffre du bouton compte les filtres posés (hors Sortis / Pas encore sortis).
// kind : Tout / Films / Séries sur la ligne du titre (File, maquette B du 26 décembre 2026 : une rangée de gagnée ;
// sur téléphone, Filtres monte aussi sur cette ligne).
// Ordinateur (maquette validée le 26 décembre 2026, mise en page alignée sur la Médiathèque) : les informations à côté
// du titre ; en tête à droite, les actions, la recherche puis l'affichage ; Tout / Films / Séries sur la ligne des
// filtres. Téléphone et tablette : inchangés.
const acDesk = matchMedia("(min-width:1000px)");
function acDeskPlace() {
  const head = $(".ac-head"), kind = $("#ac-kind"), view = $("#ac-view"), q = $("#ac-q"), act = $("#ac-act"), right = $("#ac-right");
  if (acDesk.matches) {
    $(".ac-tabrow").insertBefore(kind, $("#ac-filt"));
    // Tableau / Grille au bout de la ligne des filtres ; en haut, les actions et la recherche (demande du 27 décembre 2026)
    if (view.previousElementSibling !== $("#ac-filt")) $(".ac-tabrow").append(view);
    // un seul bloc à droite : il passe dessous en entier sur un écran étroit ; rien n'est déplacé s'il est en place
    // (déplacer le champ lui ôterait le curseur pendant la saisie)
    if (right.children[0] !== act || right.children[1] !== q) right.append(act, q);
  } else {
    $(".ac-tl").append(kind);
    $(".ac-tabrow").insertBefore(view, $("#ac-filt"));
    if (act.nextElementSibling !== right) head.insertBefore(act, right);
    if (q.parentElement !== right) right.append(q);
  }
  const sub = AC.sub === "file" || AC.sub === "requests" || AC.sub === "missing" ? AC.sub : "";
  q.hidden = !sub;
  const inp = /** @type {HTMLInputElement} */ ($("#ac-q-in"));
  if (sub && inp.value !== AC.find[sub]) inp.value = AC.find[sub];
  hqSync();  // loupe du téléphone : montrée sur la File, les Demandes et les Manquants
}
/** Affichage de Manquants : le choix gardé, sinon la grille. */
const acMView = () => AC.mview === "table" ? "table" : "cards";
/** Vrai si un des noms contient le texte cherché (champ de la page ou loupe du téléphone), sans casse ni accents. @param {...string} names */
function acFound(...names) {
  const sub = AC.sub === "requests" ? "requests" : "file", q = fold(AC.find[sub].trim());
  return !q || names.some((n) => n && fold(n).includes(q));
}
function acBar(filters, view = null, kind = null) {
  AC.bar = [filters, view, kind];
  acDeskPlace();
  $("#ac-body").inert = false;
  $("#ac-view").replaceChildren(...(view ? [view] : []));
  $("#ac-kind").replaceChildren(...(kind ? [kind] : []));
  $("#ac-fslot").replaceChildren();
  const f = filters.filter(Boolean);
  if (!phone.matches) { $("#ac-filt").replaceChildren(...f); if (flDlg.open && !flBack) flDlg.close(); return; }
  const keep = f.filter((x) => x.classList?.contains("seg")), rest = f.filter((x) => !keep.includes(x) && !x.classList?.contains("ac-sep"));
  // Maquette B2 du 26 décembre 2026 : une ligne d'outils pareille partout, les segments à gauche, les actions puis Filtres à
  // droite. L'affichage (Tableau ou Tuiles) y reste aussi, à droite (retour du 26 décembre 2026 : pas dans la feuille
  // Filtres s'il y a la place) ; s'il n'y en a pas, il passe dans la feuille.
  const side = view?.classList.contains("ac-rvsw") || view?.classList.contains("ac-kvsw") ? view : null;
  if (side) $("#ac-view").replaceChildren();
  const n = rest.reduce((a, x) => a + (x.classList?.contains("ac-fx") ? x.querySelectorAll('.fx-opt[aria-pressed="true"]').length
    : x.getAttribute?.("aria-pressed") === "true" && !x.classList.contains("fl-mode") ? 1 : 0), 0);
  const sheet = [...rest];
  const fb = el("button", { type: "button", class: "ac-fb fl-btn", "aria-haspopup": "dialog",
    "aria-label": L("Filtres") + (n ? " · " + nt(n, "{n} filtre", "{n} filtres") : ""), onclick: () => flOpen(sheet) },
  svgPath(IC.filt), el("span", { class: "lbl" }, L("Filtres")), n ? el("span", { class: "fl-n" }, String(n)) : "");
  $("#ac-kind").replaceChildren(...(kind ? [kind] : []), ...keep);
  $("#ac-filt").replaceChildren();
  $("#ac-fslot").replaceChildren(...(side ? [side] : []), ...(rest.length ? [fb] : []));
  if (side && acToolTight(side)) { sheet.push(side); $("#ac-fslot").replaceChildren(fb); }
  if (flDlg.open && !flBack) $("#fl-body").replaceChildren(...sheet);
}
/** Vrai si l'affichage, posé à droite de la ligne d'outils, n'y tient pas à côté des segments. @param {Element} side */
function acToolTight(side) {
  const k = $("#ac-kind").getBoundingClientRect(), r = side.getBoundingClientRect(), slot = $("#ac-fslot").getBoundingClientRect();
  const squeezed = [$("#ac-kind"), ...$("#ac-kind").querySelectorAll(".seg")].some((x) => x.scrollWidth > x.clientWidth + 1);  // segments tassés
  return r.width > 0 && (squeezed || r.left < k.right + 6 || r.top > k.bottom - 4 || slot.right > document.documentElement.clientWidth);
}
phone.addEventListener("change", () => { if (AC.bar) acBar(...AC.bar); acActFit(); acNavPlace(); hdSync(); });
acDesk.addEventListener("change", () => { if (!AC.bar) return; if (AC.sub === "missing") guard(loadMissing)(); else if (AC.sub === "file") acDrawQueue(); else if (AC.sub === "requests") acDrawRequests(); else acBar(...AC.bar); });
{
  let t = 0;
  $("#ac-q-in").addEventListener("input", (e) => {
    const sub = AC.sub, v = /** @type {HTMLInputElement} */ (e.target).value;
    if (sub !== "file" && sub !== "requests" && sub !== "missing") return;
    AC.find[sub] = v;
    if (sub === "file") acDrawQueue();
    else if (sub === "requests") acDrawRequests();
    else { clearTimeout(t); t = setTimeout(() => { AC.miss.page = 1; AC.miss.sel.clear(); guard(loadMissing)(); }, 250); }
  });
}
// Téléphone (retour du 26 décembre 2026 : « titre et commentaire dans la barre du haut comme pour l'Activité ; pareil
// pour la Médiathèque et toutes les pages sauf l'Accueil ») : le titre de la page et son résumé passent dans le bandeau,
// à la place du logo ; l'en-tête de la page est caché. L'Activité et les Manquants le font déjà (acHead).
const HL_RELOAD = $("#hl-reload");
function hdSync() {
  const tab = document.body.dataset.tab || "", on = phone.matches && tab !== "home";
  docTitle();
  document.body.classList.toggle("hd-on", on);
  document.querySelectorAll(".hd-moved").forEach((x) => x.classList.remove("hd-moved"));
  // Accueil sur téléphone : le logo en haut, la barre du bas dit la page ; le titre « Accueil » en double part
  if (phone.matches && tab === "home") $("#tab-home h2")?.classList.add("hd-moved");
  // Santé : « Actualiser » en icône dans la barre du haut sur téléphone, dans la page sinon
  if (phone.matches && tab === "health") $("#hd-nav").append(HL_RELOAD);
  else if (HL_RELOAD.parentElement?.id !== "hl-act") $("#hl-act").append(HL_RELOAD);
  if (!on || tab === "activity" || tab === "missing") return;
  const sec = $("#tab-" + tab);
  const h = sec && [...sec.querySelectorAll("h2")].find((x) => !x.closest("dialog, .cl-hero, .set-card, .sm-h, .fgroup") && !x.classList.contains("sm-h"));
  const n = h?.querySelector(".n");
  const title = h ? [...h.childNodes].filter((x) => x !== n).map((x) => x.textContent).join("").trim()
    : document.querySelector(`#nav [data-tab="${tab}"] .lbl`)?.textContent || "";
  const next = h?.nextElementSibling;
  const sub = h?.dataset.sub || n?.textContent || (next && !next.matches("button, label, input, select, div, nav") ? next.textContent : "") || "";
  $("#hd-title").textContent = title;
  $("#hd-sub").textContent = sub.trim();
  if (!h) return;
  // Le titre et son résumé, chacun caché à part : leur bloc n'a pas de boîte sur téléphone (display:contents)
  h.classList.add("hd-moved");
  // Médiathèque : le nombre de titres après filtres, puis le dernier scan (retour du 28 décembre 2026)
  if (tab === "items") { $("#hd-sub").textContent = [n ? nt(lastTotal, "{n} titre", "{n} titres") : "", $("#scan-ago").textContent].filter(Boolean).join(" · "); $("#scan-ago").classList.add("hd-moved"); }  // le titre change de place selon la largeur
  if (next && sub && !n && next.textContent === sub) next.classList.add("hd-moved");
  // Premier groupe qui porte le nom de la page (Réglages › « RÉGLAGES ») : en double avec la barre
  const g = sec.querySelector(".sm-h");
  if (g && g.textContent.trim().toLowerCase() === title.toLowerCase()) g.classList.add("hd-moved");
}
// Le titre suit l'écran : changement de page, résumé rempli plus tard (chargement), retour à la liste des collections…
{
  let hdT = 0;
  const later = () => { if (!hdT) hdT = requestAnimationFrame(() => { hdT = 0; hdSync(); }); };
  new MutationObserver(later).observe(document.body, { attributes: true, attributeFilter: ["data-tab"] });
  new MutationObserver((recs) => { if (phone.matches && recs.some((r) => !r.target.closest?.("#hd-page"))) later(); })
    .observe($("#contenu"), { childList: true, subtree: true, characterData: true });
}
/** Bandeau du téléphone (maquette B2) : titre de la page, résumé court, flèches du Calendrier. */
function acHead(short) {
  $("#hd-title").textContent = $("#ac-title").textContent;
  $("#hd-sub").textContent = short;
  acNavPlace();
}
function acNavPlace() {
  const nav = document.querySelector("#ac-act .ac-nav") || document.querySelector("#hd-nav .ac-nav"), hd = $("#hd-nav");
  if (!nav || AC.sub !== "cal") { hd.replaceChildren(); return; }
  if (phone.matches) { if (nav.parentElement !== hd) hd.replaceChildren(nav); } else if (nav.parentElement === hd) $("#ac-act").prepend(nav);
}
// « ⋯ » (téléphone) : au-delà de deux boutons d'action, le premier reste, les autres passent dans un menu.
function acActFit() {
  const box = $("#ac-act");
  box.querySelector(":scope > .ac-ovb")?.remove();
  // icônes seules (File : Actualiser, Nettoyer, Pause) : elles tiennent sur la ligne, pas de « ⋯ »
  const bs = [...box.children].filter((b) => b.tagName === "BUTTON" && !b.classList.contains("ac-hide-m") && !b.classList.contains("ic-only"));
  bs.forEach((b) => b.classList.remove("ac-ov"));
  if (!phone.matches || bs.length < 3) return;
  const more = bs.slice(1);
  more.forEach((b) => b.classList.add("ac-ov"));
  // Le menu sous le bouton, comme le « ⋯ » d'un téléchargement : pas de fenêtre, la barre du bas reste (retour du
  // 26 décembre 2026 : elle disparaissait).
  box.append(icAct(L("Plus d'actions"), "M5 12h.01M12 12h.01M19 12h.01", (e) => {
    popMenu(/** @type {HTMLElement} */ (e.currentTarget), more.map((b) => ({ label: b.querySelector(".ic-l")?.textContent || b.textContent || "",
      icon: b.querySelector("svg path")?.getAttribute("d") || "", fn: () => /** @type {HTMLElement} */ (b).click() })));
  }, { cls: "small ac-ovb", attrs: { "aria-haspopup": "menu", "aria-expanded": "false" } }));
}
new MutationObserver((recs) => {
  if (recs.every((r) => [...r.addedNodes, ...r.removedNodes].every((x) => x instanceof Element && x.matches(".ac-ovb")))) return;
  acActFit();
}).observe($("#ac-act"), { childList: true });
/** Liste à cocher de l'Activité (Demandes : Par, État) : un bouton qui ouvre la liste dessous ; dans la feuille Filtres
 *  du téléphone, une rangée qui se déplie. Rester ouverte après un choix : la liste est refaite, le focus revient au choix.
 *  @param {string} key @param {string} label @param {[string, string, number][]} opts @param {Set<string>} set @param {(v: string) => void} toggle */
function acFx(key, label, opts, set, toggle) {
  const open = AC.fxOpen === key, id = "acfx-" + key;
  const summary = opts.filter(([v]) => set.has(v)).map(([, t]) => t).join(", ");
  const pop = el("div", { class: "fx-pop", id, role: "group", "aria-label": label, hidden: !open },
    el("div", { class: "fx-list" }, ...opts.map(([v, t, n]) => el("button", { type: "button", class: "fx-opt", "data-v": v, "aria-pressed": String(set.has(v)),
      onclick: () => { AC.fxOpen = key; toggle(v); requestAnimationFrame(() => /** @type {HTMLElement | null} */ (document.querySelector(`#${id} .fx-opt[data-v="${CSS.escape(v)}"]`))?.focus()); } },
      el("span", { class: "box", "aria-hidden": "true" }), el("span", { class: "lbl" }, t), el("span", { class: "n" }, fmtN(n))))));
  // Feuille Filtres du téléphone (retour du 26 décembre 2026) : chaque liste dépliée, tous les choix à l'écran.
  if (phone.matches) {
    pop.hidden = false; pop.removeAttribute("aria-label"); pop.setAttribute("aria-labelledby", id + "-h");
    return el("div", { class: "fx ac-fx fx-flat", "data-k": key }, el("h3", { class: "fx-h", id: id + "-h" }, label), pop);
  }
  const btn = el("button", { type: "button", class: "fx-btn" + (summary ? " on" : ""), "aria-expanded": String(open), "aria-controls": id,
    onclick: () => { const o = AC.fxOpen !== key; document.querySelectorAll(".ac-fx").forEach((x) => acFxShow(x, false)); acFxShow(box, o); } },
  el("span", { class: "fx-l" }, label), summary ? " " : "", summary ? el("span", { class: "fx-v" }, summary) : "", chev());
  const box = el("div", { class: "fx ac-fx", "data-k": key }, btn, pop);
  if (open) queueMicrotask(() => acFxShow(box, true));
  return box;
}
function acFxShow(box, on) {
  if (box.classList.contains("fx-flat")) return;
  const pop = box.querySelector(".fx-pop"), btn = box.querySelector(".fx-btn");
  pop.hidden = !on; btn.setAttribute("aria-expanded", String(on));
  if (on) AC.fxOpen = box.dataset.k; else if (AC.fxOpen === box.dataset.k) AC.fxOpen = "";
  // Ordinateur : la liste couvre le tableau, qui ne réagit plus tant qu'elle est ouverte ; un clic dessus la referme.
  if (box.closest("#ac-filt")) $("#ac-body").inert = on;
}
// Un clic ailleurs ou Échap referme la liste (pas dans la feuille du téléphone, où elle reste dépliée)
document.addEventListener("pointerdown", (e) => {
  const t = /** @type {HTMLElement} */ (e.target);
  document.querySelectorAll("#ac-filt .ac-fx").forEach((x) => { if (!x.contains(t)) acFxShow(/** @type {HTMLElement} */ (x), false); });
});
document.addEventListener("keydown", (e) => {
  if (e.key !== "Escape") return;
  const x = /** @type {HTMLElement | null} */ (document.querySelector("#ac-filt .ac-fx:has(.fx-pop:not([hidden]))"));
  if (x) { acFxShow(x, false); /** @type {HTMLElement} */ (x.querySelector(".fx-btn")).focus(); }
});
const acToggle = (label, on, onclick, cls = "") => el("button", { type: "button", class: "ac-fb " + cls, "aria-pressed": String(!!on), onclick }, label);

// --- File -------------------------------------------------------------------------------------------------------
// Maquette retenue le 23 décembre 2026 : tableau dense avec le type de chaque titre ; sur ordinateur, un
// interrupteur passe aux cartes ; sur téléphone, liste. Filtres d'état : chacun s'allume ou s'éteint d'un clic et ils
// se combinent (demande du 26 décembre 2026 : « En pause » et « Actifs » ensemble) ; aucun allumé : tout. Par défaut,
// Actifs, En pause et Bloqués ; le partage et les terminés masqués (retour du 26 décembre 2026).
const AC_QST = { active: ["Actifs", ["downloading", "queued", "importing"]], paused: ["En pause", ["paused"]],
  blocked: ["Bloqués", ["blocked", "failed"]], seed: ["Partage", ["seeding", "done"]] };
async function loadQueue() {
  const q = await api("/api/activity/queue");
  if (AC.sub !== "file") return;
  AC.q = q;
  acCount(q).catch(() => {});
  acDegraded(q.degraded);
  const s = acSvcs();
  $("#ac-title").textContent = L("File");
  const live = q.items.filter((i) => i.state === "downloading");
  const rate = live.reduce((a, i) => a + (i.rate || 0), 0), left = Math.max(0, ...live.map((i) => i.eta || 0));
  const free = q.clients.filter((c) => c.free != null);
  const stat = (b, t) => el("span", {}, el("b", {}, b), " ", t);
  $("#ac-sub").replaceChildren(el("span", { class: "ac-sum" },
    q.items.length ? el("span", { id: "ac-qn" }) : L("Aucun téléchargement"),
    el("span", { id: "ac-qa" }),
    rate ? el("span", {}, "↓ ", el("b", {}, acRate(rate))) : "",
    left ? el("span", {}, L("reste"), " ", el("b", {}, acEta(left))) : "",
    free.length ? el("span", { title: free.map((c) => L`${c.name} : ${size(c.free)} libres sur ${c.dir}`).join("\n") }, L("libre"), " ",
      el("b", {}, size(free.reduce((a, c) => a + c.free, 0)))) : ""));
  AC.qhead = [rate ? "↓ " + acRate(rate) : "", left ? L("reste") + " " + acEta(left) : ""];
  const paused = q.items.length && q.items.every((i) => !["downloading", "queued", "seeding"].includes(i.state));
  // Sans « Ajouter un titre » (Rechercher et la fiche le font) ; « Pause » / « Reprendre » (26 décembre 2026).
  // Icônes seules partout, avec Actualiser qui relit tout de suite les clients (demandes du 27 décembre 2026).
  const only = (label, d, fn, extra = "") => icAct(label, d, fn, { cls: "small ic-only" + extra, attrs: { title: label } });
  const rl = only(L("Actualiser"), IC.reload, guard(async () => {
    rl.classList.add("spin"); rl.disabled = true;
    try { await loadQueue(); } finally { rl.classList.remove("spin"); rl.disabled = false; }
  }), " ac-reload");
  const sel = q.items.length ? only(L("Sélectionner"), IC_SEL, () => { AC.qsel = AC.qsel ? null : new Set(); acDrawQueue(); }, " ac-selb") : "";
  $("#ac-act").replaceChildren(
    sel,
    rl,
    only(L("Nettoyer"), IC.clean, guard(acClean)),
    s.clients.length ? only(paused ? L("Reprendre") : L("Pause"), paused ? IC.play : IC.pause, guard(async () => {
      await api("/api/activity/queue/pause", { json: { resume: paused } });
      toast(paused ? L("Téléchargements repris") : L("Téléchargements en pause"), true);
      await loadQueue();
    })) : "");
  acDrawQueue();
  acRefreshSoon();
}
// Tri de la file (demande du 26 décembre 2026) : en-têtes du tableau sur ordinateur, liste « Trier » dans les filtres
// sur téléphone et en cartes. Valeur de chaque colonne ; desc : sens du premier clic. Sans tri : l'ordre des clients.
// Date d'ajout (retour du 29 décembre 2026) : colonne et tri, le plus récent d'abord.
const AC_STO = ["downloading", "importing", "blocked", "failed", "queued", "paused", "seeding", "done"];
/** @type {[string, string, (x: any) => string|number, boolean][]} */
const AC_QSORT = [["media", "Type", (x) => x.media || "", false], ["title", "Titre", (x) => x.title || "", false],
  ["size", "Taille", (x) => x.size || 0, true], ["added", "Ajouté", (x) => x.added || 0, true], ["progress", "Avancement", (x) => x.progress || 0, true],
  ["rate", "Vitesse", (x) => x.rate || 0, true], ["eta", "Reste", (x) => x.eta ?? 1e12, false],
  ["state", "État", (x) => { const i = AC_STO.indexOf(x.state); return i < 0 ? 99 : i; }, false]];
function acSorted(items) {
  const col = AC_QSORT.find((c) => c[0] === AC.qsort.k);
  if (!col) return items;
  const key = col[2];
  return [...items].sort((a, b) => { const va = key(a), vb = key(b);
    const c = typeof va === "string" ? va.localeCompare(String(vb), LOCALE) : va - Number(vb); return AC.qsort.desc ? -c : c; });
}
function acSetSort(k, desc) {
  AC.qsort = { k, desc };
  try { localStorage.setItem("postero.acsort", JSON.stringify(AC.qsort)); } catch (_) { /* rien */ }
  acDrawQueue();
}
const acSortSel = (cards) => el("label", { class: "ac-qsort" + (cards ? "" : " ac-tbl") }, el("span", { class: "sr-only" }, L("Trier")),
  el("select", { "aria-label": L("Trier"), onchange: (e) => { const [k, d] = e.target.value.split(":"); acSetSort(k, d === "1"); } },
    el("option", { value: ":0", selected: !AC.qsort.k }, L("Ordre de la file")),
    ...AC_QSORT.flatMap(([k, t, , d]) => [d, !d].map((desc) => el("option", { value: `${k}:${desc ? 1 : 0}`, selected: AC.qsort.k === k && AC.qsort.desc === desc },
      `${L(t)} ${desc ? "↓" : "↑"}`)))));
const AC_VIEWS = [["table", "Tableau", "M4 6h16M4 12h16M4 18h16"], ["cards", "Cartes", "M4 4h7v7H4zM13 4h7v7h-7zM4 13h7v7H4zM13 13h7v7h-7z"]];
const acNarrow = matchMedia("(max-width: 999px)");
acNarrow.addEventListener("change", () => { if (AC.q && AC.sub === "file") acDrawQueue(); });
function acDrawQueue() {
  const q = AC.q;
  if (!q) return;
  const kinds = { all: q.items.length, movie: q.items.filter((i) => i.media === "movie").length, series: q.items.filter((i) => i.media === "series").length };
  const ofKind = q.items.filter((i) => AC.kind === "all" || i.media === AC.kind);
  const cards = AC.qview === "cards" || acNarrow.matches;  // téléphone et tablette : toujours les cartes (maquette A du 26 décembre 2026)
  const view = el("div", { class: "seg ac-vsw", role: "group", "aria-label": L("Affichage") }, ...AC_VIEWS.map(([k, t, d]) =>
    el("button", { type: "button", "aria-pressed": String(AC.qview === k), "aria-label": L(t), title: L(t), onclick: () => {
      AC.qview = k; try { localStorage.setItem("postero.acview", k); } catch (_) { /* rien */ } acDrawQueue(); } }, svgIcon(d))));
  acBar([...Object.entries(AC_QST).map(([k, [t, st]]) => {
    const n = ofKind.filter((i) => st.includes(i.state)).length;
    const on = AC.qst.has(k);
    return n || on ? acToggle(el("span", {}, L(/** @type {string} */ (t)), " ", el("span", { class: "ac-n" }, fmtN(n))), on,
      () => { if (on) AC.qst.delete(k); else AC.qst.add(k); acDrawQueue(); }, k === "blocked" ? "bad" : "") : "";
  }), q.items.length > 1 ? acSortSel(cards) : ""], q.items.length ? view : null, acKindSeg(kinds, acDrawQueue));
  const items = acSorted(ofKind.filter((i) => (!AC.qst.size || [...AC.qst].some((k) => AC_QST[k][1].includes(i.state))) && acFound(i.title, i.name)));
  // Le nombre d'éléments du titre suit le type, l'état et la recherche (retour du 28 décembre 2026)
  $("#ac-qn")?.replaceChildren(el("b", {}, fmtN(items.length)), " ", nt(items.length, "élément", "éléments"));
  const nlive = items.filter((i) => i.state === "downloading").length;
  $("#ac-qa")?.replaceChildren(...(nlive ? [el("b", {}, fmtN(nlive)), " ", nt(nlive, "actif", "actifs")] : []));
  acHead(q.items.length ? [nt(items.length, "{n} élément", "{n} éléments"), ...(AC.qhead || [])].filter(Boolean).join(" · ") : L("Aucun téléchargement"));
  // un clic trie, un second inverse, un troisième revient à l'ordre de la file
  const th = (t) => {
    const col = AC_QSORT.find((c) => L(c[1]) === t);
    if (!col) return el("span", { role: "columnheader" }, t);
    const [k, , , d] = col, on = AC.qsort.k === k;
    return el("span", { role: "columnheader", "aria-sort": on ? (AC.qsort.desc ? "descending" : "ascending") : "none" },
      el("button", { type: "button", class: "rel-sh" + (on ? " on" : ""), onclick: () => on && AC.qsort.desc !== d ? acSetSort("", false) : acSetSort(k, on ? !AC.qsort.desc : d) },
        t, on ? el("span", { "aria-hidden": "true" }, AC.qsort.desc ? " ↓" : " ↑") : ""));
  };
  if (AC.qsel) { const have = new Set(q.items.map((i) => i.id)); for (const id of AC.qsel) if (!have.has(id)) AC.qsel.delete(id); }
  if (!q.items.length) AC.qsel = null;
  $("#ac-act .ac-selb")?.setAttribute("aria-pressed", String(!!AC.qsel));
  const body = !q.items.length ? el("p", { class: "ac-empty muted" }, L("Aucun téléchargement."))
    : !items.length ? el("p", { class: "ac-empty muted" }, L("Aucun téléchargement pour ce filtre."))
      : el("div", { class: "ac-q" + (cards ? " cards" : ""), role: "table", "aria-label": L("File de téléchargement") },
        el("div", { class: "ac-qh", role: "row" }, ...[L("Type"), "", L("Titre"), L("Taille"), L("Ajouté"), L("Avancement"), L("Vitesse"), L("Reste"), L("État"), ""].map(th)), ...items.map(acQueueRow));
  // En-têtes sans texte visible (affiche, actions) : nommés pour les lecteurs d'écran (audit A11Y-13)
  body.querySelectorAll(".ac-qh > span:nth-child(2), .ac-qh > span:nth-child(10)").forEach((h, i) => h.append(el("span", { class: "sr-only" }, i ? L("Actions") : L("Affiche"))));
  // Sélection (maquette du 1er janvier 2027) : case « tout » dans l'en-tête, pour les lignes affichées
  const h1 = body.querySelector(".ac-qh > span:first-child");
  if (AC.qsel && h1) {
    const n = items.filter((i) => AC.qsel.has(i.id)).length;
    const all = acCheck(L("Tout sélectionner"), n > 0 && n === items.length, (on) => { items.forEach((i) => on ? AC.qsel.add(i.id) : AC.qsel.delete(i.id)); acDrawQueue(); });
    /** @type {HTMLInputElement} */ (all.querySelector("input")).indeterminate = n > 0 && n < items.length;
    h1.classList.add("ac-h1"); h1.prepend(all);
  }
  $("#ac-body").replaceChildren(body, ...(AC.qsel ? [acSelBar()] : []));
}
// Sélection de plusieurs téléchargements (idée et maquette du 1er janvier 2027) : une case par ligne, une barre en bas
// avec les actions communes ; chaque téléchargement va au Journal comme s'il était seul.
const IC_SEL = "M4 4h7v7H4zM13 6h7M13 9h5M4 13h7v7H4zM13 15h7M13 18h5";
// Torrent ou NZB (maquette du 1er janvier 2027) : une icône, le nom du client au survol
const IC_PROTO = { torrent: "M6 4v7a6 6 0 0 0 12 0V4h-4v7a2 2 0 0 1-4 0V4zM6 8h4M14 8h4", nzb: "M7 3h7l4 4v14H7zM12 10v7M9 14l3 3 3-3" };
const acProto = (it, cls) => it.proto ? el("span", { class: `ac-pr ${it.proto} ${cls}`, title: it.proto === "nzb" ? `NZB · ${it.by}` : `Torrent · ${it.by}`, role: "img",
  "aria-label": it.proto === "nzb" ? "NZB" : "Torrent" }, svgIcon(IC_PROTO[it.proto])) : "";
function acCheck(label, on, fn) {
  return el("label", { class: "ac-cb", title: label }, el("input", { type: "checkbox", checked: on, "aria-label": label, onchange: (e) => fn(e.target.checked) }),
    el("span", { class: "box", "aria-hidden": "true" }, svgIcon("M5 12.5l4.5 4.5L19 7.5"), svgIcon("M6 12h12")));
}
const acSelItems = () => (AC.q?.items || []).filter((i) => AC.qsel?.has(i.id));
function acSelBar() {
  const its = acSelItems();
  const tor = its.filter((i) => i.proto === "torrent").length, nzb = its.filter((i) => i.proto === "nzb").length;
  const mix = [tor ? nt(tor, "{n} torrent", "{n} torrents") : "", nzb ? nt(nzb, "{n} NZB", "{n} NZB") : ""].filter(Boolean).join(", ");
  const clients = new Set(its.filter((i) => i.client).map((i) => i.client));
  const act = (label, d, fn, on, cls = "") => el("button", { type: "button", class: "sel-act " + cls, disabled: !on, onclick: guard(fn) }, svgIcon(d), label);
  return el("div", { class: "selbar ac-selbar", role: "region", "aria-label": L("Sélection") },
    el("span", { class: "sel-sum" }, el("b", {}, nt(its.length, "{n} sélectionné", "{n} sélectionnés")), mix ? el("span", { class: "muted" }, " · " + mix) : ""),
    act(L("Pause"), "M8 5v14M16 5v14", () => acBulk("pause"), its.some((i) => i.client && !["paused", "done"].includes(i.state))),
    act(L("Reprendre"), "M7 4l13 8-13 8z", () => acBulk("resume"), its.some((i) => i.client && i.state === "paused")),
    act(L("Tags"), IC_TAG, acBulkTags, clients.size === 1),
    act(L("Chemin"), IC_MOVE, acBulkMove, its.some((i) => i.movable)),
    act(L("Retirer"), "M6 6l12 12M18 6L6 18", acBulkRemove, its.length > 0, "sel-del"),
    el("button", { type: "button", class: "icon-btn", "aria-label": L("Annuler la sélection"), title: L("Annuler la sélection"),
      onclick: () => { AC.qsel = null; acDrawQueue(); } }, svgIcon("M6 6l12 12M18 6L6 18")));
}
const AC_BULK_OK = { pause: ["{n} téléchargement mis en pause", "{n} téléchargements mis en pause"], resume: ["{n} téléchargement repris", "{n} téléchargements repris"],
  remove: ["{n} téléchargement retiré", "{n} téléchargements retirés"], move: ["{n} déplacement demandé", "{n} déplacements demandés"],
  tags: ["Tags enregistrés sur {n} téléchargement", "Tags enregistrés sur {n} téléchargements"] };
async function acBulk(action, extra = {}, its = acSelItems()) {
  const r = await api("/api/activity/queue/bulk", { json: { action, ids: its.map((i) => i.id), ...extra } });
  const [one, many] = AC_BULK_OK[action];
  if (r.errors.length) toast(L`${nt(r.done, one, many)} ; ${r.errors.length} en échec : ${r.errors.map((e) => `${e.title} (${e.error})`).join(", ")}`);
  else toast(nt(r.done, one, many), true);
  if (action === "remove") AC.qsel = null;
  await loadQueue();
}
async function acBulkRemove() {
  const its = acSelItems();
  const bl = el("input", { type: "checkbox", id: "ac-bl", checked: its.every((i) => i.state === "failed" || i.state === "blocked") });
  const extra = its.some((i) => i.tracked) ? el("label", { class: "check", for: "ac-bl" }, bl, " ", L("Liste noire : chercher une autre version")) : null;
  if (!await acConfirm(nt(its.length, "Retirer {n} téléchargement ?", "Retirer {n} téléchargements ?"), L("Les fichiers téléchargés sont effacés ; la médiathèque n'est pas touchée."),
    L("Retirer"), extra)) return;
  await acBulk("remove", { blocklist: /** @type {HTMLInputElement} */ (bl).checked }, its);
}
async function acBulkMove() {
  const its = acSelItems().filter((i) => i.movable), cl = new Set(its.map((i) => i.client));
  const here = [...new Set(its.map((i) => i.dir).filter(Boolean))];
  const dirs = [...new Set([...(AC.q?.items || []).filter((x) => cl.has(x.client)).map((x) => x.dir),
    ...(AC.q?.clients || []).filter((c) => cl.has(c.id)).map((c) => c.dir)].filter(Boolean))].sort();
  const inp = el("input", { type: "text", value: here.length === 1 ? here[0] : "", autocomplete: "off", autocorrect: "off", autocapitalize: "off",
    spellcheck: "false", "aria-label": L("Nouveau dossier") });
  const go = el("button", { type: "button", class: "primary" }, L("Déplacer"));
  go.addEventListener("click", guard(async () => {
    const path = inp.value.trim();
    if (!/^(\/|[A-Za-z]:[\\/])/.test(path) || path.split(/[\\/]/).includes("..")) {
      toast(L("Chemin invalide : un dossier complet, depuis la racine")); inp.focus(); return;
    }
    acClose();
    await acBulk("move", { path }, its);
  }));
  inp.addEventListener("keydown", (e) => { if (e.key === "Enter") go.click(); });
  acOpen(L`Changer le chemin : ${nt(its.length, "{n} torrent", "{n} torrents")}`, here.length === 1 ? L`Actuel : ${here[0]}` : "",
    [el("label", { class: "ac-mv" }, el("span", {}, L("Nouveau dossier")), inp),
      dirs.length ? el("div", { class: "ac-mv-dirs", role: "group", "aria-label": L("Dossiers connus") },
        ...dirs.map((d) => el("button", { type: "button", class: "chip", onclick: () => { inp.value = d; inp.focus(); } }, d))) : ""],
    [el("button", { type: "button", onclick: acClose }, L("Annuler")), go]);
  inp.focus(); inp.select();
}
async function acBulkTags() {
  const its = acSelItems().filter((i) => i.client);
  const d = await api(`/api/activity/queue/tags?id=${encodeURIComponent(its[0].id)}`);
  const sets = its.map((i) => new Set(i.tags || []));
  const common = [...sets[0]].filter((t) => sets.every((x) => x.has(t)));
  const names = new Set(d.options.map((o) => o.name));
  for (const i of its) for (const t of i.tags || []) if (!names.has(t)) { names.add(t); d.options.push({ name: t, dir: "" }); }
  d.current = common;
  acTagsDlg(d, L`Tags : ${nt(its.length, "{n} téléchargement", "{n} téléchargements")}`, async (on) => {
    const add = [...on], drop = common.filter((t) => !on.has(t));
    await acBulk("tags", { add, drop }, its);
  });
}
const IC_FORCE = "M4 5l8 7-8 7zM12 5l8 7-8 7z";
// Tags (retour du 30 décembre 2026, maquette validée) : catégorie NZBGet ou SABnzbd, libellé ruTorrent, tags qBittorrent,
// libellés Transmission ; en pastilles après le nom de la sortie, un clic ouvre « Tags ».
const IC_TAG = "M3 12V4h8l10 10-8 8zM7.5 7.5h.01";
function acTagBtn(it) {
  if (!it.client) return "";
  const tags = it.tags || [];
  return el("button", { type: "button", class: "ac-tags" + (tags.length ? "" : " none"), title: L("Tags"),
    "aria-label": tags.length ? L`Tags de ${it.title} : ${tags.join(", ")}` : L`Tags de ${it.title}`, onclick: guard(() => acTags(it)) },
  ...(tags.length ? tags.map((t) => el("span", { class: "ac-tag" }, svgIcon(IC_TAG), t)) : [el("span", { class: "ac-tag" }, svgIcon(IC_TAG), "+")]));
}
async function acTags(it) {
  const d = await api(`/api/activity/queue/tags?id=${encodeURIComponent(it.id)}`);
  acTagsDlg(d, L`Tags : ${it.title}`, async (on) => {
    await api("/api/activity/queue/tags", { json: { id: it.id, tags: [...on] } });
    toast(L`${it.title} : tags enregistrés`, true);
    await loadQueue();
  });
}
function acTagsDlg(d, title, save) {
  const on = new Set(d.current);
  const list = el("div", { class: "ac-tg-opts", role: d.multi ? "group" : "radiogroup", "aria-label": L("Tags") });
  const opt = (name, dir, label = name) => {
    const inp = el("input", { type: d.multi ? "checkbox" : "radio", name: "ac-tg", checked: d.multi ? on.has(name) : (d.current[0] || "") === name,
      onchange: () => { if (d.multi) { if (inp.checked) on.add(name); else on.delete(name); } else { on.clear(); if (name) on.add(name); } } });
    return el("label", { class: "ac-tg-opt" }, inp, el("span", {}, el("b", {}, label), dir ? el("small", { class: "muted" }, dir) : ""));
  };
  list.append(...d.options.map((o) => opt(o.name, o.dir)), ...(d.multi ? [] : [opt("", d.none_dir, L("Aucun"))]));
  const extra = [];
  if (d.multi) {
    const inp = el("input", { type: "text", maxlength: "64", autocomplete: "off", autocapitalize: "off", spellcheck: "false", placeholder: L("Nouveau tag"), "aria-label": L("Nouveau tag") });
    const add = () => { const v = inp.value.trim().replace(/,/g, ""); if (!v) return;
      if (!d.options.some((o) => o.name === v)) { d.options.push({ name: v, dir: "" }); on.add(v); list.append(opt(v, "")); }
      inp.value = ""; inp.focus(); };
    inp.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); add(); } });
    extra.push(el("div", { class: "ac-tg-new" }, inp, el("button", { type: "button", onclick: add }, L("Ajouter"))));
  }
  const go = el("button", { type: "button", class: "primary" }, L("Enregistrer"));
  go.addEventListener("click", guard(async () => {
    go.disabled = true;
    try { await save(on); acClose(); } finally { go.disabled = false; }
  }));
  acOpen(title, d.client, [list, ...extra], [el("button", { type: "button", onclick: acClose }, L("Annuler")), go]);
}
async function acForce(it) {
  await api("/api/activity/queue/force", { json: { id: it.id } });
  toast(L`${it.title} envoyé sans attendre`, true);
  await loadQueue();
}
function acQueueRow(it) {
  const [, tone] = AC_STATE[it.state] || ["", "muted"];
  const dl = it.state === "downloading";
  const pct = Math.floor((it.progress || 0) * 100);
  // Temporisé par Radarr ou Sonarr (maquette m70 A) : la double flèche l'envoie au client sans attendre
  const pause = it.delayed ? el("button", { type: "button", class: "icon-btn ac-pz", "aria-label": L`Forcer le téléchargement de ${it.title}`,
    title: L("Forcer le téléchargement"), onclick: guard(() => acForce(it)) }, svgIcon(IC_FORCE))
    : it.client && it.state !== "done"
    ? el("button", { type: "button", class: "icon-btn ac-pz", "aria-label": (it.state === "paused" ? L`Reprendre ${it.title}` : L`Mettre en pause ${it.title}`),
      title: it.state === "paused" ? L("Reprendre") : L("Mettre en pause"), onclick: guard(() => acPause(it)) },
    svgIcon(it.state === "paused" ? "M7 4l13 8-13 8z" : "M8 5v14M16 5v14")) : "";
  const name = acName(it);
  const short = (it.quality || "").replace(/^(WEBDL|WEBRip|Bluray|HDTV|Remux)-/i, "");
  const parts = [dl && it.eta != null ? acEta(it.eta) : "", short, it.size ? size(it.size) : ""].filter(Boolean);
  // Maquette du 26 décembre 2026 : le type en premier, ni Par ni Qualité (la qualité se lit dans le nom de la sortie) ;
  // le nom de la sortie en entier sous le titre (une ligne dans le tableau, à la ligne dans les cartes et sur téléphone)
  const selOn = !!AC.qsel?.has(it.id);
  return el("div", { class: "ac-qr" + (selOn ? " sel" : ""), role: "row", "data-state": it.state, "data-id": it.id,
    onclick: AC.qsel ? (e) => { if (!/** @type {HTMLElement} */ (e.target).closest("button, a, input, label, select")) acSelToggle(it.id); } : null },
    el("span", { role: "cell", class: "ac-c-b" }, AC.qsel ? acCheck(L`Sélectionner ${it.title}`, selOn, () => acSelToggle(it.id)) : "", acBadge(it.media), acProto(it, "")),
    el("span", { role: "cell", class: "ac-c-po" }, acPoster(it), el("span", { class: "ac-c-b3" }, acBadge(it.media))),
    el("span", { role: "cell", class: "ac-c-t" }, el("span", { class: "ac-tl" }, el("span", { class: "ac-c-b2" }, acBadge(it.media)), name,
      el("span", { class: "ac-pct2 muted" }, it.progress ? pct + " %" : "")),
    el("small", { class: "ac-m muted" }, acProto(it, "ac-pr2"), el("span", { class: "ac-mi " + tone, title: acStateText(it), "aria-hidden": "true" }, svgIcon(AC_STATE_IC[it.state] || AC_STATE_IC.queued)),
      el("span", { class: "ac-st " + tone }, acStateText(it)), el("span", { class: "ac-mt" }, parts.map((x) => " · " + x).join("")),
      // cartes (maquette B du 26 décembre 2026) : l'icône d'état au lieu du texte, le ratio gardé
      el("span", { class: "ac-mc" }, [it.state === "seeding" && it.ratio != null ? `${L("ratio")} ${it.ratio.toLocaleString(LOCALE, { maximumFractionDigits: 1 })}` : "", ...parts].filter(Boolean).join(" · "))),
    el("small", { class: "ac-m2 muted" }, [it.by, it.quality, it.size ? size(it.size) : ""].filter(Boolean).join(" · "))),
    el("span", { role: "cell", class: "ac-c-sz" }, it.size ? size(it.size) : "—"),
    el("span", { role: "cell", class: "ac-c-ad muted", title: it.added ? new Date(it.added * 1000).toLocaleString(LOCALE) : "" }, it.added ? ago(it.added) : "—"),
    el("span", { role: "cell", class: "ac-c-p" }, el("span", { class: "ac-bar " + tone, role: "progressbar", "aria-label": L`Avancement de ${it.title}`,
      "aria-valuemin": "0", "aria-valuemax": "100", "aria-valuenow": String(pct) }, el("i", { style: `width:${Math.min(100, (it.progress || 0) * 100)}%` })),
    el("small", { class: "ac-pct muted" }, pct + " %")),
    el("span", { role: "cell", class: "ac-c-rate muted" }, it.state === "seeding" && it.rate ? "↑ " + acRate(it.rate) : dl && it.rate ? acRate(it.rate) : "—"),
    el("span", { role: "cell", class: "ac-c-eta" }, dl && it.eta != null ? acEta(it.eta)
      : it.state === "seeding" && it.ratio != null ? `${L("ratio")} ${it.ratio.toLocaleString(LOCALE, { maximumFractionDigits: 1 })}` : "—"),
    el("span", { role: "cell", class: "ac-c-st " + tone, title: acStateText(it) }, svgIcon(AC_STATE_IC[it.state] || AC_STATE_IC.queued),
      el("span", { class: "ac-dot", "aria-hidden": "true" }), el("span", { class: "ac-st-t" }, acStateText(it))),
    el("span", { role: "cell", class: "ac-c-x" },
      it.state === "blocked" && it.tracked ? el("button", { type: "button", class: "icon-btn ac-imp-b", "aria-label": L`Importer ${it.title}`, title: L("Importer…"),
        onclick: guard(() => acImport(it)) }, svgIcon("M12 4v11M7 10l5 5 5-5M5 20h14")) : "",
      pause,
      // Changer le chemin : une icône dans la ligne du tableau sur ordinateur, où « ⋯ » n'est pas affiché (retour du
      // 28 décembre 2026) ; téléphone et vue Grille : dans « ⋯ ».
      it.movable ? el("button", { type: "button", class: "icon-btn ac-mv-b", "aria-label": L`Changer le chemin de ${it.title}`, title: L("Changer le chemin…"),
        onclick: guard(() => acMove(it)) }, svgIcon(IC_MOVE)) : "",
      el("button", { type: "button", class: "icon-btn", "aria-label": L`Retirer ${it.title}`, title: L("Retirer"), onclick: guard(() => acRemove(it)) }, svgIcon("M6 6l12 12M18 6L6 18")),
      el("button", { type: "button", class: "icon-btn ac-more", "aria-label": L`Actions pour ${it.title}`, title: L("Actions"),
        "aria-haspopup": "menu", "aria-expanded": "false", onclick: (e) => acActions(/** @type {HTMLElement} */ (e.currentTarget), it) },
      svgIcon("M5 12h.01M12 12h.01M19 12h.01"))),
    it.release ? el("span", { role: "cell", class: "ac-c-rel muted" }, el("span", { class: "ac-rel-t", title: it.release }, it.release), acTagBtn(it)) : "");
}
function acSelToggle(id) {
  if (!AC.qsel) return;
  const kb = !!document.activeElement?.closest(".ac-cb");
  if (AC.qsel.has(id)) AC.qsel.delete(id); else AC.qsel.add(id);
  acDrawQueue();
  if (kb) /** @type {HTMLElement | null} */ (document.querySelector(`.ac-qr[data-id="${CSS.escape(id)}"] .ac-cb input`))?.focus();
}
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && AC.qsel && AC.sub === "file" && document.body.dataset.tab === "activity" && !document.querySelector("dialog[open]") && !popM
    && !/** @type {HTMLElement} */ (e.target).closest?.("dialog, .fx-pop")) {
    AC.qsel = null; acDrawQueue();
  }
});
// Téléphone et vue en cartes : « ⋯ » ouvre les actions d'un téléchargement sous le bouton (retour du 25 décembre
// 2026 : plus de fenêtre qui monte du bas). Le nom du titre ouvre déjà sa fiche. Pause, reprise et « Forcer » sont
// sur la carte (retour du 29 décembre 2026) : la pause n'est au menu que quand la carte montre « Forcer ».
const IC_MOVE = "M3 7h6l2 2h10v10H3zM13 14h6M16 11l3 3-3 3";
function acActions(btn, it) {
  const paused = it.state === "paused";
  popMenu(btn, [
    it.state === "blocked" && it.tracked ? { label: L("Import manuel…"), icon: "M12 4v11M7 10l5 5 5-5M5 20h14", fn: () => acImport(it) } : null,
    it.delayed && it.client && it.state !== "done" ? { label: paused ? L("Reprendre") : L("Mettre en pause"), icon: paused ? "M7 4l13 8-13 8z" : "M8 5v14M16 5v14",
      fn: () => acPause(it) } : null,
    it.movable ? { label: L("Changer le chemin…"), icon: IC_MOVE, fn: () => acMove(it) } : null,
    it.client ? { label: L("Tags…"), icon: IC_TAG, fn: () => acTags(it) } : null,
    { label: L("Retirer…"), icon: "M6 6l12 12M18 6L6 18", fn: () => acRemove(it), danger: true }]);
}
function closePopMenu(focus = false) {
  if (!popM) return;
  for (const c of $("#contenu").children) /** @type {HTMLElement} */ (c).inert = false;
  popM.btn.setAttribute("aria-expanded", "false");
  popM.el.remove();
  if (focus) popM.btn.focus();
  popM = null;
}
/** Menu sous un bouton : un clic ailleurs, Échap ou le bouton le ferment ; flèches haut et bas entre les choix.
 *  @param {HTMLElement} btn @param {({label: string, icon: string, fn: () => any, danger?: boolean} | null)[]} items */
function popMenu(btn, items) {
  const again = popM?.btn === btn;
  closePopMenu();
  if (again) return;
  const list = items.filter(Boolean);
  const m = el("div", { class: "pop-menu", role: "menu", "aria-label": btn.getAttribute("aria-label") || "" },
    ...list.flatMap((x, i) => [x.danger && i ? el("hr", { "aria-hidden": "true" }) : "",
      el("button", { type: "button", role: "menuitem", class: x.danger ? "danger" : "", onclick: () => { closePopMenu(); guard(x.fn)(); } },
        svgIcon(x.icon), x.label)]));
  m.addEventListener("keydown", (e) => {
    const bs = [...m.querySelectorAll("button")], i = bs.indexOf(/** @type {HTMLButtonElement} */ (document.activeElement));
    if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); bs[(i + (e.key === "ArrowDown" ? 1 : bs.length - 1)) % bs.length].focus(); }
    else if (e.key === "Tab") { e.preventDefault(); closePopMenu(); btn.focus(); }  // retour au bouton, pas en haut de page (audit A11Y-14)
  });
  // Dans une fenêtre (fiche minimale) : le menu y est posé, sinon il serait derrière elle et inerte.
  // Hors fenêtre : dans la zone principale (lecteurs d'écran : le menu reste dans <main>, audit CI-04), le reste de la
  // page sous le menu ne réagit plus, la barre du bas et le bandeau restent : un toucher à côté referme le menu.
  const host = btn.closest("dialog"), sy = host ? 0 : scrollY;
  (host || $("#contenu")).append(m);
  if (host) m.style.position = "fixed";
  else for (const c of $("#contenu").children) if (c !== m) /** @type {HTMLElement} */ (c).inert = true;
  const r = btn.getBoundingClientRect(), h = m.offsetHeight;
  const bar = $("#tabbar").getBoundingClientRect(), bottom = bar.height ? bar.top : innerHeight;
  const up = r.bottom + 6 + h > bottom && r.top - 6 - h > 0;  // pas la place dessous (barre du bas comprise) : au-dessus
  m.style.top = (up ? r.top - 6 - h : r.bottom + 6) + sy + "px";
  m.style.right = Math.max(8, Math.min(document.documentElement.clientWidth - r.right, document.documentElement.clientWidth - m.offsetWidth - 8)) + "px";
  btn.setAttribute("aria-expanded", "true");
  popM = { el: m, btn };
  /** @type {HTMLElement} */ (m.querySelector("button")).focus({ preventScroll: true });
}
document.addEventListener("pointerdown", (e) => { if (popM && !/** @type {HTMLElement} */ (e.target).closest(".pop-menu") && !popM.btn.contains(/** @type {Node} */ (e.target))) closePopMenu(); });
addEventListener("resize", () => closePopMenu());
async function acPause(it) {
  await api("/api/activity/queue/pause", { json: { id: it.id, resume: it.state === "paused" } });
  await loadQueue();
}
async function acRemove(it) {
  const bl = el("input", { type: "checkbox", id: "ac-bl", checked: it.state === "failed" || it.state === "blocked" });
  const extra = it.tracked ? el("label", { class: "check", for: "ac-bl" }, bl, " ", L("Liste noire : chercher une autre version")) : null;
  if (!await acConfirm(L`Retirer ${it.title} ?`, L("Les fichiers téléchargés sont effacés ; la médiathèque n'est pas touchée."), L("Retirer"), extra)) return;
  await api("/api/activity/queue/remove", { json: { id: it.id, blocklist: !!it.tracked && /** @type {HTMLInputElement} */ (bl).checked } });
  toast(L`${it.title} retiré`, true);
  await loadQueue();
}
// Changer le chemin (carte du 28 décembre 2026) : Transmission et qBittorrent déplacent les fichiers ; les dossiers
// des autres téléchargements du même client sont proposés.
async function acMove(it) {
  const dirs = [...new Set([...(AC.q?.items || []).filter((x) => x.client === it.client).map((x) => x.dir),
    ...(AC.q?.clients || []).filter((c) => c.id === it.client).map((c) => c.dir)].filter(Boolean))].sort();
  // Sans liste de suggestions (retour du 28 décembre 2026 : sur iPhone, elle s'affichait en bulle au-dessus du texte
  // sélectionné) : les dossiers connus sont des pastilles sous le champ.
  const inp = el("input", { type: "text", value: it.dir || "", autocomplete: "off", autocorrect: "off", autocapitalize: "off",
    spellcheck: "false", "aria-label": L("Nouveau dossier") });
  const others = dirs.filter((d) => d !== it.dir);
  const go = el("button", { type: "button", class: "primary" }, L("Déplacer"));
  go.addEventListener("click", guard(async () => {
    const path = inp.value.trim();
    if (!/^(\/|[A-Za-z]:[\\/])/.test(path) || path.split(/[\\/]/).includes("..")) {
      toast(L("Chemin invalide : un dossier complet, depuis la racine")); inp.focus(); return;
    }
    // Retour du 30 décembre 2026 : la fenêtre se ferme tout de suite ; l'issue arrive en message et au Journal
    acClose(); toast(L`${it.title} : déplacement demandé à ${it.by}`, true);
    const r = await api("/api/activity/queue/move", { json: { id: it.id, path } });
    toast(r.done ? L`${it.title} : fichiers déplacés` : L`${it.title} : déplacement en cours chez ${it.by}`, true);
    await loadQueue();
  }));
  inp.addEventListener("keydown", (e) => { if (e.key === "Enter") go.click(); });
  acOpen(L`Changer le chemin : ${it.title}`, it.dir ? L`Actuel : ${it.dir}` : "",
    [el("label", { class: "ac-mv" }, el("span", {}, L("Nouveau dossier")), inp),
      others.length ? el("div", { class: "ac-mv-dirs", role: "group", "aria-label": L("Dossiers connus") },
        ...others.map((d) => el("button", { type: "button", class: "chip", onclick: () => { inp.value = d; inp.focus(); } }, d))) : ""],
    [el("button", { type: "button", onclick: acClose }, L("Annuler")), go]);
  inp.focus(); inp.select();
}
async function acClean() {
  const p = (await api("/api/activity/queue/clean")).items;
  if (!p.length) { toast(L("Rien à nettoyer : aucun échec, aucun partage terminé"), true); return; }
  const list = el("ul", { class: "ac-list" }, ...p.map((x) => el("li", {}, el("b", {}, x.title), " ",
    el("small", { class: "muted" }, x.state === "failed" ? L("échec : une autre version sera cherchée") : L("partage terminé")))));
  if (!await acConfirm(L("Nettoyer la file"), nt(p.length, "{n} téléchargement retiré, fichiers téléchargés compris", "{n} téléchargements retirés, fichiers téléchargés compris"), L("Nettoyer"), list)) return;
  const r = await api("/api/activity/queue/clean", { method: "POST" });
  toast(r.errors.length ? L`${r.removed.length} retirés, ${r.errors.length} en échec` : nt(r.removed.length, "{n} téléchargement retiré", "{n} téléchargements retirés"), !r.errors.length);
  await loadQueue();
}
// Import manuel guidé : Postero propose le titre et l'épisode, la personne valide, Radarr ou Sonarr importe.
async function acImport(it) {
  acOpen(L`Importer ${it.title}`, L("Lecture des fichiers…"), null, []);
  const c = await api(`/api/activity/import?id=${encodeURIComponent(it.id)}`);
  const eps = c.episodes || [];
  const guess = (name) => { const m = /s(\d{1,2})[ ._-]?e(\d{1,3})|(\d{1,2})x(\d{2,3})/i.exec(name); return m ? [Number(m[1] || m[3]), Number(m[2] || m[4])] : null; };
  const rows = c.files.map((f, n) => {
    const box = el("input", { type: "checkbox", checked: true, "aria-label": L`Importer ${f.name}` });
    let pick = null;
    if (c.kind === "sonarr") {
      const g = guess(f.name), def = f.episode_ids[0] || eps.find((e) => g && e.season === g[0] && e.episode === g[1])?.id;
      pick = el("select", { "aria-label": L`Épisode de ${f.name}` }, el("option", { value: "" }, L("Choisir l'épisode")),
        ...eps.map((e) => el("option", { value: String(e.id), selected: e.id === def }, `S${String(e.season).padStart(2, "0")}E${String(e.episode).padStart(2, "0")} · ${e.title}${e.has_file ? " · " + L("déjà là") : ""}`)));
    }
    return { f, box, pick, node: el("div", { class: "ac-imp", "data-n": String(n) }, el("label", { class: "check" }, box, " ", el("b", {}, f.name)),
      el("small", { class: "muted" }, [size(f.size), f.title, ...f.rejections].filter(Boolean).join(" · ")), pick) };
  });
  acOpen(L`Importer ${it.title}`, c.kind === "sonarr" ? L("Vérifiez l'épisode de chaque fichier ; Sonarr le range et le renomme.")
    : L("Radarr range et renomme le fichier dans le dossier du film."), rows.length ? rows.map((r) => r.node) : el("p", { class: "muted" }, L("Aucun fichier vidéo trouvé.")),
  [el("button", { type: "button", onclick: acClose }, L("Annuler")), el("button", { type: "button", class: "primary", disabled: !rows.length, onclick: guard(async () => {
    const files = rows.filter((r) => /** @type {HTMLInputElement} */ (r.box).checked).map((r) => ({ path: r.f.path, arr_id: r.f.arr_id,
      episode_ids: r.pick && /** @type {HTMLSelectElement} */ (r.pick).value ? [Number(/** @type {HTMLSelectElement} */ (r.pick).value)] : [] }));
    await api("/api/activity/import", { json: { id: it.id, files } });
    acClose(); toast(nt(files.length, "{n} fichier envoyé à l'import", "{n} fichiers envoyés à l'import"), true); await loadQueue();
  }) }, L("Importer"))]);
}

// --- Calendrier -------------------------------------------------------------------------------------------------
// Trois vues (choix du 23 décembre 2026) : Agenda (30 jours, une ligne par sortie), Semaine (un jour par ligne,
// sorties côte à côte), Mois (grille, détail du jour choisi). Les épisodes d'une série le même jour sont réunis.
const acIso = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
const acMonday = (d) => { const x = new Date(d.getFullYear(), d.getMonth(), d.getDate()); x.setDate(x.getDate() - ((x.getDay() + 6) % 7)); return x; };
const acAdd1 = (d, n) => { const x = new Date(d); x.setDate(x.getDate() + n); return x; };
const CAL_KIND = { cinema: "en salle", digital: "sortie numérique", physical: "sortie en disque" };
const acEp = (s, e) => `S${String(s ?? 0).padStart(2, "0")}E${String(e ?? 0).padStart(2, "0")}`;
/** Épisodes d'une même saison : « S04E01–E04 » s'ils se suivent, sinon « S02E05, E07 ». */
function acEps(list) {
  const bySeason = {};
  for (const x of list) (bySeason[x.season ?? 0] ||= []).push(x.episode ?? 0);
  return Object.entries(bySeason).map(([s, es]) => {
    es.sort((a, b) => a - b);
    const run = es.every((e, n) => !n || e === es[n - 1] + 1);
    return es.length === 1 ? acEp(s, es[0]) : run ? `${acEp(s, es[0])}–E${String(es.at(-1)).padStart(2, "0")}`
      : `${acEp(s, es[0])}, ${es.slice(1).map((e) => "E" + String(e).padStart(2, "0")).join(", ")}`;
  }).join(" · ");
}
function acCalRange() {
  const v = AC.cal.view, at = AC.cal.at;
  if (v === "week") { const a = acMonday(at); return [a, acAdd1(a, 6)]; }
  if (v === "month") { const a = acMonday(new Date(at.getFullYear(), at.getMonth(), 1)); const end = new Date(at.getFullYear(), at.getMonth() + 1, 0);
    return [a, acAdd1(acMonday(end), 6)]; }
  const a = new Date(at.getFullYear(), at.getMonth(), at.getDate()); return [a, acAdd1(a, 30)];
}
/** Sorties d'un jour : un film par entrée, les épisodes d'une série réunis. */
function acDayEntries(items) {
  const out = [], series = {};
  for (const it of items) {
    if (it.kind !== "episode") { out.push({ ...it, sub: L(CAL_KIND[it.kind] || ""), all: it.has_file, some: it.has_file }); continue; }
    const k = `${it.instance}:${it.arr_id}`;
    if (!series[k]) out.push(series[k] = { ...it, title: it.series || it.title.replace(/ S\d+E\d+$/, ""), eps: [] });
    series[k].eps.push(it);
  }
  for (const g of Object.values(series)) {
    g.sub = acEps(g.eps); g.all = g.eps.every((e) => e.has_file); g.some = g.eps.some((e) => e.has_file);
  }
  return out;
}
/** Agenda : la période montrée (retour du 26 décembre 2026 : après « Précédent », ce ne sont plus les 30 prochains jours). */
/** Période courte du bandeau : « 21 – 27 déc. », « 27 oct. – 26 nov. ». */
function acShortSpan(a, b) {
  const y = a.getFullYear() !== b.getFullYear() || a.getFullYear() !== new Date().getFullYear() ? { year: "numeric" } : {};
  const f = (x, o) => x.toLocaleDateString(LOCALE, { ...o, .../** @type {any} */ (y) });
  return a.getMonth() === b.getMonth() && a.getFullYear() === b.getFullYear() ? `${a.getDate()} – ${f(b, { day: "numeric", month: "short" })}`
    : `${f(a, { day: "numeric", month: "short" })} – ${f(b, { day: "numeric", month: "short" })}`;
}
function acAgendaSpan(a, b, today) {
  if (acIso(a) === today) return L("30 prochains jours");
  if (acIso(b) === today) return L("30 derniers jours");
  const y = a.getFullYear() !== b.getFullYear() || a.getFullYear() !== new Date().getFullYear() ? { year: "numeric" } : {};
  const f = (x) => x.toLocaleDateString(LOCALE, { day: "numeric", month: "long", .../** @type {any} */ (y) });
  return L`Du ${f(a)} au ${f(b)}`;
}
async function loadCal() {
  const [a, b] = acCalRange();
  const d = await api(`/api/activity/calendar?start=${acIso(a)}&end=${acIso(b)}`);
  if (AC.sub !== "cal") return;
  AC.calData = { d, a, b };
  acDrawCal();
}
function acDrawCal() {
  const { d, a, b } = AC.calData;
  acDegraded(d.degraded);
  const v = AC.cal.view;
  const now = new Date(), today = acIso(now);
  const all = d.items.filter((it) => AC.kind === "all" || it.media === AC.kind);
  const items = AC.cal.hide ? all.filter((it) => !it.has_file) : all;
  const byDay = {};
  for (const it of items) (byDay[acIso(new Date(it.date))] ||= []).push(it);
  const days = [];
  for (let x = a; x <= b; x = acAdd1(x, 1)) days.push(x);
  const inRange = (v === "month" ? all.filter((it) => new Date(it.date).getMonth() === AC.cal.at.getMonth()) : all)
    .filter((it) => !AC.cal.hide || !it.has_file);  // le nombre suit aussi « téléchargées masquées » (retour du 28 décembre 2026)
  const done = inRange.filter((it) => it.has_file).length;
  $("#ac-title").textContent = L("Calendrier");
  const span = v === "month" ? AC.cal.at.toLocaleDateString(LOCALE, { month: "long", year: "numeric" })
    : v === "week" ? L`Semaine du ${a.toLocaleDateString(LOCALE, { day: "numeric", month: "long" })}` : acAgendaSpan(a, b, today);
  $("#ac-sub").textContent = [span, nt(inRange.length, "{n} sortie", "{n} sorties") + (done ? " · " + nt(done, "{n} téléchargée", "{n} téléchargées") : "")].join(" · ");
  const step = (n) => { const x = new Date(AC.cal.at); if (v === "month") { x.setDate(1); x.setMonth(x.getMonth() + n); } else x.setDate(x.getDate() + n * (v === "week" ? 7 : 30));
    AC.cal.at = x; AC.cal.day = ""; guard(loadCal)(); };
  $("#ac-act").replaceChildren(el("div", { class: "ac-nav" },
    el("button", { type: "button", class: "icon-btn", "aria-label": L("Période précédente"), onclick: () => step(-1) }, svgIcon("M15 6l-6 6 6 6")),
    icAct(L("Aujourd'hui"), "M12 4a8 8 0 1 0 0 16 8 8 0 0 0 0-16zM12 10.5a1.5 1.5 0 1 0 0 3 1.5 1.5 0 0 0 0-3z", () => { AC.cal.at = new Date(); AC.cal.day = ""; guard(loadCal)(); }),
    el("button", { type: "button", class: "icon-btn", "aria-label": L("Période suivante"), onclick: () => step(1) }, svgIcon("M9 6l6 6-6 6"))));
  acHead([v === "month" ? span : v === "agenda" && (acIso(a) === today || acIso(b) === today) ? acAgendaSpan(a, b, today) : acShortSpan(a, b),
    nt(inRange.length, "{n} sortie", "{n} sorties")].join(" · "));
  acBar([acKindSeg(null, acDrawCal),
    el("div", { class: "seg ac-cview", role: "group", "aria-label": L("Affichage") }, ...[["agenda", L("Agenda")], ["week", L("Semaine")], ["month", L("Mois")]].map(([k, t]) =>
      el("button", { type: "button", "aria-pressed": String(v === k), onclick: () => { AC.cal.view = k; AC.cal.day = ""; guard(loadCal)(); } }, t))),
    acToggle(L("Masquer les téléchargés"), AC.cal.hide, () => { AC.cal.hide = !AC.cal.hide; acDrawCal(); })]);
  const state = (e) => {
    const past = new Date(e.date) < now;
    return e.all ? el("span", { class: "ac-cs ok" }, el("span", { class: "ac-dot", "aria-hidden": "true" }), L("téléchargé"))
      : past ? el("span", { class: "ac-cs err" }, el("span", { class: "ac-dot", "aria-hidden": "true" }), e.some ? L("en partie") : L("manquant"))
        : el("span", { class: "ac-cs muted" }, el("span", { class: "ac-dot", "aria-hidden": "true" }), L("à venir"));
  };
  const name = (e) => acName(e);
  const row = (e) => el("div", { class: "ac-cr" + (e.all ? " has" : "") }, acPoster(e), acBadge(e.media), el("span", { class: "ac-cr-t" }, name(e), el("small", { class: "muted" }, e.sub)), state(e));
  const chip = (e) => el("div", { class: "ac-chip" + (e.all ? " has" : "") }, acPoster(e), el("span", { class: "ac-cr-t" }, name(e),
    el("small", { class: "muted" }, acBadge(e.media), " ", e.sub)), e.all ? el("span", { class: "ok", title: L("téléchargé") }, "✓") : "");
  const dayName = (x) => x.toLocaleDateString(LOCALE, { weekday: "short", day: "numeric" });
  let body;
  if (v === "agenda") {
    const full = days.filter((x) => byDay[acIso(x)]);
    body = full.length ? el("div", { class: "ac-agenda" }, ...full.map((x) => el("section", { class: "ac-day" + (acIso(x) === today ? " today" : "") },
      el("h3", { class: "ac-dh" }, dayName(x), acIso(x) === today ? el("span", { class: "muted" }, " · " + L("aujourd'hui")) : ""),
      el("div", { class: "ac-dl" }, ...acDayEntries(byDay[acIso(x)]).map(row)))))
      : el("p", { class: "ac-empty muted" }, L("Aucune sortie suivie sur cette période."));
  } else if (v === "week") {
    body = el("div", { class: "ac-wk" }, ...days.map((x) => { const es = acDayEntries(byDay[acIso(x)] || []);
      return el("section", { class: "ac-wrow" + (acIso(x) === today ? " today" : "") + (es.length ? "" : " empty") }, el("h3", { class: "ac-dh" }, dayName(x)),
        el("div", { class: "ac-wl" }, ...(es.length ? es.map(chip) : [el("span", { class: "muted" }, "—")]))); }));
  } else {
    const m = AC.cal.at.getMonth();
    const pick = AC.cal.day || (acIso(now).slice(0, 7) === acIso(AC.cal.at).slice(0, 7) ? today : (days.find((x) => x.getMonth() === m && byDay[acIso(x)]) ? acIso(days.find((x) => x.getMonth() === m && byDay[acIso(x)])) : acIso(new Date(AC.cal.at.getFullYear(), m, 1))));
    const grid = el("div", { class: "ac-month" }, ...days.slice(0, 7).map((x) => el("span", { class: "ac-wd", "aria-hidden": "true" }, x.toLocaleDateString(LOCALE, { weekday: "short" }))),
      ...days.map((x) => { const es = acDayEntries(byDay[acIso(x)] || []), iso = acIso(x);
        return el("button", { type: "button", class: "ac-md" + (x.getMonth() !== m ? " out" : "") + (iso === today ? " today" : ""), "aria-pressed": String(iso === pick),
          "aria-label": x.toLocaleDateString(LOCALE, { weekday: "long", day: "numeric", month: "long" }) + (es.length ? " · " + nt(es.length, "{n} sortie", "{n} sorties") : ""),
          onclick: () => { AC.cal.day = iso; acDrawCal(); } },
        el("span", { class: "ac-mn", "aria-hidden": "true" }, String(x.getDate())),
        el("span", { class: "ac-mdots", "aria-hidden": "true" }, ...es.map((e) => el("i", { class: e.all ? "ok" : new Date(e.date) < now ? "err" : "" }))),
        ...es.slice(0, 3).map((e) => el("span", { class: "ac-mt", "aria-hidden": "true" }, el("i", { class: e.all ? "ok" : new Date(e.date) < now ? "err" : "" }),
          e.kind === "episode" ? `${e.title} ${e.sub.split(" · ")[0]}` : e.title)),
        es.length > 3 ? el("small", { class: "muted ac-mt", "aria-hidden": "true" }, L`+ ${es.length - 3}`) : ""); }));
    const sel = new Date(pick + "T12:00:00"), es = acDayEntries(byDay[pick] || []);
    const detail = el("section", { class: "ac-mdet", "aria-live": "polite" }, el("h3", { class: "ac-dh today" }, sel.toLocaleDateString(LOCALE, { weekday: "long", day: "numeric", month: "long" })),
      es.length ? el("div", { class: "ac-dl" }, ...es.map(row)) : el("p", { class: "muted" }, L("Aucune sortie ce jour-là.")),
      el("p", { class: "ac-leg muted" }, el("span", { class: "ac-cs ok" }, el("span", { class: "ac-dot" }), L("téléchargé")),
        el("span", { class: "ac-cs muted" }, el("span", { class: "ac-dot" }), L("à venir")), el("span", { class: "ac-cs err" }, el("span", { class: "ac-dot" }), L("manquant"))));
    body = el("div", { class: "ac-mwrap" }, grid, detail);
  }
  $("#ac-body").replaceChildren(body);
}

// --- Manquants --------------------------------------------------------------------------------------------------
// Maquette retenue le 23 décembre 2026 : tableau (ordinateur) ou liste (téléphone) où chaque série tient sur une
// ligne avec ses épisodes manquants, dépliable ; « Chercher » sur chaque ligne et chaque épisode ; cases pour
// chercher une sélection. Les films pas encore sortis, que Radarr compte aussi, sont à part.
const AC_MSORT = [["recent", "Sortie récente"], ["old", "Sortie ancienne"], ["title", "Titre"]];
const AC_MCOL = { title: "Titre", kind: "Type", count: "Manquant", by: "Par" };
// Colonne triée et sens d'affichage (↓ : dates, nombres et lettres décroissants) ; « recent » sur les titres à venir
// donne la sortie la plus proche d'abord, donc des dates croissantes.
function acMSortCol() {
  const s = AC.miss.sort, up = AC.miss.when === "upcoming";
  if (s === "recent" || s === "old") return ["date", (s === "recent") !== up];
  return [s.replace(/_desc$/, ""), s.endsWith("_desc")];
}
function acMSortSave() { try { localStorage.setItem("postero.acmsort", AC.miss.sort); } catch (_) { /* rien */ } }
const acMKey = (g) => `${g.instance}:${g.media}:${g.arr_id}`;
async function loadMissing() {
  const m = AC.miss;
  const q = AC.find.missing.trim();
  const d = await api(`/api/activity/missing?kind=${AC.kind}&when=${m.when}&sort=${m.sort}&page=${m.page}&per=50${q ? "&q=" + encodeURIComponent(q) : ""}`);
  if (AC.sub !== "missing") return;
  AC.missData = d;
  acDrawMissing();
}
/** Ce que « Chercher » lance pour une ligne : le film, ou les épisodes manquants de la série. */
const acMWhat = (g) => g.media === "movie" ? { instance: g.instance, arr_id: g.arr_id, episode_ids: [] } : { instance: g.instance, arr_id: null, episode_ids: g.episode_ids };
async function acMSearch(list, label) {
  const per = {};
  for (const x of list) {
    if (x.episode_ids.length) (per[x.instance] ||= []).push(...x.episode_ids);
    else await api("/api/activity/search", { json: x });
  }
  for (const [instance, ids] of Object.entries(per)) {
    for (let n = 0; n < ids.length; n += 500) await api("/api/activity/search", { json: { instance, arr_id: null, episode_ids: ids.slice(n, n + 500) } });
  }
  toast(label, true);
}
function acDrawMissing() {
  const d = AC.missData, m = AC.miss;
  acDegraded(d.degraded);
  const c = d.counts, up = m.when === "upcoming";
  // Le nombre du titre suit le type et la recherche (retour du 28 décembre 2026) ; les filtres gardent les comptes entiers
  const sh = d.shown || c, n = sh.movie + sh.episodes;
  $("#ac-title").textContent = L("Manquants");
  $("#ac-sub").textContent = [up ? nt(n, "{n} pas encore sorti", "{n} pas encore sortis") : nt(n, "{n} sorti sans fichier", "{n} sortis sans fichier"),
    [sh.series ? nt(sh.series, "{n} série", "{n} séries") : "", sh.movie ? nt(sh.movie, "{n} film", "{n} films") : ""].filter(Boolean).join(", ")].filter(Boolean).join(" · ");
  const nsel = m.sel.size;
  acHead(up ? nt(n, "{n} pas encore sorti", "{n} pas encore sortis") : nt(n, "{n} sans fichier", "{n} sans fichier"));
  $("#ac-act").replaceChildren(
    icAct(nsel ? L`Chercher la sélection (${nsel})` : L("Chercher la sélection"), IC.search, guard(async () => {
      await acMSearch([...m.sel.values()], nt(nsel, "Recherche lancée : {n} élément", "Recherche lancée : {n} éléments"));
      m.sel.clear(); acDrawMissing();
    }), { attrs: { disabled: !nsel } }),
    d.total && !up ? el("button", { type: "button", class: "small ac-hide-m", onclick: guard(async () => {
      await api("/api/activity/search", { json: {} });
      toast(L("Recherche lancée pour tous les manquants"), true);
    }) }, L("Tout chercher")) : "");
  const reload = () => { m.page = 1; m.sel.clear(); guard(loadMissing)(); };
  acBar([acKindSeg({ all: c.movie + c.episodes, movie: c.movie, series: c.episodes }, reload),
    acToggle(L("Sortis"), !up, () => { if (up) { m.when = "aired"; reload(); } }, "fl-mode"),
    acToggle(el("span", {}, L("Pas encore sortis"), c.upcoming ? el("span", { class: "ac-n" }, " " + fmtN(c.upcoming)) : ""), up, () => { if (!up) { m.when = "upcoming"; reload(); } }, "fl-mode"),
    el("label", { class: "ac-sort ac-msort" }, el("span", { class: "sr-only" }, L("Trier")), el("select", { onchange: (e) => { m.sort = e.target.value; acMSortSave(); reload(); } },
      ...(AC_MSORT.some(([k]) => k === m.sort) ? [] : [el("option", { value: m.sort, selected: true }, AC_MCOL[acMSortCol()[0]] ? L(AC_MCOL[acMSortCol()[0]]) : m.sort)]),
      ...AC_MSORT.map(([k, t]) => el("option", { value: k, selected: m.sort === k }, L(t)))))],
  el("div", { class: "seg ac-vsw ac-kvsw", role: "group", "aria-label": L("Affichage") }, ...AC_VIEWS.map(([k, t, dd]) =>
    el("button", { type: "button", "aria-pressed": String(acMView() === k), "aria-label": L(t), title: L(t), onclick: () => {
      AC.mview = k; try { localStorage.setItem("postero.acmview", k); } catch (_) { /* rien */ } acDrawMissing(); } }, svgIcon(dd)))));
  if (!d.items.length) {
    $("#ac-body").replaceChildren(el("p", { class: "ac-empty muted" }, up ? L("Aucun titre suivi à venir.") : L("Rien ne manque.")));
    return;
  }
  const fmtD = (iso) => iso ? new Date(iso).toLocaleDateString(LOCALE, { day: "numeric", month: "short", ...(new Date(iso).getFullYear() !== new Date().getFullYear() ? { year: "numeric" } : {}) }) : "—";
  const rel = (iso) => iso && new Date(iso) < new Date() ? acAgo(iso) : "";
  const box = (key, what, label) => el("input", { type: "checkbox", class: "ac-ck", checked: m.sel.has(key), "aria-label": label,
    onchange: (e) => { if (e.target.checked) m.sel.set(key, what); else m.sel.delete(key); acDrawMissing(); } });
  const srch = (what, title, small = false) => el("button", { type: "button", class: "small ac-srch" + (small ? " sm" : ""), "aria-label": L`Chercher ${title}`,
    onclick: guard(async (e) => { await acMSearch([what], L`Recherche lancée : ${title}`); /** @type {HTMLButtonElement} */ (e.currentTarget).disabled = true; }) },
  svgIcon("M11 4a7 7 0 1 0 0 14 7 7 0 0 0 0-14zM20 20l-4-4"), el("span", {}, L("Chercher")));
  // Recherche manuelle (demande du 23 décembre 2026) : la fenêtre « Recherche manuelle » pour ce film, cette saison ou cet épisode
  const pick = (g, title, scope, small = false) => el("button", { type: "button", class: "small ac-srch" + (small ? " sm" : ""), "aria-label": L`Recherche manuelle : ${title}`,
    title: L("Recherche manuelle"),
    onclick: () => guard(acReleases)(g.instance, g.arr_id, { type: g.media === "movie" ? "Movie" : "Series", display: g.title, id: g.item }, scope) },
  svgIcon("M4 6h16M4 12h16M4 18h10"), el("span", {}, L("Manuelle")));
  const scopeOf = (g) => g.media === "movie" ? {} : g.count === 1 ? { season: g.episodes[0].season, episode: g.episodes[0].episode }
    : { season: g.seasons.length === 1 ? g.seasons[0] : Math.max(...g.seasons) };
  const rows = [];
  for (const g of d.items) {
    const key = acMKey(g), many = g.media === "series" && g.count > 1, open = m.open.has(key);
    const name = acName(g);
    const what = g.media === "series" ? el("span", {}, el("b", {}, fmtN(g.count)), " ", nt(g.count, "épisode", "épisodes"),
      el("span", { class: "muted" }, " · " + (g.count === 1 ? acEp(g.episodes[0].season, g.episodes[0].episode) : g.seasons.map((s) => "S" + String(s).padStart(2, "0")).join(", ")))) : el("span", { class: "muted" }, L("film"));
    const chev = many ? el("button", { type: "button", class: "icon-btn ac-chev", "aria-expanded": String(open), "aria-label": open ? L`Replier ${g.title}` : L`Déplier ${g.title}`,
      onclick: () => { if (open) m.open.delete(key); else m.open.add(key); acDrawMissing(); } }, svgIcon(open ? "M6 9l6 6 6-6" : "M9 6l6 6-6 6")) : el("span", {});
    rows.push(el("div", { class: "ac-mr", role: "row" },
      el("span", { role: "cell", class: "ac-m-ck" }, box(key, acMWhat(g), L`Choisir ${g.title}`)),
      el("span", { role: "cell", class: "ac-m-chev" }, chev),
      el("span", { role: "cell", class: "ac-m-po" }, acPoster(g)),
      el("span", { role: "cell", class: "ac-m-t" }, el("span", { class: "ac-tl" }, el("span", { class: "ac-c-b2" }, acBadge(g.media)), name),
        el("small", { class: "ac-m muted" }, g.media === "series" ? [nt(g.count, "{n} épisode", "{n} épisodes"), fmtD(g.date)].join(" · ") : [up ? L`sortie le ${fmtD(g.date)}` : L`sorti le ${fmtD(g.date)}`, rel(g.date)].filter(Boolean).join(" · "))),
      el("span", { role: "cell", class: "ac-m-b" }, acBadge(g.media)),
      el("span", { role: "cell", class: "ac-m-w" }, what),
      el("span", { role: "cell", class: "ac-m-d" }, fmtD(g.date)),
      el("span", { role: "cell", class: "ac-m-r muted" }, rel(g.date)),
      el("span", { role: "cell", class: "ac-m-by muted" }, g.by),
      el("span", { role: "cell", class: "ac-m-x" }, srch(acMWhat(g), g.title), g.arr_id ? pick(g, g.title, scopeOf(g)) : "")));
    if (open) {
      for (const e of g.episodes) {
        const t = `${g.title} ${acEp(e.season, e.episode)}`, w = { instance: g.instance, arr_id: null, episode_ids: [e.id] };
        rows.push(el("div", { class: "ac-mr ep", role: "row" },
          el("span", { role: "cell", class: "ac-m-ck" }, box(`${g.instance}:e:${e.id}`, w, L`Choisir ${t}`)),
          el("span", { role: "cell", class: "ac-m-chev" }), el("span", { role: "cell", class: "ac-m-po" }),
          el("span", { role: "cell", class: "ac-m-t" }, el("span", { class: "ac-tl" }, el("b", {}, acEp(e.season, e.episode)), " ", el("span", { class: "muted ac-epn" }, e.name)),
            el("small", { class: "ac-m muted" }, fmtD(e.date))),
          el("span", { role: "cell", class: "ac-m-b" }), el("span", { role: "cell", class: "ac-m-w" }),
          el("span", { role: "cell", class: "ac-m-d" }, fmtD(e.date)), el("span", { role: "cell", class: "ac-m-r muted" }, rel(e.date)),
          el("span", { role: "cell", class: "ac-m-by" }),
          el("span", { role: "cell", class: "ac-m-x" }, srch(w, t, true), g.arr_id ? pick(g, t, { season: e.season, episode: e.episode }, true) : "")));
      }
    }
  }
  // Tri sur les titres de colonne (demande du 26 décembre 2026), fait par le serveur pour toutes les pages ; un second
  // clic inverse. Sortie : recent/old ; les autres colonnes : la clé, ou la clé suivie de _desc.
  const acMTh = ([k, t, sr]) => {
    if (!k) return el("span", { role: "columnheader" }, t || el("span", { class: "sr-only" }, sr));
    const [cur, desc] = acMSortCol(), on = cur === k;
    return el("span", { role: "columnheader", "aria-sort": on ? (desc ? "descending" : "ascending") : "none" },
      el("button", { type: "button", class: "rel-sh" + (on ? " on" : ""), onclick: () => {
        const d2 = on ? !desc : k === "date" ? !up : k === "count";
        m.sort = k === "date" ? (d2 !== up ? "recent" : "old") : k + (d2 ? "_desc" : "");
        acMSortSave(); reload(); } }, t, on ? el("span", { "aria-hidden": "true" }, desc ? " ↓" : " ↑") : ""));
  };
  const pages = Math.max(1, Math.ceil(d.groups / d.per)), from = (d.page - 1) * d.per + 1;
  const go = (p) => { m.page = p; guard(loadMissing)(); };
  // Pages en haut et en bas, la même navigation que la Médiathèque (maquette 2 du 26 décembre 2026)
  const pager = (label) => { if (pages <= 1) return ""; const n = el("nav", { class: "pager", "aria-label": label }); renderPager(n, d.groups, pages, { page: d.page, go }); return n; };
  const foot = () => el("div", { class: "ac-mf" }, el("span", { class: "muted" }, L`${fmtN(from)}–${fmtN(from + d.items.length - 1)} sur ${fmtN(d.groups)}`));
  const top = () => pager(L("Pages (haut)")), bot = () => pager(L("Pages (bas)"));
  // Tuiles (choix du 26 décembre 2026, mélange de A et B) : l'affiche comme dans la Médiathèque, titre et année
  // incrustés, nombre d'épisodes (ou date de sortie à venir) en pastille, case en haut à droite ; Chercher et Recherche
  // manuelle sous l'affiche.
  if (acMView() === "cards") {
    const sep = () => el("span", { class: "sr-only" }, ", ");
    $("#ac-body").replaceChildren(top(), el("ul", { class: "grid ac-mgrid", "aria-label": L("Manquants") }, ...d.items.map((g) => {
      const key = acMKey(g), ref = g.instance && g.arr_id ? { instance: g.instance, arr_id: g.arr_id } : null;
      const open = g.item ? () => guard(openMedia)(g.item) : ref ? () => guard(openTitle)(ref) : null;
      const year = g.year || (g.date ? new Date(g.date).getFullYear() : "");
      // Épisodes manquants sur sortis (« 13 / 28 ép. », choix B du 27 décembre 2026)
      // Série sortie : épisodes présents sur sortis, sur leur ligne, et la barre de la Médiathèque (maquette m69 A) ;
      // sinon le nombre d'épisodes (ou la date de sortie à venir) en pastille
      const done = g.media === "series" && !up && g.aired ? [Math.max(0, g.aired - g.count), g.aired] : null;
      const chip = done ? "" : g.media === "series" ? nt(g.count, "{n} ép.", "{n} ép.") : up && g.date ? fmtD(g.date) : "";
      const t = el(open ? "button" : "span", { class: "tile ac-mtt" + (g.item || g.poster ? "" : " noimg"), ...(open ? { type: "button", onclick: open } : {}) },
        el("span", { class: "pic" },
          g.item || g.poster ? el("img", { loading: "lazy", alt: "", src: g.item ? `/api/emby-image/${g.item}?w=300` : g.poster,
            onerror: (e) => { e.target.remove(); t.classList.add("noimg"); } }) : "",
          el("span", { class: "fallback", "data-t": (g.title || "?").trim().charAt(0).toUpperCase(), "aria-hidden": "true" }),
          done ? epBar(done[0], done[1]) : "",
          chip ? el("span", { class: "tl" }, sep(), el("span", { class: "tb" + (g.media === "series" ? " warn" : "") }, chip)) : ""),
        el("span", { class: "over" }, el("span", { class: "t" }, g.title), sep(),
          // Retour du 29 décembre 2026 : l'icône du type au lieu du mot, les épisodes en chiffres seuls (plus de coupure)
          el("span", { class: "m" }, el("span", { class: "ac-mk", title: g.media === "series" ? L("Série") : L("Film") }, svgIcon(KIND_IC[g.media === "series" ? "series" : "movie"]),
            el("span", { class: "sr-only" }, g.media === "series" ? L("Série") : L("Film"))), year ? " " + year : "",
            done ? [" · ", el("span", { class: "ep-n lacks" }, `${done[0]} / ${done[1]}`, el("span", { class: "sr-only" }, " " + L("ép.")))] : "")));
      return el("li", { class: "ac-mtile" },
        el("span", { class: "ac-mtp" }, t, box(key, acMWhat(g), L`Choisir ${g.title}`)),
        el("span", { class: "ac-mtb" }, srch(acMWhat(g), g.title), g.arr_id ? pick(g, g.title, scopeOf(g)) : ""));
    })), foot(), bot());
    return;
  }
  const allKeys = d.items.map((g) => [acMKey(g), acMWhat(g)]), allOn = allKeys.every(([k]) => m.sel.has(k));
  $("#ac-body").replaceChildren(top(), el("div", { class: "ac-mtab" + (up ? " up" : ""), role: "table", "aria-label": L("Manquants") },
    el("div", { class: "ac-mh", role: "row" },
      el("span", { role: "columnheader" }, el("input", { type: "checkbox", class: "ac-ck", checked: allOn, "aria-label": L("Choisir toute la page"),
        onchange: (e) => { for (const [k, w] of allKeys) { if (e.target.checked) m.sel.set(k, w); else m.sel.delete(k); } acDrawMissing(); } })),
      ...[["", "", L("Déplier")], ["", "", L("Affiche")], ["title", L("Titre")], ["kind", L("Type")], ["count", L("Manquant")], ["date", L("Sortie")],
        ["", "", L("Écart")], ["by", L("Par")], ["", "", L("Actions")]].map(acMTh)),
    ...rows, foot()), bot());
}

// --- Demandes Seerr ---------------------------------------------------------------------------------------------
const REQ_STATUS = { pending: ["en attente", "warn"], approved: ["acceptée", "ok"], declined: ["refusée", "err"], failed: ["en échec", "err"], completed: ["disponible", "ok"] };
async function loadRequests() {
  const d = await api("/api/activity/requests");
  if (AC.sub !== "requests") return;
  acDegraded(d.degraded);
  AC.req = d.items;
  $("#ac-title").textContent = L("Demandes");
  acDrawRequests();
}
// Filtres (demande du 23 décembre 2026) : type, demandé par, statut ; un clic choisit, un second l'enlève.
const reqMedia = (r) => (r.kind === "tv" ? "series" : "movie");
function acDrawRequests() {
  const all = AC.req || [];
  const act = (r, action, label, cls = "small") => el("button", { type: "button", class: cls, onclick: guard(async () => {
    if (action === "delete" && !await acConfirm(L`Supprimer la demande de ${r.title} ?`, L("La demande est retirée de Seerr ; rien n'est supprimé de la médiathèque."), L("Supprimer"))) return;
    await api(`/api/activity/requests/${r.id}`, { json: { action } });
    toast({ approve: L`${r.title} : demande acceptée`, decline: L`${r.title} : demande refusée`, delete: L`${r.title} : demande supprimée` }[action], true);
    await loadRequests();
  }) }, label);
  const ofKind = all.filter((r) => AC.kind === "all" || reqMedia(r) === AC.kind);
  const byOk = (r) => !AC.rby.size || AC.rby.has(r.by || ""), stOk = (r) => !AC.rst.size || AC.rst.has(r.status);
  const kinds = { all: all.length, movie: all.filter((r) => reqMedia(r) === "movie").length, series: all.filter((r) => reqMedia(r) === "series").length };
  const people = [...new Set(all.map((r) => r.by).filter(Boolean))].sort((a, b) => a.localeCompare(b, LOCALE));
  // Par et État : des listes à cocher (maquette du 26 décembre 2026, choix de Guillaume), plusieurs choix à la fois
  const cap = (t) => L(t).replace(/^./, (x) => x.toUpperCase());
  const flip = (set) => (v) => { if (set.has(v)) set.delete(v); else set.add(v); acDrawRequests(); };
  const byFx = people.length > 1 || AC.rby.size ? acFx("rby", L("Par"), people.map((p) => /** @type {[string, string, number]} */ ([p, p, ofKind.filter((r) => r.by === p && stOk(r)).length])), AC.rby, flip(AC.rby)) : "";
  const stOpts = Object.keys(REQ_STATUS).map((k) => /** @type {[string, string, number]} */ ([k, cap(REQ_STATUS[k][0]), ofKind.filter((r) => r.status === k && byOk(r)).length]))
    .filter(([k, , c]) => c || AC.rst.has(k));
  const stFx = acFx("rst", L("État"), stOpts, AC.rst, flip(AC.rst));
  const on = AC.kind !== "all" || AC.rby.size || AC.rst.size;
  const tiles = AC.rview === "cards";
  const view = el("div", { class: "seg ac-vsw ac-rvsw", role: "group", "aria-label": L("Affichage") }, ...AC_VIEWS.map(([k, t, d]) =>
    el("button", { type: "button", "aria-pressed": String(AC.rview === k), "aria-label": L(t), title: L(t), onclick: () => {
      AC.rview = k; try { localStorage.setItem("postero.acrview", k); } catch (_) { /* rien */ } acDrawRequests(); } }, svgIcon(d))));
  acBar([acKindSeg(kinds, acDrawRequests), byFx, stFx,
    on ? el("button", { type: "button", class: "fx-reset", onclick: () => { AC.kind = "all"; AC.rby.clear(); AC.rst.clear(); acDrawRequests(); } }, L("Tout effacer")) : ""],
  all.length ? view : null);
  const items = acReqSorted(ofKind.filter((r) => byOk(r) && stOk(r) && acFound(r.title)));
  // Le nombre du titre suit le type, Par, État et la recherche (retour du 28 décembre 2026)
  const pend = items.filter((r) => r.status === "pending").length;
  $("#ac-sub").textContent = [nt(items.length, "{n} demande", "{n} demandes"), pend ? nt(pend, "{n} en attente", "{n} en attente") : ""].filter(Boolean).join(" · ");
  acHead($("#ac-sub").textContent);
  const name = (r) => acName(r, r.tmdb ? { kind: reqMedia(r) === "series" ? "series" : "movie", tmdb: r.tmdb } : null);
  const what = (r) => r.kind === "tv" ? (r.seasons.length ? nt(r.seasons.length, "{n} saison", "{n} saisons") : L("série")) : "";
  const del = (r) => el("button", { type: "button", class: "icon-btn ac-rx", "aria-label": L`Supprimer la demande de ${r.title}`, title: L("Supprimer"),
    onclick: () => act(r, "delete", "").click() }, svgIcon("M6 6l12 12M18 6L6 18"));
  const okNo = (r) => r.status === "pending" ? el("span", { class: "ac-rq-ok" }, act(r, "approve", L("Accepter"), "small primary"), act(r, "decline", L("Refuser"))) : "";
  const stOf = (r) => { const [t, tone] = REQ_STATUS[r.status] || [r.status, "muted"]; return [L(t).replace(/^./, (x) => x.toUpperCase()), tone]; };
  const tag = (r) => el("span", { class: "ac-rk" }, acBadge(reqMedia(r)), r.is4k ? el("span", { class: "ac-r4k" }, "4K") : "", what(r) ? el("small", { class: "muted" }, what(r)) : "");
  const th = ([k, t, sr]) => {
    if (!k) return el("span", { role: "columnheader" }, t || el("span", { class: "sr-only" }, sr));
    const on = AC.rsort.k === k;
    return el("span", { role: "columnheader", "aria-sort": on ? (AC.rsort.desc ? "descending" : "ascending") : "none" },
      el("button", { type: "button", class: "rel-sh" + (on ? " on" : ""), onclick: () => {
        AC.rsort = { k, desc: on ? !AC.rsort.desc : REQ_SORT[k] }; try { localStorage.setItem("postero.acrsort", JSON.stringify(AC.rsort)); } catch (_) { /* rien */ }
        acDrawRequests(); } }, t, on ? el("span", { "aria-hidden": "true" }, AC.rsort.desc ? " ↓" : " ↑") : ""));
  };
  // Maquettes validées le 26 décembre 2026 : tableau en colonnes (date précise, état en texte), tri sur les titres de
  // colonne ; tuiles avec l'état en pastille sur l'affiche. Téléphone : titre, état, puis demandeur et date.
  $("#ac-body").replaceChildren(!all.length ? el("p", { class: "ac-empty muted" }, L("Aucune demande."))
    : !items.length ? el("p", { class: "ac-empty muted" }, L("Aucune demande pour ce filtre."))
      : tiles ? el("ul", { class: "ac-rtiles", "aria-label": L("Demandes") }, ...items.map((r) => {
        const [st, tone] = stOf(r);
        return el("li", { class: "ac-rtile", "data-req": r.id },
          el("span", { class: "ac-rtp" }, acPoster(r, 300), el("span", { class: "ac-rts " + tone }, st), del(r)),
          name(r), el("small", { class: "muted ac-rtm" }, acBadge(reqMedia(r)), r.is4k ? el("span", { class: "ac-r4k" }, "4K") : "",
            [r.year, what(r)].filter(Boolean).join(" · ")),
          el("small", { class: "muted" }, [r.by, acReqDate(r.date)].filter(Boolean).join(" · ")), okNo(r));
      }))
        : el("div", { class: "ac-rq", role: "table", "aria-label": L("Demandes") },
          el("div", { class: "ac-rqh", role: "row" }, ...[["", "", L("Affiche")], ["title", L("Titre")], ["kind", L("Type")], ["year", L("Année")], ["by", L("Par")],
            ["date", L("Demandée")], ["status", L("État")], ["", "", L("Actions")]].map(th)),
          ...items.map((r) => {
            const [st, tone] = stOf(r);
            return el("div", { class: "ac-rqr", role: "row", "data-req": r.id },
              el("span", { role: "cell", class: "ac-rq-po" }, acPoster(r)),
              el("span", { role: "cell", class: "ac-rq-t" }, name(r),
                el("small", { class: "ac-rq-m" }, el("span", { class: "ac-rq-st " + tone }, st), el("span", { class: "muted" }, [r.by, acReqDate(r.date)].filter(Boolean).map((x) => " · " + x).join("")))),
              el("span", { role: "cell", class: "ac-rq-k" }, tag(r)),
              el("span", { role: "cell", class: "ac-rq-y muted" }, r.year ? String(r.year) : ""),
              el("span", { role: "cell", class: "ac-rq-by" }, r.by || ""),
              el("span", { role: "cell", class: "ac-rq-d muted", title: acAgo(r.date) }, acReqDate(r.date)),
              el("span", { role: "cell", class: "ac-rq-s ac-rq-st " + tone }, st),
              el("span", { role: "cell", class: "ac-rq-a" }, okNo(r), del(r)));
          })));
}
// Tri des demandes : sens de départ de chaque colonne (vrai : décroissant) ; par défaut, les plus récentes d'abord.
const REQ_SORT = { title: false, kind: false, year: true, by: false, date: true, status: false };
function acReqSorted(list) {
  const { k, desc } = AC.rsort, st = Object.keys(REQ_STATUS);
  const key = (r) => k === "title" ? fold(r.title) : k === "kind" ? reqMedia(r) : k === "year" ? r.year || 0 : k === "by" ? fold(r.by)
    : k === "status" ? (st.indexOf(r.status) + 1 || 99) : r.date || "";
  return [...list].sort((a, b) => {
    const x = key(a), y = key(b);
    const c = typeof x === "number" ? x - Number(y) : String(x).localeCompare(String(y), LOCALE);
    return (desc ? -c : c) || String(b.date || "").localeCompare(String(a.date || ""));
  });
}
const acReqDate = (iso) => {
  if (!iso) return "";
  const d = new Date(iso);
  return d.toLocaleDateString(LOCALE, { day: "numeric", month: "short", ...(d.getFullYear() !== new Date().getFullYear() ? { year: "numeric" } : {}) });
};

// --- Rechercher (maquette 2 validée le 23 décembre 2026) ------------------------------------------------------------
// Titres : TMDB (par Seerr sans clé TMDB) ; « Demander » passe par Seerr, puis Radarr ou Sonarr selon leurs profils.
// Trackers : recherche libre de Prowlarr ; « Télécharger » envoie la version au client par défaut de Prowlarr.
const RQ = { tab: "titles", kind: "all", sort: "seeders", desc: true, seq: 0, idx: false,
  q: { titles: "", trackers: "" }, res: { titles: null, trackers: null } };
const rqWhat = (r) => [r.kind === "movie" ? L("Film") : L("Série"), r.year].filter(Boolean).join(" · ");
// État d'un résultat : une icône à contour franc sur l'affiche, le mot sous le titre (maquette B du 26 décembre 2026).
const RQ_STATE = { in: ["Dans la médiathèque", "in", "M5 12.5l4.5 4.5L19 7.5"], requested: ["Demandé", "req", "M12 4a8 8 0 1 0 0 16 8 8 0 0 0 0-16zM12 8v4.5l3 2"],
  partial: ["En partie là", "part", "M12 4a8 8 0 1 0 0 16 8 8 0 0 0 0-16zM12 4v16"] };
const rqAge = (a) => a == null ? "—" : a < 1 ? L("aujourd'hui") : a < 365 ? L`${a} j` : nt(Math.floor(a / 365), "{n} an", "{n} ans");
function rqPress(box, v) {
  box.querySelectorAll("button[data-v]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.v === v)));
}
// --- Recommandations (retour du 23/12 : « il manque une page dédiée ») --------------------------------------------
// Page Recommandations (premier niveau du menu depuis le 23/12) : chaque titre à améliorer, son score et ses recommandations, la plus urgente d'abord ;
// recherche, type de recommandation, films ou séries, tri. Une ligne ouvre la fiche du titre.
const RC = { q: "", type: "", kind: "all", sort: "prio", data: null, ign: false, rule: "" };
const RC_SORTS = [["prio", "Priorité"], ["score", "Score (bas d'abord)"], ["size", "Taille"], ["alpha", "Titre (A → Z)"]];
function rcOpen(type = "") { RC.type = type; setTab("reco"); }
function rcRows() {
  const q = fold(RC.q.trim());
  // « Ignorées » (retour du 23/12) : les titres dont on a ignoré une recommandation, pour la reprendre
  const list = (i) => RC.ign ? i.ignored : i.recs;
  const rows = RC.data.items.filter((i) => list(i).length && (!q || fold(i.name).includes(q))
    && (RC.kind === "all" || i.type === RC.kind) && (!RC.type || list(i).some((r) => r.type === RC.type))
    && (!RC.rule || list(i).some((r) => r.rule === RC.rule)));
  const by = { score: (a, b) => (a.score ?? 101) - (b.score ?? 101), size: (a, b) => (b.size || 0) - (a.size || 0),
    alpha: (a, b) => a.name.localeCompare(b.name, LOCALE) }[RC.sort];
  return by ? rows.sort(by) : rows;
}
function rcDraw() {
  const rows = rcRows(), all = RC.ign ? RC.data.ignored : RC.data.total, box = $("#rc-list");
  // Le nombre du titre suit les filtres (type, catégorie, Ignorées, recherche) : retour du 28 décembre 2026
  const h = $("#rc-h");
  if (h) { h.dataset.sub = nt(rows.length, "{n} recommandation", "{n} recommandations"); h.querySelector(".n").textContent = fmt(rows.length); }
  for (const b of document.querySelectorAll("#rc-types button[data-v]")) b.setAttribute("aria-pressed", String(b.dataset.v === RC.type));
  $("#rc-ign").setAttribute("aria-pressed", String(RC.ign));
  if (!rows.length) { box.replaceChildren(el("p", { class: "muted" }, all ? L("Aucun titre ne correspond.") : RC.ign ? L("Aucune recommandation ignorée.") : L("Aucune recommandation."))); return; }
  const shown = rows.slice(0, 300);
  const set = (i, rule, on) => guard(async () => {
    await api("/api/recommendations/ignore", { json: { id: i.id, rule, on } });
    toast(on ? L`Ignorée pour ${i.name}` : L`Reprise pour ${i.name}`, true);
    await rcShow();
  });
  // Maquette 3 du 26 décembre 2026 : une tuile par titre (deux colonnes sur ordinateur) ; sous le titre, le détail du score
  // deux par ligne ; les recommandations sur toute la largeur, « Ignorer » en icône au bout de chaque ligne.
  const parts = (p) => p ? el("ul", { class: "rc-sp", "aria-label": L("Détail du score") }, ...SCORE_PARTS.filter(([k]) => p[k]).map(([k, name]) => {
    const [v, max] = p[k], pc = max ? Math.round(v / max * 100) : 0;
    return el("li", {}, L(name), el("i", { "aria-hidden": "true" }, el("b", { class: pc < 40 ? "low" : pc < 70 ? "mid" : "", style: `width:${pc}%` })), el("em", {}, `${pc} %`));
  })) : "";
  // Sous chaque titre (variante A du 28 décembre 2026) : chercher mieux, recherche manuelle, remplacer ; en icônes sur téléphone
  const act = (label, d, onclick, cls = "") => el("button", { type: "button", class: "small " + cls, title: label, onclick }, svgPath(d), el("span", {}, label));
  const acts = (i) => {
    if (RC.ign || !i.arr) return "";
    const [iid, aid] = i.arr;
    return el("div", { class: "rc-acts", role: "group", "aria-label": i.name },
      act(L("Chercher mieux"), IC.search, guard(async (e) => {
        const b = e.currentTarget;
        await api("/api/activity/search", { json: { instance: iid, arr_id: aid } });
        toast(L`Recherche lancée pour ${i.name}`, true); b.disabled = true;
      })),
      act(L("Recherche manuelle"), IC.list, guard(() => acReleases(iid, aid, { id: i.id, type: i.type, display: i.name }))),
      act(L("Remplacer"), "M4 8h13l-3-3M20 16H7l3 3", guard(() => rcReplace(i)), "danger"));
  };
  box.replaceChildren(el("ul", { class: "rc-list" }, ...shown.map((i) => {
    const recs = RC.ign ? i.ignored : i.recs;
    return el("li", { class: "rc-row" },
      el("button", { type: "button", class: "rc-img", "aria-label": L`Ouvrir ${i.name}`, onclick: () => openMedia(i.id) },
        el("img", { loading: "lazy", alt: "", src: `/api/emby-image/${i.id}?w=120`, onerror: (e) => { e.target.replaceWith(el("span", { class: "r-noimg", "aria-hidden": "true" })); } })),
      el("div", { class: "rc-h" }, el("button", { type: "button", class: "rc-open", onclick: () => openMedia(i.id) }, i.name), el("span", { class: "muted" },
        [i.year, KIND[i.type] ? KIND[i.type][0].toUpperCase() + KIND[i.type].slice(1) : "", i.size ? size(i.size) : ""].filter(Boolean).join(" · ")),
      parts(i.parts)),
      el("div", { class: "rc-side" },
        !RC.ign && recs.length > 1 ? icAct(L("Tout ignorer"), IC.eyeOff, set(i, null, true), { cls: "rc-all", attrs: { "aria-label": L`Tout ignorer pour ${i.name}`, title: L("Tout ignorer") } }) : "",
        i.score != null ? scorePill(i.score, "qs-t") : ""),
      el("div", { class: "rc-det" },
        el("ul", { class: "rc-recs" }, ...recs.map((r) => el("li", { class: r.sev > 1 && !RC.ign ? "hi" : "" },
          el("span", { class: "rc-k" }, RECO_NAMES[r.type] || r.type), el("span", { class: "rc-tx" }, r.text),
          RC.ign ? icAct(L("Reprendre"), IC.eye, set(i, r.rule, false), { cls: "rc-x rc-back", attrs: { "aria-label": L("Reprendre") + " : " + r.text, title: L("Reprendre") } })
            : icAct(L("Ignorer"), IC.eyeOff, set(i, r.rule, true), { cls: "rc-x", attrs: { "aria-label": L("Ignorer") + " : " + r.text, title: L("Ignorer") } })))),
      acts(i)));
  })),
    rows.length > shown.length ? el("p", { class: "muted rc-more" }, L`${fmt(shown.length)} premiers titres sur ${fmt(rows.length)} : affinez avec la recherche ou les filtres.`) : "");
}
async function rcShow() {
  const body = $("#rc-body");
  body.setAttribute("aria-busy", "true");
  try { RC.data = await api("/api/recommendations"); } finally { body.removeAttribute("aria-busy"); }
  const d = RC.data;
  if (!d.ignored) RC.ign = false;
  if (!d.enabled) {
    body.replaceChildren(el("div", { class: "cl-top" }, el("h2", {}, L("Recommandations"))),
      el("p", { class: "muted" }, d.score ? L("Les recommandations sont coupées (Réglages › Recommandations).") : L("Le score de qualité est coupé (Réglages › Score).")));
    return;
  }
  const kinds = el("div", { id: "rc-kind", class: "seg kseg", role: "group", "aria-label": L("Type") },
    ...[["all", L("Tout")], ["Movie", L("Films")], ["Series", L("Séries")]].map(([v, t]) => kindBtn(v, t, "", {
      "aria-pressed": String(v === RC.kind), onclick: (e) => {
        e.currentTarget.parentElement.querySelectorAll("button").forEach((b) => b.setAttribute("aria-pressed", String(b === e.currentTarget)));
        RC.kind = v; rcDraw(); } })));
  const types = el("div", { id: "rc-types", class: "rc-types", role: "group", "aria-label": L("Recommandation") },
    ...Object.entries(d.counts).filter(([, n]) => n).map(([k, n]) => el("button", { type: "button", class: "ac-fb", "data-v": k,
      "aria-pressed": String(RC.type === k), onclick: () => { RC.type = RC.type === k ? "" : k; rcDraw(); } },
    RECO_NAMES[k] || k, " ", el("span", { class: "n" }, fmt(n)))),
    el("button", { id: "rc-ign", type: "button", class: "ac-fb", "aria-pressed": String(RC.ign), hidden: !d.ignored && !RC.ign,
      onclick: () => { RC.ign = !RC.ign; RC.type = ""; rcDraw(); } }, L("Ignorées"), " ", el("span", { class: "n" }, fmt(d.ignored))),
    // Une règle choisie dans Réglages › Recommandations (« N titres ») : ses titres seulement, « × » pour tout revoir
    RC.rule ? el("button", { type: "button", class: "ac-fb", "aria-pressed": "true", "aria-label": L`Retirer le filtre : ${rrName(RC.rule)}`,
      onclick: (e) => { RC.rule = ""; e.currentTarget.remove(); rcDraw(); } }, rrName(RC.rule), " ×") : "");
  const q = /** @type {HTMLInputElement} */ (el("input", { id: "rc-q", type: "search", placeholder: L("Rechercher un titre"), "aria-label": L("Rechercher un titre"), value: RC.q,
    oninput: (e) => { RC.q = e.target.value; rcDraw(); } }));
  const top = el("div", { class: "cl-top" },
    el("h2", { id: "rc-h", "data-sub": nt(d.total, "{n} recommandation", "{n} recommandations") }, L("Recommandations"), " ", el("span", { class: "n" }, fmt(d.total))),
    el("label", { class: "search" }, el("span", { class: "rc-ico", "aria-hidden": "true" }), q));
  // Titres pas encore analysés (choix du 28 décembre 2026, à la place du filtre « Données ») : un bandeau et « Analyser »
  const na = d.unanalysed ? el("div", { class: "rc-na", role: "status" }, svgPath("M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zM12 11v6M12 7.5v.5"),
    el("span", {}, nt(d.unanalysed, "{n} titre pas encore analysé : son score est incomplet.", "{n} titres pas encore analysés : leur score est incomplet.")),
    el("button", { type: "button", class: "small", onclick: guard(async (e) => {
      const b = e.currentTarget;
      const r = await api("/api/analysis", { method: "POST" });
      toast(r.started ? L("Analyse lancée") : L("Analyse déjà en cours"), true); b.disabled = true;
    }) }, L("Analyser"))) : "";
  body.replaceChildren(top,
    el("div", { class: "cl-bar hscroll" }, kinds, types,
      el("select", { id: "rc-sort", "aria-label": L("Trier"), onchange: (e) => { RC.sort = e.target.value; rcDraw(); } },
        ...RC_SORTS.map(([v, t]) => el("option", { value: v, selected: v === RC.sort }, L(t))))),
    na, el("div", { id: "rc-list" }));
  $("#rc-body .rc-ico").replaceWith(SVG_SEARCH());
  rcDraw();
}
// « Remplacer » : le fichier part dans la corbeille de Radarr ou de Sonarr, le titre repasse en suivi, une nouvelle
// version est cherchée selon son profil ; coupé quand Réglages › Suppression ne l'autorise pas.
async function rcReplace(i) {
  const p = await api(`/api/delete/replace/${encodeURIComponent(i.id)}`), title = L`Remplacer ${i.name} ?`;
  if (!p.ok) return acOpen(title, p.why, null, [el("button", { type: "button", onclick: acClose }, L("Fermer"))]);
  const search = el("input", { type: "checkbox", class: "sw", role: "switch", checked: true }), svc = p.service;
  const tech = [...(i.tech || []).filter(Boolean), i.size ? size(i.size) : "", i.score != null ? L`score ${i.score}` : ""].filter(Boolean).join(" · ");
  acOpen(title, "", [
    el("div", { class: "rc-file" }, el("code", {}, p.path), el("span", { class: "muted" }, tech)),
    el("ol", { class: "rc-steps" },
      el("li", {}, i.type === "Movie" ? L`Le fichier est supprimé (corbeille de ${svc}).` : L`Les fichiers sont supprimés (corbeille de ${svc}).`),
      el("li", {}, L`${i.name} repasse en suivi dans ${svc}.`),
      el("li", {}, p.profile ? L`${svc} cherche une nouvelle version, selon le profil « ${p.profile} ».` : L`${svc} cherche une nouvelle version.`)),
    el("label", { class: "check" }, search, " ", el("span", {}, L("Lancer la recherche tout de suite")))],
  [el("button", { type: "button", onclick: acClose }, L("Annuler")),
    el("button", { type: "button", class: "danger-fill", onclick: guard(async (e) => {
      const b = e.currentTarget;
      b.disabled = true;
      try {
        const r = await api("/api/delete/files", { json: { item: i.id, search: search.checked, monitor: true } });
        toast([r.bytes ? L`${size(r.bytes)} libérés` : L("Fichiers supprimés"), L`${i.name} remis en suivi`, r.search ? L("recherche lancée") : "",
          r.failed.length ? nt(r.failed.length, "{n} erreur (voir le Journal)", "{n} erreurs (voir le Journal)") : ""].filter(Boolean).join(" · "), !r.failed.length);
        acClose();
        await rcShow();
      } finally { b.disabled = false; }
    }) }, L("Supprimer et remettre en suivi"))]);
}
// --- Collections (maquette 8 validée le 23 décembre 2026) ---------------------------------------------------------
// Sous-menu de Médiathèque : la liste des collections, puis une collection avec ses titres par année (comme Emby ou
// Seerr), « × » pour en retirer un, « Ajouter un titre ». Chaque changement passe par l'API du serveur, la liste d'avant
// est gardée au Journal, d'où « Annuler ». Avec TMDB, les films de la saga qui manquent, à demander par Seerr.
const CL = { cur: null, ui: /** @type {any} */ (null) };
async function clShow(id) {
  CL.cur = id;
  const body = $("#cl-body");
  body.setAttribute("aria-busy", "true");
  try { if (id) await clOne(id); else await clList(); } finally { body.removeAttribute("aria-busy"); }
}
function clPoster(src, letter, extra = null) {
  return el("span", { class: "cl-p" }, el("span", { class: "cl-l", "aria-hidden": "true" }, (letter || "?").charAt(0).toUpperCase()),
    src ? el("img", { src, alt: "", loading: "lazy", onerror: (e) => e.currentTarget.remove() }) : "", extra || "");
}
const kindYear = (it) => [KIND[it.type] ? KIND[it.type][0].toUpperCase() + KIND[it.type].slice(1) : "", it.year].filter(Boolean).join(" · ");
const clKinds = (k) => k.length === 2 ? L("Films et séries") : k[0] === "Series" ? L("Séries") : k[0] === "Movie" ? L("Films") : "";
// Liste comme la Médiathèque (retour du 23/12) : recherche (nom de la collection ou d'un de ses titres), Grille ou
// Tableau, type, sans affiche, tri ; pas d'infos techniques. Filtres appliqués dans la page, sans nouvelle requête.
Object.assign(CL, { q: "", kind: "all", bare: false, sort: "alpha", data: null, page: 1, sig: "",
  view: localStorage.getItem("postero.cl-view") === "table" ? "table" : "grid" });
const fold = (t) => String(t || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
const CL_SORTS = [["alpha", "Titre (A → Z)"], ["count", "Plus de titres"], ["year", "Année (récentes)"], ["added", "Ajout récent"]];
const clYears = (c) => !c.years ? "" : c.years[0] === c.years[1] ? String(c.years[0]) : `${c.years[0]} – ${c.years[1]}`;
const clMeta = (c) => c.count == null ? L`${SRV} ne répond pas` : [clKinds(c.kinds) || L("Vide"), clYears(c)].filter(Boolean).join(" · ");
function clRows() {
  const q = fold(CL.q.trim());
  const ok = (c) => (!q || fold(c.title).includes(q) || (c.names || []).some((n) => fold(n).includes(q)))
    && (CL.kind === "all" || (CL.kind === "mixed" ? c.kinds.length === 2 : c.kinds.length === 1 && c.kinds[0] === CL.kind))
    && (!CL.bare || !c.poster);
  const by = { count: (a, b) => (b.count || 0) - (a.count || 0), year: (a, b) => (b.years?.[1] || 0) - (a.years?.[1] || 0),
    added: (a, b) => String(b.added).localeCompare(String(a.added)) }[CL.sort];
  const rows = CL.data.items.filter(ok);
  return by ? rows.sort((a, b) => by(a, b) || a.title.localeCompare(b.title, LOCALE)) : rows;
}
// Type des collections : les icônes des boutons Tout / Films / Séries de l'Activité (retour du 26 décembre 2026).
function clKindIcons(g) {
  for (const b of g.querySelectorAll("button")) { kindFace(b, b.dataset.v, b.textContent); b.classList.add("kb"); }
  return g;
}
/** L'affichage : en haut à droite sur ordinateur, avant Filtres sur téléphone. */
function clPlace() {
  const u = CL.ui;
  if (!u?.view) return;
  if (phone.matches) u.fb.before(u.view); else u.top.append(u.view);
  // Téléphone : seule la barre reste fixée, les pages passent dessous comme dans la Médiathèque (retour du 26 décembre 2026)
  const pg = $("#cl-pg-top");
  if (pg) { if (phone.matches) u.bar.after(pg); else u.bar.append(pg); }
}
phone.addEventListener("change", () => { if (CL.ui?.bar.isConnected) { clPlace(); clDraw(); } });
function clDraw() {
  const rows = clRows(), all = CL.data.items.length, box = $("#cl-list");
  const fb = CL.ui?.fb;
  if (fb) {
    const n = CL.bare ? 1 : 0;
    fb.setAttribute("aria-label", L("Filtres") + (n ? " · " + nt(n, "{n} filtre", "{n} filtres") : ""));
    fb.replaceChildren(svgPath(IC.filt), el("span", { class: "lbl" }, L("Filtres")), n ? el("span", { class: "fl-n" }, String(n)) : "");
  }
  // Le nombre du titre suit la recherche, le type et « Sans affiche » (retour du 28 décembre 2026)
  const h = $("#cl-h");
  if (h) { h.dataset.sub = nt(rows.length, "{n} collection", "{n} collections"); h.querySelector(".n").textContent = fmt(rows.length); }
  const open = (c) => () => pageGuard("tab-collections", clShow)(c.id);
  if (!rows.length) {
    $("#cl-pg-top").replaceChildren(); $("#cl-pg-bot").replaceChildren();
    box.replaceChildren(el("p", { class: "muted" }, all ? L("Aucune collection ne correspond.") : L("Aucune collection."))); return;
  }
  // Pages comme la Médiathèque (même nombre par page) ; un autre filtre ou tri revient à la première page.
  const sig = [CL.q, CL.kind, CL.bare, CL.sort, CL.view].join("|");
  if (sig !== CL.sig) { CL.sig = sig; CL.page = 1; }
  const pages = Math.max(1, Math.ceil(rows.length / F.n));
  CL.page = Math.min(CL.page, pages);
  const go = (p) => { CL.page = p; clDraw(); window.scrollTo({ top: 0, behavior: "smooth" }); };
  for (const id of ["#cl-pg-top", "#cl-pg-bot"]) renderPager($(id), rows.length, pages, { page: CL.page, n: F.n, go });
  const shown = rows.slice((CL.page - 1) * F.n, CL.page * F.n);
  if (CL.view === "grid") {
    box.replaceChildren(el("div", { class: "grid cl-grid" }, ...shown.map((c) => el("div", { class: "cl-t" },
      el("button", { type: "button", class: "cl-open", onclick: open(c) },
        // Saga connue (maquette m69 A) : la barre de complétude remplace la pastille du nombre de titres
        clPoster(posterUrl(c, 300), c.title, c.parts ? epBar(c.parts[0], c.parts[1]) : c.count != null ? el("span", { class: "cl-n" }, fmt(c.count)) : ""),
        el("b", {}, c.title)),
      el("small", {}, clMeta(c)),
      c.parts ? el("small", { class: "cl-parts" + (c.parts[0] < c.parts[1] ? " lacks" : "") }, nt(c.parts[1], "{have} / {n} film", "{have} / {n} films", { have: fmtN(c.parts[0]) })) : ""))));
    return;
  }
  const th = (t, cls) => el("th", { scope: "col", class: cls }, t);
  box.replaceChildren(el("div", { class: "ltable cl-table" }, el("table", {},
    el("caption", { class: "sr-only" }, L("Collections")),
    el("thead", {}, el("tr", {}, th(L("Titre"), "c-title"), th(L("Type"), "c-type"), th(L("Titres"), "c-n"),
      th(L("Années"), "c-years"), th(L("Affiche"), "c-poster"))),
    el("tbody", {}, ...shown.map((c) => el("tr", { "data-id": c.id },
      el("td", { class: "c-title" }, el("button", { type: "button", class: "r-open", onclick: open(c) },
        el("img", { loading: "lazy", alt: "", src: `/api/emby-image/${c.id}?w=120`, onerror: (e) => { e.target.replaceWith(el("span", { class: "r-noimg", "aria-hidden": "true" })); } }),
        el("span", { class: "r-t" }, el("b", {}, c.title),
          el("span", { class: "r-meta" }, [c.count != null ? nt(c.count, "{n} titre", "{n} titres") : "", clMeta(c)].filter(Boolean).join(" · "))))),
      el("td", { class: "c-type" }, c.count == null ? "—" : clKinds(c.kinds) || L("Vide")),
      el("td", { class: "c-n" }, c.count == null ? "—" : fmt(c.count)),
      el("td", { class: "c-years" }, clYears(c) || "—"),
      el("td", { class: "c-poster" }, c.poster ? el("span", { class: "ps ps-done" }, L("posée")) : el("span", { class: "ps ps-miss" }, L("manquante")))))))));
}
async function clList() {
  CL.data = await api("/api/collections");
  const seg = (id, label, cur, opts, set) => el("div", { id, class: "seg" + (id === "cl-view" ? " view-seg" : ""), role: "group", "aria-label": label },
    ...opts.map(([v, t, icon]) => el("button", { type: "button", "data-v": v, "aria-pressed": String(v === cur), "aria-label": icon ? t : null,
      onclick: (e) => { const g = e.currentTarget.parentElement;
        g.querySelectorAll("button").forEach((b) => b.setAttribute("aria-pressed", String(b === e.currentTarget))); set(v); clDraw(); } },
    icon ? icon() : "", icon ? el("span", { class: "lbl" }, t) : t)));
  const inp = el("input", { id: "cl-q", type: "search", placeholder: L("Rechercher une collection"), "aria-label": L("Rechercher une collection"), value: CL.q,
    oninput: (e) => { CL.q = e.target.value; clDraw(); } });
  const sort = el("select", { id: "cl-sort", "aria-label": L("Trier"), onchange: (e) => { CL.sort = e.target.value; clDraw(); } },
    ...CL_SORTS.map(([v, t]) => el("option", { value: v, selected: v === CL.sort }, L(t))));
  const bare = el("button", { type: "button", class: "ac-fb cl-bare", "aria-pressed": String(CL.bare),
    onclick: (e) => { CL.bare = !CL.bare; e.currentTarget.setAttribute("aria-pressed", String(CL.bare)); clDraw(); } }, L("Sans affiche"));
  // Téléphone (maquette A du 26 décembre 2026) : Sans affiche et le tri passent dans la feuille Filtres, rendus à leur place
  // à la fermeture ; l'affichage passe sur la ligne de Tout / Films / Séries.
  const fb = el("button", { type: "button", class: "ac-fb cl-fb", "aria-haspopup": "dialog", onclick: () => {
    flOpen([bare, sort]);
    flDlg.addEventListener("close", () => $("#cl-count")?.before(bare, sort), { once: true });
  } });
  const top = el("div", { class: "cl-top" },
    el("h2", { id: "cl-h", "data-sub": nt(CL.data.total, "{n} collection", "{n} collections") }, L("Collections"), " ", el("span", { class: "n" }, fmt(CL.data.total))),
    el("label", { class: "search" }, SVG_SEARCH(), inp));
  top.append(seg("cl-view", L("Vue"), CL.view, [["grid", L("Grille"), () => svgShapes([[4, 4], [13.5, 4], [4, 13.5], [13.5, 13.5]].map(([x, y]) => /** @type {[string, Record<string, number>]} */ (["rect", { x, y, width: 6.5, height: 6.5, rx: 1.5 }])))],
    ["table", L("Tableau"), () => svgPath("M4 6h16M4 12h16M4 18h10")]],
  (v) => { CL.view = v; localStorage.setItem("postero.cl-view", v); }));
  const bar = el("div", { class: "cl-bar hscroll" },
    clKindIcons(seg("cl-kind", L("Type"), CL.kind, [["all", L("Tout")], ["Movie", L("Films")], ["Series", L("Séries")], ["mixed", L("Films et séries")]], (v) => { CL.kind = v; })),
    bare, sort, el("span", { id: "cl-count", class: "muted" }), el("span", { class: "cl-sp" }), fb, el("nav", { class: "pager", id: "cl-pg-top", "aria-label": L("Pages (haut)") }));
  CL.ui = { top, bar, fb, view: top.querySelector("#cl-view") };
  $("#cl-body").replaceChildren(top, bar,
    el("div", { id: "cl-list" }),
    el("nav", { class: "pager", id: "cl-pg-bot", "aria-label": L("Pages (bas)") }));
  clPlace();
  clDraw();
}
async function clOne(id) {
  const d = await api(`/api/collections/${encodeURIComponent(id)}`);
  const soon = d.missing.filter((m) => !m.released).length, lack = d.missing.length - soon;
  const sub = [nt(d.items.length, "{n} titre dans la médiathèque", "{n} titres dans la médiathèque"),
    lack ? nt(lack, "{n} manquant", "{n} manquants") : "", soon ? L`${soon} à venir` : ""].filter(Boolean).join(" · ");
  const remove = (it) => guard(async () => {
    await api(`/api/collections/${encodeURIComponent(id)}/items`, { json: { remove: [it.id] } });
    toast(L`${it.title} retiré de ${d.title} · Annuler dans le Journal`, true);
    await clOne(id);
    /** @type {HTMLElement | null} */ ($("#cl-body .cl-acts button"))?.focus();
  });
  // Demander : comme partout, en un clic s'il n'y a rien à choisir, sinon la fenêtre (retour du 28 décembre 2026)
  const ask = (m, b) => guard(async () => {
    b.disabled = true;
    await askTitle({ kind: "movie", tmdb: m.tmdb, title: m.title }, () => b.replaceWith(el("small", { class: "cl-asked" }, L("Demandé"))))
      .finally(() => (b.disabled = false));
  });
  $("#cl-body").replaceChildren(
    el("div", { class: "cl-hero" }, el("span", { class: "cl-bg", style: `background-image:url(/api/emby-image/${encodeURIComponent(id)}?w=400)` }),
      el("div", { class: "cl-in" }, clPoster(`/api/emby-image/${encodeURIComponent(id)}?w=300`, d.title),
        el("div", {},
          el("button", { type: "button", class: "cl-back", onclick: () => pageGuard("tab-collections", clShow)(null) }, "‹ " + L("Collections")),
          el("h2", {}, d.title), el("p", {}, sub),
          el("div", { class: "cl-acts" },
            d.editable ? el("button", { type: "button", class: "primary", onclick: () => guard(clAdd)(d) }, L("Ajouter un titre")) : "",
            // l'éditeur d'affiche tout de suite, sans passer par la fiche (carte du 28 décembre 2026)
            el("button", { type: "button", onclick: () => guard(openDrawer)(id) }, L("Changer l'affiche")))))),
    el("div", { class: "grid cl-grid" },
      ...d.items.map((it) => el("div", { class: "cl-t" },
        el("button", { type: "button", class: "cl-open", onclick: () => openMedia(it.id) }, clPoster(`/api/emby-image/${it.id}?w=300`, it.title), el("b", {}, it.title)),
        el("small", {}, kindYear(it)),
        d.editable ? el("button", { type: "button", class: "cl-x", "aria-label": L`Retirer ${it.title} de la collection`, title: L`Retirer ${it.title} de la collection`,
          onclick: remove(it) }, "×") : "")),
      ...d.missing.map((m) => {
        const b = el("button", { type: "button", class: "small primary cl-ask", "aria-label": L`Demander ${m.title}` }, L("Demander"));
        b.addEventListener("click", ask(m, b));
        // Déjà demandé dans Seerr (ou déjà là pour lui) : le mot, pas de bouton (retour du 26 décembre 2026)
        const done = m.state === "requested" ? L("Demandé") : m.state === "in" ? L("Disponible") : "";
        return el("div", { class: "cl-t miss" },
          el("button", { type: "button", class: "cl-open", onclick: () => guard(openTitle)({ kind: "movie", tmdb: m.tmdb }) },
            clPoster(m.poster, m.title, el("span", { class: "cl-st" }, m.released ? L("Manquant") : L("Pas encore sorti"))), el("b", {}, m.title)),
          el("small", {}, kindYear({ type: "Movie", year: m.year })), !d.seerr ? "" : done ? el("small", { class: "cl-asked" }, done) : b);
      })),
    !d.items.length && !d.missing.length ? el("p", { class: "muted" }, L("Aucun titre dans cette collection.")) : "");
}
async function clAdd(d) {
  const inp = el("input", { type: "search", autocomplete: "off", placeholder: L("Titre d'un film ou d'une série"), "aria-label": L("Titre d'un film ou d'une série") });
  const list = el("div", { class: "cl-add" }), picked = new Set(), go = el("button", { type: "button", class: "primary" });
  const label = () => { go.textContent = picked.size ? nt(picked.size, "Ajouter {n} titre", "Ajouter {n} titres") : L("Ajouter"); go.disabled = !picked.size; };
  let seq = 0, timer;
  const load = async () => {
    const n = ++seq, r = await api(`/api/collections/${encodeURIComponent(d.id)}/candidates?q=${encodeURIComponent(inp.value.trim())}`);
    if (n !== seq) return;
    list.replaceChildren(...r.items.map((it) => el("label", {},
      el("input", { type: "checkbox", checked: picked.has(it.id), onchange: (e) => { if (e.currentTarget.checked) picked.add(it.id); else picked.delete(it.id); label(); } }),
      el("img", { src: `/api/emby-image/${it.id}?w=80`, alt: "", loading: "lazy", onerror: (e) => e.currentTarget.remove() }),
      el("span", {}, el("b", {}, it.title), el("small", { class: "muted" }, kindYear(it))))),
    r.items.length ? "" : el("p", { class: "muted" }, L("Aucun titre.")));
  };
  inp.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(guard(load), 250); });
  go.addEventListener("click", guard(async () => {
    go.disabled = true;
    const n = picked.size;
    try { await api(`/api/collections/${encodeURIComponent(d.id)}/items`, { json: { add: [...picked] } }); } finally { label(); }
    acClose();
    toast(nt(n, "{n} titre ajouté · Annuler dans le Journal", "{n} titres ajoutés · Annuler dans le Journal"), true);
    await clOne(d.id);
  }));
  label();
  acOpen(L`Ajouter à « ${d.title} »`, L`Titres de la médiathèque · le changement est écrit dans ${SRV}, gardé au Journal, annulable`,
    [el("label", { class: "search cl-q" }, strokeIcon("m20 20-3.5-3.5", [11, 11, 7]), inp), list],
    [el("button", { type: "button", onclick: acClose }, L("Annuler")), go]);
  await load();
  inp.focus();
}

// --- Réglages › Genres (maquette 3 validée le 23 décembre 2026) -----------------------------------------------------
// Doublons probables (anglais et français, ou écrits autrement) : « Fusionner », « Ignorer », « Tout fusionner ».
// Tous les genres : « Fusionner dans… ». Chaque fusion est confirmée, écrite par l'API du serveur, annulable au Journal.
async function loadGenres() {
  const d = await api("/api/genres"), body = $("#gn-body");
  $("#gn-sub").textContent = L`Genres de vos titres dans ${SRV}` + " · " + nt(d.genres.length, "{n} genre", "{n} genres") + " · " + nt(d.titles, "{n} titre", "{n} titres");
  const num = (n) => el("span", { class: "gn-n" }, fmt(n));
  const pair = (p) => [el("span", { class: "gn-g" }, p.src), num(p.src_n), el("span", { class: "gn-ar" }, el("span", { "aria-hidden": "true" }, "→"), el("span", { class: "sr-only" }, L("dans"))), el("span", { class: "gn-g" }, p.dst), num(p.dst_n)];
  body.replaceChildren(
    d.pairs.length ? el("section", { class: "gn-c", "aria-labelledby": "gn-h1" }, el("h4", { id: "gn-h1" }, L("Doublons probables")),
      el("p", { class: "muted" }, L`La fusion remplace le premier par le second sur tous les titres, et le verrouille dans ${SRV}.`),
      ...d.pairs.map((p) => el("div", { class: "gn-row" }, ...pair(p), el("span", { class: "gn-sp" }),
        el("button", { type: "button", class: "small primary", "aria-label": L`Fusionner ${p.src} dans ${p.dst}`, onclick: () => gnConfirm([p]) }, L("Fusionner")),
        el("button", { type: "button", class: "small", "aria-label": L`Ignorer ${p.src} et ${p.dst}`, onclick: guard(async () => {
          await api("/api/genres/ignore", { json: { src: p.src, dst: p.dst } }); await loadGenres(); }) }, L("Ignorer")))),
      d.pairs.length > 1 ? el("div", { class: "gn-row gn-all" }, el("span", { class: "gn-sp" }),
        el("button", { type: "button", class: "small primary", onclick: () => gnConfirm(d.pairs) }, L`Tout fusionner (${d.pairs.length})`)) : "") : "",
    el("section", { class: "gn-c", "aria-labelledby": "gn-h2" }, el("h4", { id: "gn-h2" }, L("Tous les genres")),
      d.genres.length ? el("div", { class: "gn-list" }, ...d.genres.map((g) => el("div", { class: "gn-row" },
        el("span", { class: "gn-g" }, g.name), g.dup ? el("span", { class: "gn-dup" }, L("doublon")) : "", el("span", { class: "gn-sp" }), num(g.count),
        icAct(L("Fusionner dans…"), "M6 4v6a4 4 0 0 0 4 4h8M14 10l4 4-4 4", () => gnPick(g, d.genres), { attrs: { "aria-label": `${L("Fusionner dans…")} ${g.name}`, title: L("Fusionner dans…") } }))))
        : el("p", { class: "muted" }, L("Aucun genre : lancez un scan."))));
}
// « Fusionner dans… » : le genre cible au choix, puis la même confirmation.
function gnPick(g, all) {
  // Genre cible : un genre de la liste ou un autre nom saisi (retour du 26 décembre 2026)
  const list = el("datalist", { id: "gn-dst-list" }, ...all.filter((x) => x.name !== g.name).map((x) => el("option", { value: x.name }, nt(x.count, "{n} titre", "{n} titres"))));
  const sel = el("input", { type: "text", list: "gn-dst-list", maxlength: "60", autocomplete: "off", value: g.canon && g.canon !== g.name ? g.canon : "" });
  const go = el("button", { type: "button", class: "primary" }, L("Suivant"));
  const next = () => {
    const name = sel.value.trim(), dst = all.find((x) => x.name === name);
    if (name && name !== g.name) gnConfirm([{ src: g.name, src_n: g.count, dst: name, dst_n: dst ? dst.count : 0 }]);
  };
  go.addEventListener("click", next);
  sel.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); next(); } });
  acOpen(L`Fusionner « ${g.name} » dans…`, nt(g.count, "{n} titre", "{n} titres"), [el("label", { class: "gn-pick" }, L("Genre cible"), sel), list],
    [el("button", { type: "button", onclick: acClose }, L("Annuler")), go]);
  sel.focus();
}
function gnConfirm(pairs) {
  const one = pairs.length === 1, n = pairs.reduce((a, p) => a + p.src_n, 0);
  const go = el("button", { type: "button", class: "primary" }, L("Fusionner"));
  go.addEventListener("click", guard(async () => {
    go.disabled = true;
    let done = 0, failed = 0, before = 0, timer = 0;
    // Avancement (retour du 23/12) : titres traités sur le total, lus toutes les 0,7 s pendant la fusion
    const bar = el("progress", { max: String(n), value: "0" }), txt = el("span", { class: "muted" });
    const prog = el("div", { class: "gn-prog", role: "status" }, bar, txt);
    const show = (cur, label) => { bar.value = Math.min(n, before + cur); txt.textContent = [label, L`${fmt(Math.min(n, before + cur))} sur ${fmt(n)} titres`].filter(Boolean).join(" · "); };
    $("#ac-dlg-body").append(prog);
    try {
      for (const p of pairs) {
        go.textContent = L("Fusion…");
        const label = pairs.length > 1 ? `${p.src} → ${p.dst}` : "";
        show(0, label);
        timer = setInterval(async () => {
          try { const g = await api("/api/genres/progress"); if (g.src === p.src && g.running) show(g.done, label); } catch { /* sans avancement */ }
        }, 700);
        try {
          const r = await api("/api/genres/merge", { json: { src: p.src, dst: p.dst } });
          done += r.changed; failed += r.failed.length;
        } finally { clearInterval(timer); }
        before += p.src_n; show(0, label);
      }
    } finally { go.disabled = false; }
    acClose();
    toast(nt(done, "{n} titre modifié · Annuler dans le Journal", "{n} titres modifiés · Annuler dans le Journal") + (failed ? " · " + nt(failed, "{n} erreur", "{n} erreurs") : ""), !failed);
    await loadGenres();
  }));
  acOpen(one ? L`Fusionner « ${pairs[0].src} » dans « ${pairs[0].dst} » ?` : nt(pairs.length, "Fusionner {n} genre ?", "Fusionner {n} genres ?"),
    nt(n, "{n} titre modifié dans {srv}", "{n} titres modifiés dans {srv}").replace("{srv}", SRV),
    [one ? "" : el("ul", { class: "gn-ul" }, ...pairs.map((p) => el("li", {}, `${p.src} → ${p.dst}`))),
      el("ul", { class: "gn-ul" },
        el("li", {}, one ? L`« ${pairs[0].src} » est retiré et « ${pairs[0].dst} » ajouté là où il manque.` : L("Chaque premier genre est retiré et le second ajouté là où il manque.")),
        el("li", {}, L("Les genres de chaque titre sont sauvegardés avant l'écriture : « Annuler » dans le Journal les remet tels quels.")),
        el("li", {}, L`Les genres sont verrouillés dans ${SRV} : une actualisation des métadonnées ne les change plus.`))],
    [el("button", { type: "button", onclick: acClose }, L("Annuler")), go]);
}

function rqShow() {
  const s = acSvcs(), on = { titles: s.seerr, trackers: s.prowlarr };
  if (!on[RQ.tab]) RQ.tab = on.titles ? "titles" : "trackers";
  const trk = RQ.tab === "trackers", inp = /** @type {HTMLInputElement} */ ($("#rq-in"));
  $("#rq-tabs").hidden = !(on.titles && on.trackers);
  rqPress($("#rq-tabs"), RQ.tab);
  rqPress($("#rq-kind"), RQ.kind);
  inp.value = RQ.q[RQ.tab];
  $("#rq-clear").hidden = !inp.value;
  inp.placeholder = trk ? L("Nom d'une version") : L("Titre d'un film ou d'une série");
  inp.setAttribute("aria-label", inp.placeholder);
  $("#rq-idx").hidden = $("#rq-sort").hidden = $("#rq-kw").hidden = !trk;
  if (trk && !RQ.idx) { RQ.idx = true; rqIndexers().catch(() => (RQ.idx = false)); }
  rqDraw();
}
async function rqIndexers() {
  const d = await api("/api/activity/indexers");
  $("#rq-idx").replaceChildren(el("option", { value: "" }, L("Tous les indexeurs")),
    ...d.items.filter((i) => i.enabled).map((i) => el("option", { value: String(i.id) }, i.name)));
}
async function rqRun() {
  const tab = RQ.tab, q = RQ.q[tab] = /** @type {HTMLInputElement} */ ($("#rq-in")).value.trim(), seq = ++RQ.seq;
  if (q.length < 2) { RQ.res[tab] = null; rqDraw(); return; }
  $("#rq-msg").textContent = tab === "trackers" ? L("Recherche sur les indexeurs…") : L("Recherche…");
  $("#rq-body").setAttribute("aria-busy", "true");
  const p = new URLSearchParams({ q, kind: RQ.kind }), idx = /** @type {HTMLSelectElement} */ ($("#rq-idx")).value;
  if (tab === "trackers" && idx) p.set("indexer", idx);
  let d;
  try { d = await api(`/api/discover/${tab}?${p}`); } catch (e) { d = { error: e.message }; }
  if (seq !== RQ.seq) return;
  $("#rq-body").removeAttribute("aria-busy");
  RQ.res[tab] = d;
  if (RQ.tab === tab) rqDraw();
}
function rqDraw() {
  const d = RQ.res[RQ.tab];
  if (!d || d.error) { $("#rq-msg").textContent = d ? d.error : ""; $("#rq-body").replaceChildren(); return; }
  if (RQ.tab === "titles") rqTitles(d); else rqTrackers(d);
}
function rqPoster(r, say = false) {
  const st = RQ_STATE[r.state];
  return el("span", { class: "rq-p" }, el("span", { class: "rq-l", "aria-hidden": "true" }, (r.title || "?").charAt(0).toUpperCase()),
    r.poster ? el("img", { src: r.poster, alt: "", loading: "lazy", onerror: (e) => e.currentTarget.remove() }) : "",
    st ? el("span", { class: "rq-st " + st[1], title: L(st[0]), ...(say ? { role: "img", "aria-label": L(st[0]) } : { "aria-hidden": "true" }) }, svgIcon(st[2])) : "");
}
function rqTitles(d) {
  $("#rq-msg").textContent = d.items.length ? `${nt(d.items.length, "{n} titre trouvé", "{n} titres trouvés")} · ${d.source}` : L("Aucun résultat.");
  $("#rq-body").replaceChildren(el("div", { class: "rq-grid" }, ...d.items.map((r) => {
    // La fiche commune, comme partout (retour du 2 janvier 2027) : dans Radarr ou Sonarr, Recherche manuelle et Recherche
    // auto ; dans la médiathèque, sa fiche ; sinon, celle de Seerr avec « Demander »
    const open = guard(() => openTitle({ kind: r.kind === "tv" ? "series" : "movie", tmdb: r.tmdb }));
    const act = r.state === "in" && r.item ? el("button", { type: "button", class: "small", onclick: () => openMedia(r.item) }, L("Voir la fiche"))
      : r.state === "in" || r.state === "requested" ? el("button", { type: "button", class: "small", disabled: true }, L(RQ_STATE[r.state][0]))
        : el("button", { type: "button", class: "small primary", onclick: guard(() => askTitle(r, () => { r.state = "requested"; rqDraw(); })), "aria-label": L`Demander ${r.title}` }, L("Demander"));
    return el("div", { class: "rq-c" },
      el("button", { type: "button", class: "rq-open", onclick: open }, rqPoster(r), el("b", {}, r.title)),
      el("small", {}, rqWhat(r), RQ_STATE[r.state] ? [" · ", el("span", { class: "rq-s " + RQ_STATE[r.state][1] }, L(RQ_STATE[r.state][0]))] : ""), act);
  })));
}
// Médiathèque de destination (carte du 28 décembre 2026) : demandée à chaque ajout, la dernière choisie pour ce type
// (film, série) d'abord ; une seule, rien n'est demandé.
/** @type {Record<string, Promise<any[]>>} */
const DEST = {};
/** @param {string} kind movie ou tv @returns {Promise<any[]>} */
function destList(kind) {
  DEST[kind] = DEST[kind] || api(`/api/discover/destinations?kind=${kind}`).then((r) => r.items || [], () => { delete DEST[kind]; return []; });
  return DEST[kind];
}
/** Liste des médiathèques, ou null s'il n'y en a qu'une. @param {string} kind @param {any[]} list */
function destSelect(kind, list) {
  if (list.length < 2) return null;
  let last = null;
  try { last = JSON.parse(localStorage.getItem("postero.dest." + kind) || "null"); } catch { last = null; }
  const pick = list.find((x) => last && x.server === last.server && x.folder === last.folder) || list.find((x) => x.default) || list[0];
  return el("select", { class: "dest-sel", "aria-label": L("Médiathèque"), title: L("Médiathèque") },
    ...list.map((x, i) => el("option", { value: String(i), selected: x === pick, title: x.folder }, x.label)));
}
// Profil de qualité (carte du 28 décembre 2026) : ceux du Radarr ou du Sonarr de la médiathèque choisie, le dernier
// choisi pour ce service d'abord, sinon celui de Seerr ; un seul, rien n'est demandé.
/** @param {string} kind @param {any} x médiathèque @returns {HTMLSelectElement | null} */
function profSelect(kind, x) {
  const list = (x && x.profiles) || [];
  if (list.length < 2) return null;
  const last = Number(localStorage.getItem(`postero.prof.${kind}.${x.server}`));
  const pick = list.find((p) => p.id === last) || list.find((p) => p.id === x.profile) || list[0];
  return /** @type {HTMLSelectElement} */ (el("select", { class: "dest-sel", "aria-label": L("Profil"), title: L("Profil") },
    ...list.map((p) => el("option", { value: String(p.id), selected: p === pick }, p.name))));
}
/** Une question à poser avant de demander : plusieurs médiathèques, ou plusieurs profils. @param {any[]} list */
function destAsk(list) {
  return list.length > 1 || ((list[0] && list[0].profiles) || []).length > 1;
}
/** Dossier et profil choisis, pour la demande ; gardés pour la prochaine. @param {string} kind @param {any[]} list
 * @param {HTMLSelectElement | null} sel @param {HTMLSelectElement | null} [psel] */
function destBody(kind, list, sel, psel = null) {
  const x = sel ? list[Number(sel.value)] : psel ? list[0] : null;
  if (!x) return {};
  if (sel) localStorage.setItem("postero.dest." + kind, JSON.stringify({ server: x.server, folder: x.folder }));
  const out = /** @type {Record<string, any>} */ ({ server: x.server, folder: x.folder });
  if (psel) { out.profile = Number(psel.value); localStorage.setItem(`postero.prof.${kind}.${x.server}`, psel.value); }
  return out;
}
/** « Demander », partout pareil (retour du 28 décembre 2026) : un film part en un clic quand il n'y a rien à choisir
 * (une médiathèque, un profil) ; sinon, et pour une série (saisons), la même fenêtre. done : après la demande.
 * @param {{kind: string, tmdb: number, title: string, state?: string}} r @param {() => void} [done] */
async function askTitle(r, done) {
  const dests = await destList(r.kind);
  if (r.kind === "tv" || destAsk(dests)) { await rqDetail(r, done); return; }
  await api("/api/discover/request", { json: { kind: "movie", tmdb: r.tmdb, seasons: null, title: r.title } });
  toast(L`${r.title} demandé : Seerr le transmet à Radarr`, true);
  done?.();
}
/** Titre demandé depuis sa fiche : « Demandé » aussi dans les résultats de Rechercher. @param {{kind: string, tmdb: number}} r */
function rqAsked(r) {
  const hit = (RQ.res.titles?.items || []).find((x) => x.kind === r.kind && x.tmdb === r.tmdb && !x.state);
  if (hit) { hit.state = "requested"; if (RQ.tab === "titles") rqDraw(); }
}
async function rqDetail(r, done = () => { r.state = "requested"; rqDraw(); }) {
  const [f, dests] = await Promise.all([api(`/api/discover/title/${r.kind}/${r.tmdb}`), destList(r.kind)]), tv = f.kind === "tv";
  const boxes = (f.seasons || []).map((x) => el("label", { class: "rq-se-i" + (x.state ? " off" : "") },
    el("input", { type: "checkbox", value: String(x.n), checked: !x.state || x.state === "in", disabled: !!x.state }), " ", L`Saison ${x.n}`,
    el("span", { class: "muted" }, " · " + (x.state === "in" ? L("là") : x.state === "requested" ? L("demandée") : x.state === "partial" ? L("en partie là") : L`${x.episodes} ép.`))));
  const picked = () => boxes.map((b) => /** @type {HTMLInputElement} */ (b.querySelector("input"))).filter((c) => c.checked && !c.disabled).map((c) => Number(c.value));
  const can = tv ? boxes.some((b) => !b.classList.contains("off")) : !f.state;
  const go = el("button", { type: "button", class: "primary" });
  const label = () => {
    const n = picked();
    go.textContent = !tv ? L("Demander") : n.length === 1 ? L`Demander la saison ${n[0]}` : n.length ? L`Demander ${n.length} saisons` : L("Demander");
    go.disabled = tv && !n.length;
  };
  go.addEventListener("click", guard(async () => {
    go.disabled = true;
    try { await api("/api/discover/request", { json: { kind: f.kind, tmdb: f.tmdb, seasons: tv ? picked() : null, title: f.title, ...destBody(f.kind, dests, sel, psel) } }); }
    finally { go.disabled = false; }
    acClose(); toast(L`${f.title} demandé : Seerr le transmet à ${f.server.name || (tv ? "Sonarr" : "Radarr")}`, true);
    done();
  }));
  boxes.forEach((b) => b.addEventListener("change", label));
  label();
  const meta = [f.genres.join(" · "), f.rating ? L`TMDB ${f.rating.toLocaleString(LOCALE)}` : "", f.runtime ? L`${f.runtime} min` : ""].filter(Boolean).join(" · ");
  const sel = can ? /** @type {HTMLSelectElement | null} */ (destSelect(f.kind, dests)) : null;
  // Profil : la liste suit la médiathèque choisie (son Radarr ou son Sonarr)
  const prow = el("label", { class: "dest-row" }, el("span", {}, L("Profil")));
  let psel = /** @type {HTMLSelectElement | null} */ (null);
  const prof = () => {
    psel = can ? profSelect(f.kind, sel ? dests[Number(sel.value)] : dests[0]) : null;
    prow.replaceChildren(prow.firstChild || "", psel || "");
    prow.hidden = !psel;
  };
  prof();
  sel?.addEventListener("change", prof);
  const srv = f.server && f.server.name ? [f.server.name, f.server.profile && !destAsk(dests) ? L`profil « ${f.server.profile} »` : "",
    f.server.folder && !sel ? L`dossier ${f.server.folder}` : ""].filter(Boolean).join(" · ") : "";
  const st = RQ_STATE[f.state];
  acOpen(f.title, [rqWhat(f), f.network, tv ? nt(f.seasons.length, "{n} saison", "{n} saisons") : ""].filter(Boolean).join(" · "),
    el("div", { class: "rq-dlg" }, rqPoster(f, tv), el("div", {},
      f.overview ? el("p", { class: "rq-ov" }, f.overview) : "", meta ? el("p", { class: "muted" }, meta) : "",
      boxes.length ? el("div", { class: "rq-se", role: "group", "aria-label": L("Saisons à demander") }, ...boxes) : "",
      st && !tv ? el("p", {}, el("span", { class: "rq-s " + st[1] }, L(st[0]))) : "",
      sel ? el("label", { class: "dest-row" }, el("span", {}, L("Médiathèque")), sel) : "", prow,
      can && srv ? el("p", { class: "muted" }, srv) : "")),
    [el("button", { type: "button", onclick: acClose }, can ? L("Annuler") : L("Fermer")),
      f.item ? el("button", { type: "button", class: can ? "" : "primary", onclick: () => { acClose(); openMedia(f.item); } }, L("Voir la fiche")) : "",
      can ? go : ""].filter(Boolean));
}
// Tri par un clic sur l'en-tête de n'importe quelle colonne, un second inverse (retour du 23/12) ; sur téléphone,
// où les en-têtes sont masqués, la liste « Trier ». Valeur de chaque colonne ; desc : sens du premier clic.
/** @type {[string, string, (x: any) => string|number, boolean][]} */
const RQ_COLS = [["title", "Nom", (x) => x.title || "", false], ["category", "Catégorie", (x) => x.category || "", false],
  ["size", "Taille", (x) => x.size || 0, true], ["seeders", "Sources", (x) => x.seeders || 0, true],
  ["age", "Âge", (x) => -(x.age ?? 1e9), true], ["indexer", "Indexeur", (x) => x.indexer || "", false]];
// Mot-clé (carte du 28 décembre 2026) : les résultats dont le nom contient chacun des mots, sans casse ni accents.
/** @param {string} name @param {string} kw */
function kwHas(name, kw) {
  const t = fold(name).replace(/[._-]+/g, " ");
  return fold(kw).replace(/[._-]+/g, " ").split(/\s+/).filter(Boolean).every((w) => t.includes(w));
}
function rqTrackers(d) {
  const kw = /** @type {HTMLInputElement} */ ($("#rq-kw")).value.trim(), found = kw ? d.items.filter((x) => kwHas(x.title, kw)) : d.items;
  $("#rq-msg").textContent = d.items.length ? [nt(d.total, "{n} résultat trouvé", "{n} résultats trouvés"), nt(d.indexers, "sur {n} indexeur", "sur {n} indexeurs"),
    kw ? L`${fmtN(found.length)} avec « ${kw} »` : ""].filter(Boolean).join(" · ") : L("Aucun résultat trouvé.");
  if (!found.length) { $("#rq-body").replaceChildren(); return; }
  const col = RQ_COLS.find((c) => c[0] === RQ.sort) || RQ_COLS[3], key = col[2];
  const rows = [...found].sort((a, b) => { const va = key(a), vb = key(b);
    const c = typeof va === "string" ? va.localeCompare(String(vb), LOCALE) : va - Number(vb); return RQ.desc ? -c : c; });
  const th = ([k, label, , desc], i) => {
    const on = RQ.sort === k;
    return el("th", { scope: "col", class: [2, 3, 4].includes(i) ? "r" : "", "aria-sort": on ? (RQ.desc ? "descending" : "ascending") : "none" },
      el("button", { type: "button", class: "rel-sh" + (on ? " on" : ""), onclick: () => {
        if (on) RQ.desc = !RQ.desc; else { RQ.sort = k; RQ.desc = desc; }
        /** @type {HTMLSelectElement} */ ($("#rq-sort")).value = RQ.sort; rqDraw(); } },
      L(label), on ? el("span", { "aria-hidden": "true" }, RQ.desc ? " ↓" : " ↑") : ""));
  };
  const src = (x) => [String(x.seeders ?? "—"), el("span", { class: "muted" }, ` / ${x.leechers ?? "—"}`)];
  $("#rq-body").replaceChildren(el("div", { class: "card rel-wrap rq-wrap" }, el("table", { class: "rel-t rq-t" },
    el("thead", {}, el("tr", {}, ...RQ_COLS.map(th), el("th", { scope: "col" }, el("span", { class: "sr-only" }, L("Télécharger"))))),
    el("tbody", {}, ...rows.map((x) => {
      const b = el("button", { type: "button", class: "small primary", "aria-label": L`Télécharger ${x.title}`, title: d.client ? L`Envoie à ${d.client}` : null }, L("Télécharger"));
      b.addEventListener("click", guard(async () => {
        b.disabled = true;
        try { await api("/api/discover/trackers/grab", { json: { guid: x.guid, indexer_id: x.indexer_id, title: x.title } }); }
        catch (e) { b.disabled = false; throw e; }
        b.textContent = L("Envoyé"); b.classList.remove("primary");
        toast(L`Envoyé à ${d.client || "Prowlarr"} : ${x.title}`, true);
      }));
      return el("tr", {},
        el("td", { class: "rel-n" }, el("div", { class: "rel-tt" }, x.title),
          el("div", { class: "rel-m muted" }, [x.category, size(x.size), `▲ ${x.seeders ?? "—"}`].filter(Boolean).join(" · ")),
          el("div", { class: "rel-m muted" }, [rqAge(x.age), x.indexer].filter(Boolean).join(" · "))),
        el("td", {}, x.category ? el("span", { class: "rq-k" }, x.category) : ""), el("td", { class: "r" }, size(x.size)),
        el("td", { class: "r" }, ...src(x)), el("td", { class: "r" }, rqAge(x.age)), el("td", {}, x.indexer), el("td", { class: "r" }, b));
    })))));
}
$("#rq-tabs").addEventListener("click", (e) => {
  const b = /** @type {HTMLElement} */ (e.target).closest("button[data-v]");
  if (!b) return;
  RQ.q[RQ.tab] = /** @type {HTMLInputElement} */ ($("#rq-in")).value.trim();
  RQ.tab = b.dataset.v; rqShow();
});
for (const b of document.querySelectorAll("#rq-kind button, #st-kind button")) kindFace(/** @type {HTMLElement} */ (b), b.dataset.v, b.textContent.trim());
$("#rq-kind").addEventListener("click", (e) => {
  const b = /** @type {HTMLElement} */ (e.target).closest("button[data-v]");
  if (!b) return;
  RQ.kind = b.dataset.v; rqPress($("#rq-kind"), RQ.kind);
  RQ.res.titles = RQ.res.trackers = null;
  rqRun();
});
$("#rq-form").addEventListener("submit", (e) => { e.preventDefault(); rqRun(); });
// Pas de recherche pendant la saisie : Entrée ou Chercher seulement (retour du 26 décembre 2026) ; un champ vidé efface les résultats.
$("#rq-in").addEventListener("input", (e) => {
  const v = (/** @type {HTMLInputElement} */ (e.target)).value;
  $("#rq-clear").hidden = !v;
  if (v.trim()) return;
  RQ.q[RQ.tab] = ""; RQ.res[RQ.tab] = null; rqDraw();
});
$("#rq-clear").addEventListener("click", () => {
  const inp = /** @type {HTMLInputElement} */ ($("#rq-in"));
  inp.value = ""; inp.dispatchEvent(new Event("input")); inp.focus();
});
$("#rq-sort").addEventListener("change", (e) => {
  RQ.sort = /** @type {HTMLSelectElement} */ (e.target).value; RQ.desc = (RQ_COLS.find((c) => c[0] === RQ.sort) || RQ_COLS[3])[3]; rqDraw();
});
$("#rq-idx").addEventListener("change", () => { if (RQ.q.trackers) rqRun(); });
$("#rq-kw").addEventListener("input", () => { if (RQ.tab === "trackers") rqDraw(); });
$("#rq-kw").addEventListener("keydown", (e) => { if (e.key === "Enter") e.preventDefault(); });  // filtre, ne relance pas la recherche

// --- Fiche d'un titre : chercher, recherche manuelle, suivi, diagnostic (dans le bandeau, avec les liens) ----------------------
/** Instance Radarr / Sonarr branchée qui a ce titre : [instance, arr_id], ou null. */
function acTarget(d) {
  const a = d.arr && d.arr.all && d.arr.all[0];
  return a && AC.svc?.arr.some((x) => x.id === a[0]) ? a : null;
}
// Nom d'un titre : sa fiche dans la Médiathèque, sinon sa fiche minimale (choix B du 26 décembre 2026), d'après Radarr
// ou Sonarr (instance, arr_id) ou son numéro TMDB ; un téléchargement que seul le client connaît reste en texte.
function acName(it, ref = null) {
  const r = ref || (it.instance && it.arr_id ? { instance: it.instance, arr_id: it.arr_id } : null);
  const open = it.item ? () => guard(openMedia)(it.item) : r ? () => guard(openTitle)(r) : null;
  return open ? el("button", { type: "button", class: "link ac-name", onclick: open }, it.title) : el("b", { class: "ac-name" }, it.title);
}
// Fiche minimale : la fiche de la Médiathèque sans ce qui demande un fichier (dossier, technique, score, affiche) ; le
// résumé, l'état, les actions de Radarr ou Sonarr, les saisons et l'historique. Pas encore dans Radarr ni Sonarr : la
// fiche de Seerr, avec « Demander ».
async function openTitle(ref, push = true) {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(ref)) if (v != null && v !== "") q.set(k, String(v));
  const seq = ++MF.seq;
  const f = await api("/api/activity/title?" + q);
  if (seq !== MF.seq) return;  // une autre fiche a été demandée entre-temps (retour du 27 décembre 2026)
  if (f.item) { await openMedia(f.item, push); return; }
  if (!AC.svc) await loadAcServices();
  const dlg = /** @type {HTMLDialogElement} */ ($("#media")), series = f.media === "series";
  if (!dlg.open) { MF.opener = document.activeElement; MF.nav = false; }
  MF.id = null; MF.d = null; MFN.req++;
  $("#mf-nav").hidden = true;
  dlg.classList.add("mf-min");
  const none = "data:image/gif;base64,R0lGODlhAQABAAAAACw=";  // pas d'affiche : le cadre vide, sans texte de remplacement
  $("#mf-bg").src = ext(f.poster) || none; $("#mf-poster").src = ext(f.poster) || none; $("#mf-poster").alt = f.poster ? L`Affiche : ${f.title}` : "";
  $("#mf-title").textContent = f.title;
  $("#mf-meta").textContent = [series ? L("Série") : L("Film"), f.year, !series && f.runtime ? L`${f.runtime} min` : "",
    series && f.seasons?.length ? nt(f.seasons.length, "{n} saison", "{n} saisons") : "", f.network, ...(f.genres || []).slice(0, 2),
    f.rating ? L`TMDB ${f.rating.toLocaleString(LOCALE)}` : ""].filter(Boolean).join(" · ");
  const dl = (f.queue || [])[0], pct = dl ? Math.round(dl.progress * 100) : 0;
  const state = dl ? [dl.status === "paused" ? L("Dans la File · en pause") : L("Dans la File"), `${pct} %`].join(" · ")
    : f.source === "seerr" ? (f.state === "requested" ? L("Demandé") : f.state === "partial" ? L("En partie là") : "")
      : !f.available ? L("Pas encore sorti") : f.missing ? (series ? nt(f.missing, "{n} épisode manquant", "{n} épisodes manquants") : L("Manquant")) : "";
  // Fichier là, titre pas encore sur le serveur (carte du 27 décembre 2026) : « Téléchargé », pas « Pas encore dans la médiathèque »
  $("#mf-tags").replaceChildren(el("span", { class: "chip" }, f.source === "arr" && f.files ? L("Téléchargé") : L("Pas encore dans la médiathèque")),
    state ? el("span", { class: "chip mf-st-w" }, state) : "", f.source === "arr" && !f.monitored ? el("span", { class: "chip" }, L("Non suivi")) : "");
  const d = { type: series ? "Series" : "Movie", display: f.title, arr: f.source === "arr" ? { all: [[f.instance, f.arr_id]] } : null };
  if (f.source === "arr") {
    const iid = f.instance, aid = f.arr_id;
    const follow = async () => {
      await api("/api/activity/monitor", { json: { instance: iid, arr_id: aid, on: !f.monitored } });
      toast(f.monitored ? L`${f.title} n'est plus suivi` : L`${f.title} est suivi`, true);
      await openTitle(ref, false);
    };
    const check = () => acDiagnose(iid, aid, f.title);
    $("#mf-dl").hidden = false;
    // Les mêmes boutons que la fiche d'un titre de la médiathèque (retour du 2 janvier 2027 : la fiche est la même partout)
    const on = !!f.monitored, fb = icAct(on ? L("Suivi") : L("Non suivi"), on ? IC.eye : IC.eyeOff, guard(follow), { cls: "", short: on ? L("Suivi") : L("Non suivi") });
    fb.id = "mf-follow";
    $("#mf-dl").replaceChildren(
      icAct(L("Chercher"), IC.search, guard(async () => {
        await api("/api/activity/search", { json: { instance: iid, arr_id: aid } });
        toast(series ? L("Recherche lancée pour les épisodes manquants") : L("Recherche lancée"), true);
      }), { cls: "", short: L("Chercher") }),
      icAct(L("Recherche manuelle"), IC.list, guard(() => acReleases(iid, aid, d)), { cls: "", short: L("Manuelle") }),
      icAct(L("Vérifier"), IC.pulse, guard(check), { cls: "", short: L("Vérifier") }), fb);
  } else {
    $("#mf-dl").hidden = false;
    // Demander : comme partout, un film en un clic s'il n'y a rien à choisir ; sinon, et pour une série, la fenêtre
    // (médiathèque, profil, saisons ; retour du 28 décembre 2026)
    const ask = el("button", { type: "button", class: "primary" }, L("Demander"));
    const r = { kind: series ? "tv" : "movie", tmdb: f.tmdb, title: f.title, state: f.state };
    const asked = () => { ask.replaceWith(el("span", { class: "chip mf-st-w" }, L("Demandé"))); rqAsked(r); };
    ask.addEventListener("click", !f.tmdb ? () => { closeMedia(); guard(rqDetail)(r); } : guard(async () => {
      ask.disabled = true;
      const dests = await destList(r.kind).finally(() => (ask.disabled = false));
      if (series || destAsk(dests)) { closeMedia(); await rqDetail(r, () => rqAsked(r)); return; }
      await askTitle(r, asked);
    }));
    $("#mf-dl").replaceChildren(...(!series && f.state ? [] : [ask]));
    $("#mf-dl").hidden = !series && !!f.state;
  }
  document.querySelectorAll(".mf-arr-x").forEach((x) => x.remove());
  $("#mf-arr").hidden = !f.page;
  if (f.page) { $("#mf-arr").href = f.page; $("#mf-arr").className = "btn"; $("#mf-arr").textContent = f.by; }
  $("#mf-tmdb").hidden = !f.tmdb_url;
  if (f.tmdb_url) $("#mf-tmdb").href = f.tmdb_url;
  const card = (h, ...body) => el("section", { class: "mf-card" }, el("h3", {}, h), ...body);
  const seasons = series && f.source === "arr" && f.seasons.length ? card(L("Saisons"), el("ul", { class: "mf-mseasons" }, ...[...f.seasons].reverse().map((x) =>
    el("li", {}, el("b", {}, L`Saison ${x.n}`),
      el("span", { class: "muted" }, !x.monitored ? L("non suivie") : x.missing ? nt(x.missing, "{n} épisode manquant", "{n} épisodes manquants") : L("à jour")),
      el("button", { type: "button", class: "small", "aria-label": L`Recherche manuelle : saison ${x.n}`, onclick: guard(() => acReleases(f.instance, f.arr_id, d, { season: x.n })) }, L("Recherche manuelle")),
      el("button", { type: "button", class: "small", "aria-label": L`Recherche auto de la saison ${x.n}`, onclick: guard(async () => {
        await api("/api/activity/search", { json: { instance: f.instance, arr_id: f.arr_id, season: x.n } });
        toast(L`Recherche lancée pour la saison ${x.n}`, true);
      }) }, L("Recherche auto")))))) : "";
  const hist = (f.history || []).map((h) => el("li", {}, el("span", { class: "muted", title: h.date ? new Date(h.date).toLocaleString(LOCALE) : "" }, acReqDate(h.date)), " ",
    AC_EVENT[h.event] ? L(AC_EVENT[h.event][0]) : h.event, h.release ? el("span", { class: "muted mf-rel" }, " · " + h.release) : ""));
  $("#mf-mini").replaceChildren(card(L("Résumé"), el("p", { class: "mf-ov" }, f.overview || "—")), seasons,
    f.source === "arr" && hist.length ? card(L("Historique"), el("ul", { class: "mf-hist" }, ...hist)) : "");
  $("#mf-mini").hidden = false;
  if (!dlg.open) dlg.showModal();
  dlg.scrollTop = 0;
  $("#mf-title").focus();
  if (push) history.pushState({ mtitle: ref }, "", location.href);
}
function acFiche(d) {
  const box = $("#mf-dl");
  const a = acTarget(d);
  box.hidden = !a;
  if (!a) return;
  const [iid, aid] = a, series = d.type === "Series";
  box.replaceChildren(
    icAct(L("Chercher"), IC.search, guard(async () => {
      await api("/api/activity/search", { json: { instance: iid, arr_id: aid } });
      toast(series ? L("Recherche lancée pour les épisodes manquants") : L("Recherche lancée"), true);
    }), { cls: "", short: L("Chercher") }),
    icAct(L("Recherche manuelle"), IC.list, guard(() => acReleases(iid, aid, d)), { cls: "", short: L("Manuelle") }),
    icAct(L("Vérifier"), IC.pulse, guard(() => acDiagnose(iid, aid, d.display)), { cls: "", short: L("Vérifier") }),  // « Diagnostic » renommé (retour du 24 décembre 2026)
    mfFollowBtn(d, iid, aid));
}
// Suivi : œil ouvert « Suivi », œil barré « Non suivi », d'après Radarr / Sonarr (retour du 26 décembre 2026) ;
// tant que l'état n'est pas connu, le bouton attend.
function mfFollowBtn(d, iid, aid) {
  const on = MF.parts && MF.d?.id === d.id ? MF.parts.monitored : null;
  const b = icAct(on === false ? L("Non suivi") : L("Suivi"), on === false ? IC.eyeOff : IC.eye, guard(async () => {
    const was = on ?? (await api(`/api/activity/diagnose?instance=${encodeURIComponent(iid)}&arr_id=${aid}`)).monitored;
    await api("/api/activity/monitor", { json: { instance: iid, arr_id: aid, on: !was } });
    toast(was ? L`${d.display} n'est plus suivi` : L`${d.display} est suivi`, true);
    if (MF.parts && MF.id === d.id) { MF.parts.monitored = !was; b.replaceWith(mfFollowBtn(d, iid, aid)); }
  }), { cls: "", short: on === false ? L("Non suivi") : L("Suivi") });
  b.id = "mf-follow";
  if (on === null) b.classList.add("mf-wait");
  return b;
}
// Recherche manuelle d'un film, d'une saison ou d'un épisode (maquette 1 validée le 23 décembre 2026) : la liste de Radarr / Sonarr,
// dans l'ordre de leur profil, les refusées à la fin avec leurs raisons ; filtre Acceptées / Refusées / Toutes,
// qualités, tri ; « Télécharger » envoie la version au client par le service. Tableau sur ordinateur, cartes sur téléphone.
// Langues des versions : Radarr et Sonarr donnent leur nom anglais (« French ») ; on montre le nom de l'interface.
const ARR_LANG = { French: "fr", English: "en", German: "de", Spanish: "es", Italian: "it", Portuguese: "pt", Dutch: "nl", Japanese: "ja",
  Korean: "ko", Chinese: "zh", Russian: "ru", Polish: "pl", Swedish: "sv", Danish: "da", Norwegian: "no", Finnish: "fi", Turkish: "tr",
  Czech: "cs", Hungarian: "hu" };
const REL_SORT = [["profile", "Selon le profil"], ["size", "Taille"], ["seeders", "Sources"], ["age", "Plus récentes"], ["score", "Score"], ["quality", "Qualité"], ["indexer", "Indexeur"]];
// Résolution d'une version : celle de sa qualité (« WEBDL-1080p »), sinon celle de son nom ; « ? » si aucune (BR-DISK…).
const relRes = (/** @type {{quality: string, title: string}} */ x) => {
  const m = /(\d{3,4})p\b/i.exec(x.quality || "") || /\b(2160|1080|720|576|480)[pi]\b/i.exec(x.title || "");
  return m ? `${m[1]}p` : /\b(4k|uhd)\b/i.test(x.title || "") ? "2160p" : "?";
};
const relResN = (/** @type {string} */ v) => parseInt(v, 10) || 0;
// Fenêtre « Recherche manuelle » (renommée le 28 décembre 2026, avant « Sorties »). Retour du 23 décembre 2026 : plus large, boutons Saison 1, Saison 2…,
// filtres (acceptées, saison entière ou épisodes, qualité, langue, indexeur) et colonnes triables.
/** @param {{season?: number|null, episode?: number|null}} [scope] */
async function acReleases(iid, aid, d, scope = {}) {
  const series = d.type === "Series";
  const st = { show: "all", pack: "", q: "", lang: "", ix: "", kw: "", sort: "profile", desc: true, season: scope.season ?? null, episode: scope.episode ?? null };
  acOpen(L`Recherche manuelle : ${d.display}`, "", null, [el("button", { type: "button", onclick: acClose }, L("Fermer"))]);
  acDlg.classList.add("ac-wide");
  // Parties fixes de la fenêtre : le champ du mot-clé n'est jamais recréé (il garderait sinon le curseur perdu à chaque lettre)
  const kw = el("input", { type: "search", class: "rel-kw", autocomplete: "off", enterkeyhint: "done", placeholder: L("Mot-clé"),
    "aria-label": L("Filtrer les résultats par mot-clé"), oninput: () => { st.kw = kw.value.trim(); draw(); } });
  const sBox = el("div"), chips = el("div", { class: "rel-chips", role: "group", "aria-label": L("Résultats à montrer") }),
    picks = el("div", { class: "rel-picks" }), lBox = el("div");
  const bar = el("div", { class: "rel-bar" }, chips, el("span", { class: "sp" }), kw, picks);
  let r = null, seq = 0, known = [];
  const load = async () => {
    const n = ++seq;
    r = null;
    draw();
    const q = series ? (st.season != null ? `&season=${st.season}` : "") + (st.episode != null ? "&episode=" + st.episode : "") : "";
    const res = await api(`/api/activity/releases?instance=${encodeURIComponent(iid)}&arr_id=${aid}${q}`);
    if (!acDlg.open || n !== seq) return;
    r = res;
    if (series) { st.season = res.season; known = res.seasons || []; }
    draw();
  };
  const grab = (x) => el("button", { type: "button", class: "small" + (x.rejected ? "" : " primary"), onclick: guard(async () => {
    if (x.rejected && !await acConfirm(L`Télécharger ${x.title} ?`, L`${r.by} l'a refusée : ${x.reasons.join(" · ")}`, L("Télécharger"))) return;
    await api("/api/activity/grab", { json: { instance: iid, guid: x.guid, indexer_id: x.indexer_id, title: x.title } });
    acClose(); toast(L`Envoyé au téléchargement : ${x.title}`, true);
  }) }, L("Télécharger"));
  const age = (x) => x.age == null ? "" : x.age < 1 ? L("aujourd'hui") : x.age < 365 ? L`${x.age} j` : nt(Math.floor(x.age / 365), "{n} an", "{n} ans");
  const lname = (l) => (ARR_LANG[l] && LANG_NAMES[ARR_LANG[l]]) || l;
  const langs = (x) => x.languages.map(lname).join(", ");
  const score = (x) => x.score ? (x.score > 0 ? "+" : "") + fmtN(x.score) : "";
  const why = (x) => x.rejected && x.reasons.length ? el("div", { class: "rel-why" }, x.reasons.join(" · ")) : "";
  const isPack = (x) => x.full_season || (x.episodes || []).length > 1;
  const KEY = { size: (x) => x.size, seeders: (x) => x.seeders || 0, age: (x) => -(x.age ?? 1e9), score: (x) => x.score || 0,
    quality: (x) => x.quality || "", indexer: (x) => x.indexer || "" };
  // un clic sur un filtre le choisit, un second l'enlève
  const chip = (label, on, set, n) => el("button", { type: "button", class: "ac-fb", "aria-pressed": String(on), onclick: () => { set(); draw(); } }, label,
    n != null ? el("span", { class: "ac-n" }, fmtN(n)) : "");
  // min : nombre de choix à partir duquel la liste s'affiche ; cls : classe de la liste
  const pickSel = (label, all, val, opts, set, min = 2, cls = "") => opts.length >= min ? el("select", { "aria-label": label, class: cls, onchange: (e) => { set(e.target.value); draw(); } },
    el("option", { value: "" }, all), ...opts.map(([v, t]) => el("option", { value: v, selected: val === v }, t))) : "";
  const draw = () => {
    const where = !series ? "" : st.episode != null ? `${mfSeason(st.season)} · ${L`épisode ${st.episode}`}` : st.season != null ? mfSeason(st.season) : "";
    $("#ac-dlg-title").textContent = L`Recherche manuelle : ${where ? `${d.display} · ${where}` : d.display}`;
    const seasons = known.length > 1 ? el("div", { class: "rel-seasons", role: "group", "aria-label": L("Saisons") }, ...known.map((n) =>
      el("button", { type: "button", class: "ac-fb", "aria-pressed": String(st.season === n && st.episode == null), onclick: () => {
        st.season = n; st.episode = null; st.pack = ""; guard(load)(); } }, mfSeason(n)))) : "";
    const body = $("#ac-dlg-body");
    if (body.firstChild !== sBox) body.replaceChildren(sBox, bar, lBox);
    sBox.replaceChildren(seasons);
    if (!r) {
      $("#ac-dlg-sub").hidden = true; bar.hidden = true;
      lBox.replaceChildren(el("p", { class: "muted rel-empty" }, L("Recherche auprès des indexeurs… (jusqu'à une minute)")));
      return;
    }
    bar.hidden = false;
    const base = r.items.filter((x) => (!st.q || relRes(x) === st.q) && (!st.lang || x.languages.includes(st.lang)) && (!st.ix || x.indexer === st.ix)
      && (!st.pack || (st.pack === "pack") === isPack(x)) && (!st.kw || kwHas(x.title, st.kw)));
    const rej = base.filter((x) => x.rejected).length;
    let items = base.filter((x) => st.show === "all" || (st.show === "ok") !== x.rejected);
    const k = KEY[st.sort];
    if (k) items = [...items].sort((a, b) => { const va = k(a), vb = k(b); const c = typeof va === "string" ? va.localeCompare(vb) : va - vb; return st.desc ? -c : c; });
    const uniq = (f) => [...new Set(r.items.flatMap(f).filter(Boolean))].sort();
    const packs = series && st.episode == null ? r.items.filter(isPack).length : 0;
    chips.replaceChildren(
      chip(L("Acceptées"), st.show === "ok", () => { st.show = st.show === "ok" ? "all" : "ok"; }, base.length - rej),
      chip(L("Refusées"), st.show === "rej", () => { st.show = st.show === "rej" ? "all" : "rej"; }, rej),
      packs && packs < r.items.length ? chip(L("Saison entière"), st.pack === "pack", () => { st.pack = st.pack === "pack" ? "" : "pack"; }, packs) : "",
      packs && packs < r.items.length ? chip(L("Épisodes"), st.pack === "ep", () => { st.pack = st.pack === "ep" ? "" : "ep"; }, r.items.length - packs) : "");
    picks.replaceChildren(
      // Résolution plutôt que qualité (retour du 24 décembre 2026 : « plus facile à utiliser ») : 2160p, 1080p…
      // Toujours là, même avec une seule résolution ; sur téléphone, elle remplace la Langue (retour du 28 décembre
      // 2026 : « J'ai plus le choix de la résolution sur mobile. Ça peut remplacer la langue »).
      pickSel(L("Résolution"), L("Résolution"), st.q, [...new Set(r.items.map(relRes))].sort((a, b) => relResN(b) - relResN(a))
        .map((v) => [v, v === "?" ? L("Autre") : v]), (v) => { st.q = v; }, 1),
      pickSel(L("Langue"), L("Langue"), st.lang, uniq((x) => x.languages).map((v) => [v, lname(v)]), (v) => { st.lang = v; }, 2, "rel-lang"),
      pickSel(L("Indexeur"), L("Indexeur"), st.ix, uniq((x) => [x.indexer]).map((v) => [v, v]), (v) => { st.ix = v; }),
      el("select", { class: "rel-sort", "aria-label": L("Trier"), onchange: (e) => { st.sort = e.target.value; st.desc = !["quality", "indexer"].includes(st.sort); draw(); } },
        ...REL_SORT.map(([v, t]) => el("option", { value: v, selected: st.sort === v }, L(t)))));
    // en-têtes triables : un clic trie, un second inverse ; « Nom » revient à l'ordre du profil
    const th = (label, key, cls = "") => {
      const on = st.sort === key, dir = on && key !== "profile" ? (st.desc ? "descending" : "ascending") : "none";
      return el("th", { scope: "col", class: cls, "aria-sort": on ? (key === "profile" ? "other" : dir) : "none" },
        el("button", { type: "button", class: "rel-sh" + (on ? " on" : ""), onclick: () => {
          if (on && key !== "profile") st.desc = !st.desc; else { st.sort = key; st.desc = !["quality", "indexer"].includes(key); }
          draw(); } }, label, on && key !== "profile" ? el("span", { "aria-hidden": "true" }, st.desc ? " ↓" : " ↑") : ""));
    };
    const list = !items.length ? el("p", { class: "muted rel-empty" }, r.items.length ? L("Aucun résultat pour ce filtre.") : L("Aucun résultat trouvé."))
      : el("div", { class: "rel-wrap" }, el("table", { class: "rel-t" },
        el("thead", {}, el("tr", {}, th(L("Nom"), "profile"), th(L("Qualité"), "quality"), el("th", { scope: "col" }, L("Langues")),
          th(L("Taille"), "size", "r"), th(L("Sources"), "seeders", "r"), th(L("Âge"), "age", "r"), th(L("Indexeur"), "indexer"), th(L("Score"), "score", "r"),
          el("th", { scope: "col", class: "r" }, el("span", { class: "sr-only" }, L("Télécharger"))))),
        el("tbody", {}, ...items.map((x) => el("tr", { class: x.rejected ? "rej" : "" },
          el("td", { class: "rel-n" }, el("div", { class: "rel-tt" }, x.title), why(x),
            el("div", { class: "rel-m muted" }, [x.quality, size(x.size), langs(x)].filter(Boolean).join(" · ")),
            el("div", { class: "rel-m muted" }, [x.seeders != null ? `▲ ${fmtN(x.seeders)}` : "", age(x), x.indexer, score(x)].filter(Boolean).join(" · "))),
          el("td", {}, x.quality), el("td", {}, langs(x)), el("td", { class: "r" }, size(x.size)),
          el("td", { class: "r" }, x.seeders != null ? fmtN(x.seeders) : "", x.leechers != null ? el("span", { class: "muted" }, ` / ${fmtN(x.leechers)}`) : ""),
          el("td", { class: "r" }, age(x)), el("td", {}, x.indexer), el("td", { class: "r rel-sc" }, score(x)), el("td", { class: "r" }, grab(x)))))));
    $("#ac-dlg-sub").textContent = nt(r.total, "{n} résultat trouvé", "{n} résultats trouvés") + " · " + L`classées par ${r.by} selon le profil`;
    $("#ac-dlg-sub").hidden = false;
    lBox.replaceChildren(list);
  };
  await load();
}
acDlg.addEventListener("close", () => acDlg.classList.remove("ac-wide"));
async function acDiagnose(iid, aid, title) {
  const r = await api(`/api/activity/diagnose?instance=${encodeURIComponent(iid)}&arr_id=${aid}`);
  acOpen(L`Vérification : ${title}`, r.by, [el("ul", { class: "ac-diag" }, ...r.findings.map((f) => el("li", { class: f.level }, el("span", { class: "cx-dot " + (f.level === "ok" ? "ok" : f.level === "info" ? "info" : "ko"), "aria-hidden": "true" }), f.text))),
    r.history.length ? el("h3", { class: "ac-sub-h" }, L("Derniers événements")) : "",
    r.history.length ? el("ul", { class: "ac-list" }, ...r.history.map((h) => { const [t, tone] = AC_EVENT[h.event] || [h.event, "muted"];
      return el("li", {}, el("span", { class: "ac-ev " + tone }, L(t)), " ", el("span", { class: "ac-ht" }, h.release || h.title, h.reason ? el("small", { class: "muted" }, " · " + h.reason) : ""), el("small", { class: "muted ac-when" }, acAgo(h.date))); })) : ""],
  [el("button", { type: "button", onclick: acClose }, L("Fermer"))]);
}

// --- Santé ------------------------------------------------------------------------------------------------------
// Choix du 26 décembre 2026 : une icône de couleur par partie, comme les Connexions. Ordinateur (maquette D) : des cartes
// sur deux colonnes égales, Services et Alertes puis Disques et Indexeurs, les barres des disques de même largeur.
// Téléphone (maquette C) : des parties repliables, Alertes et Services ouvertes ; les services sur deux colonnes égales.
const HL = { h: null, ix: null, shut: new Set(["hl-dk", "hl-ix"]) };
const HL_IC = { svc: ["#16a34a", "M9 2v6M15 2v6M6 8h12v4a6 6 0 0 1-12 0zM12 18v4"], al: ["#d97706", "M12 3l10 18H2zM12 10v5M12 18h.01"],
  dk: ["#2563eb", "M5 5h14a2 2 0 0 1 2 2v2a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2zM5 13h14a2 2 0 0 1 2 2v2a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-2a2 2 0 0 1 2-2zM7 8h.01M7 16h.01"],
  ix: ["#7c3aed", "M11 4a7 7 0 1 0 0 14 7 7 0 0 0 0-14zM20 20l-3.5-3.5"] };
async function loadHealth() {
  if (!HL.h) $("#hl-body").replaceChildren(el("p", { class: "muted" }, L("Chargement…")));
  [HL.h, HL.ix] = await Promise.all([api("/api/activity/health"), api("/api/activity/indexers")]);
  hlDraw();
}
function hlDraw() {
  const h = HL.h, ix = HL.ix;
  if (!h) return;
  const ko = h.services.filter((x) => !x.ok).length, nErr = h.alerts.filter((a) => a.level === "error").length,
    nWarn = h.alerts.filter((a) => a.level === "warning").length, warn = nErr + nWarn;
  $("#hl-sub").textContent = ko ? nt(ko, "{n} service ne répond pas", "{n} services ne répondent pas") : warn ? nt(warn, "{n} alerte", "{n} alertes") : L("Tout répond");
  $('#nav [data-tab="health"] .n').textContent = ko + warn ? String(ko + warn) : "";
  const dot = (tone) => el("span", { class: "cx-dot " + tone, "aria-hidden": "true" });
  // Disques : un même espace (mêmes libres et total) vu sous plusieurs chemins n'en fait qu'un
  const groups = new Map();
  for (const dk of h.disks) { const k = `${dk.free}|${dk.total}`; if (!groups.has(k)) groups.set(k, []); groups.get(k).push(dk); }
  const disks = [...groups.values()].map((g) => { const ps = g.map((x) => x.path).sort((a, b) => a.length - b.length);
    return { path: ps[0], also: ps.slice(1), free: g[0].free, total: g[0].total, used: g[0].total ? Math.round((1 - g[0].free / g[0].total) * 100) : null }; });
  const full = disks.filter((d) => d.used != null).sort((a, b) => b.used - a.used)[0];
  const ixOn = ix.items.filter((i) => i.enabled && !i.disabled_till).length, ixPause = ix.items.filter((i) => i.enabled && i.disabled_till).length,
    ixOff = ix.items.filter((i) => !i.enabled).length;
  const parts = [
    { id: "hl-svc", ic: "svc", title: L("Services"), sum: ko ? nt(ko, "{n} ne répond pas", "{n} ne répondent pas") : L`${h.services.length} sur ${h.services.length} répondent`, tone: ko ? "err" : "ok",
      body: el("ul", { class: "hl-rows hl-svc" }, ...h.services.map((x) => el("li", {}, dot(x.ok ? "ok" : "ko"), el("b", {}, x.name),
        el("span", { class: x.ok ? "muted" : "err", title: x.ok ? "" : x.detail }, x.ok ? (x.version || L("répond")) : x.detail)))) },
    { id: "hl-al", ic: "al", title: L("Alertes"), tone: nErr ? "err" : nWarn ? "warn" : "ok",
      sum: warn ? [nErr ? nt(nErr, "{n} erreur", "{n} erreurs") : "", nWarn ? nt(nWarn, "{n} avertissement", "{n} avertissements") : ""].filter(Boolean).join(" · ") : L("Aucune alerte."),
      body: h.alerts.length ? el("div", { class: "hl-scroll", tabindex: "0", role: "region", "aria-label": L("Liste des alertes") }, el("ul", { class: "hl-rows" }, ...h.alerts.map((a) => {
        const tone = a.level === "error" ? "err" : a.level === "warning" ? "warn" : "muted";
        return el("li", { class: "hl-al" }, dot(tone === "err" ? "ko" : tone === "warn" ? "warn" : "info"),
          el("span", { class: "hl-tx" }, el("b", { class: tone }, a.service), el("span", {}, a.message.replace(/\s*\((?:tmdb|tvdb|imdb)id:?\s*\w+\)/gi, ""))),
          a.url && /^https:\/\//.test(a.url) ? el("a", { href: a.url, target: "_blank", rel: "noopener noreferrer", class: "small btn" }, L("Aide")) : "");
      }))) : null },
    disks.length ? { id: "hl-dk", ic: "dk", title: L("Disques"), tone: full && full.used >= 90 ? "err" : full && full.used >= 80 ? "warn" : "muted",
      sum: full ? L`${full.path} occupé à ${full.used} %` : nt(disks.length, "{n} disque", "{n} disques"),
      body: el("ul", { class: "hl-rows hl-dks" }, ...disks.map((d) => el("li", { class: "hl-disk" },
        el("span", { class: "hl-tx" }, el("b", {}, d.path), el("small", { class: "muted" }, [d.used != null ? L`occupé à ${d.used} %` : "", d.total ? L`${size(d.total)} au total` : "", ...d.also].filter(Boolean).join(" · "))),
        d.used != null ? el("span", { class: "ac-bar " + (d.used >= 90 ? "err" : d.used >= 80 ? "warn" : "ok"), role: "img", "aria-label": L`${d.used} % occupés` }, el("i", { style: `width:${d.used}%` })) : el("span", {}),
        el("span", { class: "muted hl-free" }, L`${size(d.free)} libres`)))) } : null,
    ix.set ? { id: "hl-ix", ic: "ix", title: L("Indexeurs"), tone: ixPause ? "warn" : "muted",
      sum: ix.items.length ? [nt(ixOn, "{n} actif", "{n} actifs"), ixPause ? nt(ixPause, "{n} en pause", "{n} en pause") : "", ixOff ? nt(ixOff, "{n} désactivé", "{n} désactivés") : ""].filter(Boolean).join(" · ") : L("Aucun indexeur dans Prowlarr."),
      body: ix.items.length ? el("ul", { class: "hl-rows" }, ...ix.items.map((i) => {
        const st = !i.enabled ? [L("désactivé"), "muted"] : i.disabled_till ? [L`en pause, ${acDay(i.disabled_till)}`, "warn"] : [L("actif"), "ok"];
        return el("li", {}, dot(st[1] === "muted" ? "off" : st[1] === "warn" ? "warn" : "ok"),
          el("span", { class: "hl-tx" }, el("b", {}, i.name), el("small", {}, el("span", { class: st[1] }, st[0]), " · ",
            el("span", { class: "muted" }, [i.privacy === "private" ? L("privé") : i.privacy === "public" ? L("public") : i.privacy, i.protocol].filter(Boolean).join(" · ")))),
          el("button", { type: "button", class: "small", onclick: guard(async (e) => {
            const btn = /** @type {HTMLButtonElement} */ (e.currentTarget); btn.disabled = true;
            try { const r = await api(`/api/activity/indexers/${i.id}/test`, { method: "POST" }); toast(r.ok ? L`${i.name} répond` : `${i.name} : ${r.detail}`, r.ok); } finally { btn.disabled = false; }
          }) }, L("Tester")));
      })) : null } : null].filter(Boolean);
  const ic = (k) => el("span", { class: "sm-ic hl-ic", style: `background:${HL_IC[k][0]}` }, svgIcon(HL_IC[k][1]));
  const head = (x) => [ic(x.ic), el("span", { class: "hl-ht" }, el("h3", { id: x.id }, x.title), el("small", { class: x.tone }, x.sum))];
  if (phone.matches) {
    // Téléphone : les alertes d'abord (maquette C)
    const order = [...parts.filter((x) => x.id === "hl-al"), ...parts.filter((x) => x.id !== "hl-al")];
    $("#hl-body").replaceChildren(el("div", { class: "hl-acc" }, ...order.map((x) => {
      const d = el("details", { class: "hl-sec hl-c-" + x.id.slice(3), open: !HL.shut.has(x.id) && !!x.body },
        el("summary", {}, ...head(x), svgIcon("M9 6l6 6-6 6")), x.body || "");
      d.addEventListener("toggle", () => { if (d.open) HL.shut.delete(x.id); else HL.shut.add(x.id); });
      return d;
    })));
    return;
  }
  $("#hl-body").replaceChildren(el("div", { class: "hl-grid" }, ...parts.map((x) => el("section", { class: "hl-card hl-c-" + x.id.slice(3), "aria-labelledby": x.id },
    el("div", { class: "hl-head" }, ...head(x)), x.body || ""))));
}
phone.addEventListener("change", () => { if (document.body.dataset.tab === "health") hlDraw(); });
$("#hl-reload").addEventListener("click", pageGuard("tab-health", loadHealth));
// Réglages › Liste noire (venue de la Santé, retour du 26 décembre 2026)
async function loadBlocklist() {
  const b = await api("/api/activity/blocklist");
  $("#sum-blocklist").textContent = b.items.length ? nt(b.items.length, "{n} version", "{n} versions") : "";
  $("#bl-body").replaceChildren(b.items.length ? el("ul", { class: "ac-rows" }, ...b.items.map((x) => el("li", { class: "ac-row" },
    el("span", { class: "ac-rt" }, el("b", {}, x.title), x.release ? el("small", { class: "bl-rel", title: x.release }, x.release) : "",
      el("small", { class: "muted bl-why" }, [x.reason, x.by, acAgo(x.date)].filter(Boolean).join(" · "))),
    el("button", { type: "button", class: "tg-btn danger", title: L("Retirer"), "aria-label": L`Retirer ${x.release || x.title} de la liste noire`, onclick: guard(async () => {
      if (!await acConfirm(L`Retirer ${x.release || x.title} de la liste noire ?`, L("Cette version pourra être récupérée à nouveau."), L("Retirer"))) return;
      await api(`/api/activity/blocklist/${encodeURIComponent(x.id)}`, { method: "DELETE" });
      toast(L("Retirée de la liste noire"), true); await loadBlocklist();
    }) }, ICO_DEL()))))
    : el("p", { class: "muted" }, L("Liste noire vide.")));
}
guard(loadAcServices)();

// --- Accès Claude (MCP) ------------------------------------------------------------------------------------------
// Jeton du serveur MCP intégré : créé ici, montré une seule fois (avec l'adresse et la commande prêtes à copier),
// gardé haché ; « Lecture seule » refuse toute écriture.
const MCP = { fresh: "" };
const mcpUrl = () => location.origin + "/mcp";
async function mcpCopy(text) {
  try { await navigator.clipboard.writeText(text); toast(L("Copié"), true); } catch { toast(L("Copie impossible : sélectionnez le texte"), false); }
}
function mcpLine(label, text) {
  return el("div", { class: "mcp-line" }, el("span", { class: "muted" }, label),
    el("div", { class: "mcp-copy" }, el("code", {}, text), el("button", { type: "button", class: "small", onclick: () => mcpCopy(text) }, L("Copier"))));
}
function mcpAccess(cur, onPick) {
  const seg = el("div", { class: "seg", role: "group", "aria-label": L("Droits") },
    ...[[false, L("Lecture seule")], [true, L("Lecture et actions")]].map(([v, t]) =>
      el("button", { type: "button", "aria-pressed": String(cur === v), onclick: () => onPick(v) }, t)));
  return el("div", { class: "mcp-line" }, el("span", { class: "muted" }, L("Droits")), seg);
}
// Mot de passe du compte local, redemandé pour créer un jeton (audit SEC-29 du 27 décembre 2026)
function mcpPassword(s) {
  if (!s.need_password) return { row: null, value: () => "" };
  const inp = el("input", { type: "password", id: "mcp-pw", autocomplete: "current-password", required: "" });
  return { row: el("div", { class: "mcp-line" }, el("label", { for: "mcp-pw", class: "muted" }, L("Mot de passe")), inp),
    value: () => inp.value };
}
async function mcpNewToken(write, pw) {
  if (pw.row && !pw.value()) { $("#mcp-pw").focus(); throw new Error(L("Mot de passe à renseigner")); }
  MCP.fresh = (await api("/api/mcp/token", { json: { write, password: pw.value() } })).token;
  await loadMcp();
}
async function loadMcp() {
  const s = await api("/api/mcp"), b = $("#mcp-body"), pw = mcpPassword(s);
  $("#sum-mcp").textContent = s.set ? (s.write ? L("lecture et actions") : L("lecture seule")) : "";
  if (!s.set) {
    let write = true;
    const draw = () => b.replaceChildren(...[
      mcpAccess(write, (v) => { write = v; draw(); }), pw.row,
      el("div", { class: "bar" }, el("button", { type: "button", class: "primary", onclick: guard(() => mcpNewToken(write, pw)) },
        L("Créer le jeton")))].filter(Boolean));
    draw();
    return;
  }
  const parts = [
    mcpAccess(s.write, guard(async (v) => { await api("/api/mcp", { method: "PUT", json: { write: v } }); await loadMcp(); })),
    el("div", { class: "mcp-line" }, el("span", { class: "muted" }, L("Jeton")),
      el("span", {}, "pst_…" + s.hint, el("span", { class: "muted" }, " · " + L`créé ${ago(s.created)}` + (s.used ? " · " + L`utilisé ${ago(s.used)}` : " · " + L("jamais utilisé"))))),
  ];
  if (MCP.fresh) {
    const t = MCP.fresh;
    parts.push(el("div", { class: "mcp-fresh", role: "status" }, el("b", {}, L("Copiez-le maintenant : il ne sera plus affiché.")),
      mcpLine(L("Jeton"), t),
      mcpLine(L("Claude Code"), `claude mcp add --transport http postero ${mcpUrl()} --header "Authorization: Bearer ${t}"`),
      mcpLine(L("claude.ai, connecteur personnalisé"), `${mcpUrl()}/${t}`)));
  } else parts.push(mcpLine(L("Adresse"), mcpUrl()));
  if (pw.row) parts.push(pw.row);
  parts.push(el("div", { class: "bar" },
    el("button", { type: "button", onclick: guard(async () => {
      if (pw.row && !pw.value()) { $("#mcp-pw").focus(); throw new Error(L("Mot de passe à renseigner")); }
      if (!confirm(L("Créer un nouveau jeton ? L'actuel cesse de marcher tout de suite."))) return;
      await mcpNewToken(s.write, pw);
    }) }, L("Nouveau jeton")),
    el("button", { type: "button", class: "danger", onclick: guard(async () => {
      if (!confirm(L("Révoquer le jeton ? Claude n'aura plus accès à Postero."))) return;
      MCP.fresh = ""; await api("/api/mcp/token", { method: "DELETE" }); toast(L("Jeton révoqué"), true); await loadMcp();
    }) }, L("Révoquer"))));
  b.replaceChildren(...parts);
}

// Rechargement sur une autre page que la Médiathèque ou l'accueil (adresse « ?tab=… ») : rouverte ici, en fin de script,
// quand tout ce qu'elle utilise est défini. Après une mise à jour, l'écran demandé (AFTER_UPDATE) passe avant.
(function pageFromUrl() {
  const u = new URLSearchParams(location.search), tab = u.get("tab"), sub = u.get("sub") || "";
  if (!tab || tab === "items" || !hasPage(tab) || document.body.dataset.tab !== "items") return;  // sinon AFTER_UPDATE a déjà choisi
  if (tab === "activity" && sub === "missing") { setTab("missing"); return; }  // ancienne adresse des Manquants
  if (tab === "activity" && $(`#ac-tabs button[data-v="${CSS.escape(sub)}"]`)) AC.sub = sub;
  setTab(tab);
  if (tab === "settings" && sub && document.getElementById(sub)) openSub(sub, false);
})();

// Tirer pour rafraîchir (retour du 24 décembre 2026), dans l'application posée sur l'écran d'accueil : Safari y fait
// déjà le geste et recharge la page, qui garde désormais la page affichée (pageUrl). En haut de la page, tirer vers le
// bas puis lâcher passé le seuil relit la page affichée sans recharger Postero : toutes les pages (« sur toutes les
// pages », même jour) et la fiche d'un titre. Pas dans les autres fenêtres, les feuilles ni le choix d'affiche, qui
// ont leur propre défilement ou des choix en cours. Dans les Réglages, comme un rechargement : les valeurs enregistrées.
const PTR_LOAD = {
  home: () => loadHome(), items: () => loadItems(), activity: () => loadActivity(), missing: () => loadActivity(), stats: () => Promise.all([loadStats(), loadCoverage()]),
  reco: () => rcShow(), collections: () => clShow(CL.cur), history: () => loadJournal(), health: () => loadHealth(),
  lot: () => loadLot(),
  search: () => (/** @type {HTMLInputElement} */ ($("#rq-in")).value.trim().length >= 2 ? rqRun() : Promise.resolve(rqShow())),
  settings: () => Promise.all([loadSettings(), loadAbout()]),
};
const ptrMedia = () => /** @type {HTMLDialogElement} */ ($("#media")).open && document.querySelectorAll("dialog[open]").length === 1;
const PTR = { y0: -1, dy: 0, busy: false, el: el("div", { id: "ptr", "aria-hidden": "true" }, strokeIcon("M20 11a8 8 0 1 0-2.3 5.7M20 4v7h-7")) };
const PTR_MAX = 80, PTR_AT = 60;
document.body.append(PTR.el);
const ptrApp = () => matchMedia("(display-mode: standalone)").matches || /** @type {any} */ (navigator).standalone === true;
/** @param {EventTarget | null} t */
function ptrBlocked(t) {
  if (document.body.classList.contains("sheet-open") || !$("#drawer").hidden) return true;
  if (document.querySelector("dialog[open]") && !ptrMedia()) return true;
  if (!ptrMedia() && window.scrollY > 0) return true;
  for (let n = /** @type {Element | null} */ (t instanceof Element ? t : null); n && n !== document.body; n = n.parentElement) if (n.scrollTop > 0) return true;
  return !ptrMedia() && !PTR_LOAD[document.body.dataset.tab || ""];
}
const ptrRun = () => ptrMedia() ? (MF.id ? openMedia(MF.id, false) : null) : PTR_LOAD[document.body.dataset.tab || ""]?.();
/** @param {number} y @param {boolean} [spin] */
function ptrShow(y, spin = false) {
  PTR.el.style.transform = `translate(-50%, ${y}px) rotate(${spin ? 0 : y * 4}deg)`;
  PTR.el.style.opacity = String(Math.min(1, y / PTR_AT));
  PTR.el.classList.toggle("ready", y >= PTR_AT);
  PTR.el.classList.toggle("spin", spin);
}
document.addEventListener("touchstart", (e) => {
  PTR.y0 = -1;
  if (PTR.busy || e.touches.length !== 1 || !ptrApp() || ptrBlocked(e.target)) return;
  PTR.y0 = e.touches[0].clientY; PTR.dy = 0;
  const host = ptrMedia() ? $("#media") : document.body;  // la fiche est au premier plan : le rond y va avec elle
  if (PTR.el.parentElement !== host) host.append(PTR.el);
}, { passive: true });
document.addEventListener("touchmove", (e) => {
  if (PTR.y0 < 0 || e.touches.length !== 1) return;
  PTR.dy = Math.min(PTR_MAX, Math.max(0, (e.touches[0].clientY - PTR.y0) * 0.5));
  PTR.el.classList.remove("back");
  ptrShow(PTR.dy);
}, { passive: true });
document.addEventListener("touchend", async () => {
  if (PTR.y0 < 0) return;
  PTR.y0 = -1;
  const hide = () => { PTR.el.classList.add("back"); ptrShow(0); };
  const run = PTR.dy >= PTR_AT ? ptrRun() : null;
  if (!run) return hide();
  PTR.busy = true;
  ptrShow(PTR_AT, true);
  try { await Promise.all([run, new Promise((r) => setTimeout(r, 500))]); } catch (err) { toast(/** @type {Error} */ (err).message); }
  PTR.busy = false;
  hide();
});
document.addEventListener("touchcancel", () => { if (PTR.y0 >= 0 && !PTR.busy) { PTR.y0 = -1; PTR.el.classList.add("back"); ptrShow(0); } });
