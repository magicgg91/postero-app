// Découpage d'app.js au build de l'image (audit de performance du 27 décembre 2026, carte « découpage du script ») :
// le dépôt garde un seul app.js ; l'image sert un noyau (app.js) et des fichiers par page (app-<partie>.js), chargés à
// la demande puis en fond après le premier affichage. Mesuré sur le banc : chaque Ko compressé d'app.js retarde le
// premier affichage d'environ 5 ms sur un téléphone en 4G lente.
//
// Règles, pour que le comportement ne change pas :
// - toute instruction exécutée au chargement (écouteurs, appels, fonctions lancées tout de suite) reste au noyau, avec
//   tout ce qu'elle lit ;
// - un nom lu hors de son fichier va au noyau, sauf une fonction dont aucun appel extérieur ne lit le résultat tout de
//   suite (appel seul, await, .then, gestionnaire, retour d'une fonction async) : le noyau la remplace alors par une
//   fonction relais qui charge son fichier puis l'appelle (le fichier, en se chargeant, remplace le relais) ;
// - une partie inconnue (nouvelle section « // --- ») reste au noyau.
//
// Usage : node split.mjs <app.js> <boot.js> <dossier de sortie>  (écrit app.js, app-<partie>.js et boot.js)
import fs from "node:fs";
import path from "node:path";
import * as acorn from "acorn";
import * as walk from "acorn-walk";

// Section (début du titre « // --- … ») -> fichier. « $ » : titre exact.
const GROUPS = [
  ["liste des titres", "lib"], ["Vue Tableau", "lib"], ["revue", "lib"], ["série et saisons", "lib"], ["affiches en lot", "lib"],
  ["Badges de qualité", "lib"], ["Affiches à reposer", "lib"], ["import", "lib"],
  ["fiche d'un titre (modale)", "fiche"], ["éditeur", "fiche"], ["fiche d'un média", "fiche"], ["Fiche d'un titre : chercher", "fiche"],
  ["Suppression de médias", "fiche"],
  ["Réglages ›", "settings"], ["réglages", "settings"], ["sauvegardes", "settings"], ["à propos", "settings"], ["Tags Radarr", "settings"],
  ["Accès Claude", "settings"],
  ["Activité et Santé", "activity"], ["File", "activity"], ["Calendrier", "activity"], ["Manquants", "activity"], ["Demandes Seerr", "activity"],
  ["Santé", "activity"], ["Rechercher", "activity"], ["Recommandations", "activity"],
  ["Statistiques", "stats"], ["journal global", "journal"], ["couverture", "journal"], ["Collections", "collections"],
];
// Fichiers demandés dès la tête de la page selon l'adresse (boot.js), pour qu'ils arrivent avec le noyau.
const TAB_CHUNKS = { items: ["lib"], collections: ["lib", "collections"], history: ["journal"], stats: ["stats", "journal"], activity: ["activity"],
  missing: ["activity"], health: ["activity"], search: ["activity"], reco: ["activity"], settings: ["settings"] };
// Fonctions appelées au démarrage de toutes les pages (relevé sur le banc) : au noyau, avec ce qu'elles lisent, pour
// qu'aucune page n'attende un fichier qu'elle n'affiche pas.
const STARTUP = ["limitLabels", "closePopMenu", "renderNavSaved", "refreshNews", "watchUpdate", "syncSegs", "syncCols", "acCount", "hdSync", "renderAboutChip", "renderSaved"];
const VALUE_CALLS = new Set(["map", "filter", "some", "every", "find", "findIndex", "reduce", "sort", "flatMap", "join", "includes"]);

const [appPath, bootPath, outDir] = process.argv.slice(2);
if (!appPath || !bootPath || !outDir) { console.error("usage : node split.mjs <app.js> <boot.js> <dossier>"); process.exit(2); }
const src = fs.readFileSync(appPath, "utf8");
const lines = src.split("\n");
const marks = [];
lines.forEach((l, i) => { if (l.startsWith("// --- ")) marks.push({ line: i + 1, name: l.replace(/^\/\/ --- /, "").replace(/\s*-+\s*$/, "") }); });
const secOf = (line) => { let s = ""; for (const m of marks) if (m.line <= line) s = m.name; return s; };
const unknown = new Set();
const grpOf = (sec) => {
  if (!sec) return "core";
  for (const [p, g] of GROUPS) if (p.endsWith("$") ? sec === p.slice(0, -1) : sec.startsWith(p)) return g;
  return "core";
};

