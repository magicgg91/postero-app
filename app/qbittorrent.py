"""Client qBittorrent (API WebUI v2) : téléchargements, pause et reprise, retrait, limites de partage, place libre.

Demande de Guillaume du 23 décembre 2026, branché comme Transmission (même interface, voir dlclients.py). Connexion
par identifiant et mot de passe (cookie de session), facultatifs quand qBittorrent dispense le réseau local de
connexion ; l'en-tête Referer est celui de qBittorrent (protection CSRF de la WebUI). Comme pour Radarr et Sonarr,
aucune redirection vers une autre machine n'est suivie."""
import json

import httpx

from . import tls
from .errors import UserError
from .i18n import tr

NAME = "qBittorrent"
# États de qBittorrent vers ceux de Transmission (transmission.STATUS), que la file comprend
STATUS = {"uploading": "seed", "forcedUP": "seed", "stalledUP": "seed", "queuedUP": "seed_wait",
          "pausedUP": "stopped", "stoppedUP": "stopped", "pausedDL": "stopped", "stoppedDL": "stopped",
          "queuedDL": "download_wait", "checkingDL": "check", "checkingUP": "check", "checkingResumeData": "check",
          "allocating": "check", "moving": "check", "downloading": "download", "forcedDL": "download",
          "stalledDL": "download", "metaDL": "download", "forcedMetaDL": "download"}
INFINITE = 8640000  # ETA « inconnue » de qBittorrent (100 jours)


