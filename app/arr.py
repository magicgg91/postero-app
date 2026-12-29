"""Clients Radarr et Sonarr (API v3) : état, tags, films ou séries, création d'un tag, tags en lot ; et l'activité
(reprise d'arr-mcp, décisions de Guillaume du 22 décembre 2026) : file, historique, calendrier, manquants, recherche,
liste noire, santé, disques, ajout, sorties, suivi, import manuel. Seerr (API v1) : offres de streaming d'un titre,
seconde source après TMDB, et demandes. Prowlarr (API v1) : indexeurs et santé.

Radarr range les films, Sonarr les séries ; les deux ont la même API pour les tags. La clé part dans l'en-tête
X-Api-Key (Seerr aussi), jamais dans l'adresse (elle finirait dans les journaux d'un proxy)."""
from datetime import datetime, timezone
from urllib.parse import quote

import httpx

from . import tls
from .errors import UserError
from .i18n import tr

SERVICES = {"radarr": "Radarr", "sonarr": "Sonarr"}
NAMES = {**SERVICES, "seerr": "Seerr", "prowlarr": "Prowlarr"}
PORTS = {"radarr": 7878, "sonarr": 8989, "seerr": 5055, "prowlarr": 9696}  # ports par défaut, pour les messages d'erreur
# Chemin des titres et nom de leur liste dans l'éditeur en lot, par service.
_MEDIA = {"radarr": ("movie", "movieIds"), "sonarr": ("series", "seriesIds")}


def _health(kind: str, m: dict) -> dict:
    """Statistiques (maquette 7) : film présent et qualité voulue atteinte (Radarr) ; épisodes sortis, présents et
    saisons entières absentes (Sonarr)."""
    if kind == "radarr":
        f = m.get("movieFile") or {}
        return {"file": bool(m.get("hasFile")), "cutoff": bool(f.get("qualityCutoffNotMet")),
                "avail": bool(m.get("isAvailable", True)), "mon": bool(m.get("monitored", True))}  # manquants (évolution)
    st = m.get("statistics") or {}
    gone = sum(1 for x in m.get("seasons") or [] if int(x.get("seasonNumber") or 0) > 0
               and int((x.get("statistics") or {}).get("episodeCount") or 0) > 0
               and not int((x.get("statistics") or {}).get("episodeFileCount") or 0))
    return {"aired": int(st.get("episodeCount") or 0), "have": int(st.get("episodeFileCount") or 0), "gone": gone}



