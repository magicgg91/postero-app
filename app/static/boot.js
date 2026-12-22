// @ts-check
// Réglages de cet appareil posés avant l'affichage, pour éviter un éclair : mode clair ou sombre et taille des
// vignettes. Fichier à part (et non dans la page) : la politique de sécurité
// du contenu (CSP) n'autorise que les scripts servis par Postero.
try {
  const r = document.documentElement, t = localStorage.getItem("postero.theme");
  if (t === "light" || t === "dark") r.dataset.theme = t;
  const v = localStorage.getItem("postero.tiles");
  if (v === "s" || v === "m" || v === "l") r.dataset.tiles = v;
} catch (e) { /* stockage local indisponible : réglages par défaut */ }
