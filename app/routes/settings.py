"""Routes : réglages, à propos, quoi de neuf."""
import time
from pathlib import Path

import httpx
from fastapi import APIRouter, Body

from .. import changelog, config, db, deps, i18n, journal, tags, tpdb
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
            "seerr_url", "seerr_key")
    if any(before.get(k) != cfg.get(k) for k in keys):
        tags.start()
    return _public(cfg)


# Réglages › Connexions : un service par ligne, testé seul ; « Tout tester » passe sur ceux qui sont renseignés.
CONN = ("emby", "radarr", "sonarr", "seerr", "tmdb", "fanart")
FORGET = {"radarr": ("radarr_url", "radarr_key"), "sonarr": ("sonarr_url", "sonarr_key"), "seerr": ("seerr_url", "seerr_key"),
          "tmdb": ("tmdb_key",), "fanart": ("fanart_key",)}
TYPED = ("emby_url", "emby_key", "tmdb_key", "fanart_key", "radarr_url", "radarr_key", "sonarr_url", "sonarr_key",
         "seerr_url", "seerr_key")


def _typed(cfg: dict, typed: dict | None) -> dict:
    """Valeurs tapées dans les Réglages, même pas encore enregistrées : une adresse remplace l'enregistrée, une
    clé vide garde l'enregistrée (elle n'est jamais réaffichée)."""
    cfg = dict(cfg)
    for k, v in (typed or {}).items():
        if k not in TYPED or v is None:
            continue
        v = str(v).strip()
        if k.endswith("_key"):
            if v:
                cfg[k] = v
        else:
            cfg[k] = config.arr_url(v) if k in ("radarr_url", "sonarr_url", "seerr_url") else v.rstrip("/")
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


def _test_arr(k: str, cfg: dict) -> dict:
    try:
        info = (deps.make_seerr(cfg) if k == "seerr" else deps.make_arr(k, cfg)).ping()
        return {"ok": True, "detail": f"{info['name']} {info['version']}".strip()}
    except (ValueError, httpx.HTTPError) as e:
        detail = _why(e)
        try:
            url = httpx.URL(cfg.get(f"{k}_url") or "")
        except httpx.InvalidURL:
            url = None
        # Adresse sans port qui ne répond pas : souvent le port oublié (http://192.168.1.10 au lieu de :7878)
        if isinstance(e, httpx.ConnectError | httpx.TimeoutException) and url is not None and url.host and url.port is None:
            detail = tr("{why} : port oublié ? ({name} : {port} par défaut)", why=detail, name=NAMES[k], port=PORTS[k])
        return {"ok": False, "detail": detail}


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
    one = part in CONN
    out = {}
    if part in ("", "emby"):
        out["emby"] = _test_emby(cfg)
    if part in ("", "sources", "tmdb"):
        if one and not cfg["tmdb_key"]:
            out["tmdb"] = {"ok": False, "detail": tr("clé à renseigner")}
        elif cfg["tmdb_enabled"] or one:  # source coupée : pas testée par « Tout tester », sauf demande
            out["tmdb"] = _test_key(deps.make_tmdb, cfg)
    if part in ("", "sources", "fanart"):
        if one and not cfg["fanart_key"]:
            out["fanart"] = {"ok": False, "detail": tr("clé à renseigner")}
        elif cfg["fanart_key"] and (cfg["fanart_enabled"] or one):
            out["fanart"] = _test_key(deps.make_fanart, cfg)
    if part in ("", "arr", "seerr", *SERVICES):
        for k in [part] if part in NAMES else [*SERVICES, "seerr"] if part == "" else SERVICES:
            if not (cfg[k + "_url"] or cfg[k + "_key"]):
                if part:
                    out[k] = {"ok": False, "detail": tr("adresse et clé à renseigner")}
                continue  # service non renseigné : rien à tester
            out[k] = _test_arr(k, cfg)
    if part == "":
        root = Path(cfg["import_dir"])
        out["import"] = {"ok": root.is_dir(), "detail": tr("{n} affiche(s) indexée(s)", n=len(INDEX.local))
                         if root.is_dir() else tr("dossier introuvable")}
    last = db.meta_get("conn_tests") or {}
    now = time.time()
    for k, v in out.items():
        if k in CONN:
            last[k] = {**v, "at": now}
    db.meta_set("conn_tests", last)
    return out


@router.get("/api/connections")
def connections():
    """État de chaque service pour Réglages › Connexions : renseigné ou non, dernier test, dernière lecture
    réussie (scan pour le serveur, tags pour Radarr et Sonarr). ThePosterDB n'est jamais interrogé pour un test
    (accord du 8 décembre 2026 : une recherche à l'ouverture d'un titre, rien d'autre) : son état est lu ici."""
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
    for k, name in SERVICES.items():
        ok = k in counts and not err.startswith(name) and f"; {name}" not in err
        out[k] = {"set": bool(cfg[k + "_url"] and cfg[k + "_key"]), "url": cfg[k + "_url"],
                  "read": sync.get("at") if ok else None, "count": counts.get(k, 0)}
    out["seerr"] = {"set": bool(cfg["seerr_url"] and cfg["seerr_key"]), "url": cfg["seerr_url"]}
    for k in CONN:
        out[k]["last"] = last.get(k)
    return out


@router.post("/api/connections/{svc}/forget")
def forget(svc: str):
    """« Déconnecter » : adresse et clé effacées (le serveur multimédia, lui, ne se déconnecte pas)."""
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
