"""Client ruTorrent (XML-RPC de rTorrent) : téléchargements, pause et reprise, retrait, place libre.

Demande de Guillaume du 23 décembre 2026, branché comme Transmission (même interface, voir dlclients.py).
L'adresse est celle de ruTorrent : les appels passent par son plugin rpc (/plugins/rpc/rpc.php), sinon par /RPC2 ;
une adresse qui finit par .php ou /RPC2 est prise telle quelle. Identifiant et mot de passe (facultatifs) partent
en Basic. Les limites de partage restent celles de rTorrent (groupes de ratio) : pas réglables depuis Postero.
Retrait avec les fichiers : convention du plugin erasedata (d.custom5 = 1), comme ruTorrent. Comme pour Radarr et
Sonarr, aucune redirection vers une autre machine n'est suivie."""
import xmlrpc.client
from urllib.parse import quote, unquote

import defusedxml.xmlrpc
import httpx

from . import tls
from .errors import UserError
from .i18n import tr

# Réponses de ruTorrent lues sans entités XML ni DTD (audit SEC-32 du 27 décembre 2026)
defusedxml.xmlrpc.monkey_patch()

NAME = "ruTorrent"
FIELDS = ["d.hash=", "d.name=", "d.state=", "d.is_active=", "d.complete=", "d.size_bytes=", "d.left_bytes=",
          "d.down.rate=", "d.up.rate=", "d.ratio=", "d.message=", "d.directory=", "d.custom=addtime",
          "d.is_hash_checking=", "d.custom1="]


