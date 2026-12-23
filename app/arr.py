"""Clients Radarr et Sonarr (API v3) : état, tags, films ou séries, création d'un tag, tags en lot. Et Seerr (API v1) :
offres de streaming d'un titre, seconde source après TMDB.

Radarr range les films, Sonarr les séries ; les deux ont la même API pour les tags. La clé part dans l'en-tête
X-Api-Key (Seerr aussi), jamais dans l'adresse (elle finirait dans les journaux d'un proxy)."""
import httpx

from .errors import UserError
from .i18n import tr

SERVICES = {"radarr": "Radarr", "sonarr": "Sonarr"}
NAMES = {**SERVICES, "seerr": "Seerr"}
PORTS = {"radarr": 7878, "sonarr": 8989, "seerr": 5055}  # ports par défaut, pour les messages d'erreur
# Chemin des titres et nom de leur liste dans l'éditeur en lot, par service.
_MEDIA = {"radarr": ("movie", "movieIds"), "sonarr": ("series", "seriesIds")}


class Arr:
    def __init__(self, kind: str, url: str, key: str, transport=None, name: str = ""):
        if kind not in NAMES:
            raise ValueError(kind)
        name = name or NAMES[kind]  # nom de l'instance (« Sonarr 4K »), dans les messages
        if not url or not key:
            raise UserError(tr("{name} n'est pas configuré", name=name))
        if not url.lower().startswith(("http://", "https://")):
            raise UserError(tr("Adresse de {name} invalide (http:// ou https://)", name=name))
        self.kind, self.name = kind, name
        self.api = "/api/v1" if kind == "seerr" else "/api/v3"
        self.url = url.rstrip("/")
        self.c = httpx.Client(headers={"X-Api-Key": key.strip()}, timeout=30, transport=transport)

    def _req(self, method: str, path: str, **kw):
        """Requête à l'API. Une redirection sur la même machine (http vers https, sous-dossier ajouté) est suivie,
        la clé avec elle ; vers une autre machine (page de connexion d'un proxy), jamais : la clé n'y part pas, et
        le message dit où le service renvoie."""
        url = httpx.URL(f"{self.url}{self.api}{path}")
        for _ in range(5):
            r = self.c.request(method, url, **kw)
            if not r.is_redirect:
                break
            nxt = url.join(r.headers.get("location", ""))
            same = nxt.host == url.host and (nxt.scheme == url.scheme or (url.scheme, nxt.scheme) == ("http", "https"))
            if not same or (method != "GET" and r.status_code in (301, 302, 303)):
                where = f"{nxt.host}{nxt.path}" if nxt.host != url.host else nxt.path
                raise UserError(tr("{name} renvoie vers {where} : proxy avec page de connexion ? Essayez son adresse "
                                   "interne (ex. http://192.168.1.10:{port})", name=self.name, where=where,
                                   port=PORTS[self.kind]))
            if nxt.path.endswith(f"{self.api}{path}"):  # adresse de base corrigée (https, sous-dossier) : gardée
                self.url = str(nxt.copy_with(path=nxt.path[: -len(f"{self.api}{path}")], query=None)).rstrip("/")
            url = nxt
        else:
            raise UserError(tr("{name} renvoie vers une autre page : adresse à vérifier (sous-dossier, proxy avec connexion)", name=self.name))
        if r.status_code == 401:
            raise UserError(tr("Clé API de {name} refusée", name=self.name))
        r.raise_for_status()
        if not r.content:
            return None
        try:
            return r.json()
        except ValueError:  # page HTML : ce n'est pas l'API (adresse d'un autre service, sous-dossier oublié)
            raise UserError(tr("{name} ne répond pas comme une API ({where}) : adresse à vérifier", name=self.name,
                               where=r.url.path)) from None

    def ping(self) -> dict:
        """Nom et version du service (vérifie aussi que l'adresse est bien celle d'un Radarr ou d'un Sonarr)."""
        s = self._req("GET", "/system/status")
        app = NAMES[self.kind]
        if not isinstance(s, dict) or app.lower() not in str(s.get("appName", app)).lower():
            raise UserError(tr("Ce service n'est pas un {name}", name=app))
        return {"name": s.get("appName") or app, "version": s.get("version") or ""}

    def tags(self) -> dict[int, str]:
        return {int(t["id"]): str(t["label"]) for t in self._req("GET", "/tag") or []}

    def media(self) -> list[dict]:
        """Films (Radarr) ou séries (Sonarr) : numéro, titre, année, numéros TMDB et TVDB, tags, taille sur
        le disque, dossier et adresse de la page du titre dans le service."""
        path, _ = _MEDIA[self.kind]
        out = []
        for m in self._req("GET", "/" + path) or []:
            size = m.get("sizeOnDisk")
            if size is None:  # Sonarr : la taille est dans les statistiques
                size = (m.get("statistics") or {}).get("sizeOnDisk")
            slug = m.get("titleSlug") or ""
            out.append({"id": int(m["id"]), "title": m.get("title") or "", "year": m.get("year") or None,
                        "tmdb": m.get("tmdbId") or None, "tvdb": m.get("tvdbId") or None,
                        "tags": [int(t) for t in m.get("tags") or []], "size": int(size or 0),
                        "path": m.get("path") or "", "slug": slug})
        return out

    def page(self, slug: str) -> str:
        """Adresse de la page d'un titre dans l'interface du service."""
        return f"{self.url}/{_MEDIA[self.kind][0]}/{slug}" if slug else self.url

    def create_tag(self, label: str) -> int:
        """Numéro du tag, créé s'il n'existe pas encore (Radarr et Sonarr veulent des minuscules)."""
        label = label.strip().lower()
        for i, name in self.tags().items():
            if name == label:
                return i
        return int(self._req("POST", "/tag", json={"label": label})["id"])

    def rename_tag(self, tag_id: int, label: str) -> None:
        self._req("PUT", f"/tag/{int(tag_id)}", json={"id": int(tag_id), "label": label})

    def delete_tag(self, tag_id: int) -> None:
        """Supprime un tag. Le service refuse un tag encore utilisé ailleurs (indexeur, profil, liste…) : dit tel quel."""
        try:
            self._req("DELETE", f"/tag/{int(tag_id)}")
        except httpx.HTTPStatusError as e:
            if e.response.status_code in (400, 409):
                raise UserError(tr("{name} refuse de supprimer ce tag : il sert encore ailleurs (indexeur, profil, liste…)",
                                   name=self.name)) from None
            raise

    def delete_media(self, arr_id: int) -> None:
        """Supprime un film (Radarr) ou une série (Sonarr) : le titre, ses fichiers, et une exclusion pour qu'il ne
        revienne pas par une liste d'import (choix de Guillaume du 22 décembre 2026)."""
        if self.kind == "radarr":
            self._req("DELETE", f"/movie/{int(arr_id)}", params={"deleteFiles": "true", "addImportExclusion": "true"})
        else:
            self._req("DELETE", f"/series/{int(arr_id)}", params={"deleteFiles": "true", "addImportListExclusion": "true"})

    def seasons(self, arr_id: int) -> list[dict]:
        """Saisons d'une série (Sonarr) : numéro et taille sur le disque (les spéciaux, saison 0, compris)."""
        s = self._req("GET", f"/series/{int(arr_id)}") or {}
        return sorted(({"season": int(x["seasonNumber"]), "size": int((x.get("statistics") or {}).get("sizeOnDisk") or 0)}
                       for x in s.get("seasons") or [] if "seasonNumber" in x), key=lambda x: x["season"])

    def delete_seasons(self, arr_id: int, numbers: list[int]) -> int:
        """Efface les fichiers de saisons d'une série (Sonarr) et cesse de les suivre, pour qu'elles ne soient pas
        téléchargées à nouveau. Renvoie la taille effacée."""
        want = {int(n) for n in numbers}
        s = self._req("GET", f"/series/{int(arr_id)}") or {}
        changed = False
        for x in s.get("seasons") or []:
            if x.get("seasonNumber") in want and x.get("monitored"):
                x["monitored"], changed = False, True
        if changed:
            self._req("PUT", f"/series/{int(arr_id)}", json=s)
        files = [f for f in self._req("GET", "/episodefile", params={"seriesId": int(arr_id)}) or []
                 if f.get("seasonNumber") in want]
        if files:
            self._req("DELETE", "/episodefile/bulk", json={"episodeFileIds": [int(f["id"]) for f in files]})
        return sum(int(f.get("size") or 0) for f in files)

    def edit_tags(self, ids: list[int], tag_ids: list[int], add: bool) -> None:
        """Ajoute ou retire des tags sur des titres, en une requête (éditeur en lot du service)."""
        if not ids or not tag_ids:
            return
        path, field = _MEDIA[self.kind]
        self._req("PUT", f"/{path}/editor", json={field: ids, "tags": tag_ids, "applyTags": "add" if add else "remove"})


