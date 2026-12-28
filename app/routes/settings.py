"""Routes : réglages, à propos, quoi de neuf."""
import time
from pathlib import Path

import httpx
from fastapi import APIRouter, Body
from pydantic import BaseModel, Field

from .. import changelog, config, conns, db, delete, deps, i18n, journal, servers, tags, tpdb
from ..arr import NAMES, PORTS, SERVICES
from ..catalog import _public, _read_libraries, _why
from ..deps import _detect_other
from ..errors import UserError
from ..i18n import tr
from ..importer import INDEX

router = APIRouter()



@router.get("/api/news")
def news():
    return {**changelog.news_state(), "entries": changelog.localized(changelog.ENTRIES, i18n.current())}


@router.post("/api/news")
def news_mark(body: dict):
    return changelog.mark(seen=body.get("seen"), dismissed=body.get("dismissed"))


@router.get("/api/about")
def about():
    """Version installée, liens du projet et sources d'affiches actives (réservé aux personnes connectées)."""
    cfg = config.load()
    sources = [k for k, on in (("tmdb", cfg["tmdb_enabled"] and cfg["tmdb_key"]),
                               ("fanart", cfg["fanart_enabled"] and cfg["fanart_key"]),
                               ("tpdb", cfg["tpdb_enabled"])) if on]
    return {"commit": changelog.installed_commit(), "version": changelog.VERSION, "repo": changelog.REPO,
            "developer": changelog.DEVELOPER, "check": not changelog.check_disabled(), "sources": sources}


@router.get("/api/update-check")
def update_check(force: bool = False):
    r = changelog.update_check(force)
    if r.get("upcoming"):  # entrées de la prochaine version, dans la langue de l'interface
        r = {**r, "upcoming": changelog.localized(r["upcoming"], i18n.current())}
    return r


@router.get("/api/settings")
def get_settings():
    return _public()


@router.put("/api/settings")
def put_settings(patch: dict):
    before = config.load()
    cfg = config.save(patch)
    journal.settings_changed(before, cfg)
    if "import_dir" in patch:
        INDEX.build(cfg["import_dir"])
    # Radarr, Sonarr ou les plateformes changés : titres et tags relus tout de suite, sans attendre le scan
    keys = ("radarr_url", "radarr_key", "sonarr_url", "sonarr_key", "streaming_tags", "streaming_country",
            "streaming_extra", "seerr_url", "seerr_key")
    if any(before.get(k) != cfg.get(k) for k in keys):
        tags.start()
    return _public(cfg)


# Réglages › Connexions : un service par ligne, testé seul ; « Tout tester » passe sur ceux qui sont renseignés.
# Clients de téléchargement : adresse, identifiant, mot de passe ; SABnzbd : adresse et clé d'API
DL = ("transmission", "qbittorrent", "rutorrent", "sabnzbd", "nzbget")
DL_KEYS = {k: (k + "_url", k + "_key") if k == "sabnzbd" else (k + "_url", k + "_user", k + "_password") for k in DL}
CONN = ("emby", "radarr", "sonarr", "seerr", "prowlarr", *DL, "tmdb", "fanart", "tpdb")
FORGET = {"radarr": ("radarr_url", "radarr_key"), "sonarr": ("sonarr_url", "sonarr_key"), "seerr": ("seerr_url", "seerr_key"),
          "prowlarr": ("prowlarr_url", "prowlarr_key"), **DL_KEYS,
          "tmdb": ("tmdb_key",), "fanart": ("fanart_key",)}
TYPED = ("emby_url", "emby_key", "tmdb_key", "fanart_key", "radarr_url", "radarr_key", "sonarr_url", "sonarr_key",
         "seerr_url", "seerr_key", "prowlarr_url", "prowlarr_key", *(x for k in DL for x in DL_KEYS[k]))
URLS = ("radarr_url", "sonarr_url", "seerr_url", "prowlarr_url", *(k + "_url" for k in DL))


def _typed(cfg: dict, typed: dict | None) -> dict:
    """Valeurs tapées dans les Réglages, même pas encore enregistrées : une adresse remplace l'enregistrée, une
    clé vide garde l'enregistrée (elle n'est jamais réaffichée)."""
    saved, cfg = cfg, dict(cfg)
    for k, v in (typed or {}).items():
        if k not in TYPED or v is None:
            continue
        v = str(v).strip()
        if k.endswith(("_key", "_password")):
            if v:
                cfg[k] = v
        else:
            cfg[k] = config.arr_url(v) if k in URLS else v.rstrip("/") if k.endswith("_url") else v
    # Adresse tapée sur un autre hôte ou port : la clé enregistrée n'y part pas (audit SEC-25)
    for uk, sks in config.URL_SECRETS.items():
        typed_key = "".join(str((typed or {}).get(k) or "") for k in sks)
        if uk in (typed or {}) and config.key_moved(saved.get(uk), cfg.get(uk), typed_key):
            for k in sks:
                cfg[k] = ""
    return cfg


