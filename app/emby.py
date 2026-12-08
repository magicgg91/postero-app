"""Client Emby : lecture de la bibliothèque, lecture/envoi d'images, rafraîchissement."""
import base64

import httpx


class Emby:
    def __init__(self, url: str, key: str, transport=None):
        base = (url or "").strip().rstrip("/")
        if base.endswith("/emby"):
            base = base[:-5]
        if not base:
            raise ValueError("URL d'Emby non renseignée")
        if not key:
            raise ValueError("Clé API d'Emby non renseignée")
        self.c = httpx.Client(
            base_url=base,
            headers={"X-Emby-Token": key, "Accept": "application/json"},
            timeout=30,
            transport=transport,
        )
        self._uid = None

    # -- bas niveau --------------------------------------------------------
    def _get(self, path: str, params: dict | None = None) -> httpx.Response:
        r = self.c.get("/emby" + path, params=params)
        r.raise_for_status()
        return r

    def _admin_user(self) -> str:
        if not self._uid:
            users = self._get("/Users").json()
            admin = next((u for u in users if (u.get("Policy") or {}).get("IsAdministrator")), None)
            self._uid = (admin or users[0])["Id"]
        return self._uid

    # -- lecture -----------------------------------------------------------
    def ping(self) -> dict:
        return self._get("/System/Info").json()

    def libraries(self) -> list[dict]:
        return self._get("/Library/VirtualFolders").json()

    def _items_page(self, params: dict) -> dict:
        try:
            return self._get("/Items", params).json()
        except httpx.HTTPStatusError as e:
            if e.response.status_code in (400, 401, 403, 404):
                return self._get(f"/Users/{self._admin_user()}/Items", params).json()
            raise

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
        """L'API Emby attend le corps encodé en base64, avec le type MIME de l'image."""
        r = self.c.post(
            f"/emby/Items/{item_id}/Images/{kind}",
            content=base64.b64encode(data),
            headers={"Content-Type": content_type},
        )
        r.raise_for_status()

    def refresh(self, item_id: str) -> None:
        r = self.c.post(
            f"/emby/Items/{item_id}/Refresh",
            params={
                "MetadataRefreshMode": "ValidationOnly",
                "ImageRefreshMode": "FullRefresh",
                "ReplaceAllImages": "false",
                "ReplaceAllMetadata": "false",
            },
        )
        r.raise_for_status()