class Seerr(Arr):
    """Seerr (Overseerr, Jellyseerr) : la fiche d'un film ou d'une série donne ses offres de streaming par pays,
    lues chez TMDB par Seerr. Sert quand Postero n'a pas de clé TMDB, ou quand TMDB ne répond pas."""

    def __init__(self, url: str, key: str, transport=None):
        super().__init__("seerr", url, key, transport)

    def ping(self) -> dict:
        """Version (page publique /status), puis clé vérifiée sur /auth/me (refusée : 401 ou 403)."""
        s = self._req("GET", "/status")
        if not isinstance(s, dict) or "version" not in s or "commitTag" not in s:
            raise UserError(tr("Ce service n'est pas un {name}", name=self.name))
        try:
            me = self._req("GET", "/auth/me")
        except httpx.HTTPStatusError as e:
            if e.response.status_code == 403:
                raise UserError(tr("Clé API de {name} refusée", name=self.name)) from None
            raise
        if not isinstance(me, dict) or "id" not in me:
            raise UserError(tr("Clé API de {name} refusée", name=self.name))
        return {"name": self.name, "version": str(s.get("version") or "")}

    def forget_media(self, kind: str, tmdb_id: int) -> bool:
        """Retire un titre de Seerr avec ses demandes (kind : movie ou tv) : il pourra être demandé à nouveau.
        False : Seerr ne le connaît pas."""
        try:
            d = self._req("GET", f"/{'movie' if kind == 'movie' else 'tv'}/{int(tmdb_id)}") or {}
        except httpx.HTTPStatusError as e:
            if e.response.status_code == 404:
                return False
            raise
        mid = (d.get("mediaInfo") or {}).get("id")
        if not mid:
            return False
        self._req("DELETE", f"/media/{int(mid)}")
        return True

    def watch_providers(self, kind: str, tmdb_id: int) -> dict:
        """Offres d'un titre (kind : movie ou tv), au format de TMDB : {"results": {"FR": {"flatrate": [...]}}}."""
        d = self._req("GET", f"/{'movie' if kind == 'movie' else 'tv'}/{int(tmdb_id)}") or {}
        out = {}
        for w in d.get("watchProviders") or []:
            country = str(w.get("iso_3166_1") or "").upper()
            if country:
                out[country] = {"flatrate": [{"provider_name": p.get("name") or ""} for p in w.get("flatrate") or []]}
        return {"results": out}
