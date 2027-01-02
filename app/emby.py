"""Client Emby et Jellyfin : lecture de la bibliothèque, lecture/envoi d'images, rafraîchissement.

Jellyfin vient d'Emby et garde la même API pour ce qu'utilise Postero. Deux différences : Emby préfixe ses
chemins par /emby et lit la clé dans X-Emby-Token ; Jellyfin n'a pas de préfixe et lit la clé dans
Authorization (« MediaBrowser Token="…" »)."""
import base64

import httpx

from . import tls
from .errors import UserError
from .i18n import tr


NAMES = {"emby": "Emby", "jellyfin": "Jellyfin"}


def _folder(path: str) -> str:
    """Dossier comparable : barres obliques, sans la dernière, en minuscules."""
    return str(path or "").replace("\\", "/").rstrip("/").casefold()
OF = {"emby": "d'Emby", "jellyfin": "de Jellyfin"}  # « URL d'Emby », « URL de Jellyfin »


class Emby:
    def __init__(self, url: str, key: str, transport=None, kind: str = "emby"):
        self.kind = kind if kind in NAMES else "emby"
        base = (url or "").strip().rstrip("/")
        if self.kind == "emby" and base.endswith("/emby"):
            base = base[:-5]
        if not base:
            raise UserError(tr("URL {de} non renseignée", de=OF[self.kind], name=NAMES[self.kind]))
        if not key:
            raise UserError(tr("Clé API {de} non renseignée", de=OF[self.kind], name=NAMES[self.kind]))
        self.prefix = "/emby" if self.kind == "emby" else ""
        auth = {"X-Emby-Token": key} if self.kind == "emby" else {"Authorization": f'MediaBrowser Token="{key}"'}
        self.c = httpx.Client(verify=tls.CONTEXT, 
            base_url=base,
            headers={**auth, "Accept": "application/json"},
            timeout=30,
            transport=transport,
        )
        self._uid = None
        self._as_user = False  # vrai dès que les titres ne se lisent qu'au nom d'un utilisateur

    # -- bas niveau --------------------------------------------------------
    def _get(self, path: str, params: dict | None = None) -> httpx.Response:
        r = self.c.get(self.prefix + path, params=params)
        r.raise_for_status()
        return r

    def _admin_user(self) -> str:
        if not self._uid:
            users = self._get("/Users").json()
            admin = next((u for u in users if (u.get("Policy") or {}).get("IsAdministrator")), None)
            self._uid = (admin or users[0])["Id"]
        return self._uid

    # -- lecture -----------------------------------------------------------
    def detect(self) -> str | None:
        """Type du serveur qui répond à cette adresse, d'après sa page publique : « jellyfin », « emby », ou
        None si rien ne répond comme l'un ou l'autre. Jellyfin se nomme dans ProductName, pas Emby.
        Serveur injoignable ou muet : l'erreur remonte tout de suite (pas d'autre essai)."""
        for path in ("/System/Info/Public", "/emby/System/Info/Public"):
            r = self.c.get(path)
            try:
                info = r.json() if r.status_code == 200 else None
            except ValueError:
                continue
            if isinstance(info, dict) and (info.get("Id") or info.get("ServerName")):
                return "jellyfin" if "jellyfin" in str(info.get("ProductName") or "").lower() else "emby"
        return None

    def ping(self) -> dict:
        return self._get("/System/Info").json()

    def server_id(self) -> str | None:
        """Identifiant du serveur, pour les liens « Ouvrir dans Emby » (ou Jellyfin) de la fiche du média."""
        info = self._get("/System/Info/Public").json()
        return str(info.get("Id") or "") or None if isinstance(info, dict) else None

    def libraries(self) -> list[dict]:
        """Médiathèques (/Library/VirtualFolders), chacune avec son identifiant (ItemId). Jellyfin 13 ne le donne
        plus dans cette liste (vu chez un ami de Guillaume le 11 décembre 2026 : seulement Name, CollectionType et
        Locations) : il est alors repris par le nom dans /Library/MediaFolders, sinon dans les vues de
        l'administrateur. Sans identifiant, le scan sautait la médiathèque."""
        libs = self._get("/Library/VirtualFolders").json()
        if not isinstance(libs, list) or all(lib.get("ItemId") or lib.get("Id") for lib in libs if isinstance(lib, dict)):
            return libs
        ids: dict[str, str] = {}
        for path in ("/Library/MediaFolders", None):
            try:
                found = self._get(path).json() if path else self._get(f"/Users/{self._admin_user()}/Views").json()
            except (httpx.HTTPError, ValueError, LookupError, IndexError):
                continue
            for it in (found.get("Items") if isinstance(found, dict) else found) or []:
                if it.get("Id") and it.get("Name"):
                    ids.setdefault(it["Name"].casefold(), str(it["Id"]))
            if all(lib.get("ItemId") or (lib.get("Name") or "").casefold() in ids for lib in libs):
                break
        return [lib if lib.get("ItemId") or lib.get("Id") else {**lib, "ItemId": ids.get((lib.get("Name") or "").casefold())}
                for lib in libs]

    def _items_page(self, params: dict) -> dict:
        """Une page de titres. Jellyfin : toujours au nom de l'administrateur, car la clé seule y rend une liste
        incomplète, sans erreur (Jellyfin 13, chez un ami de Guillaume le 11 décembre 2026 : 140 films au lieu de
        211, aucune collection). Emby : d'abord avec la clé seule ; refusée, ou vide au premier appel d'une
        médiathèque, la demande est refaite au nom de l'administrateur."""
        if self._as_user or self.kind == "jellyfin":
            return self._user_items(params)
        try:
            page = self._get("/Items", params).json()
        except httpx.HTTPStatusError as e:
            if e.response.status_code in (400, 401, 403, 404):
                self._as_user = True
                return self._user_items(params)
            raise
        if not page.get("Items") and not params.get("StartIndex"):
            try:
                alt = self._user_items(params)
            except (httpx.HTTPError, LookupError, ValueError):
                return page
            if alt.get("Items"):
                self._as_user = True
                return alt
        return page

    def _user_items(self, params: dict) -> dict:
        """Titres vus par l'administrateur : /Users/{id}/Items (vérifié sur Jellyfin 13 et sur Emby) ; si un
        Jellyfin ne l'a plus, /Items avec userId en paramètre."""
        uid = self._admin_user()
        try:
            return self._get(f"/Users/{uid}/Items", params).json()
        except httpx.HTTPStatusError as e:
            if self.kind == "jellyfin" and e.response.status_code in (404, 405):
                return self._get("/Items", {**params, "userId": uid}).json()
            raise

    FIELDS = "Path,ProviderIds,ProductionYear,OriginalTitle,SeriesId,ParentId,IndexNumber,SeriesName,ImageTags,DateCreated,Genres,CommunityRating"

    def items(self, types: str, parent_id: str | None = None, streams: bool = False):
        """Titres des types demandés. streams : avec les flux vidéo et audio (qualité des films : 4K, HDR…)."""
        start = 0
        while True:
            params = {
                "Recursive": "true",
                "IncludeItemTypes": types,
                "Fields": self.FIELDS + (",MediaStreams" if streams else ""),
                "StartIndex": start,
                "Limit": 500,
            }
            if parent_id:
                params["ParentId"] = parent_id
            page = self._items_page(params)
            batch = page.get("Items") or []
            yield from batch
            start += len(batch)
            if not batch or start >= page.get("TotalRecordCount", start):
                break

    def recent(self, kind: str, n: int = 100) -> list[tuple[dict, str]]:
        """Derniers titres ajoutés (kind : Movie ou Series), du plus récent au plus ancien, chacun avec le nom de sa
        médiathèque (d'après son dossier) : un titre qui vient d'arriver, sans relire toute la bibliothèque."""
        page = self._items_page({"Recursive": "true", "IncludeItemTypes": kind, "SortBy": "DateCreated",
                                 "SortOrder": "Descending", "Limit": int(n), "Fields": self.FIELDS + ",MediaStreams"})
        libs = [(lib.get("Name") or "", _folder(loc)) for lib in self.libraries() for loc in lib.get("Locations") or []]
        out = []
        for it in page.get("Items") or []:
            p = _folder(it.get("Path") or "") + "/"
            hit = max(((name, loc) for name, loc in libs if loc and p.startswith(loc + "/")), key=lambda x: len(x[1]), default=("", ""))
            out.append((it, hit[0]))
        return out

    def seasons(self, series_id: str) -> list[dict]:
        return list(self.items("Season", parent_id=series_id))

    def notify_path(self, path: str) -> None:
        """Prévient le serveur qu'un dossier vient de changer, comme Radarr et Sonarr après un import : il le relit."""
        r = self.c.post(self.prefix + "/Library/Media/Updated", json={"Updates": [{"Path": path, "UpdateType": "Created"}]})
        r.raise_for_status()

    def children(self, parent_id: str) -> list[str]:
        """Titres d'une collection (identifiants), dans l'ordre d'Emby ou de Jellyfin."""
        page = self._items_page({"ParentId": parent_id, "Fields": "ProviderIds", "Limit": 2000})
        return [str(i["Id"]) for i in page.get("Items") or [] if i.get("Type") in ("Movie", "Series")]

    def item_full(self, item_id: str) -> dict:
        """Fiche complète d'un titre, telle que l'éditeur de métadonnées d'Emby ou de Jellyfin la renvoie."""
        return self._get(f"/Users/{self._admin_user()}/Items/{item_id}").json()

    def overview(self, item_id: str) -> str:
        """Résumé d'un titre (fiche d'un titre de la Médiathèque, retour du 2 janvier 2027)."""
        return (self.item_full(item_id).get("Overview") or "").strip()

    def update_item(self, item_id: str, dto: dict) -> None:
        """Enregistre une fiche modifiée (POST /Items/{id}, comme l'éditeur de métadonnées)."""
        r = self.c.post(f"{self.prefix}/Items/{item_id}", json=dto)
        r.raise_for_status()

    def collection_edit(self, cid: str, ids: list[str], add: bool) -> None:
        """Ajoute des titres à une collection, ou les en retire (POST ou DELETE /Collections/{id}/Items)."""
        if not ids:
            return
        r = (self.c.post if add else self.c.delete)(f"{self.prefix}/Collections/{cid}/Items", params={"Ids": ",".join(ids)})
        r.raise_for_status()

    def get_image(self, item_id: str, kind: str = "Primary", max_width: int | None = None):
        params = {"maxWidth": max_width} if max_width else None
        r = self._get(f"/Items/{item_id}/Images/{kind}", params)
        return r.content, r.headers.get("content-type", "image/jpeg")

    # -- écriture ----------------------------------------------------------
    def put_image(self, item_id: str, data: bytes, content_type: str, kind: str = "Primary") -> None:
        """Emby et Jellyfin attendent le corps encodé en base64, avec le type MIME de l'image."""
        r = self.c.post(
            f"{self.prefix}/Items/{item_id}/Images/{kind}",
            content=base64.b64encode(data),
            headers={"Content-Type": content_type},
        )
        r.raise_for_status()

    def refresh(self, item_id: str) -> None:
        r = self.c.post(
            f"{self.prefix}/Items/{item_id}/Refresh",
            params={
                "MetadataRefreshMode": "ValidationOnly",
                "ImageRefreshMode": "FullRefresh",
                "ReplaceAllImages": "false",
                "ReplaceAllMetadata": "false",
            },
        )
        r.raise_for_status()