const ast = acorn.parse(src, { ecmaVersion: "latest", sourceType: "script", locations: true });
const strict = ast.body[0]?.type === "ExpressionStatement" && ast.body[0].directive === "use strict";
const names = (p, out) => {
  if (!p) return;
  if (p.type === "Identifier") out.push(p.name);
  else if (p.type === "ObjectPattern") p.properties.forEach((q) => names(q.value || q.argument, out));
  else if (p.type === "ArrayPattern") p.elements.forEach((q) => names(q, out));
  else if (p.type === "AssignmentPattern") names(p.left, out);
  else if (p.type === "RestElement") names(p.argument, out);
};
const stmts = ast.body.map((st, i) => {
  const decl = [];
  if (st.type === "FunctionDeclaration" || st.type === "ClassDeclaration") decl.push(st.id.name);
  if (st.type === "VariableDeclaration") st.declarations.forEach((d) => names(d.id, decl));
  return { i, node: st, home: grpOf(secOf(st.loc.start.line)), decl, fn: st.type === "FunctionDeclaration", refs: new Set(), imm: new Set(), value: new Set() };
});
const owner = new Map();
for (const s of stmts) for (const n of s.decl) {
  if (owner.has(n)) { console.error(`split : « ${n} » déclaré deux fois`); process.exit(1); }
  owner.set(n, s.i);
}
for (const n of ["__need", "__lazy", "__CHUNKS"]) if (owner.has(n)) { console.error(`split : nom réservé « ${n} » utilisé`); process.exit(1); }

const enclosingFn = (anc, k) => { for (let m = k; m >= 0; m--) if (/Function/.test(anc[m].type)) return anc[m]; return null; };
// Résultat de l'appel lu tout de suite (« value ») ou non (« safe »).
const usage = (node, anc) => {
  let k = anc.length - 2, par = anc[k];
  if (par.type === "CallExpression" && par.callee === node) {
    let cur = par, up = anc[k - 1];
    while (up && (up.type === "LogicalExpression" && up.right === cur || up.type === "ConditionalExpression" && up.test !== cur
      || up.type === "SequenceExpression" || up.type === "UnaryExpression" && up.operator === "void")) { cur = up; k--; up = anc[k - 1]; }
    if (!up) return "value";
    if (up.type === "ExpressionStatement" || up.type === "AwaitExpression") return "safe";
    if (up.type === "MemberExpression" && up.object === cur && ["then", "catch", "finally"].includes(up.property.name)) return "safe";
    if (up.type === "ArrayExpression") {
      const c = anc[k - 2];
      return c && c.type === "CallExpression" && c.callee.type === "MemberExpression" && c.callee.object.name === "Promise" ? "safe" : "value";
    }
    if (up.type === "ReturnStatement") { const f = enclosingFn(anc, k - 2); return f && f.async ? "safe" : "value"; }
    if (up.type === "ArrowFunctionExpression" && up.body === cur) {
      if (up.async) return "safe";
      const h = anc[k - 2];
      return h && h.type === "CallExpression" && h.callee.type === "MemberExpression" && VALUE_CALLS.has(h.callee.property.name) ? "value" : "safe";
    }
    return "value";
  }
  if (par.type === "CallExpression" && par.arguments.includes(node)) {
    return par.callee.type === "MemberExpression" && VALUE_CALLS.has(par.callee.property.name) ? "value" : "safe";
  }
  if (par.type === "Property" && par.value === node && /^on/.test(par.key.name || par.key.value || "")) return "safe";
  return "value";
};
// Une fonction n'est différée que si elle n'est pas lancée tout de suite (fonction appelée sur place au premier niveau).
const deferred = (anc) => anc.slice(0, -1).some((a, m, arr) => /Function/.test(a.type)
  && !(arr[m - 1] && arr[m - 1].type === "CallExpression" && arr[m - 1].callee === a));
for (const s of stmts) {
  walk.fullAncestor(s.node, (node, _st, anc) => {
    if (node.type !== "Identifier" || !owner.has(node.name)) return;
    const par = anc[anc.length - 2];
    if (par && par.type === "MemberExpression" && par.property === node && !par.computed) return;
    if (par && par.type === "Property" && par.key === node && !par.computed && !par.shorthand) return;
    if (par && (par.type === "FunctionDeclaration" || par.type === "ClassDeclaration") && par.id === node) return;
    if (par && par.type === "VariableDeclarator" && par.id === node) return;
    if (owner.get(node.name) === s.i) return;
    s.refs.add(node.name);
    if (!deferred(anc)) s.imm.add(node.name);
    if (usage(node, anc) === "value") s.value.add(node.name);
  });
}

