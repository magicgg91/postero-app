"""Client SABnzbd (API, clé d'API) : téléchargements newsgroup, pause et reprise, retrait, place libre.

Demande de Guillaume du 25 décembre 2026 (« ajouter les clients newsgroup comme sabnzbd ou nzbget »), même interface
que les clients torrent (transmission.py) : la file réunit chaque téléchargement avec Radarr et Sonarr par son
identifiant (« SABnzbd_nzo_… », le downloadId de leur file) ; « hash » porte cet identifiant en minuscules, comme
les empreintes des torrents. Pas de partage : limits() n'a rien à régler. Comme pour Radarr et Sonarr, aucune
redirection vers une autre machine n'est suivie."""
import httpx

from . import tls
from .errors import UserError
from .i18n import tr

NAME = "SABnzbd"
# États d'une ligne de la file de SABnzbd vers ceux de Transmission (transmission.STATUS), que la file comprend
STATUS = {"downloading": "download", "fetching": "download", "grabbing": "download", "propagating": "download_wait",
          "queued": "download_wait", "paused": "stopped", "checking": "check", "verifying": "check",
          "repairing": "check", "extracting": "check", "moving": "check", "running": "check"}


def _secs(left: str) -> int:
    """Reste de SABnzbd (« 0:12:34 », « 1:02:03:04 ») en secondes ; -1 s'il n'est pas lisible."""
    try:
        parts = [int(x) for x in str(left or "").split(":")]
    except ValueError:
        return -1
    if not parts or len(parts) > 4:
        return -1
    s = 0
    for v, m in zip(reversed(parts), (1, 60, 3600, 86400)[:len(parts)], strict=True):
        s += v * m
    return s


def _mb(v) -> int:
    try:
        return int(float(v or 0) * (1 << 20))
    except (TypeError, ValueError):
        return 0


