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


def platforms_of(names) -> set[str]:
    """Plateformes connues parmi des noms d'offres TMDB."""
    out = set()
    for n in names:
        n = str(n).strip().lower()
        for k, (_label, pattern) in PLATFORMS.items():
            if re.search(pattern, n):
                out.add(k)
    return out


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