// Placement : point fixe
const place = stmts.map((s) => (s.decl.length ? s.home : "core"));
for (const n of STARTUP) { if (!owner.has(n)) { console.error(`split : « ${n} » (STARTUP) introuvable`); process.exit(1); } place[owner.get(n)] = "core"; }
const entry = new Set(stmts.filter((s) => s.fn).flatMap((s) => s.decl));
let changed = true;
while (changed) {
  changed = false;
  for (const s of stmts) for (const r of s.refs) {
    const j = owner.get(r);
    if (place[j] === place[s.i] || place[j] === "core") continue;
    if (entry.has(r) && !s.imm.has(r) && !s.value.has(r)) continue;
    place[j] = "core"; changed = true;
  }
}
// Vérification : hors de son fichier, un nom n'est lu que s'il est au noyau ou relayé.
const lazy = new Map(); // nom -> fichier
for (const s of stmts) for (const r of s.refs) {
  const j = owner.get(r);
  if (place[j] === place[s.i] || place[j] === "core") continue;
  if (!(entry.has(r) && !s.imm.has(r) && !s.value.has(r))) { console.error(`split : « ${r} » lu hors de son fichier`); process.exit(1); }
  lazy.set(r, place[j]);
}
for (const [i, p] of place.entries()) if (p !== "core" && !stmts[i].decl.length) { console.error("split : instruction exécutée hors du noyau"); process.exit(1); }

const chunks = [...new Set(place)].filter((g) => g !== "core").sort();
const text = (s) => src.slice(s.node.start, s.node.end);
const head = strict ? '"use strict";\n' : "";
const prelude = `${head}// Chargement des fichiers de l'interface découpée au build (tools/minify/split.mjs).
const __CHUNKS = {};
const __Q = document.currentScript ? new URL(document.currentScript.src).search : "";
function __need(g) {
  return __CHUNKS[g] ||= new Promise((ok, ko) => {
    const s = document.createElement("script");
    s.src = "/static/app-" + g + ".js" + __Q;
    s.onload = () => ok(undefined);
    s.onerror = () => { delete __CHUNKS[g]; s.remove(); ko(new Error(L("Serveur injoignable : vérifiez la connexion"))); };
    document.head.append(s);
  });
}
function __lazy(g, n, a) {
  return __need(g).then(() => {
    const f = /** @type {any} */ (self)[n];
    if (f.__relay) throw new Error(n);
    return f(...a);
  });
}
// Fichiers de la page ouverte tout de suite ; les autres en fond, après le premier affichage.
for (const g of __TAB_CHUNKS()) __need(g).catch(() => {});
addEventListener("load", () => setTimeout(() => { for (const g of ${JSON.stringify(chunks)}) __need(g).catch(() => {}); }, 1000));
function __TAB_CHUNKS() {
  const q = new URLSearchParams(location.search), tab = q.get("tab"), map = ${JSON.stringify(TAB_CHUNKS)};
  const out = tab ? map[tab] || [] : [...q.keys()].some((k) => k !== "item") ? ["lib"] : [];
  return q.has("item") ? [...out, "lib", "fiche"] : out;
}
`;
const relays = [...lazy.entries()].sort().map(([n, g]) => `function ${n}(...a) { return __lazy("${g}", "${n}", a); }`).join("\n");
const relayMark = lazy.size ? `\nfor (const f of [${[...lazy.keys()].sort().join(", ")}]) /** @type {any} */ (f).__relay = true;\n` : "";
const core = prelude + relays + relayMark + "\n" + stmts.filter((s, i) => place[i] === "core" && !(strict && i === 0)).map(text).join("\n") + "\n";
fs.mkdirSync(outDir, { recursive: true });
fs.writeFileSync(path.join(outDir, "app.js"), core);
const sizes = { "app.js": core.length };
for (const g of chunks) {
  const body = head + stmts.filter((s, i) => place[i] === g).map(text).join("\n") + "\n";
  fs.writeFileSync(path.join(outDir, `app-${g}.js`), body);
  sizes[`app-${g}.js`] = body.length;
}
// boot.js : les fichiers de la page ouverte demandés dès la tête de la page, en même temps que le noyau.
const boot = fs.readFileSync(bootPath, "utf8") + `
// Ajouté au build (tools/minify/split.mjs) : fichiers de l'interface de la page ouverte, demandés tout de suite.
try {
  const me = document.currentScript, v = me ? new URL(me.src).search : "", q = new URLSearchParams(location.search), tab = q.get("tab");
  const map = ${JSON.stringify(TAB_CHUNKS)};
  let want = tab ? map[tab] || [] : [...q.keys()].some((k) => k !== "item") ? ["lib"] : [];
  if (q.has("item")) want = [...want, "lib", "fiche"];
  if (document.querySelector('meta[name="postero-boot"]')) for (const g of new Set(want)) {
    const l = document.createElement("link");
    l.rel = "preload"; l.as = "script"; l.href = "/static/app-" + g + ".js" + v;
    document.head.append(l);
  }
} catch (e) { /* adresse illisible : les fichiers viendront à la demande */ }
`;
fs.writeFileSync(path.join(outDir, "boot.js"), boot);
const total = Object.values(sizes).reduce((a, b) => a + b, 0);
console.log(`split : ${chunks.length + 1} fichiers, ${lazy.size} fonctions relayées ; noyau ${sizes["app.js"]} octets sur ${total}`);
for (const [f, n] of Object.entries(sizes)) console.log(`  ${f.padEnd(20)} ${n}`);
