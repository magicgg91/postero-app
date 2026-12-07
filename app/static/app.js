"use strict";
const $ = (s, r = document) => r.querySelector(s);
const el = (tag, attrs = {}, ...kids) => {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") e.className = v;
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (v === true) e.setAttribute(k, "");
    else if (v !== false && v != null) e.setAttribute(k, v);
  }
  for (const c of kids.flat()) e.append(c);
  return e;
};

async function api(path, opts = {}) {
  const o = { ...opts };
  if (o.json !== undefined) {
    o.body = JSON.stringify(o.json);
    o.headers = { "Content-Type": "application/json" };
    o.method = o.method || "POST";
    delete o.json;
  }
  const r = await fetch(path, o);
  if (!r.ok) {
    let d = r.statusText;
    try { d = (await r.json()).detail || d; } catch (_) { /* pas de JSON */ }
    throw new Error(d);
  }
  return (r.headers.get("content-type") || "").includes("json") ? r.json() : r;
}

let toastTimer;
function toast(msg, ok = false) {
  const t = $("#toast");
  t.textContent = msg;
  t.className = ok ? "ok" : "";
  t.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (t.hidden = true), 5000);
}
const guard = (fn) => async (...a) => { try { await fn(...a); } catch (e) { toast(e.message); } };

// --- onglets ------------------------------------------------------------------
$("#nav").addEventListener("click", (e) => {
  const tab = e.target.dataset.tab;
  if (!tab) return;
  document.querySelectorAll("#nav button").forEach((b) => b.classList.toggle("on", b === e.target));
  document.querySelectorAll("main > section").forEach((s) => (s.hidden = s.id !== "tab-" + tab));
  if (tab === "history") guard(loadHistory)();
  if (tab === "settings") guard(loadSettings)();
  if (tab === "import") guard(loadImportInfo)();
});

// --- liste des titres ---------------------------------------------------------
let offset = 0;
const LIMIT = 60;
const STATUS = { todo: "à traiter", redhead: "affiche importée", done: "remplacée", ignored: "ignorée" };

async function loadItems() {
  const p = new URLSearchParams({
    type: $("#f-type").value, library: $("#f-lib").value, q: $("#f-q").value,
    status: $("#f-status").value, limit: LIMIT, offset,
  });
  const d = await api("/api/items?" + p);
  const sel = $("#f-lib"), cur = sel.value;
  sel.replaceChildren(el("option", { value: "" }, "Toutes bibliothèques"),
    ...d.libraries.map((l) => el("option", { value: l, selected: l === cur }, l)));
  $("#count").textContent = d.total ? `${d.total} titre(s)` : "Aucun titre : lancer un scan d'Emby.";
  $("#grid").replaceChildren(...d.items.map((it) =>
    el("div", { class: "card", onclick: () => openDrawer(it.id) },
      el("img", { class: "img", loading: "lazy", src: `/api/emby-image/${it.id}?w=240`, alt: "", onerror: (e) => (e.target.style.visibility = "hidden") }),
      el("div", { class: "meta" },
        el("span", { class: "t", title: it.display }, it.display),
        el("span", { class: "muted" }, [it.year || "", it.type === "Movie" ? "film" : it.type === "Series" ? "série" : "saison"].filter(Boolean).join(" · ")),
        el("br"),
        el("span", { class: "badge " + it.status }, STATUS[it.status] + (it.status === "redhead" && it.redhead > 1 ? ` (${it.redhead})` : "")),
      ))));
  $("#prev").disabled = offset === 0;
  $("#next").disabled = offset + LIMIT >= d.total;
}
["f-type", "f-lib", "f-status"].forEach((id) => $("#" + id).addEventListener("change", () => { offset = 0; guard(loadItems)(); }));
let qTimer;
$("#f-q").addEventListener("input", () => { clearTimeout(qTimer); qTimer = setTimeout(() => { offset = 0; guard(loadItems)(); }, 300); });
$("#prev").addEventListener("click", () => { offset = Math.max(0, offset - LIMIT); guard(loadItems)(); });
$("#next").addEventListener("click", () => { offset += LIMIT; guard(loadItems)(); });
$("#scan").addEventListener("click", guard(async () => {
  $("#scan").disabled = true;
  $("#scan").textContent = "Scan en cours…";
  try {
    const r = await api("/api/scan", { method: "POST" });
    toast(`${r.total} titre(s) lus dans Emby`, true);
    offset = 0;
    await loadItems();
  } finally {
    $("#scan").disabled = false;
    $("#scan").textContent = "Scanner Emby";
  }
}));