def _test_emby(cfg: dict) -> dict:
    try:
        emby = deps.make_emby(cfg)
        # Le type choisi est vérifié : un Jellyfin pris pour un Emby (ou l'inverse) répondrait mal ou pas du tout,
        # avec un message trompeur.
        found = emby.detect() or _detect_other(cfg, emby)
        if found and found != emby.kind:
            raise UserError(tr("Ce serveur est un {found}, pas un {name}", found=config.SERVERS[found][0],
                               name=config.server_name(cfg)))
        info = emby.ping()
        # Page publique muette : Jellyfin se nomme aussi dans /System/Info (Emby y répond sans nom de produit).
        if not found and emby.kind == "emby" and "jellyfin" in str(info.get("ProductName") or "").lower():
            raise UserError(tr("Ce serveur est un Jellyfin, pas un {name}", name=config.server_name(cfg)))
        try:  # médiathèques et types lus dès le test, pour Réglages › Serveur (un échec ici ne change pas le test)
            _read_libraries(emby)
        except (ValueError, httpx.HTTPError):
            pass
        return {"ok": True, "detail": f"{info.get('ServerName', config.server_name(cfg))} {info.get('Version', '')}".strip()}
    except (ValueError, httpx.HTTPError) as e:
        return {"ok": False, "detail": _why(e)}


def _test_key(make, cfg: dict) -> dict:
    try:
        make(cfg).ping()
        return {"ok": True, "detail": tr("clé valide")}
    except (ValueError, httpx.HTTPError) as e:
        return {"ok": False, "detail": _why(e)}


def _test_arr(k: str, cfg: dict, make=None, raw_url: str | None = None) -> dict:
    """Test de Seerr, de la première instance de Radarr ou de Sonarr (k) ou d'une autre (make : son client)."""
    try:
        if make is not None:
            info = make().ping()
        else:
            info = (deps.make_seerr(cfg) if k == "seerr" else deps.make_prowlarr(cfg) if k == "prowlarr"
                    else deps.make_arr(k, cfg)).ping()
        return {"ok": True, "detail": f"{info['name']} {info['version']}".strip()}
    except (ValueError, httpx.HTTPError) as e:
        detail = _why(e)
        try:
            url = httpx.URL(raw_url if raw_url is not None else cfg.get(f"{k}_url") or "")
        except httpx.InvalidURL:
            url = None
        # Adresse sans port qui ne répond pas : souvent le port oublié (http://192.168.1.10 au lieu de :7878)
        if isinstance(e, httpx.ConnectError | httpx.TimeoutException) and url is not None and url.host and url.port is None:
            detail = tr("{why} : port oublié ? ({name} : {port} par défaut)", why=detail, name=NAMES[k], port=PORTS[k])
        return {"ok": False, "detail": detail}


def _test_server(kind: str, url: str, key: str) -> dict:
    """Test d'un serveur ajouté (ou à ajouter) : il répond, et c'est bien le type choisi."""
    if not (url and key):
        return {"ok": False, "detail": tr("adresse et clé à renseigner")}
    name = config.SERVERS[kind][0]
    try:
        srv = deps.new_server(kind, url, key)
        found = srv.detect() or _detect_other({"emby_url": url}, srv)
        if found and found != kind:
            raise UserError(tr("Ce serveur est un {found}, pas un {name}", found=config.SERVERS[found][0], name=name))
        info = srv.ping()
        return {"ok": True, "detail": f"{info.get('ServerName', name)} {info.get('Version', '')}".strip()}
    except (ValueError, httpx.HTTPError) as e:
        return {"ok": False, "detail": _why(e)}


def _test_dl(kind: str, cfg: dict) -> dict:
    """Client de téléchargement (Transmission, qBittorrent, ruTorrent, SABnzbd, NZBGet)."""
    if not cfg[kind + "_url"]:
        return {"ok": False, "detail": tr("adresse à renseigner")}
    try:
        info = deps.make_client(kind, cfg).ping()
        return {"ok": True, "detail": f"{info['name']} {info['version']}".strip()}
    except (ValueError, httpx.HTTPError) as e:
        return {"ok": False, "detail": _why(e)}