class RuTorrent:
    def __init__(self, url: str, user: str = "", password: str = "", transport=None):
        if not url:
            raise UserError(tr("{name} n'est pas configuré", name=NAME))
        if not url.lower().startswith(("http://", "https://")):
            raise UserError(tr("Adresse de {name} invalide (http:// ou https://)", name=NAME))
        url = url.rstrip("/")
        given = url.lower().endswith((".php", "/rpc2"))
        self.base = url.rsplit("/plugins/", 1)[0] if "/plugins/" in url else (url.rsplit("/", 1)[0] if given else url)
        self.tries = [url] if given else [url + "/plugins/rpc/rpc.php", url + "/RPC2"]
        auth = httpx.BasicAuth(user, password) if user or password else None
        self.c = httpx.Client(verify=tls.CONTEXT, auth=auth, timeout=30, transport=transport, follow_redirects=False)

    def _rpc(self, method: str, *params):
        body = xmlrpc.client.dumps(tuple(params), method, allow_none=False).encode()
        for i, ep in enumerate(self.tries):
            r = self.c.post(ep, content=body, headers={"Content-Type": "text/xml"})
            if r.status_code == 404 and i + 1 < len(self.tries):
                continue
            if r.status_code == 401:
                raise UserError(tr("Identifiant ou mot de passe de {name} refusé", name=NAME))
            if r.is_redirect:
                raise UserError(tr("{name} renvoie vers une autre page : adresse à vérifier (sous-dossier, proxy avec connexion)", name=NAME))
            if r.status_code == 404:
                raise UserError(tr("{name} ne répond pas comme une API ({where}) : adresse à vérifier", name=NAME, where=r.url.path))
            r.raise_for_status()
            try:
                out = xmlrpc.client.loads(r.content, use_builtin_types=True)[0]
            except xmlrpc.client.Fault as e:
                raise UserError(f"{NAME} : {e.faultString}") from None
            except Exception:  # noqa: BLE001 — réponse qui n'est pas du XML-RPC
                raise UserError(tr("{name} ne répond pas comme une API ({where}) : adresse à vérifier", name=NAME,
                                   where=r.url.path)) from None
            self.tries = [ep]  # la bonne adresse, gardée
            return out[0] if out else None
        return None

    def _multi(self, calls: list[tuple[str, list]]) -> list:
        res = self._rpc("system.multicall", [{"methodName": m, "params": p} for m, p in calls]) or []
        for x in res:
            if isinstance(x, dict) and "faultString" in x:
                raise UserError(f"{NAME} : {x['faultString']}")
        return res

    def ping(self) -> dict:
        return {"name": "rTorrent", "version": str(self._rpc("system.client_version") or "")}

    def torrents(self) -> list[dict]:
        out = []
        for row in self._rpc("d.multicall2", "", "main", *FIELDS) or []:
            (h, name, state, active, complete, size, left, down, up, ratio, msg, folder, added, checking, *rest) = row
            label = unquote(str(rest[0] or "")).strip() if rest else ""
            size, left, down = int(size or 0), int(left or 0), int(down or 0)
            msg = str(msg or "")
            status = ("check" if int(checking or 0) else "stopped" if not int(state or 0) or not int(active or 0)
                      else "seed" if int(complete or 0) else "download")
            err = msg if msg and not msg.lower().startswith(("tracker:", "timeout was reached")) else ""
            try:
                added = int(str(added or "0").strip() or 0)
            except ValueError:
                added = 0
            out.append({"id": str(h), "hash": str(h).lower(), "name": name or "", "status": status,
                        "progress": (1 - left / size) if size else 0.0, "rate": down, "up": int(up or 0),
                        "eta": int(left / down) if down and left else (0 if not left else -1),
                        "ratio": int(ratio or 0) / 1000, "error": err, "size": size, "left": left, "dir": folder or "",
                        "finished": bool(int(complete or 0)), "added": added, "tags": [label] if label else []})
        return out

    def tag_info(self) -> dict:
        """Libellé de ruTorrent : un seul par torrent ; ceux déjà posés sont proposés."""
        return {"multi": False, "options": [{"name": n, "dir": ""} for n in sorted({x for t in self.torrents() for x in t["tags"]}, key=str.lower)]}

    def set_tags(self, h: str, tags: list[str]) -> None:
        self._rpc("d.custom1.set", h.upper(), quote(tags[0] if tags else "", safe=""))

    def _hashes(self, hashes: list[str] | None) -> list[str]:
        return [h.upper() for h in hashes] if hashes else [t["id"] for t in self.torrents()]

    def stop(self, hashes: list[str] | None = None) -> None:
        """Met en pause ; sans liste, tout."""
        hs = self._hashes(hashes)
        if hs:
            self._multi([("d.stop", [h]) for h in hs])

    def start(self, hashes: list[str] | None = None) -> None:
        hs = self._hashes(hashes)
        if hs:  # d.start relance un torrent arrêté, d.resume un torrent en pause
            self._multi([c for h in hs for c in (("d.start", [h]), ("d.resume", [h]))])

    def remove(self, hashes: list[str], delete_data: bool = True) -> None:
        calls: list[tuple[str, list]] = []
        for h in (x.upper() for x in hashes):
            if delete_data:
                calls.append(("d.custom5.set", [h, "1"]))
            calls += [("d.delete_tied", [h]), ("d.erase", [h])]
        self._multi(calls)

    def limits(self) -> dict:
        """Dossier de téléchargement ; les limites de partage de rTorrent ne se règlent pas d'ici."""
        return {"ratio": 0.0, "ratio_on": False, "idle": 0, "idle_on": False,
                "dir": str(self._rpc("directory.default") or ""), "editable": False, "idle_ok": False}

    def set_limits(self, ratio: float | None, idle: int | None) -> None:
        raise UserError(tr("Les limites de partage de rTorrent se règlent dans ruTorrent"))

    def free_space(self, path: str) -> int | None:
        """Place libre d'après le plugin diskspace de ruTorrent ; None s'il n'est pas là."""
        try:
            r = self.c.get(self.base + "/plugins/diskspace/action.php")
            if r.status_code != 200:
                return None
            v = r.json().get("free")
            return int(v) if v is not None else None
        except (ValueError, httpx.HTTPError, AttributeError):
            return None