// --- éditeur ------------------------------------------------------------------
const S = { item: null, source: null, thumb: "", style: null, fonts: [], presets: {}, req: 0 };

const defaultStyle = (item) => ({
  frame: { enabled: false, thickness: 40, color: "#ffffff" },
  gradient: { enabled: true, color: "#000000", opacity: 85, height: 40, position: "bottom" },
  texts: [
    { text: item.display, font: "", size: 90, color: "#ffffff", position: "bottom", offset: 0, align: "center", upper: false, shadow: true },
    { text: "", font: "", size: 50, color: "#ffffff", position: "top", offset: 0, align: "center", upper: false, shadow: true },
  ],
});

function thumb(kind, ref, src, caption) {
  const f = el("figure", { onclick: () => selectSource(kind, ref, src, f) },
    el("img", { src, loading: "lazy", alt: "" }), el("figcaption", { title: caption }, caption));
  return f;
}

async function openDrawer(id) {
  const d = await api("/api/items/" + id);
  S.item = d; S.source = null; S.style = defaultStyle(d);
  $("#d-title").textContent = d.display;
  const t = d.target;
  $("#d-target").textContent = t.error ? "Écriture impossible : " + t.error
    : `Fichier visé : ${t.dir}/${t.file} (${t.reason})${t.dir_exists ? "" : " — dossier introuvable pour l'outil"}`;
  $("#preview").hidden = true; $("#p-hint").hidden = false; $("#a-out").textContent = "";
  $("#c-lang").value = "";
  $("#drawer").hidden = false;
  buildStyle();
  const cur = thumb("emby", d.id, `/api/emby-image/${d.id}?w=200`, "Affiche actuelle");
  $("#c-current").replaceChildren(el("div", { class: "thumbs" }, cur));
  selectSource("emby", d.id, "", cur); // l'affiche actuelle d'Emby s'affiche en premier, dans l'aperçu
  guard(loadTpdb)(false);
  await loadCandidates();
}

async function loadTpdb(refresh) {
  const id = S.item.id, box = $("#c-tpdb"), msg = $("#c-tpdb-msg");
  box.replaceChildren();
  $("#c-tpdb-h").hidden = false;
  msg.textContent = "Recherche sur ThePosterDB…";
  const d = await api(`/api/items/${id}/tpdb?refresh=${refresh ? "true" : "false"}`);
  if (S.item.id !== id) return;
  if (!d.enabled) { $("#c-tpdb-h").hidden = true; msg.textContent = ""; return; }
  if (d.error) { msg.textContent = d.error; return; }
  msg.textContent = d.results.length ? `${d.results.length} affiche(s) de ${d.user}${d.cached ? " (résultat gardé en mémoire)" : ""}`
    : `Aucune affiche de ${d.user} trouvée pour « ${d.searched.join(" » / « ")} ».`;
  box.replaceChildren(...d.results.map((r) => {
    const pid = r.rel.slice(5);
    return thumb("tpdb", pid, `/api/tpdb/image/${pid}?w=200`, `${r.title} ${r.year || ""}`);
  }));
}
$("#c-tpdb-reload").addEventListener("click", guard(() => loadTpdb(true)));

async function loadCandidates() {
  const id = S.item.id;
  $("#c-redhead").replaceChildren(el("span", { class: "muted" }, "Chargement…"));
  $("#c-tmdb").replaceChildren();
  $("#c-tmdb-err").textContent = "";
  const d = await api(`/api/items/${id}/candidates?languages=${encodeURIComponent($("#c-lang").value)}`);
  if (S.item.id !== id) return;
  $("#c-redhead").replaceChildren(...(d.redhead.length
    ? d.redhead.map((r) => thumb("import", r.rel, `/api/import/image?rel=${encodeURIComponent(r.rel)}&w=200`, `${r.title} ${r.year || ""} · ${r.score}`))
    : [el("span", { class: "muted" }, "Aucune affiche importée ne correspond.")]));
  $("#c-tmdb-err").textContent = d.tmdb_error || (d.tmdb_guess ? "Identifiant TMDB deviné d'après le titre : à vérifier." : "");
  $("#c-tmdb").replaceChildren(...d.tmdb.map((p) => thumb("tmdb", p.file_path, p.thumb, `${p.lang} · ${p.width}×${p.height}`)));
}
$("#c-lang").addEventListener("change", guard(loadCandidates));
$("#d-close").addEventListener("click", () => { $("#drawer").hidden = true; });

