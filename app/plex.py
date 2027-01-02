"""Client Plex : lecture de la bibliothèque, lecture/envoi d'affiches, verrou de l'affiche, actualisation.

Plex n'a rien de commun avec l'API d'Emby et Jellyfin. Ce client en donne pourtant la même interface (mêmes
méthodes, titres décrits avec les mêmes champs : Id, Type, Name, Path, ProviderIds…), pour que le scan,
l'écriture et le journal restent les mêmes pour les trois serveurs.

- jeton dans l'en-tête X-Plex-Token, réponses en JSON (Accept) ;
- médiathèques : /library/sections ; titres : /library/sections/{id}/all?type=1 (films), 2 (séries),
  3 (saisons), 4 (épisodes, pour le dossier de chaque saison) ; collections : /library/sections/{id}/collections ;
- numéros TMDB, TVDB et IMDb dans Guid (tmdb://…), ou dans guid pour les anciens agents ;
- affiche : POST /library/metadata/{id}/posters avec l'image telle quelle ; verrou : thumb.locked."""
import hashlib
import re
from datetime import datetime, timezone
from urllib.parse import quote

import httpx

from . import tls
from .errors import UserError
from .i18n import tr

# Type des titres pour /library/sections/{id}/all et pour le verrou (thumb.locked).
TYPE_NUM = {"movie": 1, "show": 2, "season": 3, "episode": 4, "collection": 18}
KIND = {"movie": "movies", "show": "tvshows", "artist": "music", "photo": "photos"}
PAGE = 300
HDR_TRC = ("smpte2084", "arib-std-b67")  # PQ (HDR10, HDR10+) et HLG


def _ids(meta: dict) -> dict:
    """Numéros TMDB, TVDB et IMDb : Guid (agents actuels), sinon guid (anciens agents Plex)."""
    out = {}
    for g in meta.get("Guid") or []:
        m = re.match(r"(tmdb|tvdb|imdb)://(.+)", str(g.get("id") or ""))
        if m:
            out[m.group(1).capitalize()] = m.group(2)
    old = re.match(r"com\.plexapp\.agents\.(themoviedb|thetvdb|imdb)://([^?/]+)", str(meta.get("guid") or ""))
    if old:
        out.setdefault({"themoviedb": "Tmdb", "thetvdb": "Tvdb", "imdb": "Imdb"}[old.group(1)], old.group(2))
    return out


