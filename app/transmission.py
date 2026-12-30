"""Client Transmission (RPC) : téléchargements, pause et reprise, retrait, limites de partage, place libre.

Reprise d'arr-mcp (décisions de Guillaume du 22 décembre 2026). Le RPC demande un en-tête X-Transmission-Session-Id,
donné par une première réponse 409 ; l'identifiant et le mot de passe (facultatifs) partent en Basic. Comme pour
Radarr et Sonarr, aucune redirection vers une autre machine n'est suivie."""
import httpx

from . import tls
from .errors import UserError
from .i18n import tr

FIELDS = ["id", "hashString", "name", "status", "percentDone", "rateDownload", "rateUpload", "eta", "uploadRatio",
          "error", "errorString", "totalSize", "leftUntilDone", "downloadDir", "isFinished", "seedRatioLimit",
          "seedRatioMode", "addedDate", "doneDate", "labels"]
MOVE_WAIT = 10  # secondes d'attente de la réponse à un déplacement (voir move)
# Codes d'état de Transmission
STATUS = {0: "stopped", 1: "check_wait", 2: "check", 3: "download_wait", 4: "download", 5: "seed_wait", 6: "seed"}


class Transmission:
    def __init__(self, url: str, user: str = "", password: str = "", transport=None):
        if not url:
            raise UserError(tr("{name} n'est pas configuré", name="Transmission"))
        if not url.lower().startswith(("http://", "https://")):
            raise UserError(tr("Adresse de {name} invalide (http:// ou https://)", name="Transmission"))
        url = url.rstrip("/")
        self.url = url if url.endswith("/rpc") else url + "/transmission/rpc"
        auth = httpx.BasicAuth(user, password) if user or password else None
        self.c = httpx.Client(verify=tls.CONTEXT, auth=auth, timeout=30, transport=transport, follow_redirects=False)
        self.sid = ""

    def _rpc(self, method: str, _timeout: float | None = None, **args) -> dict:
        extra = {"timeout": httpx.Timeout(30, read=_timeout)} if _timeout else {}
        for _ in range(2):
            r = self.c.post(self.url, json={"method": method, "arguments": args}, headers={"X-Transmission-Session-Id": self.sid},
                            **extra)
            if r.status_code == 409:  # premier appel : l'identifiant de session est dans la réponse
                self.sid = r.headers.get("X-Transmission-Session-Id", "")
                continue
            break
        if r.status_code == 401:
            raise UserError(tr("Identifiant ou mot de passe de {name} refusé", name="Transmission"))
        if r.is_redirect:
            raise UserError(tr("{name} renvoie vers une autre page : adresse à vérifier (sous-dossier, proxy avec connexion)", name="Transmission"))
        r.raise_for_status()
        try:
            d = r.json()
        except ValueError:
            raise UserError(tr("{name} ne répond pas comme une API ({where}) : adresse à vérifier", name="Transmission",
                               where=r.url.path)) from None
        if d.get("result") != "success":
            raise UserError(str(d.get("result") or tr("Transmission a refusé la demande")))
        return d.get("arguments") or {}

    def ping(self) -> dict:
        s = self._rpc("session-get", fields=["version", "rpc-version"])
        return {"name": "Transmission", "version": str(s.get("version") or "").split(" ")[0]}

    def torrents(self) -> list[dict]:
        out = []
        for t in self._rpc("torrent-get", fields=FIELDS).get("torrents") or []:
            out.append({"id": int(t["id"]), "hash": str(t.get("hashString") or "").lower(), "name": t.get("name") or "",
                        "status": STATUS.get(int(t.get("status") or 0), ""), "progress": float(t.get("percentDone") or 0),
                        "rate": int(t.get("rateDownload") or 0), "up": int(t.get("rateUpload") or 0),
                        "eta": int(t.get("eta") if t.get("eta") is not None else -1), "ratio": float(t.get("uploadRatio") or 0),
                        "error": t.get("errorString") if t.get("error") else "", "size": int(t.get("totalSize") or 0),
                        "left": int(t.get("leftUntilDone") or 0), "dir": t.get("downloadDir") or "",
                        "finished": bool(t.get("isFinished")), "added": int(t.get("addedDate") or 0),
                        "tags": [str(x) for x in t.get("labels") or [] if str(x)]})
        return out

    def stop(self, hashes: list[str] | None = None) -> None:
        """Met en pause ; sans liste, tout."""
        self._rpc("torrent-stop", **({"ids": hashes} if hashes else {}))

    def start(self, hashes: list[str] | None = None) -> None:
        self._rpc("torrent-start", **({"ids": hashes} if hashes else {}))

    def remove(self, hashes: list[str], delete_data: bool = True) -> None:
        self._rpc("torrent-remove", ids=hashes, **{"delete-local-data": bool(delete_data)})

    def move(self, hashes: list[str], location: str) -> bool:
        """Change le dossier des torrents ; leurs fichiers y sont déplacés par Transmission. Transmission ne répond
        qu'une fois les fichiers déplacés (retour du 30 décembre 2026 : fenêtre restée ouverte, la demande abandonnée
        au bout de 30 s) : sans réponse en 10 s, la demande est partie et le déplacement continue. False dans ce cas."""
        try:
            self._rpc("torrent-set-location", _timeout=MOVE_WAIT, ids=hashes, location=location, move=True)
        except httpx.ReadTimeout:
            return False
        return True

    def tag_info(self) -> dict:
        """Tags (libellés de Transmission 3 et suivants) : plusieurs par torrent ; ceux déjà posés sont proposés."""
        return {"multi": True, "options": [{"name": n, "dir": ""} for n in sorted({x for t in self.torrents() for x in t["tags"]}, key=str.lower)]}

    def set_tags(self, h: str, tags: list[str]) -> None:
        self._rpc("torrent-set", ids=[h], labels=tags)

    def limits(self) -> dict:
        """Limites de partage : ratio et inactivité (minutes), avec leur état, et le dossier de téléchargement."""
        s = self._rpc("session-get", fields=["seedRatioLimit", "seedRatioLimited", "idle-seeding-limit",
                                             "idle-seeding-limit-enabled", "download-dir"])
        return {"ratio": float(s.get("seedRatioLimit") or 0), "ratio_on": bool(s.get("seedRatioLimited")),
                "idle": int(s.get("idle-seeding-limit") or 0), "idle_on": bool(s.get("idle-seeding-limit-enabled")),
                "dir": s.get("download-dir") or "", "editable": True, "idle_ok": True}

    def set_limits(self, ratio: float | None, idle: int | None) -> None:
        """Ratio maximal (None : pas de limite) et minutes d'inactivité avant l'arrêt du partage (None : pas de limite)."""
        self._rpc("session-set", **{"seedRatioLimited": ratio is not None, "seedRatioLimit": float(ratio or 0),
                                    "idle-seeding-limit-enabled": idle is not None, "idle-seeding-limit": int(idle or 0)})

    def free_space(self, path: str) -> int | None:
        return int(self._rpc("free-space", path=path).get("size-bytes") or 0)