def _test_tpdb(cfg: dict) -> dict:
    """ThePosterDB, sur clic de « Tester » seulement : une requête légère (tpdb.ping)."""
    if not cfg["tpdb_enabled"]:
        return {"ok": False, "detail": tr("source coupée")}
    try:
        tpdb.ping(cfg)
        return {"ok": True, "detail": tr("site joignable, avec cookie") if cfg["tpdb_cookie"] else tr("site joignable, sans cookie")}
    except (ValueError, httpx.HTTPError) as e:
        return {"ok": False, "detail": _why(e)}


def _test_instance(i: dict) -> dict:
    """Test d'une instance de Radarr ou de Sonarr, avec son adresse et sa clé (peut-être pas encore enregistrées)."""
    if not (i.get("url") and i.get("key")):
        return {"ok": False, "detail": tr("adresse et clé à renseigner")}
    return _test_arr(i["kind"], {}, lambda: deps.new_arr(i["kind"], i["url"], i["key"], i.get("name") or ""), i["url"])


@router.post("/api/settings/test")
def test_settings(part: str = "", kind: str = "", typed: dict | None = Body(None)):
    """Teste les connexions. part : un service (« emby », « radarr », « sonarr », « tmdb », « fanart »), testé
    même s'il n'est pas renseigné (le message le dit) ; « sources » (TMDB et Fanart.tv) ou « arr » (Radarr et
    Sonarr) ; sans partie, tout ce qui est renseigné, avec le dossier d'import. kind : type de serveur choisi,
    peut-être pas encore enregistré (c'est lui qui est vérifié). typed : valeurs tapées, pas encore enregistrées.
    Le résultat de chaque service est gardé pour Réglages › Connexions."""
    cfg = _typed(config.load(), typed)
    if kind:
        cfg = {**cfg, "server_kind": config.server_kind(kind)}
    out = {}
    if part in ("", "emby"):
        out["emby"] = _test_emby(cfg)
    out.update(_test_sources(part, cfg))
    if part == "tpdb":  # jamais par « Tout tester » : une requête sur clic seulement (accord du 23 décembre 2026)
        out["tpdb"] = _test_tpdb(cfg)
    out.update({k: _test_dl(k, cfg) for k in DL if part == k or (part == "" and cfg[k + "_url"])})
    out.update(_test_arrs(part, cfg))
    if part == "":
        root = Path(cfg["import_dir"])
        out["import"] = {"ok": root.is_dir(), "detail": tr("{n} affiche(s) indexée(s)", n=len(INDEX.local))
                         if root.is_dir() else tr("dossier introuvable")}
    _keep_results(out)
    return out


def _test_sources(part: str, cfg: dict) -> dict:
    """TMDB et Fanart.tv : une source coupée n'est pas testée par « Tout tester », sauf demande."""
    one, out = part in CONN, {}
    if part in ("", "sources", "tmdb"):
        if one and not cfg["tmdb_key"]:
            out["tmdb"] = {"ok": False, "detail": tr("clé à renseigner")}
        elif cfg["tmdb_enabled"] or one:
            out["tmdb"] = _test_key(deps.make_tmdb, cfg)
    if part in ("", "sources", "fanart"):
        if one and not cfg["fanart_key"]:
            out["fanart"] = {"ok": False, "detail": tr("clé à renseigner")}
        elif cfg["fanart_key"] and (cfg["fanart_enabled"] or one):
            out["fanart"] = _test_key(deps.make_fanart, cfg)
    return out


def _test_arrs(part: str, cfg: dict) -> dict:
    """Radarr, Sonarr, Seerr, Prowlarr, puis les instances et serveurs multimédia ajoutés."""
    out = {}
    if part in ("", "arr", "seerr", "prowlarr", *SERVICES):
        for k in [part] if part in NAMES else [*SERVICES, "seerr", "prowlarr"] if part == "" else SERVICES:
            if cfg[k + "_url"] or cfg[k + "_key"]:
                out[k] = _test_arr(k, cfg)
            elif part:  # service non renseigné : rien à tester, sauf demande
                out[k] = {"ok": False, "detail": tr("adresse et clé à renseigner")}
    if part in ("", "arr"):  # instances ajoutées (« Sonarr 4K »…)
        out.update({i["id"]: _test_instance(i) for i in conns.listed(cfg) if not i["primary"]})
    if part in ("", "servers"):  # serveurs multimédia ajoutés
        out.update({i["id"]: _test_server(i["kind"], i["url"], i["key"]) for i in servers.extras()})
    return out