def _epoch(iso) -> int:
    """Date ISO de Radarr ou Sonarr en secondes depuis 1970 ; 0 si absente ou illisible."""
    try:
        d = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except ValueError:
        return 0
    return int((d if d.tzinfo else d.replace(tzinfo=timezone.utc)).timestamp())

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
        self.api = "/api/v1" if kind in ("seerr", "prowlarr") else "/api/v3"
        self.url = url.rstrip("/")
        self.c = httpx.Client(verify=tls.CONTEXT, headers={"X-Api-Key": key.strip()}, timeout=30, transport=transport)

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
                        "path": m.get("path") or "", "slug": slug, "health": _health(self.kind, m),
                        # Titre original et autres titres (anglais quand Radarr est réglé en français) : rapprochement
                        # des téléchargements en partage par leur nom (retour du 26 décembre 2026)
                        "names": list(dict.fromkeys(n for n in [m.get("originalTitle"), *(a.get("title") for a in m.get("alternateTitles") or [])]
                                                    if n and n != m.get("title")))[:30]})
        return out

    def cutoff_unmet(self) -> int | None:
        """Nombre de titres (Radarr) ou d'épisodes (Sonarr) sous la qualité voulue par leur profil (Wanted › Cutoff
        Unmet). None : le service ne répond pas à cette question."""
        try:
            r = self._req("GET", "/wanted/cutoff", params={"page": 1, "pageSize": 1})
            return int(r["totalRecords"]) if isinstance(r, dict) and "totalRecords" in r else None
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            return None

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

    def parts(self, arr_id: int) -> dict:
        """Fichiers d'un film (Radarr), ou saisons et épisodes d'une série (Sonarr) : suivi, fichier, taille. Pour
        supprimer des fichiers sans retirer le titre et pour suivre une saison ou un épisode (26 décembre 2026)."""
        if self.kind == "radarr":
            m = self.item(arr_id)
            files = [{"id": int(f["id"]), "name": f.get("relativePath") or f.get("path") or "", "size": int(f.get("size") or 0)}
                     for f in self._req("GET", "/moviefile", params={"movieId": int(arr_id)}) or []]
            return {"monitored": bool(m.get("monitored")), "files": files}
        s = self.item(arr_id)
        sizes = {int(f["id"]): int(f.get("size") or 0) for f in self._req("GET", "/episodefile", params={"seriesId": int(arr_id)}) or []}
        eps = []
        for e in self._req("GET", "/episode", params={"seriesId": int(arr_id)}) or []:
            fid = int(e.get("episodeFileId") or 0) if e.get("hasFile") else 0
            eps.append({"id": int(e["id"]), "season": int(e.get("seasonNumber") or 0), "episode": int(e.get("episodeNumber") or 0),
                        "title": e.get("title") or "", "monitored": bool(e.get("monitored")), "file": fid, "size": sizes.get(fid, 0),
                        "date": e.get("airDateUtc") or ""})  # date de sortie : épisodes manquants de la fiche (27 décembre 2026)
        eps.sort(key=lambda e: (e["season"], e["episode"]))
        seasons = sorted(({"season": int(x["seasonNumber"]), "monitored": bool(x.get("monitored"))}
                          for x in s.get("seasons") or [] if "seasonNumber" in x), key=lambda x: x["season"])
        return {"monitored": bool(s.get("monitored")), "seasons": seasons, "episodes": eps}

    def delete_files(self, arr_id: int, seasons: list[int] | None = None, episodes: list[list[int]] | None = None) -> tuple[int, list[int]]:
        """Efface des fichiers sans retirer le titre (retour du 26 décembre 2026) : le film, ou, pour une série, tout,
        des saisons ou des épisodes ([saison, épisode]). La corbeille du service les garde s'il en a une. Le suivi
        reste ce qu'il était : un service qui l'enlève à la suppression le voit remis. Renvoie (taille effacée,
        épisodes concernés)."""
        if self.kind == "radarr":
            on = bool(self.item(arr_id).get("monitored"))
            files = self._req("GET", "/moviefile", params={"movieId": int(arr_id)}) or []
            for f in files:
                self._req("DELETE", f"/moviefile/{int(f['id'])}")
            if on and files and not self.item(arr_id).get("monitored"):
                self.set_monitored(arr_id, True)
            return sum(int(f.get("size") or 0) for f in files), []
        want_s = {int(n) for n in seasons or []}
        want_e = {(int(a), int(b)) for a, b in episodes or []}
        every = not want_s and not want_e

        def hit(e: dict) -> bool:
            n = int(e.get("seasonNumber") or 0)
            return every or n in want_s or (n, int(e.get("episodeNumber") or 0)) in want_e
        eps = [e for e in self._req("GET", "/episode", params={"seriesId": int(arr_id)}) or [] if hit(e) and e.get("hasFile")]
        fids = sorted({int(e["episodeFileId"]) for e in eps if e.get("episodeFileId")})
        if not fids:
            return 0, []
        sizes = {int(f["id"]): int(f.get("size") or 0) for f in self._req("GET", "/episodefile", params={"seriesId": int(arr_id)}) or []}
        self._req("DELETE", "/episodefile/bulk", json={"episodeFileIds": fids})
        was = {int(e["id"]) for e in eps if e.get("monitored")}
        if was:
            now = {int(e["id"]) for e in self._req("GET", "/episode", params={"seriesId": int(arr_id)}) or [] if e.get("monitored")}
            if was - now:
                self.set_episodes_monitored(sorted(was - now), True)
        return sum(sizes.get(f, 0) for f in fids), [int(e["id"]) for e in eps]

    def set_season_monitored(self, arr_id: int, season: int, on: bool) -> None:
        """Suit une saison ou cesse de la suivre (Sonarr), avec ses épisodes, comme le fait le service."""
        s = self._req("GET", f"/series/{int(arr_id)}") or {}
        for x in s.get("seasons") or []:
            if x.get("seasonNumber") == int(season):
                x["monitored"] = bool(on)
        self._req("PUT", f"/series/{int(arr_id)}", json=s)
        ids = [int(e["id"]) for e in self._req("GET", "/episode", params={"seriesId": int(arr_id)}) or [] if e.get("seasonNumber") == int(season)]
        if ids:
            self.set_episodes_monitored(ids, on)

    def set_episodes_monitored(self, ids: list[int], on: bool) -> None:
        self._req("PUT", "/episode/monitor", json={"episodeIds": [int(i) for i in ids], "monitored": bool(on)})

    def edit_tags(self, ids: list[int], tag_ids: list[int], add: bool) -> None:
        """Ajoute ou retire des tags sur des titres, en une requête (éditeur en lot du service)."""
        if not ids or not tag_ids:
            return
        path, field = _MEDIA[self.kind]
        self._req("PUT", f"/{path}/editor", json={field: ids, "tags": tag_ids, "applyTags": "add" if add else "remove"})

    # --- activité (reprise d'arr-mcp) ---------------------------------------------------------------------------
    def _label(self, r: dict) -> str:
        """Titre lisible d'un élément (file, historique, calendrier) : « Dune », « Severance S02E05 »."""
        if self.kind == "radarr":
            m = r.get("movie") or r
            return str(m.get("title") or r.get("title") or "")
        s, e = r.get("series") or {}, r.get("episode") or r
        num = e.get("seasonNumber"), e.get("episodeNumber")
        tail = f" S{int(num[0]):02d}E{int(num[1]):02d}" if None not in num else ""
        return f"{s.get('title') or r.get('title') or ''}{tail}".strip()

    def _ref(self, r: dict) -> dict:
        """Titre visé : numéro dans le service, numéro TMDB (films) ou TVDB (séries)."""
        m = r.get("movie") if self.kind == "radarr" else r.get("series")
        m = m or {}
        arr_id = r.get("movieId") if self.kind == "radarr" else r.get("seriesId")
        return {"arr_id": int(arr_id or m.get("id") or 0) or None, "tmdb": m.get("tmdbId") or None, "tvdb": m.get("tvdbId") or None}

    def queue(self) -> list[dict]:
        """File : chaque téléchargement suivi par le service (numéro, titre, qualité, avancement, reste, état, messages,
        identifiant du téléchargement chez le client)."""
        params = {"pageSize": 500, "includeUnknownMovieItems" if self.kind == "radarr" else "includeUnknownSeriesItems": "true",
                  **({"includeMovie": "true"} if self.kind == "radarr" else {"includeSeries": "true", "includeEpisode": "true"})}
        d = self._req("GET", "/queue", params=params) or {}
        out = []
        for r in d.get("records", d if isinstance(d, list) else []):
            size, left = float(r.get("size") or 0), float(r.get("sizeleft") or 0)
            msgs = [m for s in r.get("statusMessages") or [] for m in s.get("messages") or [s.get("title")] if m]
            out.append({"id": int(r["id"]), "title": self._label(r) or str(r.get("title") or ""), "release": r.get("title") or "",
                        "quality": ((r.get("quality") or {}).get("quality") or {}).get("name") or "",
                        "size": int(size), "left": int(left), "progress": round(1 - left / size, 4) if size else 0,
                        "timeleft": r.get("timeleft") or "", "status": str(r.get("status") or "").lower(),
                        "tracked": str(r.get("trackedDownloadStatus") or "").lower(),
                        "state": str(r.get("trackedDownloadState") or "").lower(), "messages": msgs[:5],
                        "error": r.get("errorMessage") or "", "client": r.get("downloadClient") or "",
                        "download_id": str(r.get("downloadId") or ""), "protocol": r.get("protocol") or "",
                        "episode_ids": [int(r["episodeId"])] if r.get("episodeId") else [], "added": _epoch(r.get("added")),
                        **self._ref(r)})
        return out

    def queue_grab(self, qid: int) -> None:
        """Envoie tout de suite au client une sortie temporisée (profil de délai), sans attendre la fin du délai."""
        self._req("POST", f"/queue/grab/{int(qid)}")

    def queue_remove(self, qid: int, blocklist: bool = False, remove_from_client: bool = True) -> None:
        """Retire un élément de la file ; blocklist : la sortie passe en liste noire et une autre est cherchée."""
        self._req("DELETE", f"/queue/{int(qid)}", params={"removeFromClient": str(remove_from_client).lower(),
                                                         "blocklist": str(blocklist).lower(), "skipRedownload": "false"})

    def history(self, n: int = 20) -> list[dict]:
        """Derniers événements : récupéré, importé, échec, supprimé…"""
        params = {"pageSize": int(n), "sortKey": "date", "sortDirection": "descending",
                  **({"includeMovie": "true"} if self.kind == "radarr" else {"includeSeries": "true", "includeEpisode": "true"})}
        d = self._req("GET", "/history", params=params) or {}
        return [{"id": int(r.get("id") or 0), "title": self._label(r), "release": r.get("sourceTitle") or "",
                 "event": str(r.get("eventType") or ""), "date": r.get("date") or "",
                 "quality": ((r.get("quality") or {}).get("quality") or {}).get("name") or "",
                 "reason": (r.get("data") or {}).get("message") or (r.get("data") or {}).get("reason") or "", **self._ref(r)}
                for r in d.get("records") or []]

    def calendar(self, start: str, end: str) -> list[dict]:
        """Sorties suivies entre deux dates (AAAA-MM-JJ) : épisodes (Sonarr), films en salle, numérique, physique (Radarr)."""
        params = {"start": start, "end": end, "unmonitored": "false",
                  **({"includeSeries": "true"} if self.kind == "sonarr" else {})}
        out = []
        for r in self._req("GET", "/calendar", params=params) or []:
            if self.kind == "sonarr":
                out.append({"title": self._label(r), "name": r.get("title") or "", "date": r.get("airDateUtc") or r.get("airDate") or "",
                            "has_file": bool(r.get("hasFile")), "kind": "episode", "episode_ids": [int(r["id"])],
                            "series": (r.get("series") or {}).get("title") or "", "season": r.get("seasonNumber"),
                            "episode": r.get("episodeNumber"), **self._ref(r)})
                continue
            for k, what in (("inCinemas", "cinema"), ("digitalRelease", "digital"), ("physicalRelease", "physical")):
                if r.get(k) and start <= str(r[k])[:10] <= end:
                    out.append({"title": r.get("title") or "", "name": "", "date": r[k], "has_file": bool(r.get("hasFile")),
                                "kind": what, "episode_ids": [], "arr_id": int(r["id"]), "tmdb": r.get("tmdbId"), "tvdb": None})
        return out

    def missing(self, n: int = 5000) -> tuple[list[dict], int]:
        """Suivis sans fichier : (éléments, nombre total). Radarr y met aussi les films pas encore sortis :
        available le dit (isAvailable de Radarr, ou date passée) ; date : la sortie retenue, passée ou à venir."""
        params = {"pageSize": int(n), "sortKey": "airDateUtc" if self.kind == "sonarr" else "digitalRelease",
                  "sortDirection": "descending", "monitored": "true", **({"includeSeries": "true"} if self.kind == "sonarr" else {})}
        d = self._req("GET", "/wanted/missing", params=params) or {}
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        rows = []
        for r in d.get("records") or []:
            if self.kind == "sonarr":
                date = r.get("airDateUtc") or ""
                rows.append({"title": self._label(r), "date": date, "available": bool(date) and date <= now,
                             "series": (r.get("series") or {}).get("title") or "", "year": (r.get("series") or {}).get("year"),
                             "season": r.get("seasonNumber"), "episode": r.get("episodeNumber"), "name": r.get("title") or "",
                             "episode_ids": [int(r["id"])], **self._ref(r)})
                continue
            dates = sorted(str(r[k]) for k in ("digitalRelease", "physicalRelease", "inCinemas") if r.get(k))
            past = [x for x in dates if x <= now]
            avail = bool(r["isAvailable"]) if "isAvailable" in r else bool(past)
            if avail:  # sortie connue la plus récente déjà passée, numérique de préférence
                date = r.get("digitalRelease") if (r.get("digitalRelease") or "z") <= now else (past[-1] if past else "")
            else:  # prochaine sortie annoncée
                date = next((x for x in dates if x > now), dates[-1] if dates else "")
            rows.append({"title": r.get("title") or "", "year": r.get("year"), "date": date or "", "available": avail,
                         "episode_ids": [], "arr_id": int(r["id"]), "tmdb": r.get("tmdbId"), "tvdb": None})
        return rows, int(d.get("totalRecords") or len(rows))

    def poster(self, arr_id: int) -> tuple[bytes, str]:
        """Affiche d'un film ou d'une série gardée par le service (MediaCover), pour les titres pas encore dans la
        médiathèque. La clé ne part que vers le service lui-même ; une redirection n'est pas suivie."""
        r = self.c.get(f"{self.url}{self.api}/mediacover/{int(arr_id)}/poster-250.jpg")
        if r.status_code != 200 or not r.headers.get("content-type", "").startswith("image/"):
            raise UserError(tr("Pas d'image"))
        return r.content, r.headers["content-type"]

    def search(self, arr_id: int | None = None, episode_ids: list[int] | None = None, season: int | None = None) -> None:
        """Lance une recherche : un film, une série entière, une saison, des épisodes ; sans rien, tous les manquants."""
        if season is not None and arr_id and self.kind == "sonarr":
            body = {"name": "SeasonSearch", "seriesId": int(arr_id), "seasonNumber": int(season)}
        elif episode_ids:
            body = {"name": "EpisodeSearch", "episodeIds": [int(i) for i in episode_ids]}
        elif arr_id:
            body = {"name": "MoviesSearch", "movieIds": [int(arr_id)]} if self.kind == "radarr" else {"name": "SeriesSearch", "seriesId": int(arr_id)}
        else:
            body = {"name": "MissingMoviesSearch" if self.kind == "radarr" else "MissingEpisodeSearch"}
        self._req("POST", "/command", json=body)

    def item_history(self, arr_id: int, n: int = 10) -> list[dict]:
        """Derniers événements d'un titre (le plus récent d'abord)."""
        if self.kind == "radarr":
            rows = self._req("GET", "/history/movie", params={"movieId": int(arr_id)}) or []
        else:
            rows = self._req("GET", "/history/series", params={"seriesId": int(arr_id), "includeEpisode": "true"}) or []
        rows = sorted(rows, key=lambda r: r.get("date") or "", reverse=True)[:n]
        return [{"title": self._label(r), "release": r.get("sourceTitle") or "", "event": str(r.get("eventType") or ""),
                 "date": r.get("date") or "", "reason": (r.get("data") or {}).get("message") or ""} for r in rows]

    def blocklist(self, n: int = 50) -> list[dict]:
        d = self._req("GET", "/blocklist", params={"pageSize": int(n), "sortKey": "date", "sortDirection": "descending",
                                                    **({"includeMovie": "true"} if self.kind == "radarr" else {"includeSeries": "true"})}) or {}
        return [{"id": int(r["id"]), "title": self._label(r), "release": r.get("sourceTitle") or "", "date": r.get("date") or "",
                 "reason": r.get("message") or "", **self._ref(r)} for r in d.get("records") or []]

    def blocklist_remove(self, bid: int) -> None:
        self._req("DELETE", f"/blocklist/{int(bid)}")

    def health(self) -> list[dict]:
        """Alertes du service (indexeur en panne, dossier introuvable…)."""
        return [{"level": str(h.get("type") or "").lower(), "source": h.get("source") or "", "message": h.get("message") or "",
                 "url": h.get("wikiUrl") or ""} for h in self._req("GET", "/health") or []]

    def diskspace(self) -> list[dict]:
        return [{"path": d.get("path") or "", "label": d.get("label") or "", "free": int(d.get("freeSpace") or 0),
                 "total": int(d.get("totalSpace") or 0)} for d in self._req("GET", "/diskspace") or []]

    def find(self, tmdb: int | None = None, tvdb: int | None = None) -> dict | None:
        """Titre déjà dans le service d'après son numéro TMDB ou TVDB (fiche minimale, demande du 26 décembre 2026) :
        le service filtre la liste quand il connaît le paramètre, sinon elle est filtrée ici."""
        key, val = ("tvdbId", tvdb) if tvdb else ("tmdbId", tmdb)
        if not val:
            return None
        rows = self._req("GET", "/" + _MEDIA[self.kind][0], params={key: int(val)}) or []
        return next((m for m in rows if m.get(key) == int(val)), None)

    def item(self, arr_id: int) -> dict:
        path = _MEDIA[self.kind][0]
        return self._req("GET", f"/{path}/{int(arr_id)}") or {}

    def episodes(self, series_id: int) -> list[dict]:
        return [{"id": int(e["id"]), "season": int(e.get("seasonNumber") or 0), "episode": int(e.get("episodeNumber") or 0),
                 "title": e.get("title") or "", "date": e.get("airDateUtc") or "", "has_file": bool(e.get("hasFile")),
                 "monitored": bool(e.get("monitored"))} for e in self._req("GET", "/episode", params={"seriesId": int(series_id)}) or []]

    def lookup(self, term: str) -> list[dict]:
        """Recherche d'un titre à ajouter (base TMDB ou TVDB du service) ; arr_id : déjà dans le service."""
        path = _MEDIA[self.kind][0]
        out = []
        for m in (self._req("GET", f"/{path}/lookup", params={"term": term}) or [])[:20]:
            img = next((i.get("remoteUrl") or i.get("url") for i in m.get("images") or [] if i.get("coverType") == "poster"), "")
            out.append({"title": m.get("title") or "", "year": m.get("year") or None, "tmdb": m.get("tmdbId") or None,
                        "tvdb": m.get("tvdbId") or None, "overview": (m.get("overview") or "")[:400], "poster": img or "",
                        "arr_id": int(m["id"]) if m.get("id") else None, "raw": m})
        return out

    def options(self) -> dict:
        """Dossiers racines et profils de qualité, pour l'ajout d'un titre."""
        return {"roots": [{"path": r.get("path") or "", "free": int(r.get("freeSpace") or 0)} for r in self._req("GET", "/rootfolder") or []],
                "profiles": [{"id": int(p["id"]), "name": p.get("name") or ""} for p in self._req("GET", "/qualityprofile") or []]}

    def add(self, raw: dict, root: str, profile: int, monitored: bool = True, search: bool = True) -> dict:
        """Ajoute un titre trouvé par lookup (son objet brut), avec dossier, profil, suivi et recherche immédiate."""
        body = {**raw, "rootFolderPath": root, "qualityProfileId": int(profile), "monitored": bool(monitored)}
        body.pop("id", None)
        if self.kind == "radarr":
            body["addOptions"] = {"searchForMovie": bool(search), "monitor": "movieOnly" if monitored else "none"}
            r = self._req("POST", "/movie", json=body)
        else:
            body["languageProfileId"] = body.get("languageProfileId") or 1
            body["seasonFolder"] = True
            body["addOptions"] = {"searchForMissingEpisodes": bool(search), "monitor": "all" if monitored else "none"}
            r = self._req("POST", "/series", json=body)
        return {"arr_id": int((r or {}).get("id") or 0), "title": (r or {}).get("title") or raw.get("title") or ""}

    def profile_name(self, arr_id: int) -> str:
        """Nom du profil de qualité d'un titre (fenêtre « Remplacer » des Recommandations)."""
        pid = int(self.item(arr_id).get("qualityProfileId") or 0)
        return next((p.get("name") or "" for p in self._req("GET", "/qualityprofile") or [] if int(p.get("id") or 0) == pid), "")

    def set_monitored(self, arr_id: int, on: bool) -> None:
        path, field = _MEDIA[self.kind]
        self._req("PUT", f"/{path}/editor", json={field: [int(arr_id)], "monitored": bool(on)})

    def releases(self, arr_id: int | None = None, episode_id: int | None = None, season: int | None = None) -> list[dict]:
        """Sorties trouvées par les indexeurs (recherche interactive) : un film, un épisode, ou une saison entière."""
        if self.kind == "radarr":
            params = {"movieId": int(arr_id or 0)}
        elif episode_id:
            params = {"episodeId": int(episode_id)}
        else:
            params = {"seriesId": int(arr_id or 0), "seasonNumber": int(season or 0)}
        out = []
        for i, r in enumerate(self._req("GET", "/release", params=params) or []):
            # rank : ordre de préférence du service (releaseWeight : rang de la sortie selon le profil, 0 = la meilleure ;
            # sinon l'ordre de sa réponse)
            w = r.get("releaseWeight")
            out.append({"guid": r.get("guid") or "", "indexer_id": int(r.get("indexerId") or 0), "indexer": r.get("indexer") or "",
                        "title": r.get("title") or "", "size": int(r.get("size") or 0), "seeders": r.get("seeders"),
                        "leechers": r.get("leechers"),
                        "quality": ((r.get("quality") or {}).get("quality") or {}).get("name") or "", "age": r.get("age"),
                        "languages": [str(x.get("name") or "") for x in r.get("languages") or [] if isinstance(x, dict) and x.get("name")][:6],
                        "score": r.get("customFormatScore"),
                        "protocol": r.get("protocol") or "", "rejected": bool(r.get("rejected")),
                        "rank": float(w) if isinstance(w, (int, float)) else float(i),
                        "reasons": [str(x) for x in r.get("rejections") or []][:4],
                        "full_season": bool(r.get("fullSeason")),
                        "episodes": [int(x) for x in r.get("episodeNumbers") or [] if isinstance(x, int)][:60]})
        return out

    def grab(self, guid: str, indexer_id: int) -> None:
        self._req("POST", "/release", json={"guid": guid, "indexerId": int(indexer_id)})

    def manual_candidates(self, download_id: str) -> list[dict]:
        """Import manuel : les fichiers d'un téléchargement bloqué, avec ce que le service en a compris."""
        out = []
        for f in self._req("GET", "/manualimport", params={"downloadId": download_id, "filterExistingFiles": "false"}) or []:
            m = f.get("movie") or f.get("series") or {}
            eps = f.get("episodes") or []
            out.append({"path": f.get("path") or "", "name": f.get("relativePath") or f.get("name") or "", "size": int(f.get("size") or 0),
                        "arr_id": int(m.get("id") or 0) or None, "title": m.get("title") or "",
                        "season": f.get("seasonNumber"), "episode_ids": [int(e["id"]) for e in eps if e.get("id")],
                        "episodes": [f"S{int(e.get('seasonNumber') or 0):02d}E{int(e.get('episodeNumber') or 0):02d}" for e in eps],
                        "quality": f.get("quality"), "languages": f.get("languages") or [],
                        "rejections": [str((x or {}).get("reason") or x) for x in f.get("rejections") or []][:4]})
        return out

    def manual_import(self, download_id: str, files: list[dict]) -> None:
        """Importe les fichiers validés (chemin, titre, épisodes, qualité) ; le service range et renomme."""
        body = []
        for f in files:
            one = {"path": f["path"], "downloadId": download_id, "quality": f.get("quality"), "languages": f.get("languages") or []}
            if self.kind == "radarr":
                one["movieId"] = int(f["arr_id"])
            else:
                one["seriesId"], one["episodeIds"] = int(f["arr_id"]), [int(i) for i in f.get("episode_ids") or []]
            body.append(one)
        self._req("POST", "/command", json={"name": "ManualImport", "files": body, "importMode": "auto"})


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

    def provider_list(self, country: str) -> list[dict]:
        """Plateformes connues de TMDB dans un pays, lues par Seerr (films et séries), comme Tmdb.provider_list."""
        out: dict[int, dict] = {}
        for kind in ("movies", "tv"):
            for r in self._req("GET", f"/watchproviders/{kind}", params={"watchRegion": country}) or []:
                if r.get("id") and r.get("name"):
                    out.setdefault(int(r["id"]), {"id": int(r["id"]), "name": r["name"], "logo": r.get("logoPath") or "",
                                                  "prio": r.get("displayPriority")})
        return list(out.values())

    REQ_STATUS = {1: "pending", 2: "approved", 3: "declined", 4: "failed", 5: "completed"}

    def requests(self, n: int = 50) -> list[dict]:
        """Demandes, les plus récentes d'abord : film ou série, qui, quand, état (attente, acceptée, refusée…)."""
        d = self._req("GET", "/request", params={"take": int(n), "skip": 0, "sort": "added", "filter": "all"}) or {}
        out = []
        for r in d.get("results") or []:
            m = r.get("media") or {}
            out.append({"id": int(r["id"]), "kind": "movie" if r.get("type") == "movie" else "tv", "tmdb": m.get("tmdbId"),
                        "tvdb": m.get("tvdbId") or None, "status": self.REQ_STATUS.get(int(r.get("status") or 0), ""), "date": r.get("createdAt") or "",
                        "by": (r.get("requestedBy") or {}).get("displayName") or "",
                        "seasons": [int(s.get("seasonNumber") or 0) for s in r.get("seasons") or []], "is4k": bool(r.get("is4k"))})
        return out

    def title_of(self, kind: str, tmdb_id: int) -> dict:
        d = self._req("GET", f"/{'movie' if kind == 'movie' else 'tv'}/{int(tmdb_id)}") or {}
        date = d.get("releaseDate") or d.get("firstAirDate") or ""
        return {"title": d.get("title") or d.get("name") or "", "year": int(date[:4]) if date[:4].isdigit() else None,
                "poster": d.get("posterPath") or ""}

    def search(self, query: str) -> list[dict]:
        """Recherche de titres (films, séries) chez TMDB par Seerr, avec leur état dans Seerr (mediaInfo).
        La requête est encodée à la main : Seerr refuse une espace encodée « + »."""
        d = self._req("GET", f"/search?query={quote(query, safe='')}&page=1&language=fr") or {}
        return [r for r in d.get("results") or [] if r.get("mediaType") in ("movie", "tv")]

    def detail(self, kind: str, tmdb_id: int) -> dict:
        """Fiche d'un titre (kind : movie ou tv) : résumé, genres, saisons, et mediaInfo (état, saisons là ou demandées)."""
        return self._req("GET", f"/{'movie' if kind == 'movie' else 'tv'}/{int(tmdb_id)}", params={"language": "fr"}) or {}

    def request(self, kind: str, tmdb_id: int, seasons: list[int] | None = None, server: int | None = None,
                folder: str = "", profile: int | None = None) -> dict:
        """Demande d'un film, ou de saisons d'une série (seasons None : toutes). Seerr la transmet à Radarr ou Sonarr
        selon ses réglages (accord automatique, profil, dossier) ; server, folder et profile : le service, le dossier et
        le profil de qualité choisis."""
        body: dict = {"mediaType": "movie" if kind == "movie" else "tv", "mediaId": int(tmdb_id)}
        if kind != "movie":
            body["seasons"] = [int(n) for n in seasons] if seasons else "all"
        if server is not None:
            body["serverId"] = int(server)
        if folder:
            body["rootFolder"] = folder
        if profile is not None:
            body["profileId"] = int(profile)
        return self._req("POST", "/request", json=body) or {}

    def destinations(self, kind: str) -> list[dict]:
        """Dossiers où Seerr peut envoyer un titre (kind : movie ou tv), hors 4K : pour chaque Radarr ou Sonarr branché,
        ses dossiers racines et ses profils de qualité ; default : le dossier par défaut du service par défaut ;
        profile : le profil que Seerr prend pour ce service."""
        svc = "radarr" if kind == "movie" else "sonarr"
        out: list[dict] = []
        for r in self._req("GET", f"/settings/{svc}") or []:
            if r.get("is4k") or r.get("id") is None:
                continue
            try:
                d = self._req("GET", f"/service/{svc}/{int(r['id'])}") or {}
            except httpx.HTTPError:
                d = {}
            roots = [x.get("path") or "" for x in d.get("rootFolders") or []]
            profiles = [{"id": int(x["id"]), "name": x.get("name") or ""} for x in d.get("profiles") or [] if x.get("id") is not None]
            if not profiles and r.get("activeProfileId") is not None:
                profiles = [{"id": int(r["activeProfileId"]), "name": r.get("activeProfileName") or ""}]
            active = r.get("activeDirectory") or ""
            for path in [p for p in roots if p] or ([active] if active else []):
                out.append({"server": int(r["id"]), "service": r.get("name") or "", "folder": path,
                            "default": bool(r.get("isDefault")) and path == active, "profiles": profiles,
                            "profile": int(r["activeProfileId"]) if r.get("activeProfileId") is not None else None})
        return out

    def default_server(self, kind: str) -> dict:
        """Radarr ou Sonarr par défaut de Seerr (hors 4K) : nom, profil, dossier. {} si Seerr n'en a pas."""
        rows = self._req("GET", f"/settings/{'radarr' if kind == 'movie' else 'sonarr'}") or []
        r = next((x for x in rows if x.get("isDefault") and not x.get("is4k")), None) or next(iter(rows), None) or {}
        return {"name": r.get("name") or "", "profile": r.get("activeProfileName") or "",
                "folder": r.get("activeDirectory") or ""} if r else {}

    def request_action(self, rid: int, action: str) -> None:
        """approve, decline (refuser) ou delete (supprimer la demande)."""
        if action == "delete":
            self._req("DELETE", f"/request/{int(rid)}")
        elif action in ("approve", "decline"):
            self._req("POST", f"/request/{int(rid)}/{action}")
        else:
            raise ValueError(action)


