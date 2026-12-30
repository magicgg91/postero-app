"""Client NZBGet (JSON-RPC, identifiant et mot de passe) : téléchargements newsgroup, pause et reprise, retrait,
place libre.

Demande de Guillaume du 25 décembre 2026 (« ajouter les clients newsgroup comme sabnzbd ou nzbget »), même interface
que les clients torrent (transmission.py). Radarr et Sonarr confient chaque NZB avec un paramètre « drone » (un
identifiant à 32 caractères) qui devient le downloadId de leur file ; sans lui, c'est le numéro NZBID. « hash »
porte cet identifiant, comme les empreintes des torrents ; les commandes passent par le NZBID. editqueue suit la
forme de NZBGet 18 et suivants (commande, paramètre, numéros). Pas de partage : limits() n'a rien à régler. Comme
pour Radarr et Sonarr, aucune redirection vers une autre machine n'est suivie."""
import httpx

from . import tls
from .errors import UserError
from .i18n import tr

NAME = "NZBGet"
# États d'un groupe de NZBGet vers ceux de Transmission (transmission.STATUS), que la file comprend ; le reste
# (vérification, réparation, décompression, script) est l'après-téléchargement
STATUS = {"QUEUED": "download_wait", "PAUSED": "stopped", "DOWNLOADING": "download", "FETCHING": "download"}


def _big(d: dict, name: str) -> int:
    """Taille en octets : NZBGet la coupe en deux entiers de 32 bits (…Lo, …Hi), ou la donne en Mo."""
    if f"{name}Lo" in d:
        return int(d.get(f"{name}Hi") or 0) * (1 << 32) + int(d.get(f"{name}Lo") or 0)
    return int(float(d.get(f"{name}MB") or 0) * (1 << 20))