def _keep_results(out: dict) -> None:
    """Résultat de chaque service gardé pour Réglages › Connexions."""
    last, now = db.meta_get("conn_tests") or {}, time.time()
    last.update({k: {**v, "at": now} for k, v in out.items() if k in CONN or conns.kind_of(k) or servers.is_extra(k)})
    db.meta_set("conn_tests", last)


@router.get("/api/connections")
def connections():
    """État de chaque service pour Réglages › Connexions : renseigné ou non, dernier test, dernière lecture
    réussie (scan pour le serveur, tags pour Radarr et Sonarr). ThePosterDB n'est testé que sur clic de son bouton
    « Tester » (accord du 23 décembre 2026) ; son état (activé, cookie, pause) est lu ici."""
    cfg = config.load()
    last = db.meta_get("conn_tests") or {}
    sync = db.meta_get("tags_sync") or {}
    counts: dict[str, int] = {}
    for r in db.arr_media():
        counts[r["service"]] = counts.get(r["service"], 0) + 1
    err = str(sync.get("error") or "")
    out = {
        "emby": {"set": bool(cfg["emby_url"] and cfg["emby_key"]), "url": cfg["emby_url"],
                 "read": db.meta_get("last_scan"),
                 "count": sum(1 for r in db.all_items() if r["type"] in ("Movie", "Series"))},
        "tmdb": {"set": bool(cfg["tmdb_key"]), "enabled": bool(cfg["tmdb_enabled"])},
        "fanart": {"set": bool(cfg["fanart_key"]), "enabled": bool(cfg["fanart_enabled"])},
        "tpdb": {"set": True, "enabled": bool(cfg["tpdb_enabled"]), "cookie": bool(cfg["tpdb_cookie"]),
                 "paused": tpdb.PAUSE["until"] if tpdb.PAUSE["until"] > time.time() else None},
    }
    # Instances de Radarr et de Sonarr, dans l'ordre (la première de chaque service, puis les ajoutées) ; jamais la clé
    out["arr"] = []
    for i in conns.listed(cfg):
        name = i["name"]
        ok = i["id"] in counts and not err.startswith(name + " :") and f"; {name} :" not in err
        out["arr"].append({"id": i["id"], "kind": i["kind"], "name": name, "primary": i["primary"],
                           "set": bool(i["url"] and i["key"]), "url": i["url"],
                           "read": sync.get("at") if ok else None, "count": counts.get(i["id"], 0), "last": last.get(i["id"])})
    # Serveurs multimédia ajoutés (le principal est « emby ») ; jamais la clé
    scans = db.meta_get("server_scans") or {}
    out["servers"] = []
    for i in servers.extras():
        sc = scans.get(i["id"]) or {}
        out["servers"].append({"id": i["id"], "kind": i["kind"], "name": i["name"], "set": bool(i["url"] and i["key"]),
                               "url": i["url"], "read": sc.get("at") if sc.get("at") and not sc.get("error") else None,
                               "count": sc.get("count") or 0, "error": sc.get("error"), "last": last.get(i["id"])})
    out["seerr"] = {"set": bool(cfg["seerr_url"] and cfg["seerr_key"]), "url": cfg["seerr_url"]}
    out["prowlarr"] = {"set": bool(cfg["prowlarr_url"] and cfg["prowlarr_key"]), "url": cfg["prowlarr_url"]}
    for k in DL:
        out[k] = {"set": bool(cfg[k + "_url"] and (k != "sabnzbd" or cfg["sabnzbd_key"])), "url": cfg[k + "_url"],
                  "user": cfg.get(k + "_user", "")}
    for k in CONN:
        if k in out:
            out[k]["last"] = last.get(k)
    return out


class ConnIn(BaseModel):
    kind: str = Field("", max_length=10)
    name: str | None = Field(None, max_length=conns.NAME_MAX)
    url: str | None = Field(None, max_length=500)
    key: str | None = Field(None, max_length=500)


def _conn_event(state: str, i: dict) -> None:
    journal.log("settings", "connection", {"service": i["kind"], "name": i["name"], "state": state,
                                           "url": journal._host(i.get("url"))})


@router.post("/api/connections")
def conn_add(body: ConnIn):
    """« Ajouter un service » : une instance de Radarr ou de Sonarr (la première, ou une de plus), ou un serveur
    multimédia (le principal s'il n'y en a pas, sinon un de plus : ses titres sont lus au prochain scan)."""
    if body.kind in config.SERVERS:
        sid = servers.add(body.kind, body.name or "", body.url or "", body.key or "")
        _conn_event("added", servers.get(sid))
        return {"id": sid, **connections()}
    iid = conns.add(body.kind, body.name or "", body.url or "", body.key or "")
    _conn_event("added", conns.get(iid))
    tags.start()  # titres et tags de la nouvelle instance relus tout de suite
    return {"id": iid, **connections()}


