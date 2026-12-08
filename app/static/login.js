// Page de connexion : affiche le mot de passe et/ou le bouton OIDC selon la configuration du serveur.
(async () => {
  const q = new URLSearchParams(location.search);
  const next = q.get("next") || "/";
  const $ = (s) => document.querySelector(s);
  if (q.get("error")) { $("#login-error").textContent = q.get("error"); $("#login-error").hidden = false; }
  const m = await (await fetch("/auth/methods")).json();
  if (!m.enabled) { location.replace("/"); return; }
  if (m.password) {
    $("#login-pw").hidden = false;
    $("#login-pw [name=next]").value = next;
    if (m.oidc) $("#login-pw button").classList.remove("primary");  // le bouton du fournisseur est le principal
    else $("#login-pw [name=password]").focus();
  }
  if (m.oidc) {
    const a = $("#login-oidc");
    a.hidden = false;
    a.href = "/auth/oidc?" + new URLSearchParams({ next });
    a.querySelector("b").textContent = m.oidc_name;
  }
  $("#login-or").hidden = !(m.password && m.oidc);
})();
