"""Client Emby et Jellyfin : lecture de la bibliothèque, lecture/envoi d'images, rafraîchissement.

Jellyfin vient d'Emby et garde la même API pour ce qu'utilise Postero. Deux différences : Emby préfixe ses
chemins par /emby et lit la clé dans X-Emby-Token ; Jellyfin n'a pas de préfixe et lit la clé dans
Authorization (« MediaBrowser Token="…" »)."""
import base64

import httpx


NAMES = {"emby": "Emby", "jellyfin": "Jellyfin"}
OF = {"emby": "d'Emby", "jellyfin": "de Jellyfin"}  # « URL d'Emby », « URL de Jellyfin »


class Emby:
    def __init__(self, url: str, key: str, transport=None, kind: str = "emby"):
        self.kind = kind if kind in NAMES else "emby"
        base = (url or "").strip().rstrip("/")
        if self.kind == "emby" and base.endswith("/emby"):
            base = base[:-5]
        if not base:
            raise ValueError(f"URL {OF[self.kind]} non renseignée")
        if not key:
            raise ValueError(f"Clé API {OF[self.kind]} non renseignée")
        self.prefix = "/emby" if self.kind == "emby" else ""
        auth = {"X-Emby-Token": key} if self.kind == "emby" else {"Authorization": f'MediaBrowser Token="{key}"'}
        self.c = httpx.Client(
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

    def libraries(self) -> list[dict]:
        return self._get("/Library/VirtualFolders").json()

    def _items_page(self, params: dict) -> dict:
        """Une page de titres. D'abord avec la clé seule ; refusée, ou vide au premier appel d'une médiathèque,
        la demande est refaite au nom de l'administrateur. Jellyfin peut en effet répondre une liste vide, sans
        erreur, à la clé seule (vu chez un ami de Guillaume le 11 décembre 2026 : connexion OK, 0 titre au scan)."""
        if self._as_user:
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
        """Titres vus par l'administrateur : Jellyfin prend userId en paramètre (/Users/{id}/Items y est
        ancien), Emby le prend dans le chemin."""
        uid = self._admin_user()
        if self.kind == "jellyfin":
            return self._get("/Items", {**params, "userId": uid}).json()
        return self._get(f"/Users/{uid}/Items", params).json()

    FIELDS = "Path,ProviderIds,ProductionYear,OriginalTitle,SeriesId,ParentId,IndexNumber,SeriesName,ImageTags,DateCreated"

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
