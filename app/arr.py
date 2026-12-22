"""Clients Radarr et Sonarr (API v3) : état, tags, films ou séries, création d'un tag, tags en lot.

Radarr range les films, Sonarr les séries ; les deux ont la même API pour les tags. La clé part dans l'en-tête
X-Api-Key, jamais dans l'adresse (elle finirait dans les journaux d'un proxy)."""
import httpx

from .errors import UserError
from .i18n import tr

SERVICES = {"radarr": "Radarr", "sonarr": "Sonarr"}
# Chemin des titres et nom de leur liste dans l'éditeur en lot, par service.
_MEDIA = {"radarr": ("movie", "movieIds"), "sonarr": ("series", "seriesIds")}


class Arr:
    def __init__(self, kind: str, url: str, key: str, transport=None):
        if kind not in SERVICES:
            raise ValueError(kind)
        if not url or not key:
            raise UserError(tr("{name} n'est pas configuré", name=SERVICES[kind]))
        if not url.lower().startswith(("http://", "https://")):
            raise UserError(tr("Adresse de {name} invalide (http:// ou https://)", name=SERVICES[kind]))
        self.kind, self.name = kind, SERVICES[kind]
        self.url = url.rstrip("/")
        self.c = httpx.Client(headers={"X-Api-Key": key.strip()}, timeout=30, transport=transport)

    def _req(self, method: str, path: str, **kw):
        """Requête à l'API. Une redirection sur la même machine (http vers https, sous-dossier ajouté) est suivie,
        la clé avec elle ; vers une autre machine (page de connexion d'un proxy), jamais : la clé n'y part pas, et
        le message dit où le service renvoie."""
        url = httpx.URL(f"{self.url}/api/v3{path}")
        for _ in range(5):
            r = self.c.request(method, url, **kw)
            if not r.is_redirect:
                break
            nxt = url.join(r.headers.get("location", ""))
            same = nxt.host == url.host and (nxt.scheme == url.scheme or (url.scheme, nxt.scheme) == ("http", "https"))
            if not same or (method != "GET" and r.status_code in (301, 302, 303)):
                where = f"{nxt.host}{nxt.path}" if nxt.host != url.host else nxt.path
                raise UserError(tr("{name} renvoie vers {where} : proxy avec page de connexion ? Essayez son adresse "
                                   "interne (ex. http://192.168.1.10:7878)", name=self.name, where=where))
            if nxt.path.endswith(f"/api/v3{path}"):  # adresse de base corrigée (https, sous-dossier) : gardée
                self.url = str(nxt.copy_with(path=nxt.path[: -len(f"/api/v3{path}")], query=None)).rstrip("/")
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
        if not isinstance(s, dict) or self.name.lower() not in str(s.get("appName", self.name)).lower():
            raise UserError(tr("Ce service n'est pas un {name}", name=self.name))
        return {"name": s.get("appName") or self.name, "version": s.get("version") or ""}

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

    def edit_tags(self, ids: list[int], tag_ids: list[int], add: bool) -> None:
        """Ajoute ou retire des tags sur des titres, en une requête (éditeur en lot du service)."""
        if not ids or not tag_ids:
            return
        path, field = _MEDIA[self.kind]
        self._req("PUT", f"/{path}/editor", json={field: ids, "tags": tag_ids, "applyTags": "add" if add else "remove"})