class Prowlarr(Arr):
    """Prowlarr : indexeurs (état, test) et santé."""

    def __init__(self, url: str, key: str, transport=None):
        super().__init__("prowlarr", url, key, transport)

    def indexers(self) -> list[dict]:
        st = {int(s["indexerId"]): s for s in self._req("GET", "/indexerstatus") or [] if s.get("indexerId")}
        out = []
        for i in self._req("GET", "/indexer") or []:
            s = st.get(int(i["id"])) or {}
            out.append({"id": int(i["id"]), "name": i.get("name") or "", "enabled": bool(i.get("enable")),
                        "protocol": i.get("protocol") or "", "privacy": i.get("privacy") or "",
                        "disabled_till": s.get("disabledTill") or "", "failure": s.get("mostRecentFailure") or ""})
        return out

    def search(self, query: str, categories: list[int] | None = None, indexer_ids: list[int] | None = None) -> list[dict]:
        """Recherche libre sur les indexeurs (comme la page Recherche de Prowlarr)."""
        params: dict = {"query": query, "type": "search", "limit": 100, "offset": 0}
        if categories:
            params["categories"] = [int(c) for c in categories]
        if indexer_ids:
            params["indexerIds"] = [int(i) for i in indexer_ids]
        return self._req("GET", "/search", params=params, timeout=90) or []

    def grab(self, guid: str, indexer_id: int) -> None:
        """Envoie une sortie trouvée par search() au client de téléchargement par défaut de Prowlarr."""
        self._req("POST", "/search", json={"guid": guid, "indexerId": int(indexer_id)}, timeout=60)

    def default_client(self) -> str:
        """Nom du client de téléchargement que Prowlarr utilise par défaut (actif, priorité la plus forte)."""
        rows = [c for c in self._req("GET", "/downloadclient") or [] if c.get("enable")]
        rows.sort(key=lambda c: (c.get("protocol") != "torrent", c.get("priority") or 1))
        return rows[0].get("name") or "" if rows else ""

    def test_indexer(self, iid: int) -> None:
        """Teste un indexeur : une erreur (HTTP 400) dit pourquoi il ne répond pas."""
        i = self._req("GET", f"/indexer/{int(iid)}")
        try:
            self._req("POST", "/indexer/test", json=i)
        except httpx.HTTPStatusError as e:
            if e.response.status_code == 400:
                try:
                    msg = "; ".join(str(x.get("errorMessage") or "") for x in e.response.json() if isinstance(x, dict))
                except ValueError:
                    msg = ""
                raise UserError(msg or tr("Indexeur en échec")) from None
            raise