class QBittorrent:
    def __init__(self, url: str, user: str = "", password: str = "", transport=None):
        if not url:
            raise UserError(tr("{name} n'est pas configuré", name=NAME))
        if not url.lower().startswith(("http://", "https://")):
            raise UserError(tr("Adresse de {name} invalide (http:// ou https://)", name=NAME))
        url = url.rstrip("/")
        self.url = url[:-7] if url.endswith("/api/v2") else url
        self.user, self.password = user, password
        self.c = httpx.Client(verify=tls.CONTEXT, timeout=30, transport=transport, follow_redirects=False, headers={"Referer": self.url + "/"})
        self.logged = False

    def _login(self) -> None:
        r = self.c.post(self.url + "/api/v2/auth/login", data={"username": self.user, "password": self.password})
        if r.status_code == 403:
            raise UserError(tr("{name} bloque cette adresse après trop d'échecs de connexion : réessayez plus tard", name=NAME))
        self._check(r)
        if r.text.strip() != "Ok.":
            raise UserError(tr("Identifiant ou mot de passe de {name} refusé", name=NAME))
        self.logged = True

    def _check(self, r: httpx.Response) -> None:
        if r.is_redirect:
            raise UserError(tr("{name} renvoie vers une autre page : adresse à vérifier (sous-dossier, proxy avec connexion)", name=NAME))
        if r.status_code == 404:
            raise UserError(tr("{name} ne répond pas comme une API ({where}) : adresse à vérifier", name=NAME, where=r.url.path))
        r.raise_for_status()

    def _call(self, method: str, path: str, **kw) -> httpx.Response:
        if (self.user or self.password) and not self.logged:
            self._login()
        r = self.c.request(method, self.url + "/api/v2/" + path, **kw)
        if r.status_code == 403:  # pas connecté, ou session expirée
            if not (self.user or self.password):
                raise UserError(tr("{name} demande un identifiant et un mot de passe", name=NAME))
            if self.logged:
                self.logged = False
                return self._call(method, path, **kw)
            raise UserError(tr("Identifiant ou mot de passe de {name} refusé", name=NAME))
        return r

    def _get(self, path: str, **params):
        r = self._call("GET", path, params=params)
        self._check(r)
        return r

    def _json(self, path: str, **params):
        r = self._get(path, **params)
        try:
            return r.json()
        except ValueError:
            raise UserError(tr("{name} ne répond pas comme une API ({where}) : adresse à vérifier", name=NAME,
                               where=r.url.path)) from None

    def _post(self, path: str, data: dict) -> httpx.Response:
        r = self._call("POST", path, data=data)
        self._check(r)
        return r

    def ping(self) -> dict:
        return {"name": NAME, "version": self._get("app/version").text.strip().lstrip("v")}

    def torrents(self) -> list[dict]:
        out = []
        for t in self._json("torrents/info") or []:
            state, progress = str(t.get("state") or ""), float(t.get("progress") or 0)
            eta = int(t.get("eta") if t.get("eta") is not None else -1)
            err = {"error": tr("Erreur de qBittorrent"), "missingFiles": tr("Fichiers manquants")}.get(state, "")
            out.append({"id": str(t.get("hash") or ""), "hash": str(t.get("hash") or "").lower(), "name": t.get("name") or "",
                        "status": STATUS.get(state, "stopped" if err else "download"), "progress": progress,
                        "rate": int(t.get("dlspeed") or 0), "up": int(t.get("upspeed") or 0),
                        "eta": -1 if eta >= INFINITE else eta, "ratio": float(t.get("ratio") or 0), "error": err,
                        "size": int(t.get("size") or t.get("total_size") or 0), "left": int(t.get("amount_left") or 0),
                        "dir": t.get("save_path") or "", "finished": progress >= 1, "added": int(t.get("added_on") or 0),
                        "tags": [x.strip() for x in str(t.get("tags") or "").split(",") if x.strip()]})
        return out

    def _act(self, new: str, old: str, hashes: list[str] | None) -> None:
        """stop / start depuis qBittorrent 5, pause / resume avant."""
        data = {"hashes": "|".join(hashes) if hashes else "all"}
        r = self._call("POST", "torrents/" + new, data=data)
        if r.status_code == 404:
            r = self._call("POST", "torrents/" + old, data=data)
        self._check(r)

    def stop(self, hashes: list[str] | None = None) -> None:
        """Met en pause ; sans liste, tout."""
        self._act("stop", "pause", hashes)

    def start(self, hashes: list[str] | None = None) -> None:
        self._act("start", "resume", hashes)

    def remove(self, hashes: list[str], delete_data: bool = True) -> None:
        self._post("torrents/delete", {"hashes": "|".join(hashes), "deleteFiles": "true" if delete_data else "false"})

    def move(self, hashes: list[str], location: str) -> bool:
        """Change le dossier des torrents ; qBittorrent déplace leurs fichiers après avoir répondu : False, le
        déplacement est en cours."""
        self._post("torrents/setLocation", {"hashes": "|".join(hashes), "location": location})
        return False

    def tag_info(self) -> dict:
        """Tags de qBittorrent : plusieurs par torrent ; tous ceux qui existent sont proposés."""
        return {"multi": True, "options": [{"name": str(n), "dir": ""} for n in sorted(self._json("torrents/tags") or [], key=lambda x: str(x).lower())]}

    def set_tags(self, h: str, tags: list[str]) -> None:
        """Ajoute les tags qui manquent (qBittorrent crée les nouveaux) et retire les autres."""
        cur = next(([x.strip() for x in str(t.get("tags") or "").split(",") if x.strip()]
                    for t in self._json("torrents/info", hashes=h) or []), [])
        add, rem = [x for x in tags if x not in cur], [x for x in cur if x not in tags]
        if add:
            self._post("torrents/addTags", {"hashes": h, "tags": ",".join(add)})
        if rem:
            self._post("torrents/removeTags", {"hashes": h, "tags": ",".join(rem)})

    def limits(self) -> dict:
        """Limites de partage : ratio et inactivité (minutes, qBittorrent 4.6 et après), avec leur état, et le dossier
        de téléchargement."""
        p = self._json("app/preferences")
        idle_ok = "max_inactive_seeding_time" in p
        return {"ratio": float(p.get("max_ratio") or 0) if p.get("max_ratio_enabled") else 0.0,
                "ratio_on": bool(p.get("max_ratio_enabled")),
                "idle": max(0, int(p.get("max_inactive_seeding_time") or 0)) if idle_ok else 0,
                "idle_on": bool(p.get("max_inactive_seeding_time_enabled")) if idle_ok else False,
                "dir": p.get("save_path") or "", "editable": True, "idle_ok": idle_ok}

    def set_limits(self, ratio: float | None, idle: int | None) -> None:
        """Ratio maximal (None : pas de limite) et minutes d'inactivité avant l'arrêt du partage (None : pas de limite)."""
        prefs: dict = {"max_ratio_enabled": ratio is not None}
        if ratio is not None:
            prefs["max_ratio"] = float(ratio)
        if "max_inactive_seeding_time" in self._json("app/preferences"):
            prefs["max_inactive_seeding_time_enabled"] = idle is not None
            if idle is not None:
                prefs["max_inactive_seeding_time"] = int(idle)
        elif idle is not None:
            raise UserError(tr("Cette version de {name} ne règle pas l'inactivité (qBittorrent 4.6 ou plus récent)", name=NAME))
        self._post("app/setPreferences", {"json": json.dumps(prefs)})

    def free_space(self, path: str) -> int | None:
        """Place libre du disque de téléchargement (celui que qBittorrent surveille)."""
        st = (self._json("sync/maindata") or {}).get("server_state") or {}
        v = st.get("free_space_on_disk")
        return int(v) if v is not None else None
