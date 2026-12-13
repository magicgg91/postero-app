// Parcours de bout en bout avec axe-core : grille, fiche, Lot et chaque partie des Réglages, sur ordinateur et sur
// iPhone 16, en thème clair et sombre. Échoue sur toute violation WCAG 2.2 AA (et bonne pratique grave), sur une
// erreur de la console, ou si le clavier perd le focus (lien d'évitement, ouverture et fermeture de la fiche).
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { chromium, devices } from "playwright";

const require = createRequire(import.meta.url);
const AXE = readFileSync(require.resolve("axe-core/axe.min.js"), "utf8");
const BASE = process.env.BASE || "http://127.0.0.1:8100";
const problems = [];

async function audit(page, name) {
  await page.waitForTimeout(500);
  await page.addScriptTag({ content: AXE });
  const r = await page.evaluate(() => axe.run(document, {
    runOnly: { type: "tag", values: ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa", "best-practice"] } }));
  for (const v of r.violations) {
    const wcag = v.tags.some((t) => t.startsWith("wcag"));
    if (wcag || ["serious", "critical"].includes(v.impact))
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
for (const theme of ["light", "dark"]) {
  for (const [dev, opts] of [["ordinateur", { viewport: { width: 1366, height: 900 } }], ["iPhone 16", devices["iPhone 16"]]]) {
    // bypassCSP : seulement pour injecter axe-core dans la page (la CSP de Postero refuse tout script en ligne).
    const ctx = await browser.newContext({ ...opts, colorScheme: theme, bypassCSP: true });
    const page = await ctx.newPage();
    const tag = `${dev}, ${theme}`;
    page.on("console", (m) => { if (m.type() === "error") problems.push(`${tag} : console : ${m.text()}`); });
    page.on("pageerror", (e) => problems.push(`${tag} : erreur JS : ${e.message}`));

    await page.goto(BASE + "/");
    await page.waitForSelector("#grid .tile:not(.skel)");
    await audit(page, `${tag}, grille`);

    if (dev === "ordinateur") {  // clavier seul : évitement, fiche, retour à la vignette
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

    await page.goto(BASE + "/?status=all&badges=1");  // panneau des badges de qualité à refaire
    await page.waitForSelector("#badges-panel:not([hidden])");
    await audit(page, `${tag}, badges à refaire`);

    await page.goto(BASE + "/");
    await visible(page, "[data-tab=lot]").click();
    await audit(page, `${tag}, Lot`);
    for (const part of ["set-emby", "set-sources", "set-look", "set-models", "backups", "set-about"]) {
      await page.goto(BASE + "/");
      await visible(page, "[data-tab=settings]").click();
      await page.waitForTimeout(200);
      await visible(page, `[data-go=${part}]`).click();
      await audit(page, `${tag}, Réglages ${part}`);
    }
    await ctx.close();
  }
}
await browser.close();
if (problems.length) {
  console.error(problems.join("\n"));
  process.exit(1);
}
console.log("Accessibilité et clavier : aucun problème (2 appareils × 2 thèmes).");
