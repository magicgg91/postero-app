"""Client Fanart.tv (clé personnelle, facultative) : affiches de films, de séries et de saisons.

Une requête par titre, à l'ouverture de sa fiche ; la réponse est gardée 7 jours dans la base.
Films : par numéro TMDB ; séries et saisons : par numéro TVDB (lu dans Emby au scan)."""
import re

import httpx

from . import db, tls
from .errors import UserError
from .i18n import tr

API = "https://webservice.fanart.tv/v3"
# Adresse d'une image : https://assets.fanart.tv/fanart/movies/<id>/movieposter/<fichier>
URL_RE = re.compile(r"^https://assets\.fanart\.tv/fanart/(movies|tv)/\d+/[a-z]+/[A-Za-z0-9_.-]+\.(jpg|jpeg|png)$")
CACHE_DAYS = 7


class Fanart:
    def __init__(self, key: str, transport=None):
        if not key:
            raise UserError(tr("Clé API Fanart.tv non renseignée (Réglages > Sources d'affiches)"))
        self.key = key
        self.c = httpx.Client(verify=tls.CONTEXT, timeout=20, transport=transport, headers={"Accept": "application/json"})

    def ping(self) -> None:
        """Vérifie la clé (bouton « Tester les clés ») : une requête sur un film connu, sans cache."""
        r = self.c.get(f"{API}/movies/603", params={"api_key": self.key})
        if r.status_code in (401, 403):
            raise UserError(tr("Clé Fanart.tv refusée"))
        r.raise_for_status()

    def get(self, kind: str, ident: int, refresh: bool = False) -> tuple[dict, bool]:
        """Réponse de Fanart.tv pour un film (movies) ou une série (tv), et si elle vient du cache.
        Un titre inconnu de Fanart.tv (404) donne une réponse vide, gardée elle aussi."""
        key = f"fanart:{kind}:{ident}"
        if not refresh:
            hit = db.tpdb_cache_get(key, CACHE_DAYS * 86400)
            if hit is not None:
                return hit, True
        r = self.c.get(f"{API}/{kind}/{ident}", params={"api_key": self.key})
        if r.status_code == 404:
            data = {}
        else:
            if r.status_code in (401, 403):
                raise UserError(tr("Clé Fanart.tv refusée"))
            r.raise_for_status()
            data = r.json() if isinstance(r.json(), dict) else {}
        db.tpdb_cache_put(key, data)
        return data, False


def _lang(code: str) -> str:
    """Fanart.tv note « 00 » une affiche sans texte : c'est « null » dans l'ordre des langues."""
    code = (code or "").lower()
    return "null" if code in ("", "00") else code


def posters(data: dict, field: str, languages: str, season: int | None = None) -> list[dict]:
    """Affiches d'un champ de la réponse (movieposter, tvposter, seasonposter), dans l'ordre des langues
    puis par nombre de « j'aime ». Pour une saison : celles de ce numéro (et celles marquées « all »)."""
    rank = {c: i for i, c in enumerate(languages.split(","))}
    out = []
    for p in data.get(field) or []:
        url = p.get("url") or ""
        if not URL_RE.match(url):
            continue
        if season is not None and str(p.get("season")) not in (str(season), "all"):
            continue
        lang = _lang(p.get("lang"))
        try:
            likes = int(p.get("likes") or 0)
        except ValueError:
            likes = 0
        out.append({"url": url, "thumb": url.replace("/fanart/", "/preview/", 1), "lang": lang, "likes": likes,
                    "known": lang in rank, "_r": rank.get(lang, len(rank))})
    out.sort(key=lambda p: (p["_r"], -p["likes"]))
    for p in out:
        del p["_r"]
    return out


def fetch_image(url: str, transport=None) -> bytes:
    if not URL_RE.match(url):
        raise UserError(tr("Référence Fanart.tv invalide"))
    r = httpx.get(url, verify=tls.CONTEXT, timeout=60, transport=transport)
    r.raise_for_status()
    return r.content