class SABnzbd:
    def __init__(self, url: str, key: str = "", transport=None):
        if not url:
            raise UserError(tr("{name} n'est pas configuré", name=NAME))
        if not url.lower().startswith(("http://", "https://")):
            raise UserError(tr("Adresse de {name} invalide (http:// ou https://)", name=NAME))
        if not key:
            raise UserError(tr("Clé d'API de {name} à renseigner", name=NAME))
        url = url.rstrip("/")
        self.url = url if url.endswith("/api") else url + "/api"
        self.key = key
        self.c = httpx.Client(verify=tls.CONTEXT, timeout=30, transport=transport, follow_redirects=False)

    def _api(self, mode: str, **params) -> dict:
        r = self.c.get(self.url, params={"mode": mode, "output": "json", "apikey": self.key, **params})
        if r.is_redirect:
            raise UserError(tr("{name} renvoie vers une autre page : adresse à vérifier (sous-dossier, proxy avec connexion)", name=NAME))
        if r.status_code in (401, 403):
            raise UserError(tr("Clé d'API de {name} refusée", name=NAME))
        if r.status_code == 404:
            raise UserError(tr("{name} ne répond pas comme une API ({where}) : adresse à vérifier", name=NAME, where=r.url.path))
        r.raise_for_status()
        try:
            d = r.json()
        except ValueError:
            raise UserError(tr("{name} ne répond pas comme une API ({where}) : adresse à vérifier", name=NAME,
                               where=r.url.path)) from None
        if isinstance(d, dict) and d.get("status") is False:
            err = str(d.get("error") or "")
            if "key" in err.lower():
                raise UserError(tr("Clé d'API de {name} refusée", name=NAME))
            raise UserError(f"{NAME} : {err}" if err else tr("{name} a refusé la demande", name=NAME))
        return d if isinstance(d, dict) else {}

    def _queue(self) -> dict:
        return self._api("queue", limit=500).get("queue") or {}

    def _ids(self, hashes: list[str]) -> list[str]:
        """Identifiants tels que SABnzbd les écrit (« SABnzbd_nzo_… ») : la file les donne en minuscules."""
        known = {str(s.get("nzo_id") or "").lower(): str(s.get("nzo_id") or "") for s in self._queue().get("slots") or []}
        return [known.get(h.lower(), h) for h in hashes]

    def ping(self) -> dict:
        v = self._api("version").get("version") or ""
        self._queue()  # la version répond sans clé : la file vérifie la clé
        return {"name": NAME, "version": str(v)}

    def torrents(self) -> list[dict]:
        q = self._queue()
        paused = bool(q.get("paused"))
        rate = int(float(q.get("kbpersec") or 0) * 1024)
        out = []
        for s in q.get("slots") or []:
            st = STATUS.get(str(s.get("status") or "").lower(), "download")
            if paused and st in ("download", "download_wait"):
                st = "stopped"
            size, left = _mb(s.get("mb")), _mb(s.get("mbleft"))
            live = st == "download" and rate and not any(o["rate"] for o in out)  # SABnzbd ne donne que le débit total
            out.append({"id": str(s.get("nzo_id") or ""), "hash": str(s.get("nzo_id") or "").lower(),
                        "name": s.get("filename") or "", "status": st,
                        "progress": round(1 - left / size, 4) if size else 0.0, "rate": rate if live else 0, "up": 0,
                        "eta": _secs(s.get("timeleft")) if st == "download" else -1, "ratio": 0.0, "error": "",
                        "size": size, "left": left, "dir": "", "finished": False, "added": 0,
                        "tags": [str(s["cat"])] if s.get("cat") and s.get("cat") != "*" else []})
        return out

    def stop(self, hashes: list[str] | None = None) -> None:
        """Met en pause ; sans liste, toute la file."""
        if not hashes:
            self._api("pause")
            return
        for i in self._ids(hashes):
            self._api("queue", name="pause", value=i)

    def start(self, hashes: list[str] | None = None) -> None:
        if not hashes:
            self._api("resume")
            return
        for i in self._ids(hashes):
            self._api("queue", name="resume", value=i)

    def remove(self, hashes: list[str], delete_data: bool = True) -> None:
        self._api("queue", name="delete", value=",".join(self._ids(hashes)), del_files=int(bool(delete_data)))

    def tag_info(self) -> dict:
        """Catégories de SABnzbd : une seule par téléchargement ; chacune avec son dossier final (relatif au dossier
        des téléchargements terminés s'il n'est pas complet)."""
        conf = self._api("get_config").get("config") or {}
        done = str((conf.get("misc") or {}).get("complete_dir") or "").rstrip("/")
        opts = []
        for c in conf.get("categories") or []:
            name, d = str(c.get("name") or ""), str(c.get("dir") or "")
            if name and name != "*":
                opts.append({"name": name, "dir": d if d.startswith("/") else (f"{done}/{d}" if d else done)})
        return {"multi": False, "options": opts, "none_dir": done}

    def set_tags(self, h: str, tags: list[str]) -> None:
        for i in self._ids([h]):
            self._api("change_cat", value=i, value2=tags[0] if tags else "*")

    def limits(self) -> dict:
        """Pas de partage en newsgroup ; le dossier des téléchargements terminés, pour la place libre."""
        misc = (self._api("get_config", section="misc").get("config") or {}).get("misc") or {}
        return {"ratio": 0.0, "ratio_on": False, "idle": 0, "idle_on": False, "dir": misc.get("complete_dir") or "",
                "editable": False, "idle_ok": False}

    def set_limits(self, ratio: float | None, idle: int | None) -> None:
        raise UserError(tr("Pas de partage avec {name}", name=NAME))

    def free_space(self, path: str) -> int | None:
        q = self._queue()
        try:
            return int(float(q.get("diskspace2") or q.get("diskspace1")) * (1 << 30))
        except (TypeError, ValueError):
            return None