function selectSource(kind, ref, src, fig) {
  document.querySelectorAll("#drawer figure").forEach((f) => f.classList.remove("sel"));
  fig.classList.add("sel");
  S.source = { kind, ref };
  S.thumb = kind === "import" ? `/api/import/image?rel=${encodeURIComponent(ref)}&w=600`
    : kind === "tpdb" ? `/api/tpdb/image/${ref}?w=600`
    : kind === "emby" ? `/api/emby-image/${ref}?w=600` : src.replace("/w342/", "/w500/");
  $("#raw").checked = kind !== "tmdb"; // actuelle, import, ThePosterDB : telles quelles par défaut (retouche = à décocher)
  $("#p-hint").hidden = true;
  schedulePreview(0);
}
$("#raw").addEventListener("change", () => schedulePreview(0));

let pvTimer;
function schedulePreview(delay = 300) {
  clearTimeout(pvTimer);
  pvTimer = setTimeout(guard(preview), delay);
}
async function preview() {
  if (!S.source) return;
  const n = ++S.req, img = $("#preview");
  img.hidden = false;
  if ($("#raw").checked) { img.src = S.thumb; return; }
  const r = await api("/api/preview", { json: { source: S.source, style: S.style } });
  const url = URL.createObjectURL(await r.blob());
  if (n === S.req) img.src = url;
}

