"""Titres importés par Radarr ou Sonarr, pas encore dans la Médiathèque (carte du 27 décembre 2026 : « 100% Wolf
importé », la fiche disait encore « Pas encore dans la médiathèque », même après un scan, car Emby ne l'avait pas
encore ajouté).

Plan validé par Guillaume :
1. le serveur multimédia est prévenu du dossier importé, en filet de sécurité (Radarr et Sonarr le font d'habitude) ;
2. ce seul titre est cherché sur le serveur (parmi ses derniers ajouts, par numéro TMDB ou TVDB, sinon par dossier) et
   ajouté à la Médiathèque sans scan complet ; nouvel essai à 2, 5, 15 et 60 minutes tant qu'il n'y est pas ;
3. la fiche minimale fait la même recherche à son ouverture (fiche complète si le titre est arrivé) ;
4. un titre importé depuis plus d'une heure et toujours absent est signalé dans Santé.

Serveur principal seulement : un titre que seul un serveur ajouté donnerait arrive au scan suivant."""
import logging
import threading
import time

import httpx

from . import db, deps
from .errors import UserError

log = logging.getLogger("postero.arrivals")

TRIES = (120, 300, 900, 3600)  # secondes après l'import
LATE = 3600  # signalé dans Santé au-delà
FORGET = 7 * 86400  # un titre jamais arrivé est oublié au bout d'une semaine
RECENT = 60  # derniers ajouts lus sur le serveur, films ou séries
_LOCK = threading.Lock()


def _key(instance: str, arr_id) -> str:
    return f"{instance}:{int(arr_id)}"


def _load() -> dict:
    return dict(db.meta_get("arrivals") or {})


def _save(d: dict) -> None:
    db.meta_set("arrivals", d)


def _folder(path: str) -> str:
    return str(path or "").replace("\\", "/").rstrip("/").casefold()


def _arr_row(instance: str, arr_id: int) -> tuple[str, str]:
    """Dossier et nom du titre chez Radarr ou Sonarr : ceux relus à la dernière synchronisation, sinon demandés au
    service."""
    for m in db.arr_media():
        if m["service"] == instance and int(m["arr_id"]) == int(arr_id) and m.get("path"):
            return m["path"], m.get("title") or ""
    try:
        m = deps.make_arr(instance).item(int(arr_id)) or {}
    except (ValueError, httpx.HTTPError):
        return "", ""
    return str(m.get("path") or ""), str(m.get("title") or "")


def _notify(path: str) -> None:
    """Prévient chaque serveur multimédia que ce dossier vient de changer ; un serveur injoignable est ignoré."""
    from . import servers  # import tardif : servers importe db
    for sid in [servers.PRIMARY] + [i["id"] for i in servers.extras() if i["url"] and i["key"]]:
        try:
            deps.make_server(sid).notify_path(path)
        except (ValueError, httpx.HTTPError, AttributeError) as e:
            log.info("Dossier importé non signalé à %s : %s", sid, e)


def note(instance: str, kind: str, arr_id: int, title: str, tmdb=None, tvdb=None, at: float | None = None) -> bool:
    """Un import de Radarr (kind movie) ou de Sonarr (series) dont le titre n'est pas dans la Médiathèque : le serveur
    est prévenu une fois, puis le titre est cherché aux heures prévues. Rend True pour un titre nouveau à suivre."""
    if not arr_id:
        return False
    k = _key(instance, arr_id)
    with _LOCK:
        d = _load()
        if k in d:
            return False
        path, name = _arr_row(instance, int(arr_id))
        d[k] = {"instance": instance, "kind": kind, "arr_id": int(arr_id), "title": name or title or "", "tmdb": int(tmdb) if tmdb else None,
                "tvdb": int(tvdb) if tvdb else None, "path": path, "at": at or time.time(), "tries": 0}
        _save(d)
    if path:
        _notify(path)
    return True


