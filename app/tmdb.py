"""Client TMDB : recherche et liste des affiches (clé v3 ou jeton v4 détecté automatiquement)."""
import re

import httpx

from . import tls
from .errors import UserError
from .i18n import tr

API = "https://api.themoviedb.org/3"
IMG = "https://image.tmdb.org/t/p/"
PATH_RE = re.compile(r"^/[A-Za-z0-9_.-]+$")


class Tmdb:
    def __init__(self, key: str, transport=None):
        if not key:
            raise UserError(tr("Clé API TMDB non renseignée"))
        headers, self.params = {}, {}
        if key.startswith("eyJ"):  # jeton v4 (JWT)
            headers["Authorization"] = f"Bearer {key}"
        else:
            self.params["api_key"] = key
        self.c = httpx.Client(verify=tls.CONTEXT, headers=headers, timeout=20, transport=transport)

    def _get(self, path: str, **params):
        r = self.c.get(API + path, params={**self.params, **params})
        r.raise_for_status()
        return r.json()

    def ping(self) -> bool:
        self._get("/configuration")
        return True

    def search(self, kind: str, query: str, year: int | None = None) -> list[dict]:
        params = {"query": query, "language": "fr-FR"}
        if year:
            params["year" if kind == "movie" else "first_air_date_year"] = year
        return self._get(f"/search/{kind}", **params).get("results", [])

    def watch_providers(self, kind: str, tmdb_id: int) -> dict:
        """Offres de streaming d'un film ou d'une série, par pays (données JustWatch)."""
        return self._get(f"/{kind}/{int(tmdb_id)}/watch/providers")

    def provider_list(self, country: str) -> list[dict]:
        """Plateformes connues de TMDB dans un pays, films et séries : numéro, nom, logo, rang d'affichage."""
        out: dict[int, dict] = {}
        for kind in ("movie", "tv"):
            for r in self._get(f"/watch/providers/{kind}", watch_region=country, language="fr-FR").get("results") or []:
                if r.get("provider_id") and r.get("provider_name"):
                    prio = (r.get("display_priorities") or {}).get(country, r.get("display_priority"))
                    out.setdefault(int(r["provider_id"]), {"id": int(r["provider_id"]), "name": r["provider_name"],
                                                           "logo": r.get("logo_path") or "", "prio": prio})
        return list(out.values())

    def details(self, kind: str, tmdb_id: int) -> dict:
        """Nom et année d'un numéro TMDB (film, série ou saga), en français."""
        return brief(self._get(f"/{kind}/{int(tmdb_id)}", language="fr-FR"))

    def collection_parts(self, tmdb_id: int) -> list[dict]:
        """Films d'une saga TMDB (page Collections : ceux qui manquent à la médiathèque)."""
        return self._get(f"/collection/{int(tmdb_id)}", language="fr-FR").get("parts") or []

    def images(self, kind: str, tmdb_id: int, season: int | None = None, languages: str = "null,fr,en") -> dict:
        """Réponse brute de TMDB : affiches, et logos pour un film ou une série (pas pour une saison).
        kind « collection » : affiches d'une saga TMDB (collection Emby)."""
        path = f"/{kind}/{tmdb_id}/images"
        if kind == "tv" and season is not None:
            path = f"/tv/{tmdb_id}/season/{season}/images"
        return self._get(path, include_image_language=languages)

    def posters(self, kind: str, tmdb_id: int, season: int | None = None, languages: str = "null,fr,en",
                min_width: int = 0, sort: str = "rating") -> list[dict]:
        return posters_from(self.images(kind, tmdb_id, season, languages), languages, min_width, sort)


def brief(r: dict) -> dict:
    """Résumé d'un résultat TMDB (recherche ou fiche) : numéro, nom, nom d'origine, année, vignette, résumé."""
    date = r.get("release_date") or r.get("first_air_date") or ""
    year = int(date[:4]) if date[:4].isdigit() else None
    poster = r.get("poster_path") or ""
    return {"id": r.get("id"), "title": r.get("title") or r.get("name") or "",
            "original": r.get("original_title") or r.get("original_name") or "", "year": year,
            "thumb": f"{IMG}w92{poster}" if PATH_RE.match(poster) else "",
            "overview": (r.get("overview") or "")[:300]}


def _rank(languages: str) -> dict[str, int]:
    return {code: i for i, code in enumerate(languages.split(","))}


def logos_from(data: dict, languages: str = "null,fr,en") -> list[dict]:
    """Logos PNG (détourés) d'une réponse /images, dans l'ordre des langues puis par note. Les SVG sont écartés."""
    rank = _rank(languages)
    out = []
    for p in data.get("logos", []):
        fp = p.get("file_path", "")
        if not PATH_RE.match(fp) or not fp.lower().endswith(".png"):
            continue
        out.append({"file_path": fp, "lang": p.get("iso_639_1") or "sans texte", "code": p.get("iso_639_1") or "null",
                    "width": p.get("width"), "height": p.get("height"), "votes": p.get("vote_average", 0),
                    "thumb": f"{IMG}w300{fp}"})
    out.sort(key=lambda x: (rank.get(x["code"], len(rank)), -(x["votes"] or 0), -(x["width"] or 0)))
    for x in out:
        x.pop("code")
    return out


def posters_from(data: dict, languages: str = "null,fr,en", min_width: int = 0, sort: str = "rating") -> list[dict]:
    """Affiches des langues demandées, rangées dans l'ordre de `languages` (« null » : sans texte), puis selon
    `sort` dans chaque langue : note (rating), nombre de votes (votes) ou taille (size) ; ressemblance (similar) :
    rangées par note ici, puis reclassées d'après similar.py par la fiche ou le lot.
    Les affiches de moins de `min_width` px de large sont marquées `small` (masquées par défaut dans la fiche)."""
    out = []
    for p in data.get("posters", []):
        fp = p.get("file_path", "")
        if not PATH_RE.match(fp):
            continue
        width = p.get("width") or 0
        out.append(
            {
                "file_path": fp,
                "lang": p.get("iso_639_1") or "sans texte",
                "code": p.get("iso_639_1") or "null",
                "width": p.get("width"),
                "height": p.get("height"),
                "votes": p.get("vote_average", 0),
                "vote_count": p.get("vote_count", 0),
                "small": bool(min_width) and width < min_width,
                "thumb": f"{IMG}w342{fp}",
                "url": f"{IMG}original{fp}",
            }
        )
    rank = _rank(languages)
    keys = {
        "rating": lambda x: (-(x["votes"] or 0), -(x["vote_count"] or 0), -(x["width"] or 0)),
        "votes": lambda x: (-(x["vote_count"] or 0), -(x["votes"] or 0), -(x["width"] or 0)),
        "size": lambda x: (-(x["width"] or 0), -(x["votes"] or 0)),
    }
    by = keys.get(sort, keys["rating"])
    out.sort(key=lambda x: (rank.get(x["code"], len(rank)), *by(x)))
    for x in out:
        x.pop("code")
    return out
