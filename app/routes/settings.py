"""Routes : réglages, à propos, quoi de neuf."""
from pathlib import Path

import httpx
from fastapi import APIRouter, Body

from .. import changelog, config, deps, i18n, tags
from ..arr import SERVICES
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
    if "import_dir" in patch:
        INDEX.build(cfg["import_dir"])
    # Radarr, Sonarr ou les plateformes changés : titres et tags relus tout de suite, sans attendre le scan
    keys = ("radarr_url", "radarr_key", "sonarr_url", "sonarr_key", "streaming_tags", "streaming_country")
    if any(before.get(k) != cfg.get(k) for k in keys):
        tags.start()
    return _public(cfg)


@router.post("/api/settings/test")
def test_settings(part: str = "", kind: str = "", typed: dict | None = Body(None)):
    """Teste les connexions de la partie ouverte des Réglages : « emby », « sources » (TMDB, et Fanart.tv si
    sa clé est renseignée) ; sans partie, tout, avec le dossier d'import. kind : type de serveur affiché dans
    Réglages › Serveur, choisi mais peut-être pas encore enregistré (c'est lui qui est vérifié)."""
    cfg = config.load()
    if kind:
        cfg = {**cfg, "server_kind": config.server_kind(kind)}
    # Radarr et Sonarr : les valeurs tapées, même pas encore enregistrées (une clé vide garde celle enregistrée)
    for k in ("radarr", "sonarr"):
        if typed and typed.get(k + "_url") is not None:
            cfg = {**cfg, k + "_url": config.arr_url(typed[k + "_url"])}
        if typed and str(typed.get(k + "_key") or "").strip():
            cfg = {**cfg, k + "_key": str(typed[k + "_key"]).strip()}
    out = {}
    if part in ("", "emby"):
        try:
            emby = deps.make_emby(cfg)
            # Le type choisi dans Réglages > Serveur est vérifié : un Jellyfin pris pour un Emby (ou l'inverse)
            # répondrait mal ou pas du tout, avec un message trompeur.
            found = emby.detect() or _detect_other(cfg, emby)
            if found and found != emby.kind:
                raise UserError(tr("Ce serveur est un {found}, pas un {name}", found=config.SERVERS[found][0],
                                   name=config.server_name(cfg)))
            info = emby.ping()
            # Page publique muette : Jellyfin se nomme aussi dans /System/Info (Emby y répond sans nom de produit).
            if not found and emby.kind == "emby" and "jellyfin" in str(info.get("ProductName") or "").lower():
                raise UserError(tr("Ce serveur est un Jellyfin, pas un {name}", name=config.server_name(cfg)))
            out["emby"] = {"ok": True, "detail": f"{info.get('ServerName', config.server_name(cfg))} {info.get('Version', '')}".strip()}
            try:  # médiathèques et types lus dès le test, pour Réglages > Emby (un échec ici ne change pas le test)
                _read_libraries(emby)
            except (ValueError, httpx.HTTPError):
                pass
        except (ValueError, httpx.HTTPError) as e:
            out["emby"] = {"ok": False, "detail": _why(e)}
    if part in ("", "sources"):
        if cfg["tmdb_enabled"]:  # source coupée : pas testée, pas interrogée
            try:
                deps.make_tmdb(cfg).ping()
                out["tmdb"] = {"ok": True, "detail": tr("clé valide")}
            except (ValueError, httpx.HTTPError) as e:
                out["tmdb"] = {"ok": False, "detail": _why(e)}
        if cfg["fanart_enabled"] and cfg["fanart_key"]:
            try:
                deps.make_fanart(cfg).ping()
                out["fanart"] = {"ok": True, "detail": tr("clé valide")}
            except (ValueError, httpx.HTTPError) as e:
                out["fanart"] = {"ok": False, "detail": _why(e)}
    if part in ("", "arr", *SERVICES):
        for k in [part] if part in SERVICES else SERVICES:
            if not (cfg[k + "_url"] or cfg[k + "_key"]):
                if part:
                    out[k] = {"ok": False, "detail": tr("adresse et clé à renseigner")}
                continue  # service non renseigné : rien à tester
            try:
                info = deps.make_arr(k, cfg).ping()
                out[k] = {"ok": True, "detail": f"{info['name']} {info['version']}".strip()}
            except (ValueError, httpx.HTTPError) as e:
                out[k] = {"ok": False, "detail": _why(e)}
    if part == "":
        root = Path(cfg["import_dir"])
        out["import"] = {"ok": root.is_dir(), "detail": tr("{n} affiche(s) indexée(s)", n=len(INDEX.local))
                         if root.is_dir() else tr("dossier introuvable")}
    return out
