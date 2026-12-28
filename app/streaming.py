"""Disponibilité en streaming d'après TMDB (offres « abonnement » de JustWatch, par pays), ou Seerr quand TMDB n'est pas
branché ou ne répond pas (Seerr relit les mêmes données chez TMDB) : plateformes connues, lecture des offres d'un
titre, gardée quelques jours.

Une plateforme se reconnaît au nom de l'offre chez TMDB (« Netflix », « Netflix Standard with Ads »…) : les
numéros changent quand une plateforme lance une formule, les noms gardent la marque."""
import re

from . import db

# Plateformes proposées dans Réglages > Streaming : nom affiché et motif du nom de l'offre chez TMDB.
PLATFORMS = {
    "netflix": ("Netflix", r"^netflix\b"),
    "prime": ("Prime Video", r"^amazon prime video\b"),
    "disney": ("Disney+", r"^disney plus\b|^disney\+"),
    "apple": ("Apple TV+", r"^apple tv(\+| plus)?$"),
    "canal": ("Canal+", r"^canal\+|^canal plus\b"),
    "paramount": ("Paramount+", r"^paramount\+|^paramount plus\b"),
    "max": ("Max", r"^(hbo )?max$"),
}
CACHE_DAYS = 3  # une offre lue est gardée 3 jours : un scan quotidien relit un tiers des titres
# Autres plateformes (carte du 28 décembre 2026) : toutes celles que TMDB connaît pour le pays, choisies dans Réglages ›
# Streaming ; clé « p » suivie de leur numéro TMDB, nom gardé dans streaming_extra, reconnues au début du nom de l'offre.
EXTRA_KEY = re.compile(r"p\d{1,7}")
CATALOG_DAYS = 7  # liste des plateformes d'un pays, relue chaque semaine


def _extra_pattern(name: str) -> str:
    return "^" + re.escape(name.strip().lower()) + r"(?![a-z0-9])"


def platforms(cfg: dict | None = None) -> dict[str, tuple[str, str]]:
    """Les 7 plateformes de départ, puis celles ajoutées dans Réglages › Streaming : clé -> (nom, motif)."""
    if cfg is None:
        from . import config  # import tardif : config importe ce module
        cfg = config.load()
    extra = cfg.get("streaming_extra") or {}
    return {**PLATFORMS, **{k: (n, _extra_pattern(n)) for k, n in extra.items() if k not in PLATFORMS and n}}


def platforms_of(names, plats: dict | None = None) -> set[str]:
    """Plateformes connues parmi des noms d'offres TMDB (plats : celles de platforms(), lues une fois par l'appelant)."""
    plats = platforms() if plats is None else plats
    out = set()
    for n in names:
        n = str(n).strip().lower()
        for k, (_label, pattern) in plats.items():
            if re.search(pattern, n):
                out.add(k)
    return out


def catalog(sources, country: str) -> dict:
    """Plateformes que TMDB connaît pour un pays (films et séries), d'après la première source qui répond (TMDB, puis
    Seerr), gardées CATALOG_DAYS jours : les 7 de départ sous leur clé, les autres sous « p » et leur numéro."""
    key = f"providers:{country}"
    rows = db.stream_get(key, CATALOG_DAYS * 86400)
    src_name = ""
    if rows is None:
        for name, src in sources:
            try:
                rows = src.provider_list(country)
                src_name = name
                break
            except Exception:  # réseau, clé : source suivante ; rien n'est gardé si aucune ne répond
                continue
        if rows is not None:
            db.stream_put(key, rows)
    seen: dict[str, dict] = {}
    for r in sorted(rows or [], key=lambda r: (r.get("prio") or 999, r.get("name") or "")):
        name = str(r.get("name") or "").strip()
        if not name or not r.get("id"):
            continue
        k = next(iter(platforms_of([name], PLATFORMS)), None) or f"p{int(r['id'])}"
        if k not in seen:
            seen[k] = {"key": k, "name": PLATFORMS[k][0] if k in PLATFORMS else name, "logo": r.get("logo") or ""}
    for k, (label, _p) in PLATFORMS.items():  # les 7 de départ toujours là
        seen.setdefault(k, {"key": k, "name": label, "logo": ""})
    return {"items": list(seen.values()), "read": rows is not None, "source": src_name}


def offers(sources, kind: str, tmdb_id: int, country: str) -> list[str] | None:
    """Noms des offres par abonnement (avec ou sans publicité) d'un titre dans un pays, d'après la première source
    qui répond (TMDB, puis Seerr) ; gardés CACHE_DAYS jours. sources : clients ayant watch_providers(kind, id),
    ou un seul. kind : movie ou tv. None si aucune source ne répond."""
    key = f"{kind}:{int(tmdb_id)}:{country}"
    hit = db.stream_get(key, CACHE_DAYS * 86400)
    if hit is not None:
        return hit
    r = None
    for src in sources if isinstance(sources, list | tuple) else [sources]:
        try:
            r = src.watch_providers(kind, tmdb_id)
            break
        except Exception:  # réseau, clé, titre inconnu : source suivante ; rien n'est gardé si aucune ne répond
            continue
    if r is None:
        return None
    here = (r.get("results") or {}).get(country) or {}
    names = sorted({p.get("provider_name", "") for k in ("flatrate", "ads") for p in here.get(k) or []} - {""})
    db.stream_put(key, names)
    return names