function field(label, input) { return el("label", {}, label, input); }
function bind(obj, key, input, kind) {
  input.addEventListener("input", () => {
    obj[key] = kind === "check" ? input.checked : kind === "num" ? Number(input.value) : input.value;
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

function buildStyle() {
  const st = S.style, box = $("#style");
  const parts = [
    el("fieldset", {}, el("legend", {}, "Cadre"),
      el("div", { class: "row" }, field("Actif", check(st.frame, "enabled")), field("Épaisseur (px)", num(st.frame, "thickness", 0, 200)), field("Couleur", color(st.frame, "color")))),
    el("fieldset", {}, el("legend", {}, "Dégradé"),
      el("div", { class: "row" }, field("Actif", check(st.gradient, "enabled")), field("Couleur", color(st.gradient, "color")),
        field("Opacité (%)", num(st.gradient, "opacity", 0, 100)), field("Hauteur (%)", num(st.gradient, "height", 5, 100)),
        field("Position", select(st.gradient, "position", [["bottom", "Bas"], ["top", "Haut"]])))),
  ];
  st.texts.forEach((t, i) => {
    const ta = bind(t, "text", el("textarea", { rows: 2 }, t.text));
    parts.push(el("fieldset", {}, el("legend", {}, `Texte ${i + 1}`), ta,
      el("div", { class: "row" },
        field("Police", select(t, "font", [["", "Par défaut"], ...S.fonts.map((f) => [f, f])])),
        field("Taille", num(t, "size", 10, 400)), field("Couleur", color(t, "color"))),
      el("div", { class: "row" },
        field("Position", select(t, "position", [["top", "Haut"], ["middle", "Milieu"], ["bottom", "Bas"]])),
        field("Décalage (px)", num(t, "offset", -1500, 1500)),
        field("Alignement", select(t, "align", [["center", "Centré"], ["left", "Gauche"], ["right", "Droite"]])),
        field("Majuscules", check(t, "upper")), field("Ombre", check(t, "shadow")))));
  });
  box.replaceChildren(...parts);
}

// modèles de style
async function loadPresets() {
  S.presets = await api("/api/presets");
  $("#preset").replaceChildren(el("option", { value: "" }, "Modèle de style…"), ...Object.keys(S.presets).map((n) => el("option", { value: n }, n)));
}
$("#preset").addEventListener("change", () => {
  const p = S.presets[$("#preset").value];
  if (!p) return;
  S.style = JSON.parse(JSON.stringify(p));
  buildStyle(); schedulePreview(0);
});
$("#preset-save").addEventListener("click", guard(async () => {
  const name = prompt("Nom du modèle de style :");
  if (!name) return;
  await api("/api/presets/" + encodeURIComponent(name), { method: "PUT", json: S.style });
  await loadPresets(); $("#preset").value = name;
}));
$("#preset-del").addEventListener("click", guard(async () => {
  const n = $("#preset").value;
  if (!n || !confirm(`Supprimer le modèle « ${n} » ?`)) return;
  await api("/api/presets/" + encodeURIComponent(n), { method: "DELETE" });
  await loadPresets();
}));

// application
async function doApply(dry) {
  if (!S.source) throw new Error("Choisissez d'abord une affiche");
  const body = { item_id: S.item.id, source: S.source, style: $("#raw").checked ? null : S.style, dry_run: dry };
  if ($("#a-mode").value) body.mode = $("#a-mode").value;
  const r = await api("/api/apply", { json: body });
  $("#a-out").textContent = r.dry_run
    ? "Simulation — rien n'a été écrit :\n" + JSON.stringify(r.plan, null, 2)
    : "Enregistré :\n" + JSON.stringify(r.detail, null, 2);
  if (!r.dry_run) { toast("Affiche enregistrée", true); loadItems().catch(() => {}); }
}
$("#a-sim").addEventListener("click", guard(() => doApply(true)));
$("#a-go").addEventListener("click", guard(async () => {
  const cfg = await api("/api/settings");
  if (cfg.dry_run && !confirm("Le mode simulation est activé dans les réglages. Écrire quand même ?")) return;
  await doApply(false);
}));
$("#a-ignore").addEventListener("click", guard(async () => {
  await api(`/api/items/${S.item.id}/decision`, { json: { status: "ignored" } });
  $("#drawer").hidden = true; await loadItems();
}));

// --- import -------------------------------------------------------------------
async function loadImportInfo() {
  const s = await api("/api/import/stats");
  $("#import-info").textContent = `${s.count} fichier(s) indexé(s) dans ${s.dir}`;
}

// --- journal ------------------------------------------------------------------
async function loadHistory() {
  const rows = await api("/api/history");
  $("#hist tbody").replaceChildren(...rows.map((h) => el("tr", {},
    el("td", {}, new Date(h.ts * 1000).toLocaleString("fr-FR")), el("td", {}, h.name), el("td", {}, h.source), el("td", {}, h.mode),
    el("td", {}, h.restored ? el("span", { class: "muted" }, "restaurée")
      : el("button", { onclick: guard(async () => { await api(`/api/history/${h.id}/restore`, { method: "POST" }); toast("Affiche restaurée", true); await loadHistory(); }) }, "Restaurer")))));
}

// --- réglages -----------------------------------------------------------------
const form = $("#settings");
async function loadSettings() {
  const s = await api("/api/settings");
  for (const el_ of form.elements) {
    if (!el_.name) continue;
    if (el_.name === "path_map") el_.value = s.path_map.map((r) => `${r.emby}=${r.local}`).join("\n");
    else if (el_.type === "checkbox") el_.checked = !!s[el_.name];
    else if (el_.name.endsWith("_key") || el_.name.endsWith("_cookie")) { el_.value = ""; el_.placeholder = s[el_.name + "_set"] ? "déjà enregistrée (laisser vide pour la conserver)" : "non renseignée"; }
    else el_.value = s[el_.name] ?? "";
  }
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
  await api("/api/settings", { method: "PUT", json: patch });
  toast("Réglages enregistrés", true);
  await loadSettings();
}));
$("#test").addEventListener("click", guard(async () => {
  const r = await api("/api/settings/test", { method: "POST" });
  $("#test-out").textContent = Object.entries(r).map(([k, v]) => `${v.ok ? "OK " : "ÉCHEC"}  ${k} : ${v.detail}`).join("\n");
}));

// --- démarrage ----------------------------------------------------------------
(async () => {
  try { S.fonts = await api("/api/fonts"); await loadPresets(); await loadItems(); } catch (e) { toast(e.message); }
})();