class NZBGet:
    def __init__(self, url: str, user: str = "", password: str = "", transport=None):
        if not url:
            raise UserError(tr("{name} n'est pas configuré", name=NAME))
        if not url.lower().startswith(("http://", "https://")):
            raise UserError(tr("Adresse de {name} invalide (http:// ou https://)", name=NAME))
        url = url.rstrip("/")
        self.url = url if url.endswith("/jsonrpc") else url + "/jsonrpc"
        auth = httpx.BasicAuth(user, password) if user or password else None
        self.c = httpx.Client(verify=tls.CONTEXT, auth=auth, timeout=30, transport=transport, follow_redirects=False)

    def _rpc(self, method: str, *params):
        r = self.c.post(self.url, json={"version": "1.1", "method": method, "params": list(params), "id": 1})
        if r.status_code in (401, 403):
            raise UserError(tr("Identifiant ou mot de passe de {name} refusé", name=NAME))
        if r.is_redirect:
            raise UserError(tr("{name} renvoie vers une autre page : adresse à vérifier (sous-dossier, proxy avec connexion)", name=NAME))
        if r.status_code == 404:
            raise UserError(tr("{name} ne répond pas comme une API ({where}) : adresse à vérifier", name=NAME, where=r.url.path))
        r.raise_for_status()
        try:
            d = r.json()
        except ValueError:
            raise UserError(tr("{name} ne répond pas comme une API ({where}) : adresse à vérifier", name=NAME,
                               where=r.url.path)) from None
        if d.get("error"):
            e = d["error"]
            raise UserError(f"{NAME} : {e.get('message') if isinstance(e, dict) else e}")
        return d.get("result")

    @staticmethod
    def _id(g: dict) -> str:
        drone = next((str(p.get("Value") or "") for p in g.get("Parameters") or [] if p.get("Name") == "drone"), "")
        return (drone or str(g.get("NZBID") or "")).lower()

    def _nzbids(self, hashes: list[str]) -> list[int]:
        want = {h.lower() for h in hashes}
        return [int(g["NZBID"]) for g in self._rpc("listgroups", 0) or [] if self._id(g) in want]

    def _edit(self, command: str, hashes: list[str], param: str = "") -> None:
        ids = self._nzbids(hashes)
        if ids and not self._rpc("editqueue", command, param, ids):
            raise UserError(tr("{name} a refusé la demande", name=NAME))

    def ping(self) -> dict:
        return {"name": NAME, "version": str(self._rpc("version") or "")}

    def torrents(self) -> list[dict]:
        st = self._rpc("status") or {}
        paused, rate = bool(st.get("DownloadPaused")), int(st.get("DownloadRate") or 0)
        out = []
        for g in self._rpc("listgroups", 0) or []:
            s = STATUS.get(str(g.get("Status") or "").upper(), "check")
            if paused and s in ("download", "download_wait"):
                s = "stopped"
            size, left = _big(g, "FileSize"), _big(g, "RemainingSize")
            live = s == "download" and rate and not any(o["rate"] for o in out)  # NZBGet ne donne que le débit total
            out.append({"id": int(g.get("NZBID") or 0), "hash": self._id(g), "name": g.get("NZBName") or "", "status": s,
                        "progress": round(1 - left / size, 4) if size else 0.0, "rate": rate if live else 0, "up": 0,
                        "eta": int(left / rate) if live else -1, "ratio": 0.0,
                        "error": "", "size": size, "left": left, "dir": g.get("DestDir") or "", "finished": False, "added": 0,
                        "tags": [str(g["Category"])] if g.get("Category") else []})
        return out

    def stop(self, hashes: list[str] | None = None) -> None:
        """Met en pause ; sans liste, tout le téléchargement."""
        if hashes:
            self._edit("GroupPause", hashes)
        else:
            self._rpc("pausedownload")

    def start(self, hashes: list[str] | None = None) -> None:
        if hashes:
            self._edit("GroupResume", hashes)
        else:
            self._rpc("resumedownload")

    def remove(self, hashes: list[str], delete_data: bool = True) -> None:
        self._edit("GroupFinalDelete" if delete_data else "GroupDelete", hashes)

    def tag_info(self) -> dict:
        """Catégories de NZBGet : une seule par téléchargement ; chacune avec son dossier final (le sien, sinon celui
        des téléchargements terminés, suivi du nom de la catégorie si AppendCategoryDir est activé)."""
        conf = {str(c.get("Name")): str(c.get("Value") or "") for c in self._rpc("config") or []}
        dest, append = conf.get("DestDir", "").rstrip("/"), conf.get("AppendCategoryDir", "yes").lower() != "no"
        opts = []
        for k, name in conf.items():
            if k.startswith("Category") and k.endswith(".Name") and name:
                own = conf.get(k[:-5] + ".DestDir", "")
                opts.append({"name": name, "dir": own or (f"{dest}/{name}" if append and dest else dest)})
        return {"multi": False, "options": opts, "none_dir": dest}

    def set_tags(self, h: str, tags: list[str]) -> None:
        """Change la catégorie et applique ses réglages (dossier final, scripts) au téléchargement."""
        self._edit("GroupApplyCategory", [h], tags[0] if tags else "")

    def limits(self) -> dict:
        """Pas de partage en newsgroup ; le dossier des téléchargements terminés, pour la place libre."""
        conf = {str(c.get("Name")): str(c.get("Value") or "") for c in self._rpc("config") or []}
        return {"ratio": 0.0, "ratio_on": False, "idle": 0, "idle_on": False, "dir": conf.get("DestDir", ""),
                "editable": False, "idle_ok": False}

    def set_limits(self, ratio: float | None, idle: int | None) -> None:
        raise UserError(tr("Pas de partage avec {name}", name=NAME))

    def free_space(self, path: str) -> int | None:
        st = self._rpc("status") or {}
        return _big(st, "FreeDiskSpace") if "FreeDiskSpaceLo" in st or "FreeDiskSpaceMB" in st else None