def _matches(a: dict, it: dict) -> bool:
    pi = {k.lower(): str(v) for k, v in (it.get("ProviderIds") or {}).items()}
    if a["kind"] == "movie" and a.get("tmdb") and pi.get("tmdb") == str(a["tmdb"]):
        return True
    if a["kind"] == "series" and ((a.get("tvdb") and pi.get("tvdb") == str(a["tvdb"])) or (a.get("tmdb") and pi.get("tmdb") == str(a["tmdb"]))):
        return True
    p, mine = _folder(it.get("Path") or ""), _folder(a.get("path") or "")
    return bool(mine) and (p == mine or p.startswith(mine + "/"))


def _in_library(a: dict) -> str | None:
    for i in db.all_items():
        if a["kind"] == "movie" and i["type"] == "Movie" and a.get("tmdb") and i.get("tmdb") == a["tmdb"]:
            return i["id"]
        if a["kind"] == "series" and i["type"] == "Series" and ((a.get("tvdb") and i.get("tvdb") == a["tvdb"])
                                                                 or (a.get("tmdb") and i.get("tmdb") == a["tmdb"])):
            return i["id"]
    return None


def find(a: dict, srv=None) -> str | None:
    """Cherche ce titre sur le serveur principal et l'ajoute à la Médiathèque (avec ses saisons) ; rend son
    identifiant, ou None s'il n'y est pas encore."""
    from .catalog import _row  # import tardif : catalog importe beaucoup
    if (iid := _in_library(a)):
        return iid
    srv = srv or deps.make_emby()
    for it, lib in srv.recent("Movie" if a["kind"] == "movie" else "Series", RECENT):
        if not _matches(a, it):
            continue
        rows = [_row(it, lib)]
        if a["kind"] == "series":
            rows += [_row(se, lib) for se in srv.seasons(str(it["Id"]))]
        db.add_items(rows)
        return str(it["Id"])
    return None


def check(now: float | None = None) -> list[str]:
    """Essais dus (2, 5, 15 et 60 minutes après l'import) ; rend les titres arrivés. Un titre arrivé, ou déjà là
    grâce à un scan, n'est plus suivi ; un titre jamais arrivé est oublié au bout d'une semaine."""
    now = now or time.time()
    d = _load()
    if not d:
        return []
    srv, came, changed = None, [], False
    for k, a in list(d.items()):
        if (iid := _in_library(a)):
            del d[k]
            changed = True
            continue
        if now - a["at"] > FORGET:
            del d[k]
            changed = True
            continue
        if a["tries"] >= len(TRIES) or now < a["at"] + TRIES[a["tries"]]:
            continue
        try:
            srv = srv or deps.make_emby()
            iid = find(a, srv)
        except (ValueError, httpx.HTTPError, KeyError) as e:
            log.info("Recherche de %s sur le serveur : %s", a["title"], e)
            iid = None
        a["tries"] = sum(1 for t in TRIES if now >= a["at"] + t)  # un essai manqué (Postero arrêté) n'est pas rejoué
        changed = True
        if iid:
            del d[k]
            came.append(a["title"])
    if changed:
        with _LOCK:
            cur = _load()
            for k in list(cur):
                if k not in d:
                    del cur[k]
                else:
                    cur[k] = d[k]
            _save(cur)
    return came


def now_for(instance: str, arr_id: int, kind: str, title: str, tmdb=None, tvdb=None) -> str | None:
    """Fiche minimale d'un titre dont Radarr ou Sonarr a le fichier : la même recherche, tout de suite."""
    a = _load().get(_key(instance, arr_id)) or {"instance": instance, "kind": kind, "arr_id": int(arr_id), "title": title,
                                                 "tmdb": tmdb, "tvdb": tvdb, "path": _arr_row(instance, int(arr_id))[0]}
    try:
        iid = find(a)
    except (ValueError, UserError, httpx.HTTPError, KeyError):
        return None
    if iid:
        with _LOCK:
            d = _load()
            if d.pop(_key(instance, arr_id), None) is not None:
                _save(d)
    return iid


def late(now: float | None = None) -> list[dict]:
    """Titres importés depuis plus d'une heure et toujours absents du serveur (Santé)."""
    now = now or time.time()
    return sorted((a for a in _load().values() if now - a["at"] >= LATE and not _in_library(a)), key=lambda a: a["at"])
