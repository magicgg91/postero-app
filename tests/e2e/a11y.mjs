// Parcours de bout en bout avec axe-core : création du compte (premier démarrage), connexion, accueil, menu, grille,
// éditeur, fiche d'un média, Lot et
// chaque partie des Réglages, sur ordinateur et sur iPhone 16, en thème clair et sombre, en français et en anglais
// (langue du navigateur).
// « node a11y.mjs setup » : seulement la page du premier démarrage, puis création du compte (E2E_USER, E2E_PW). Échoue sur toute violation WCAG 2.2 AA ou bonne pratique, sur une
// erreur de la console, ou si le clavier perd le focus (lien d'évitement, ouverture et fermeture de la fiche).
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { chromium, devices } from "playwright";

const require = createRequire(import.meta.url);
const AXE = readFileSync(require.resolve("axe-core/axe.min.js"), "utf8");
const BASE = process.env.BASE || "http://127.0.0.1:8100";
const USER = process.env.E2E_USER || "admin", PW = process.env.E2E_PW || "mot de passe des essais";
const SETUP = process.argv[2] === "setup";
const problems = [];

async function audit(page, name) {
  await page.waitForTimeout(500);
  await page.addScriptTag({ content: AXE });
  const r = await page.evaluate(() => axe.run(document, {
    runOnly: { type: "tag", values: ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa", "best-practice"] } }));
  // Toute violation, WCAG ou bonne pratique, quel que soit son impact (audit CI-04 du 27 décembre 2026)
  for (const v of r.violations) {
    problems.push(`${name} : ${v.id} (${v.impact}) ${v.nodes.slice(0, 3).map((n) => n.target.join(" ")).join(" | ")}`);
  }
}
const visible = (page, sel) => page.locator(`${sel}:visible`).first();
const focused = (page) => page.evaluate(() => {
  const a = document.activeElement;
  return { id: a.id, cls: a.className, data: a.dataset?.id || "" };
});

// CHROMIUM : chemin d'un Chromium déjà installé (sinon celui de « npx playwright install chromium »).
const browser = await chromium.launch(process.env.CHROMIUM ? { executablePath: process.env.CHROMIUM } : {});
for (const [theme, locale] of [["light", "fr-FR"], ["dark", "fr-FR"], ["light", "en-US"], ["dark", "en-US"]]) {
  for (const [dev, opts] of [["ordinateur", { viewport: { width: 1366, height: 900 } }], ["iPhone 16", devices["iPhone 16"]]]) {
    // bypassCSP : seulement pour injecter axe-core dans la page (la CSP de Postero refuse tout script en ligne).
    const ctx = await browser.newContext({ ...opts, colorScheme: theme, locale, bypassCSP: true });
    const page = await ctx.newPage();
    const tag = `${dev}, ${theme}, ${locale}`;
    page.on("console", (m) => { if (m.type() === "error") problems.push(`${tag} : console : ${m.text()}`); });
    page.on("pageerror", (e) => problems.push(`${tag} : erreur JS : ${e.message}`));

    await page.goto(BASE + "/");
    const lang = await page.evaluate(() => document.documentElement.lang);
    if (lang !== locale.slice(0, 2)) problems.push(`${tag} : page en « ${lang} »`);
    if (SETUP) {  // premier démarrage : toute page mène à la création du compte
      await page.waitForSelector("#login-setup:not([hidden])");
      await audit(page, `${tag}, création du compte`);
      await ctx.close();
      continue;
    }
    await page.waitForSelector("#login-pw:not([hidden])");
    await audit(page, `${tag}, connexion`);
    await page.fill("#login-pw [name=user]", USER);
    await page.fill("#login-pw [name=password]", PW);
    await page.click("#login-pw button[type=submit]");
    await page.waitForSelector("#tab-home .h-tile");  // « / » : l'accueil
    await audit(page, `${tag}, accueil`);
    const menu = async (sel) => {  // téléphone : la barre du bas, sinon la feuille « Plus »
      if (dev === "ordinateur") return visible(page, sel).click();
      // La barre peut changer pendant le chargement (Activité ou Rechercher paraissent) : choix et clic d'un seul coup.
      const key = sel.match(/=(\w+)/)[1];
      await page.waitForSelector(`#nav ${sel}:not([hidden])`, { state: "attached" });
      const where = await page.evaluate((k) => {
        const b = document.querySelector(`#tabbar [data-key=${k}]`);
        if (b) { b.click(); return "bar"; }
        document.querySelector("#tb-more-open").click();
        return "more";
      }, key);
      if (where === "more") {
        await page.waitForSelector(`#tb-more[open] #tb-grid [data-key=${key}]`);
        await page.evaluate((k) => document.querySelector(`#tb-grid [data-key=${k}]`).click(), key);
      }
    };
    if (dev !== "ordinateur") {  // barre du bas : « Plus », puis « Modifier la barre »
      await audit(page, `${tag}, barre du bas`);
      await page.click("#tb-more-open");
      await page.waitForSelector("#tb-more[open]");
      await page.waitForTimeout(300);
      await audit(page, `${tag}, Plus`);
      await page.click("#tb-edit");
      await page.waitForSelector("#tb-editor:not([hidden])");
      await audit(page, `${tag}, Modifier la barre`);
      await page.keyboard.press("Escape");
      if ((await focused(page)).id !== "tb-more-open") problems.push(`${tag} : Échap ne rend pas le focus au bouton « Plus »`);
    }
    await menu("[data-list=lib]");
    await page.waitForSelector("#grid .tile:not(.skel)");
    await audit(page, `${tag}, grille`);
    // Filtres (refonte du 22 décembre 2026) : la liste Affiche ouverte (ordinateur : sous son bouton ; téléphone : dans la feuille).
    if (dev === "ordinateur") await page.click(".fx[data-k=status] .fx-btn");
    else { await page.click("#filters-open"); await page.waitForSelector("body.sheet-open"); await page.click(".fx[data-k=status] .fx-btn"); }
    await page.waitForSelector("#fx-status:not([hidden])");
    await page.waitForTimeout(300);
    await audit(page, `${tag}, filtres`);
    await page.keyboard.press("Escape");
    if (dev !== "ordinateur") { await page.keyboard.press("Escape"); await page.waitForSelector("body:not(.sheet-open)"); }
    // Affichage (ordinateur) : nombre par page, taille des vignettes, badges (deux au plus) ; sur téléphone, dans la feuille.
    if (dev === "ordinateur") {
      await page.click("#view-btn");
      await page.waitForSelector("#view-pop .badge-pick");
      await audit(page, `${tag}, affichage`);
      await page.keyboard.press("Escape");
    }
    // Vue Tableau (maquette lib2) puis sélection : deux titres cochés, barre du bas.
    await page.click("#f-view [data-v=table]");
    await page.waitForSelector("#ltable tbody tr");
    await audit(page, `${tag}, tableau`);
    if (dev !== "ordinateur") await page.click("#sel-open");
    await page.locator("#ltable .rsel").nth(0).check();
    await page.locator("#ltable .rsel").nth(1).check();
    await page.waitForSelector("#selbar:not([hidden])");
    await audit(page, `${tag}, sélection`);
    await page.click("#sel-posters");  // Affiches en lot depuis la sélection : la feuille, puis la source « Importées »
    await page.waitForSelector("#lot-dlg[open] #lot-dlg-body .lq-seg");
    await audit(page, `${tag}, Affiches en lot`);
    await page.locator("#lot-dlg-body .lq-seg").first().locator("button").last().click();
    await page.waitForFunction(() => !/…$/.test(document.querySelector("#lot-sum")?.textContent || "…"));
    await audit(page, `${tag}, Affiches en lot, Importées`);
    await page.keyboard.press("Escape");
    await page.click("#sel-cancel");
    await page.click("#f-view [data-v=grid]");
    // Mes filtres : la liste ouverte avec un filtre en cours (de quoi l'enregistrer).
    if (dev === "ordinateur") await page.click(".fx[data-k=saved] .fx-btn");
    else { await page.click("#filters-open"); await page.waitForSelector("body.sheet-open"); await page.click(".fx[data-k=saved] .fx-btn"); }
    await page.waitForSelector("#fx-saved:not([hidden])");
    await page.waitForTimeout(300);
    await audit(page, `${tag}, mes filtres`);
    await page.keyboard.press("Escape");
    if (dev !== "ordinateur") { await page.keyboard.press("Escape"); await page.waitForSelector("body:not(.sheet-open)"); }
    await page.goto(BASE + "/?status=todo");
    await page.waitForSelector("#grid .tile:not(.skel)");

    if (dev === "ordinateur") {  // clavier seul : évitement, fiche, retour à la vignette
      await page.goto(BASE + "/?status=todo");
      await page.waitForSelector("#grid .tile:not(.skel)");
      await page.keyboard.press("Tab");
      if ((await focused(page)).cls !== "skip") problems.push(`${tag} : le premier Tab ne va pas au lien d'évitement`);
      await page.keyboard.press("Enter");
      const tile = await focused(page);
      if (!tile.cls.includes("tile")) problems.push(`${tag} : le lien d'évitement ne mène pas aux vignettes`);
      await page.keyboard.press("Enter");
      await page.waitForSelector("#drawer:not([hidden])");
      if ((await focused(page)).id !== "d-title") problems.push(`${tag} : la fiche ouverte n'a pas le focus`);
      await audit(page, `${tag}, fiche`);
      await page.keyboard.press("Escape");
      await page.waitForSelector("#drawer[hidden]", { state: "attached" });
      if ((await focused(page)).data !== tile.data) problems.push(`${tag} : Échap ne rend pas le focus à la vignette`);
    } else {
      await page.locator("#grid .tile:not(.skel)").first().click();
      await page.waitForSelector("#drawer:not([hidden])");
      await audit(page, `${tag}, fiche`);
    }

    // Fiche d'un média : depuis la Médiathèque (Films), focus sur son titre, Échap la ferme.
    await page.goto(BASE + "/");
    await menu("[data-list=lib]");
    await page.waitForSelector("#grid .tile:not(.skel)");
    await page.locator("#grid .tile:not(.skel)").first().click();
    await page.waitForSelector("#media[open]");
    await page.waitForTimeout(300);
    if ((await focused(page)).id !== "mf-title") problems.push(`${tag} : la fiche du média ouverte n'a pas le focus`);
    await audit(page, `${tag}, fiche du média`);
    // Titre suivant (flèche → du clavier), puis précédent (bouton) : même liste que la grille
    await page.waitForSelector("#mf-next:not([disabled])");
    const before = await page.textContent("#mf-title");
    await page.keyboard.press("ArrowRight");
    await page.waitForFunction((t) => document.querySelector("#mf-title").textContent !== t, before);
    await page.waitForSelector("#mf-prev:not([disabled])");
    await page.click("#mf-prev");
    await page.waitForFunction((t) => document.querySelector("#mf-title").textContent === t, before);
    // Le focus reste sur la flèche ; au premier titre (flèche désactivée), il revient sur le titre de la fiche
    const ok = await page.waitForFunction(() => {
      const prev = document.querySelector("#mf-prev"), a = document.activeElement;
      return a === prev || (prev.disabled && a?.id === "mf-title");
    }, null, { timeout: 3000 }).then(() => true, () => false);
    if (!ok) problems.push(`${tag} : après « Titre précédent », le focus n'est ni sur la flèche ni sur le titre`);
    await page.keyboard.press("Escape");
    await page.waitForSelector("#media:not([open])", { state: "attached" });

    // Fiche d'une série (fichiers analysés) : tuiles, puis une saison dépliée en épisodes, sans débordement
    await page.evaluate(() => openMedia("502"));
    await page.waitForSelector("#media[open] #mf-files:not([hidden]) .mf-srow");
    if (await page.locator("#mf-tiles .mf-tile").count() !== 6) problems.push(`${tag} : la fiche de la série n'a pas ses 6 tuiles`);
    await page.locator("#mf-files .mf-srow").last().click();
    await page.waitForSelector("#mf-files .mf-eps .mf-ep");
    const over = await page.evaluate(() => { const m = document.querySelector("#media"); return m.scrollWidth > m.clientWidth + 1; });
    if (over) problems.push(`${tag} : la fiche de la série déborde en largeur`);
    await audit(page, `${tag}, fiche d'une série`);
    // Détail de l'analyse d'un épisode (maquette A du 25 décembre 2026) : le numéro l'ouvre, sans débordement
    await page.locator("#mf-files button.mf-ep-n").first().click();
    await page.waitForSelector("#ad-dlg[open] #ad-body .ad-sec");
    if (await page.evaluate(() => { const d = document.querySelector("#ad-dlg"); return d.scrollWidth > d.clientWidth + 1; }))
      problems.push(`${tag} : le détail de l'analyse déborde en largeur`);
    await audit(page, `${tag}, détail de l'analyse`);
    await page.keyboard.press("Escape");
    await page.waitForSelector("#ad-dlg[open]", { state: "detached" });
    // Coin des tags : « + » ouvre le champ, un clic ailleurs dans la fiche le ferme
    if (await page.locator("#mf-tagplus").isVisible()) {
      await page.click("#mf-tagplus");
      await page.waitForSelector("#mf-tagadd:not([hidden])");
      await page.click("#mf-title");
      if (await page.locator("#mf-tagadd").isVisible()) problems.push(`${tag} : le champ d'ajout de tag ne se ferme pas au clic en dehors`);
    }
    await page.keyboard.press("Escape");
    await page.waitForSelector("#media:not([open])", { state: "attached" });

    await page.goto(BASE + "/?status=all&badges=1");  // panneau des badges de qualité à refaire
    await page.waitForSelector("#badges-panel:not([hidden])");
    await audit(page, `${tag}, badges à refaire`);

    await page.goto(BASE + "/");
    await menu("[data-tab=stats]");
    await page.waitForSelector("#st-rings .st-card");
    await page.waitForSelector("#st-bars .tb-row");
    await page.waitForSelector("#cov tbody tr");
    await audit(page, `${tag}, Statistiques`);
    await page.focus("#st-bars .tb-row:not([disabled])");  // filtre croisé posé au clavier
    await page.keyboard.press("Enter");
    await page.waitForSelector("#st-fbar:not([hidden]) .st-chip");
    await audit(page, `${tag}, Statistiques filtrées`);
    await page.reload();  // recharger garde la page affichée (retour du 24 décembre 2026 : retour à la Médiathèque)
    await page.waitForSelector("#st-rings .st-card");
    if (await page.evaluate(() => document.body.dataset.tab) !== "stats") problems.push(`${tag} : recharger quitte les Statistiques`);

    await page.goto(BASE + "/");
    await menu("[data-tab=settings]");  // Réglages › Tags (faux Radarr) : la liste, puis un renommage ouvert
    await page.waitForTimeout(200);
    await visible(page, "[data-go=set-tags]").click();
    await page.waitForSelector("#tags-body .tags-table");
    await audit(page, `${tag}, Tags`);
    await page.click('#tags-body button[aria-label$=" keep"].tg-btn');
    await page.waitForSelector("#tags-body .tg-ren input");
    await audit(page, `${tag}, Tags, renommer`);

    await page.goto(BASE + "/");
    await menu("[data-tab=history]");  // Journal global : la pose de tag en lot, dépliée
    await page.waitForSelector("#jg-list button.jg-t");
    await page.click("#jg-list button.jg-t");
    await page.waitForSelector("#jg-list .jg-more");
    await audit(page, `${tag}, Journal`);
    if (dev !== "ordinateur") {  // téléphone : feuille « Filtres » du Journal (type, par, période)
      await page.click("#jg-fb");
      await page.waitForSelector("#fl-dlg[open] #jg-days");
      await audit(page, `${tag}, Journal, filtres`);
      await page.keyboard.press("Escape");
      if (await page.locator(".jg-bar #jg-days").count() !== 1) throw new Error("listes du Journal non rendues à la fermeture des filtres");
    }

    // Filtre Tag de la Médiathèque (—, avec, sans), qui remplace la page Streaming
    await page.goto(BASE + "/?status=all&notag=keep");
    await page.waitForSelector('#fbar .fx[data-k="tag"]', { state: "attached" });
    if (dev !== "ordinateur") { await page.click("#filters-open"); await page.waitForSelector("body.sheet-open"); }
    await visible(page, '#fbar .fx[data-k="tag"] .fx-btn').click();
    await page.waitForSelector("#fx-tag .fx-tri");
    await audit(page, `${tag}, Filtre Tag`);
    // Accueil personnalisable : mode « Modifier », puis le panneau « Ajouter une tuile » ; une tuile se déplace au clavier
    await page.goto(BASE + "/");
    await page.waitForSelector("#tab-home .h-tile");
    await page.click("#home-act button");
    await page.waitForSelector("#home-groups .h-ed");
    await audit(page, `${tag}, Modifier l'accueil`);
    const first = await page.$eval("#home-groups .h-ed", (x) => x.dataset.id);
    await page.focus("#home-groups .h-ed .h-handle");
    await page.keyboard.press("ArrowDown");
    if (await page.$eval("#home-groups .h-ed", (x) => x.dataset.id) === first) throw new Error("tuile non déplacée au clavier");
    if (!(await page.textContent("#home-live"))) throw new Error("déplacement non annoncé");
    await page.locator("#home-add-btn:visible, .h-add-tile:visible").first().click();
    await page.waitForSelector("#home-add:not([hidden]) .ha-item");
    await audit(page, `${tag}, Ajouter une tuile`);
    await page.keyboard.press("Escape");
    await page.click("#home-cancel");  // Annuler : rien d'enregistré

    await page.goto(BASE + "/?tab=lot");  // revue des affiches en lot, sans analyse : la page vide
    await page.waitForSelector("#lr-empty:not([hidden])");
    await audit(page, `${tag}, Lot`);
    // Activité (File, Cartes, Calendrier en mois et en agenda, Manquants, Demandes), menu « ⋯ » du téléphone, Santé
    await page.goto(BASE + "/");
    await menu("[data-tab=activity]");
    await page.waitForSelector("#ac-body .ac-qr");
    await audit(page, `${tag}, Activité, File`);
    if (dev !== "ordinateur") {
      await page.locator("#ac-body .ac-qr .ac-more").first().click();
      await page.waitForSelector(".pop-menu [role=menuitem]");  // menu sous « ⋯ » (retour du 25 décembre 2026)
      await audit(page, `${tag}, Activité, actions`);
      await page.keyboard.press("Escape");
      await page.waitForSelector(".pop-menu", { state: "detached" });
      // Nettoyer et Pause seulement (« Ajouter un titre » retiré, 26 décembre 2026) : deux boutons, pas de « ⋯ »
      if (await page.locator("#ac-act .ac-ovb").count()) problems.push(`${tag} : « ⋯ » dans la File pour deux actions`);
      if (await page.locator('#ac-act button[aria-label="Ajouter un titre"], #ac-act button[aria-label="Add a title"]').count()) problems.push(`${tag} : « Ajouter un titre » encore dans la File`);
    } else {
      await page.locator("#ac-view button").nth(1).click();  // vue Cartes, ordinateur seulement
      await page.waitForSelector("#ac-body .ac-q.cards");
      await audit(page, `${tag}, Activité, File en cartes`);
      await page.locator("#ac-view button").nth(0).click();
    }
    await page.click('#ac-tabs [data-v="cal"]');
    await page.locator("#ac-filt .ac-cview button, #ac-kind .ac-cview button").nth(2).click();
    await page.waitForSelector("#ac-body .ac-month");
    await audit(page, `${tag}, Activité, Calendrier`);
    await page.locator("#ac-filt .ac-cview button, #ac-kind .ac-cview button").nth(0).click();
    await page.waitForSelector("#ac-body .ac-agenda, #ac-body .ac-empty");
    await audit(page, `${tag}, Activité, Agenda`);
    await menu("[data-tab=missing]");  // Médiathèque › Manquants (26 décembre 2026)
    await page.waitForSelector("#ac-body .ac-mtab, #ac-body .ac-mgrid, #ac-body .ac-empty");
    // Sans choix gardé : la grille (26 décembre 2026) ; la suite part du tableau
    const mgrid = await page.locator("#ac-body .ac-mgrid").count();
    if (await page.locator("#ac-body .ac-mtab").count()) problems.push(`${tag} : Manquants pas en grille par défaut`);
    if (mgrid) {
      await page.locator("#tab-activity .ac-kvsw button").nth(0).click();
      await page.waitForSelector("#ac-body .ac-mtab");
    }
    if (await page.locator("#ac-tabs").isVisible()) problems.push(`${tag} : onglets de l'Activité visibles dans Manquants`);
    if (dev === "ordinateur" && !(await page.locator("#ac-filt .seg, #ac-kind .seg").first().isVisible())) problems.push(`${tag} : Tout / Films / Séries absent des Manquants`);
    await audit(page, `${tag}, Médiathèque, Manquants`);
    if (dev === "ordinateur" && await page.locator("#ac-body .ac-mh button").count()) {  // tri sur les titres de colonne
      await page.locator("#ac-body .ac-mh button").first().click();
      await page.waitForSelector('#ac-body .ac-mh [aria-sort="ascending"]');
      await page.locator("#ac-body .ac-mh button").nth(2).click();  // Manquant : le plus d'abord
      await page.waitForSelector('#ac-body .ac-mh [aria-sort="descending"]');
      await page.evaluate(() => localStorage.removeItem("postero.acmsort"));
    }
    // Recherche manuelle d'une ligne des Manquants : la fenêtre « Sorties » (sans rien télécharger)
    const pick = page.locator('#ac-body .ac-m-x button[aria-label^="Recherche manuelle"], #ac-body .ac-m-x button[aria-label^="Manual search"]');
    if (!(await pick.count())) problems.push(`${tag} : pas de bouton de recherche manuelle dans les Manquants`);
    else {
      await pick.first().click();
      await page.waitForSelector("#ac-dlg[open] .rel-t, #ac-dlg[open] .muted");
      await page.waitForTimeout(400);
      await audit(page, `${tag}, Manquants, recherche manuelle`);
      await page.click("#ac-dlg-close");
    }
    // Fiche minimale d'un titre pas encore dans la Médiathèque, depuis son nom dans les Manquants
    const mini = page.locator("#ac-body button.ac-name");
    if (await mini.count()) {
      await mini.first().click();
      await page.waitForSelector("#media[open]");
      await page.waitForTimeout(300);
      await audit(page, `${tag}, fiche minimale`);
      if (dev === "ordinateur") {  // clic sur le fond : la fiche se ferme, la page reste (un seul retour en arrière)
        await page.mouse.click(5, 400);
        await page.waitForSelector("#media[open]", { state: "detached" });
        await page.waitForTimeout(300);
        if ((await page.evaluate(() => document.body.dataset.tab)) !== "missing") problems.push(`${tag} : fermer la fiche par le fond quitte les Manquants`);
      } else {
        await page.click("#mf-close");
        await page.waitForSelector("#media[open]", { state: "detached" });
      }
      // Puis la fiche d'un titre de la Médiathèque : sans le résumé ni l'historique du titre précédent (27 décembre 2026)
      await page.evaluate(() => openMedia("502"));
      await page.waitForSelector("#media[open] #mf-files:not([hidden]) .mf-srow");
      if (await page.locator("#mf-mini").isVisible()) problems.push(`${tag} : la fiche minimale reste sous la fiche suivante`);
      await page.keyboard.press("Escape");
      await page.waitForSelector("#media[open]", { state: "detached" });
    }
    // Manquants en tuiles : affiche, case, Chercher et Recherche manuelle sous l'affiche ; retour au tableau
    const mv = page.locator("#tab-activity .ac-kvsw button");
    if (await mv.count()) {
      await mv.nth(1).click();
      await page.waitForSelector("#ac-body .ac-mgrid .ac-mtile");
      await audit(page, `${tag}, Manquants, tuiles`);
      await mv.nth(0).click();
      await page.waitForSelector("#ac-body .ac-mtab");
    } else problems.push(`${tag} : affichage Tableau / Tuiles absent des Manquants`);
    await menu("[data-tab=activity]");
    await page.click('#ac-tabs [data-v="requests"]');
    await page.waitForSelector("#ac-body [data-req]");
    await audit(page, `${tag}, Activité, Demandes`);
    // Tri sur les titres de colonne (ordinateur), puis la vue Tuiles
    if (dev === "ordinateur") {
      await page.locator("#ac-body .ac-rqh button").first().click();
      await page.waitForSelector('#ac-body [aria-sort="ascending"]');
      await page.locator("#ac-view button").nth(1).click();
      await page.waitForSelector("#ac-body .ac-rtile");
      await audit(page, `${tag}, Activité, Demandes en tuiles`);
      await page.locator("#ac-view button").nth(0).click();
      await page.waitForSelector("#ac-body .ac-rqr");
    }
    // Filtres des demandes : demandé par, puis Tout effacer
    const nReq = await page.locator("#ac-body [data-req]").count();
    // (téléphone : dans la feuille « Filtres »)
    const fbar = dev !== "ordinateur" ? "#fl-body" : "#ac-filt";
    if (dev !== "ordinateur") { await page.click("#ac-fslot .fl-btn"); await page.waitForSelector("#fl-dlg[open]"); }
    // Par et État : listes à cocher (maquette du 26 décembre 2026)
    // (téléphone : Par et État dépliés dans la feuille, retour du 26 décembre 2026)
    if (dev === "ordinateur") await page.locator(`${fbar} .ac-fx[data-k="rby"] .fx-btn`).click();
    else if (await page.locator(`${fbar} .ac-fx.fx-flat`).count() !== 2) throw new Error("Par et État pas dépliés dans Filtres");
    await page.locator(`${fbar} .ac-fx[data-k="rby"] .fx-opt`, { hasText: "Léo" }).click();
    if (await page.locator(`${fbar} .ac-fx[data-k="rby"] .fx-pop:not([hidden])`).count() !== 1) throw new Error("liste « Par » refermée après un choix");
    if (await page.locator("#ac-body [data-req]").count() !== 1) throw new Error("filtre « demandé par » sans effet");
    await audit(page, `${tag}, Activité, Demandes filtrées`);
    await page.locator(`${fbar} .fx-reset`).click();
    if (await page.locator("#ac-body [data-req]").count() !== nReq) throw new Error("« Tout effacer » ne remet pas toutes les demandes");
    if (dev !== "ordinateur") await page.click("#fl-x");
    // Rechercher : Titres (par Seerr), fiche de découverte, Trackers (Prowlarr)
    await page.goto(BASE + "/");
    await menu("[data-tab=search]");
    await page.fill("#rq-in", "squid");
    await page.press("#rq-in", "Enter");
    await page.waitForSelector("#rq-body .rq-c");
    await audit(page, `${tag}, Rechercher, Titres`);
    // Un titre ouvre la fiche commune, comme partout (retour du 2 janvier 2027) ; « Demander » une série, la fenêtre des saisons
    await page.locator("#rq-body .rq-open").first().click();
    await page.waitForSelector("#media[open]");
    await page.waitForTimeout(300);
    if (await page.locator("#ac-dlg[open] .rq-dlg").count()) problems.push(`${tag} : Rechercher ouvre encore une fenêtre à part`);
    await audit(page, `${tag}, Rechercher, fiche`);
    await page.click("#mf-close");
    await page.waitForSelector("#media[open]", { state: "detached" });
    await page.locator("#rq-body .rq-c button.primary").first().click();
    await page.waitForSelector("#ac-dlg[open] .rq-dlg");
    await audit(page, `${tag}, Rechercher, Demander`);
    await page.click("#ac-dlg-close");
    await page.click('#rq-tabs [data-v="trackers"]');
    await page.fill("#rq-in", "squid game");
    await page.press("#rq-in", "Enter");
    await page.waitForSelector("#rq-body .rq-t tbody tr");
    await audit(page, `${tag}, Rechercher, Trackers`);
    // Collections (maquette 8) : la liste, une collection et ses titres, la fenêtre « Ajouter un titre » (sans écrire)
    await page.goto(BASE + "/");
    await menu("[data-tab=collections]");
    await page.waitForSelector("#cl-body .cl-open");
    await audit(page, `${tag}, Collections`);
    // Mêmes tuiles et mêmes pages que la Médiathèque (26 décembre 2026) : 75 collections, une page pleine, la page 2
    const cl = await page.evaluate(() => {
      const src = CL.data.items, out = [];
      for (let i = 0; i < 75; i++) out.push({ ...src[i % src.length], id: src[i % src.length].id, title: `${src[i % src.length].title} ${i}` });
      CL.data.items = out; clDraw();
      return { n: F.n, shown: document.querySelectorAll("#cl-list .cl-t").length, grid: !!document.querySelector("#cl-list .grid.cl-grid"),
        pages: document.querySelectorAll("#cl-pg-bot .pages button").length };
    });
    if (!cl.grid || cl.shown !== Math.min(75, cl.n) || !cl.pages) problems.push(`${tag} : Collections sans les tuiles ou les pages de la Médiathèque (${JSON.stringify(cl)})`);
    else {
      await audit(page, `${tag}, Collections, pages`);
      await page.locator("#cl-pg-bot .pages button").last().click();
      if (await page.evaluate(() => CL.page) !== 2) problems.push(`${tag} : Collections, la page suivante ne s'ouvre pas`);
    }
    await page.goto(BASE + "/");
    await menu("[data-tab=collections]");
    await page.waitForSelector("#cl-body .cl-open");
    await page.locator("#cl-body .cl-open").first().click();
    await page.waitForSelector("#cl-body .cl-x");
    await audit(page, `${tag}, Collection`);
    await page.click("#cl-body .cl-acts .primary");
    await page.waitForSelector("#ac-dlg[open] .cl-add label");
    await page.waitForTimeout(400);  // fin de l'ouverture de la fenêtre (fond assombri)
    await audit(page, `${tag}, Collection, ajouter`);
    await page.click("#ac-dlg-close");
    await page.goto(BASE + "/");
    await menu("[data-tab=health]");
    await page.waitForSelector("#hl-body :is(.hl-card, .hl-sec)");
    await audit(page, `${tag}, Santé`);
    for (const part of ["set-conn", "set-emby", "set-files", "set-models", "set-blocklist", "set-mcp", "account", "backups", "set-about"]) {
      await page.goto(BASE + "/");
      await menu("[data-tab=settings]");
      await page.waitForTimeout(200);
      await visible(page, `[data-go=${part}]`).click();
      await audit(page, `${tag}, Réglages ${part}`);
    }
    // Genres (maquette 3) : doublons probables, la confirmation d'une fusion (sans écrire), « Fusionner dans… »
    await page.goto(BASE + "/");
    await menu("[data-tab=settings]");
    await page.waitForTimeout(200);
    await visible(page, "[data-go=set-genres]").click();
    await page.waitForSelector("#gn-body .gn-c .primary");
    await audit(page, `${tag}, Réglages, Genres`);
    await page.locator("#gn-body .gn-c .primary").first().click();
    await page.waitForSelector("#ac-dlg[open] .gn-ul");
    await page.waitForTimeout(400);  // fin de l'ouverture de la fenêtre (fond assombri)
    await audit(page, `${tag}, Genres, fusion`);
    await page.click("#ac-dlg-close");
    await page.locator("#gn-body .gn-list button").first().click();
    await page.waitForSelector("#ac-dlg[open] .gn-pick input");
    await page.waitForTimeout(400);  // fin de l'ouverture de la fenêtre (fond assombri)
    await audit(page, `${tag}, Genres, fusionner dans`);
    await page.click("#ac-dlg-close");
    // Connexions : « Ajouter un service » (liste, recherche), puis le bloc d'un nouveau Sonarr
    await page.goto(BASE + "/");
    await menu("[data-tab=settings]");
    await page.waitForTimeout(200);
    await visible(page, "[data-go=set-conn]").click();
    await page.locator("#set-head-add:visible, #cx-add:visible").first().click();
    await page.waitForSelector("#cx-pick[open] [data-pick=sonarr]");
    await audit(page, `${tag}, Ajouter un service`);
    await page.click("#cx-pick [data-pick=sonarr]");
    await page.waitForSelector('.cx-row.on[data-k="new:sonarr"]');
    if ((await focused(page)).id !== "cxa-url") problems.push(`${tag} : nouveau Sonarr, le focus n'est pas sur l'adresse`);
    await audit(page, `${tag}, nouveau Sonarr`);
    await ctx.close();
  }
}
if (SETUP) {  // création du compte par le formulaire, comme une vraie première ouverture
  const page = await (await browser.newContext({ locale: "fr-FR" })).newPage();
  await page.goto(BASE + "/");
  await page.fill("#login-setup [name=user]", USER);
  await page.fill("#login-setup [name=password]", PW);
  await page.fill("#login-setup [name=confirm]", PW);
  await page.click("#login-setup button[type=submit]");
  await page.waitForURL(BASE + "/");
  const me = await (await page.request.get(BASE + "/api/me")).json();
  if (me.user !== USER || me.via !== "local") problems.push(`création du compte : session inattendue ${JSON.stringify(me)}`);
}
await browser.close();
if (problems.length) {
  console.error(problems.join("\n"));
  process.exit(1);
}
console.log(SETUP ? "Création du compte : aucun problème (2 appareils × 2 thèmes × 2 langues)."
  : "Accessibilité et clavier : aucun problème (2 appareils × 2 thèmes × 2 langues).");