def _date(ts) -> str:
    try:
        return datetime.fromtimestamp(int(ts), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (TypeError, ValueError, OSError):
        return ""


def _file(meta: dict) -> str:
    for media in meta.get("Media") or []:
        for part in media.get("Part") or []:
            if part.get("file"):
                return part["file"]
    return ""


def _qkey(meta: dict) -> str:
    """Signature des fichiers d'un film (numéro et taille de chaque partie, donnés par la liste) : tant qu'elle ne change
    pas, les badges lus dans sa fiche restent bons."""
    return ",".join(f"{pt.get('id')}:{pt.get('size')}" for media in meta.get("Media") or [] for pt in media.get("Part") or [])


def _streams(meta: dict) -> list[dict]:
    """Flux vidéo et audio d'un film, décrits comme ceux d'Emby (Type, Width, Height, DisplayTitle) pour
    les badges de qualité : 4K, HDR, Dolby Vision, Atmos."""
    out = []
    for media in meta.get("Media") or []:
        res = str(media.get("videoResolution") or "").lower()
        for part in media.get("Part") or []:
            for st in part.get("Stream") or []:
                text = " ".join(str(st.get(k) or "") for k in ("displayTitle", "extendedDisplayTitle", "title", "codec", "profile"))
                if st.get("streamType") == 1:
                    if st.get("DOVIPresent"):
                        text += " Dolby Vision"
                    if str(st.get("colorTrc") or "").lower() in HDR_TRC:
                        text += " HDR"
                    if res == "4k":
                        text += " 4K"
                    out.append({"Type": "Video", "Width": st.get("width"), "Height": st.get("height"), "DisplayTitle": text,
                                "Codec": st.get("codec"), "Profile": st.get("profile")})
                elif st.get("streamType") == 2:
                    out.append({"Type": "Audio", "DisplayTitle": text, "Codec": st.get("codec"), "Profile": st.get("profile"),
                                "Language": st.get("languageCode"), "IsDefault": bool(st.get("selected") or st.get("default"))})
        if res == "4k" and not out:
            out.append({"Type": "Video", "DisplayTitle": "4K"})
    return out


def _genres_rating(m: dict) -> dict:
    """Genres et note du public (sur 10), comme Emby les donne."""
    return {"Genres": [g.get("tag") for g in m.get("Genre") or [] if g.get("tag")],
            "CommunityRating": m.get("audienceRating") or m.get("rating")}

class Plex:
    kind = "plex"

    def __init__(self, url: str, key: str, transport=None, kind: str = "plex"):
        base = (url or "").strip().rstrip("/")
        if not base:
            raise UserError(tr("URL de Plex non renseignée"))
        if not key:
            raise UserError(tr("Jeton de Plex non renseigné"))
        self.c = httpx.Client(verify=tls.CONTEXT, 
            base_url=base,
            headers={"X-Plex-Token": key, "Accept": "application/json", "X-Plex-Product": "Postero",
                     "X-Plex-Client-Identifier": "postero"},
            timeout=30,
            transport=transport,
        )
        self._sections: dict[str, str] = {}

    # -- bas niveau --------------------------------------------------------
    def _get(self, path: str, params: dict | None = None) -> httpx.Response:
        r = self.c.get(path, params=params)
        r.raise_for_status()
        return r

    def _mc(self, path: str, params: dict | None = None) -> dict:
        return self._get(path, params).json().get("MediaContainer") or {}

    def _pages(self, path: str, params: dict | None = None):
        start = 0
        while True:
            mc = self._mc(path, {**(params or {}), "X-Plex-Container-Start": start, "X-Plex-Container-Size": PAGE})
            batch = mc.get("Metadata") or []
            yield from batch
            start += len(batch)
            if not batch or start >= int(mc.get("totalSize") or mc.get("size") or start):
                break

    def _meta(self, item_id: str) -> dict:
        return (self._mc(f"/library/metadata/{item_id}").get("Metadata") or [{}])[0]

    # -- lecture -----------------------------------------------------------
    def detect(self) -> str | None:
        """« plex » si l'adresse répond comme un serveur Plex (/identity répond sans jeton), sinon None."""
        r = self.c.get("/identity")
        try:
            mc = (r.json() or {}).get("MediaContainer") if r.status_code == 200 else None
        except ValueError:
            return None
        return "plex" if isinstance(mc, dict) and mc.get("machineIdentifier") else None

    def server_id(self) -> str | None:
        """machineIdentifier du serveur, pour le lien « Ouvrir dans Plex » de la fiche du média."""
        r = self._get("/identity")
        mc = (r.json() or {}).get("MediaContainer") or {}
        return str(mc.get("machineIdentifier") or "") or None

    def ping(self) -> dict:
        mc = self._mc("/")
        return {"ServerName": mc.get("friendlyName") or "Plex", "Version": mc.get("version") or "", "ProductName": "Plex Media Server"}

    def libraries(self) -> list[dict]:
        dirs = self._mc("/library/sections").get("Directory") or []
        self._sections = {str(d.get("key")): d.get("type") or "" for d in dirs}
        return [{"Name": d.get("title") or "", "ItemId": str(d.get("key")), "CollectionType": KIND.get(d.get("type"), d.get("type") or ""),
                 "Locations": [x.get("path") or "" for x in d.get("Location") or [] if isinstance(x, dict)]} for d in dirs]

    def items(self, types: str, parent_id: str | None = None, streams: bool = False):
        """Titres d'une médiathèque (parent_id : sa clé), décrits comme ceux d'Emby. La liste ne donne que le 4K
        (streams n'y change rien) : HDR, Dolby Vision et Atmos se lisent dans la fiche du film (streams_of), seulement
        quand il le faut (titre ouvert, lot avec badges)."""
        want = set(types.split(","))
        if not self._sections:
            self.libraries()
        kind = self._sections.get(str(parent_id))
        sec = f"/library/sections/{parent_id}"
        if kind == "movie" and "Movie" in want:
            for m in self._pages(f"{sec}/all", {"type": 1, "includeGuids": 1}):
                yield self._movie(m)
        if kind == "show":
            if "Series" in want:
                for s in self._pages(f"{sec}/all", {"type": 2, "includeGuids": 1}):
                    yield self._series(s)
            if "Season" in want:
                folders = self._season_folders(sec)
                for se in self._pages(f"{sec}/all", {"type": 3}):
                    yield self._season(se, folders)
        if kind in ("movie", "show") and "BoxSet" in want:
            for c in self._pages(f"{sec}/collections"):
                yield {"Id": str(c["ratingKey"]), "Type": "BoxSet", "Name": c.get("title") or "", "Path": "",
                       "ProviderIds": _ids(c), "ImageTags": {"Primary": c["thumb"]} if c.get("thumb") else {},
                       "DateCreated": _date(c.get("addedAt"))}

    def recent(self, kind: str, n: int = 100) -> list[tuple[dict, str]]:
        """Derniers films (Movie) ou séries (Series) ajoutés, médiathèque par médiathèque, avec le nom de celle-ci."""
        movie, out = kind == "Movie", []
        for lib in self.libraries():
            if self._sections.get(lib["ItemId"]) != ("movie" if movie else "show"):
                continue
            mc = self._mc(f"/library/sections/{lib['ItemId']}/all", {"type": 1 if movie else 2, "includeGuids": 1, "sort": "addedAt:desc",
                                                                       "X-Plex-Container-Start": 0, "X-Plex-Container-Size": int(n)})
            out += [(self._movie(m) if movie else self._series(m), lib["Name"]) for m in mc.get("Metadata") or []]
        return out

    def seasons(self, series_id: str) -> list[dict]:
        return []  # Plex : les saisons d'une série arrivée viennent au scan suivant

    def notify_path(self, path: str) -> None:
        """Fait relire à Plex le dossier qui vient de changer, dans la médiathèque qui le contient."""
        p = path.replace("\\", "/").rstrip("/").casefold() + "/"
        best = max(((lib["ItemId"], loc.replace("\\", "/").rstrip("/").casefold()) for lib in self.libraries() for loc in lib["Locations"]
                    if loc and p.startswith(loc.replace("\\", "/").rstrip("/").casefold() + "/")), key=lambda x: len(x[1]), default=None)
        if best:
            self._get(f"/library/sections/{best[0]}/refresh", {"path": path})

    def children(self, parent_id: str) -> list[str]:
        """Titres d'une collection de Plex (lecture seule : l'ajout et le retrait passent par Plex)."""
        mc = self._mc(f"/library/collections/{parent_id}/children")
        return [str(m["ratingKey"]) for m in mc.get("Metadata") or [] if m.get("type") in ("movie", "show")]

    def item_full(self, item_id: str) -> dict:
        raise UserError(tr("Plex : modifiez les genres dans Plex"))

    def overview(self, item_id: str) -> str:
        """Résumé d'un titre (fiche d'un titre de la Médiathèque, retour du 2 janvier 2027)."""
        md = (self._mc(f"/library/metadata/{item_id}").get("Metadata") or [{}])[0]
        return (md.get("summary") or "").strip()

    def update_item(self, item_id: str, dto: dict) -> None:
        raise UserError(tr("Plex : modifiez les genres dans Plex"))

    def collection_edit(self, cid: str, ids: list[str], add: bool) -> None:
        raise UserError(tr("Plex : ajoutez ou retirez les titres d'une collection dans Plex"))

    def _movie(self, m: dict) -> dict:
        return {"Id": str(m["ratingKey"]), "Type": "Movie", "Name": m.get("title") or "", "OriginalTitle": m.get("originalTitle") or "",
                "ProductionYear": m.get("year"), "Path": _file(m), "ProviderIds": _ids(m),
                "ImageTags": {"Primary": m["thumb"]} if m.get("thumb") else {}, "DateCreated": _date(m.get("addedAt")),
                "MediaStreams": _streams(m), "_qkey": _qkey(m), **_genres_rating(m)}

    def streams_of(self, item_id: str) -> list[dict]:
        """Flux d'un film lus dans sa fiche (une requête), pour tous ses badges de qualité."""
        return _streams(self._meta(item_id))

    def _series(self, s: dict) -> dict:
        loc = s.get("Location") or []
        if not loc:  # pas toujours dans la liste : lu dans la fiche de la série
            try:
                loc = self._meta(s["ratingKey"]).get("Location") or []
            except httpx.HTTPError:
                loc = []
        return {"Id": str(s["ratingKey"]), "Type": "Series", "Name": s.get("title") or "", "OriginalTitle": s.get("originalTitle") or "",
                "ProductionYear": s.get("year"), "Path": (loc[0].get("path") if loc else "") or "", "ProviderIds": _ids(s),
                "ImageTags": {"Primary": s["thumb"]} if s.get("thumb") else {}, "DateCreated": _date(s.get("addedAt")),
                **_genres_rating(s)}

    def _season_folders(self, sec: str) -> dict[str, str]:
        """Dossier de chaque saison : celui de son premier épisode (une seule liste pour la médiathèque)."""
        out: dict[str, str] = {}
        for ep in self._pages(f"{sec}/all", {"type": 4}):
            key = str(ep.get("parentRatingKey") or "")
            f = _file(ep)
            if key and f and key not in out:
                out[key] = f.replace("\\", "/").rsplit("/", 1)[0]
        return out

    def _season(self, se: dict, folders: dict) -> dict:
        key = str(se["ratingKey"])
        return {"Id": key, "Type": "Season", "Name": se.get("title") or "", "Path": folders.get(key, ""),
                "SeriesId": str(se.get("parentRatingKey") or ""), "ParentId": str(se.get("parentRatingKey") or ""),
                "SeriesName": se.get("parentTitle") or "", "IndexNumber": se.get("index"), "ProviderIds": {},
                "ImageTags": {"Primary": se["thumb"]} if se.get("thumb") else {}, "DateCreated": _date(se.get("addedAt"))}

    def get_image(self, item_id: str, kind: str = "Primary", max_width: int | None = None):
        """Affiche actuelle du titre ; réduite par le serveur si max_width est donné."""
        thumb = self._meta(item_id).get("thumb")
        if not thumb:
            req = self.c.build_request("GET", f"/library/metadata/{item_id}/thumb")
            raise httpx.HTTPStatusError(tr("Pas d'affiche dans Plex"), request=req,
                                        response=httpx.Response(404, request=req))
        if max_width:
            r = self._get("/photo/:/transcode", {"url": thumb, "width": max_width, "height": max_width * 3, "minSize": 1, "upscale": 0})
        else:
            r = self._get(thumb)
        return r.content, r.headers.get("content-type", "image/jpeg")

    # -- écriture ----------------------------------------------------------
    def put_image(self, item_id: str, data: bytes, content_type: str, kind: str = "Primary") -> None:
        """Envoie l'affiche (l'image telle quelle) ; si Plex ne la choisit pas de lui-même, elle est choisie."""
        r = self.c.post(f"/library/metadata/{item_id}/posters", content=data, headers={"Content-Type": content_type})
        r.raise_for_status()
        try:
            posters = self._mc(f"/library/metadata/{item_id}/posters").get("Metadata") or []
            mine = [p for p in posters if str(p.get("ratingKey") or "").startswith("upload://")]
            digest = hashlib.sha1(data, usedforsecurity=False).hexdigest()  # empreinte d'image, pas de sécurité
            pick = next((p for p in mine if digest in str(p.get("ratingKey"))), mine[-1] if mine else None)
            if pick and not pick.get("selected"):
                self.c.put(f"/library/metadata/{item_id}/poster?url={quote(pick['ratingKey'], safe='')}").raise_for_status()
        except (httpx.HTTPError, ValueError):
            pass  # l'envoi a réussi : Plex garde son choix

    def lock_poster(self, item_id: str, on: bool = True) -> None:
        """Verrou de l'affiche (thumb.locked) : une actualisation de Plex ne la remplace plus."""
        m = self._meta(item_id)
        sec, typ = m.get("librarySectionID"), TYPE_NUM.get(m.get("type") or "")
        if not sec or not typ:
            raise UserError(tr("Titre inconnu de Plex"))
        self.c.put(f"/library/sections/{sec}/all", params={"type": typ, "id": item_id, "thumb.locked": 1 if on else 0}).raise_for_status()

    def refresh(self, item_id: str) -> None:
        self.c.put(f"/library/metadata/{item_id}/refresh").raise_for_status()