@router.put("/api/connections/{iid}")
def conn_update(iid: str, body: ConnIn):
    """Modifie une instance : nom, adresse, clé (vide : gardée)."""
    if servers.is_extra(iid):
        before = servers.get(iid)
        after = servers.update(iid, body.name, body.url, body.key)
        if before and any(before.get(k) != after.get(k) for k in ("name", "url", "key")):
            _conn_event("changed", after)
        if before and (before.get("url") != after["url"] or before.get("key") != after["key"]):
            last = db.meta_get("conn_tests") or {}
            last.pop(iid, None)
            db.meta_set("conn_tests", last)
        return connections()
    if not conns.kind_of(iid):
        raise UserError(tr("Connexion introuvable"))
    before = conns.get(iid)
    after = conns.update(iid, body.name, body.url, body.key)
    if any(before.get(k) != after.get(k) for k in ("name", "url", "key")):
        _conn_event("changed", after)
    if before.get("url") != after["url"] or before.get("key") != after["key"]:
        last = db.meta_get("conn_tests") or {}
        last.pop(iid, None)
        db.meta_set("conn_tests", last)
        tags.start()
    return connections()


@router.post("/api/connections/test")
def conn_test(body: ConnIn, iid: str = ""):
    """Teste une instance avec les valeurs tapées (une clé vide : l'enregistrée) ; gardé si elle existe déjà."""
    if body.kind in config.SERVERS or servers.is_extra(iid):
        cur = servers.get(iid) if servers.is_extra(iid) else None
        kind = cur["kind"] if cur else body.kind
        url = config.arr_url(body.url) if body.url else (cur or {}).get("url") or ""
        keep = "" if cur and config.key_moved(cur["url"], url, body.key) else (cur or {}).get("key") or ""  # SEC-25
        r = _test_server(kind, url, (body.key or "").strip() or keep)
        if cur:
            last = db.meta_get("conn_tests") or {}
            last[iid] = {**r, "at": time.time()}
            db.meta_set("conn_tests", last)
        return r
    cur = conns.get(iid) if iid and conns.kind_of(iid) else None
    kind = cur["kind"] if cur else body.kind
    if kind not in SERVICES:
        raise UserError(tr("Service inconnu"))
    url = config.arr_url(body.url) if body.url else (cur or {}).get("url") or ""
    keep = "" if cur and config.key_moved(cur["url"], url, body.key) else (cur or {}).get("key") or ""  # SEC-25
    i = {"kind": kind, "name": body.name or (cur or {}).get("name") or "", "url": url,
         "key": (body.key or "").strip() or keep}
    r = _test_arr(kind, {}, lambda: deps.new_arr(kind, i["url"], i["key"], i["name"]), i["url"]) if i["url"] and i["key"] \
        else {"ok": False, "detail": tr("adresse et clé à renseigner")}
    if cur and (cur["url"] or cur["key"]):
        last = db.meta_get("conn_tests") or {}
        last[iid] = {**r, "at": time.time()}
        db.meta_set("conn_tests", last)
    return r


@router.post("/api/connections/{svc}/forget")
def forget(svc: str):
    """« Déconnecter » : adresse et clé effacées (le serveur multimédia principal, lui, ne se déconnecte pas)."""
    if servers.is_extra(svc):  # un serveur ajouté : supprimé, avec les titres que lui seul donnait
        gone = servers.remove(svc)
        _conn_event("removed", gone)
        last = db.meta_get("conn_tests") or {}
        last.pop(svc, None)
        db.meta_set("conn_tests", last)
        return _public()
    if conns.kind_of(svc):  # une instance de Radarr ou de Sonarr : supprimée
        with tags.WRITE:  # une synchronisation en cours n'écrit plus ses titres
            gone = conns.remove(svc)
            db.arr_clear(svc)
        _conn_event("removed", gone)
        last = db.meta_get("conn_tests") or {}
        last.pop(svc, None)
        db.meta_set("conn_tests", last)
        delete.forget_instance(svc)
        tags.start()
        return _public()
    if svc not in FORGET:
        raise UserError(tr("Ce service ne se déconnecte pas"))
    before = config.load()
    config.forget(FORGET[svc])
    journal.settings_changed(before, config.load())
    last = db.meta_get("conn_tests") or {}
    last.pop(svc, None)
    db.meta_set("conn_tests", last)
    if svc in SERVICES:
        db.arr_clear(svc)  # titres et tags de ce service retirés tout de suite
        tags.start()
    return _public()
