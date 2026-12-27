// @ts-check
// Page de connexion : création du compte administrateur au premier démarrage, sinon compte local et/ou bouton OIDC,
// selon la configuration du serveur.
(async () => {
  // Textes anglais envoyés avec la page (voir app/i18n.py) ; le texte français sert de clé.
  /** @type {Record<string, string>} */
  let I18N = {};
  try { I18N = JSON.parse(document.getElementById("i18n")?.textContent || "{}"); } catch (_) { /* français */ }
  /** @param {string} s */
  const L = (s) => I18N[s] ?? s;
  const q = new URLSearchParams(location.search);
  const next = q.get("next") || "/";
  /** @type {(s: string) => any} */
  const $ = (s) => document.querySelector(s);
  const m = await (await fetch("/auth/methods")).json();
  if (m.error) { $("#login-error").textContent = m.error; $("#login-error").hidden = false; }
  // Après une erreur : le nom tapé revient, les champs sont marqués et reliés au message (audit A11Y-17)
  /** @param {HTMLFormElement} f */
  const marked = (f) => {
    if (!m.error || !m.user) return;  // erreur venue d'ailleurs (OIDC, réglage) : champs non marqués
    f.querySelectorAll("input:not([type=hidden])").forEach((i) => { i.setAttribute("aria-invalid", "true"); i.setAttribute("aria-describedby", ["login-error", i.getAttribute("aria-describedby")].filter(Boolean).join(" ")); });
    f.querySelector("[name=user]").value = m.user;
    f.querySelector("[name=password]").focus();
  };
  if (m.setup) {
    document.title = L("Bienvenue · Postero");
    $("#login-welcome").hidden = false;
    $("#login-sub").textContent = L("Créez le compte administrateur. Il protège Postero, qui peut écrire dans la médiathèque.");
    const f = $("#login-setup");
    f.hidden = false;
    f.querySelector("[name=next]").value = next;
    const pw = f.querySelector("[name=password]"), confirm = f.querySelector("[name=confirm]");
    const same = () => confirm.setCustomValidity(confirm.value && confirm.value !== pw.value ? L("Les deux mots de passe sont différents") : "");
    pw.addEventListener("input", same);
    confirm.addEventListener("input", same);
    f.querySelector("[name=user]").focus();
    marked(f);
    return;
  }
  if (m.password) {
    $("#login-pw").hidden = false;
    $("#login-pw [name=next]").value = next;
    if (m.oidc) $("#login-pw button").classList.remove("primary");  // le bouton du fournisseur est le principal
    else $("#login-pw [name=user]").focus();
    marked($("#login-pw"));
  }
  if (m.oidc) {
    const a = $("#login-oidc");
    a.hidden = false;
    a.href = "/auth/oidc?" + new URLSearchParams({ next });
    a.querySelector("b").textContent = m.oidc_name;
  }
  $("#login-or").hidden = !(m.password && m.oidc);
})();

// iPhone : ni zoom au pincement ni au double toucher (demandes du 24 décembre 2026), comme dans l'application.
for (const t of ["gesturestart", "gesturechange"]) document.addEventListener(t, (e) => e.preventDefault(), { passive: false });
document.addEventListener("touchmove", (e) => { if (e.touches.length > 1) e.preventDefault(); }, { passive: false });
