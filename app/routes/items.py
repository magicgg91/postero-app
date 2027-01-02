"""Routes : scan, liste et fiche des titres, propositions des sources (TMDB, ThePosterDB, Fanart.tv)."""
import io
import json
import threading
import time
import urllib.parse
from typing import Literal

import httpx
from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi import Path as PathParam
from pydantic import BaseModel, Field

from collections import Counter, OrderedDict

from .. import analysis, config, images, conns, db, delete, deps, genre_names, journal, fanart, notify, paths, servers, similar, stats, streaming, tags, tpdb
from ..badges import state as badges_state  # « badges » est aussi un paramètre de la liste
from ..repose import state as repose_state  # « repose » aussi
from ..catalog import (
    NEW_DAYS,
    poster_version,
    SCAN_LOCK,
    TYPES,
    FILE_KEYS,
    UNKNOWN_KEYS,
    VIDEO_KINDS,
    Filters,
    _by_id,
    _collection_query,
    _display,
    _full_quality,
    _is_new,
    _keep,
    _libraries,
    _no_tmdb,
    _next_scan,
    _read_libraries,
    _scan,
    _season_badges,
    _status,
    _tag_ok,
    _walk,
    file_fails,
    status_list,
)
from ..errors import UserError, public
from ..i18n import tr
from ..images import open_image
from ..importer import INDEX
from ..tmdb import brief, logos_from, posters_from

router = APIRouter()



@router.post("/api/scan")
def scan():
    with SCAN_LOCK:  # un seul scan à la fois (bouton et scan automatique)
        r = _scan()
        r.pop("new", None)
        r["badges_new"] = len(r["badges_new"])
        return r


def _filters(type: str, library: list[str], q: str, status: list[str], xstatus: bool, tag: list[str], xtag: bool,
             file: dict | None = None, notag: list[str] | None = None, **flags) -> Filters:
    """Tag : « avec » (tag) et « sans » (notag) ; l'ancien « Exclure » (xtag, liens et filtres enregistrés) passe
    ses tags en « sans »."""
    with_, without = [x for x in tag if x], [x for x in notag or [] if x]
    if xtag:
        with_, without = [], with_ + without
    return Filters(type=type, library=[x for x in library if x], q=q, status=status_list(status), xstatus=xstatus,
                   tags=with_, notags=list(dict.fromkeys(without)),
                   **{k: [x for x in v if x] for k, v in (file or {}).items()}, **flags)


def _sizes(by_id: dict, fidx: dict, idx: dict | None) -> dict:
    """Taille de chaque film et série, pour le tri par taille."""
    return {i: stats.size_of(it, fidx, idx) for i, it in by_id.items() if it["type"] in ("Movie", "Series")}


def _order_sizes(sort: str, by_id: dict, fidx: dict | None, idx: dict | None) -> dict | None:
    """Taille (tri size) ou excédent sur la taille attendue (tri excess) de chaque titre ; None pour les autres tris."""
    if sort == "size":
        return _sizes(by_id, fidx or {}, idx)
    if sort == "excess":
        return {i: t.get("excess") or 0 for i, t in (fidx or {}).items()}
    return None


def _file_params(*values) -> dict:
    d = dict(zip(FILE_KEYS, values, strict=True))
    d["genre"] = [genre_names.canon(g) for g in d["genre"]]  # « Comedy » d'un ancien lien : « Comédie »
    return d


def _tag_index(by_id: dict, f: Filters) -> dict | None:
    return tags.index(by_id) if f.tags or f.notags or tags.configured() else None


@router.get("/api/items")
def list_items(type: str = "", library: list[str] = Query([]), q: str = "", status: list[str] = Query([]),
               xstatus: bool = False, missing: bool = False, new: bool = False, badges: bool = False,
               notmdb: bool = False, repose: bool = False, sort: str = "alpha", limit: int = 60, offset: int = 0,
               tag: list[str] = Query([]), xtag: bool = False, notag: list[str] = Query([]),
               res: list[str] = Query([]), hdr: list[str] = Query([]),
               vcodec: list[str] = Query([]), acodec: list[str] = Query([]), version: list[str] = Query([]),
               lang: list[str] = Query([]), sub: list[str] = Query([]), gb: list[str] = Query([]),
               year: list[str] = Query([]), genre: list[str] = Query([]), note: list[str] = Query([]),
               plat: list[str] = Query([]), fit: list[str] = Query([]), score: list[str] = Query([]),
               reco: list[str] = Query([]), ids: bool = False, request: Request = None):
    """Liste de la Médiathèque. Plusieurs valeurs d'un filtre : paramètre répété (library, status, tag, et les filtres
    Fichier res, hdr, vcodec, acodec, version, lang, sub) ; xstatus exclut les états cochés ; tag et notag : avec, sans ces tags.
    ids : tous les titres du filtre, sans page ni compteurs (« Tout le filtre » de la sélection) : [numéro, taille]."""
    cfg = config.load()
    key = (tuple((k, v) for k, v in sorted((request.query_params.multi_items() if request else []))
                 if k not in ("limit", "offset", "ids")),
           db.data_gen(), db.files_version(), INDEX.gen, json.dumps(cfg, sort_keys=True, default=str),
           repr(config.exclude_rules(cfg)))  # la variable EXCLUDE_DIRS compte aussi
    with _LIST_LOCK:
        hit = _LIST_CACHE.get(key) if request else None
        if hit and time.time() - hit["ts"] < LIST_TTL:
            _LIST_CACHE.move_to_end(key)
    if not (hit and time.time() - hit["ts"] < LIST_TTL):
        hit = _list_compute(type, library, q, status, xstatus, missing, new, badges, notmdb, repose, sort, tag, xtag,
                            notag, res, hdr, vcodec, acodec, version, lang, sub, gb, year, genre, note, plat, fit, score,
                            reco)
        if request:
            with _LIST_LOCK:
                _LIST_CACHE[key] = hit
                while len(_LIST_CACHE) > LIST_KEPT:
                    _LIST_CACHE.popitem(last=False)
    by_id, fidx, idx, out = hit["by_id"], hit["fidx"], hit["idx"], hit["out"]
    if ids:
        return {"total": len(out), "ids": [[it["id"], stats.size_of(it, fidx, idx)] for it in out]}
    page = [dict(it) for it in out[offset: offset + limit]]  # copies : la page reçoit ses colonnes, pas le cache
    _season_badges(page, by_id)
    poster_version(page)
    stats.page_extra(page, fidx, idx, config.load())
    return {"total": len(out), "size": hit["size"], "items": page, **hit["libs"], "counts": hit["counts"],
            "lib_counts": hit["lib_counts"], "lib_seasons": hit["lib_seasons"], "tag_counts": hit["tag_counts"],
            "new_days": NEW_DAYS, "file_counts": hit["file_counts"],
            "last_scan": db.meta_get("last_scan"),
            "tags": sorted({n for tn in tags.labels().values() for n in tn.values()}) if tags.configured() else [],
            "score_on": bool(config.load().get("score_enabled", True)),
            "arr": bool(tags.configured()), "platforms": {k: v[0] for k, v in streaming.platforms().items()},
            "subs": [k for k in streaming.platforms() if k in (config.load().get("streaming_tags") or {})]}


# Liste filtrée de la Médiathèque gardée par filtres et par version des données (titres, fichiers, réglages, index des
# affiches à importer) : changer de page ou y revenir ne refait pas le parcours des 4 200 titres (audit de performance
# du 27 décembre 2026). Au plus 60 s : « Nouveau » dépend de l'heure.
LIST_TTL = 60
LIST_KEPT = 8
_LIST_CACHE: OrderedDict = OrderedDict()
_LIST_LOCK = threading.Lock()


def _list_compute(type, library, q, status, xstatus, missing, new, badges, notmdb, repose, sort, tag, xtag, notag, res,
                  hdr, vcodec, acodec, version, lang, sub, gb, year, genre, note, plat, fit, score, reco) -> dict:
    by_id = _by_id()
    fp = _file_params(res, hdr, vcodec, acodec, version, lang, sub, gb, year, genre, note, plat, fit, score, reco)
    # Les saisons ne sont pas une catégorie (choix du 9 décembre 2026) : la grille d'une médiathèque de séries
    # ne montre que les séries, les saisons sont comptées à côté (« 310 · 1 599 saisons ») et s'ouvrent depuis
    # la fiche de leur série. type=Season les liste encore (ancien lien, API).
    f = _filters("" if type != "Season" else type, library, q, status, xstatus, tag, xtag, fp, notag=notag, missing=missing,
                 new=new, badges=badges, notmdb=notmdb, repose=repose, sort=sort)
    idx = _tag_index(by_id, f)
    fidx = stats.filter_index(by_id, idx, config.load())
    file_c: dict[str, Counter] = {k: Counter() for k in FILE_KEYS}
    redo = badges_state(by_id)
    replaced = repose_state(by_id)
    out = []
    # Compteurs des filtres, chacun avec les autres filtres : par état d'affiche, par médiathèque (sans le type :
    # toutes les catégories restent dans la liste), saisons par médiathèque, par tag, et pour les cases
    # « sans affiche », « nouveaux »… (sans compter ces cases elles-mêmes).
    counts = {"todo": 0, "redhead": 0, "done": 0, "ignored": 0, "all": 0, "missing": 0, "new": 0, "badges": 0,
              "notmdb": 0, "repose": 0}
    lib_counts: dict[str, int] = {}
    lib_seasons: dict[str, int] = {}
    tag_counts: dict[str, int] = {}
    bare = f.model_copy(update={"tags": [], "notags": [], **{k: [] for k in FILE_KEYS}})
    sizes = _order_sizes(f.sort, by_id, fidx, idx)
    for it, s, matches, lib_ok, flags_ok, status_ok in _walk(by_id, bare, redo=redo, replaced=replaced, sizes=sizes):
        # Les collections ont leur page (sous-menu de Médiathèque, maquette 8 du 23 décembre 2026) : la grille ne
        # montre que les films et les séries ; type=BoxSet les liste encore (ancien lien, API).
        if it["type"] == "BoxSet" and type != "BoxSet":
            continue
        tag_ok = _tag_ok(it, f, idx, tags.NONE)
        fails = file_fails(it, f, fidx)
        base_ok, flags_ok = flags_ok, flags_ok and not fails
        season = it["type"] == "Season" and type != "Season"
        if flags_ok and tag_ok and status_ok:
            c = lib_seasons if season else lib_counts
            c[it["library"]] = c.get(it["library"], 0) + 1
        if season or not lib_ok or (type and it["type"] != type):
            continue
        if base_ok and tag_ok and status_ok and it["id"] in fidx:
            t = fidx[it["id"]]
            for k in FILE_KEYS:  # chaque filtre Fichier compté avec les autres (un seul manqué : celui-là)
                if fails and fails != [k]:
                    continue
                v = t.get(k)
                file_c[k].update(v if isinstance(v, set) else [v] if v else ["?"] if k in UNKNOWN_KEYS else [])
        if fails:
            continue
        if flags_ok and status_ok and idx and it["id"] in idx:
            for t in idx[it["id"]]["tags"] or [tags.NONE]:
                tag_counts[t] = tag_counts.get(t, 0) + 1
        if not tag_ok:
            continue
        if status_ok:
            counts["missing"] += not it["has_primary"]
            counts["new"] += _is_new(it)
            counts["badges"] += it["id"] in redo
            counts["notmdb"] += _no_tmdb(it)
            counts["repose"] += it["id"] in replaced
        if not flags_ok:
            continue
        for k in ("todo", "redhead", "done", "ignored", "all"):
            counts[k] += _keep(s, k)
        if status_ok:
            out.append({**it, "display": _display(it), "status": s, "redhead": len(matches), "new": _is_new(it),
                        "badges_redo": it["id"] in redo})
    total_size = sum(stats.size_of(it, fidx, idx) or 0 for it in out if it["type"] != "Season")
    return {"ts": time.time(), "by_id": by_id, "fidx": fidx, "idx": idx, "out": out, "size": total_size,
            "counts": counts, "lib_counts": lib_counts, "lib_seasons": lib_seasons, "tag_counts": tag_counts,
            "file_counts": stats.file_counts(file_c) if fidx else {},
            "libs": _libraries(by_id if type == "BoxSet" else {k: v for k, v in by_id.items() if v["type"] != "BoxSet"})}


class SavedFilterIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    query: str = Field(max_length=2000)


SAVED_MAX = 50  # filtres enregistrés au plus


@router.get("/api/filters")
def saved_filters():
    """Mes filtres : filtres de la Médiathèque enregistrés (nom et adresse de la liste, sans la page) ; en tête,
    « Place récupérable » (mes plateformes, sans tag protégé), d'après les réglages. Il se supprime comme les autres
    (retour du 26 décembre 2026) ; enregistré sous son nom après changement, le filtre enregistré prend sa place."""
    rec = stats.recoverable_query(config.load())
    have = db.filters_list()
    name = tr("Place récupérable")
    off = db.meta_get("rec_filter_off") or any(f["name"].casefold() == name.casefold() for f in have)
    return {"filters": have, "builtin": [{"id": "rec", "name": name, "query": rec}] if rec and not off else []}


@router.post("/api/filters")
def saved_filter_put(body: SavedFilterIn):
    name = " ".join(body.name.split())
    query = body.query.lstrip("?")
    if not name:
        raise UserError(tr("Donnez un nom au filtre"))
    if "://" in query or query.startswith("/"):
        raise UserError(tr("Filtre invalide"))
    have = db.filters_list()
    if len(have) >= SAVED_MAX and name not in {f["name"] for f in have}:
        raise UserError(tr("{n} filtres au plus : supprimez-en un d'abord", n=SAVED_MAX))
    return {"id": db.filter_save(name, query), "filters": db.filters_list()}


@router.delete("/api/filters/rec")
def saved_filter_rec_delete():
    """« Place récupérable » retiré de Mes filtres (la tuile de l'Accueil reste)."""
    db.meta_set("rec_filter_off", True)
    return {"filters": db.filters_list()}


@router.delete("/api/filters/{fid}")
def saved_filter_delete(fid: int):
    if not db.filter_delete(fid):
        raise HTTPException(404, tr("Filtre inconnu"))
    return {"filters": db.filters_list()}


@router.get("/api/emby/libraries")
def emby_libraries():
    """Médiathèques d'Emby vues au dernier scan (ordre d'Emby) : type dans Emby, titres par type, gérée
    (au moins un film, une série, une saison ou une collection) et coupée ou non dans Réglages > Emby."""
    skip = set(config.load().get("skip_libraries") or [])
    counts: dict[str, dict] = {}
    for it in _by_id(skipped=True).values():
        c = counts.setdefault(it["library"], {})
        c[it["type"]] = c.get(it["type"], 0) + 1
    if db.meta_get("library_kinds") is None:  # types jamais lus (version précédente) : on les lit une fois
        try:
            _read_libraries(deps.make_emby())
        except (ValueError, httpx.HTTPError):
            pass
    kinds = db.meta_get("library_kinds") or {}
    order = db.meta_get("libraries") or []
    names = order + sorted((n for n in counts if n not in order), key=str.casefold)
    # Gérée : d'après son contenu au dernier scan ; avant tout scan, d'après son type dans Emby.
    scanned = db.meta_get("last_scan") is not None
    return [{"name": n, "kind": kinds.get(n), "counts": {t: counts[n][t] for t in TYPES if t in counts.get(n, {})},
             "managed": n in counts or (not scanned and kinds.get(n) in VIDEO_KINDS), "scanned": scanned,
             "enabled": n not in skip} for n in names]


@router.get("/api/items/{item_id}/overview")
def item_overview(item_id: str):
    """Résumé du titre, demandé au serveur qui le donne à l'ouverture de sa fiche (retour du 2 janvier 2027) ; vide si
    le serveur n'en a pas ou ne répond pas."""
    if item_id not in _by_id():
        raise HTTPException(404, tr("Titre inconnu : lancer un scan"))
    try:
        srv, rid = deps.server_for(item_id, config.load())
        text = srv.overview(rid)
    except (httpx.HTTPError, UserError, ValueError, KeyError, IndexError):
        text = ""
    return {"overview": text[:4000]}


@router.get("/api/items/{item_id}")
def item_detail(item_id: str):
    by_id = _by_id()
    it = by_id.get(item_id)
    if not it:
        raise HTTPException(404, tr("Titre inconnu : lancer un scan"))
    cfg = config.load()
    it = by_id[item_id] = _full_quality(it, cfg)
    applied, decided = db.applied_item_ids(), db.decisions()
    s, matches = _status(it, by_id, applied, decided)
    target = None
    try:
        if it["type"] == "BoxSet":
            raise LookupError(tr("Collection {name} : l'affiche est envoyée par l'API {de} seulement (pas de fichier), "
                                 "avec une sauvegarde de l'affiche actuelle.",
                                 name=config.server_name(cfg), de=config.server_de(cfg)))
        home = servers.split(item_id)[0]
        if home != servers.PRIMARY:
            raise LookupError(tr("Titre de {name} seulement : l'affiche est envoyée par son API (pas de fichier), "
                                 "avec une sauvegarde de l'affiche actuelle.", name=servers.name_of(home, cfg)))
        t = paths.target_for(it, by_id, cfg["path_map"], cfg["movie_naming"], deps.item_server_kind(item_id, cfg))
        target = {"dir": str(t["dir"]), "file": t["base"] + ".jpg", "reason": t["reason"], "dir_exists": t["dir"].is_dir()}
    except ValueError as e:
        target = {"error": str(e)}
    except LookupError as e:
        target = {"api_only": str(e)}
    redo = badges_state({item_id: it}, cfg).get(item_id)
    a = tags.index({item_id: it}).get(item_id)
    arr = None
    if a:  # un lien par instance qui a le titre (« Radarr », « Radarr 4K »)
        rows = {(m["service"], m["arr_id"]): m for m in db.arr_media()}
        pages = []
        for svc, aid, _t in a["all"]:
            inst, m = conns.get(svc, cfg), rows.get((svc, aid))
            if inst and m and inst["url"]:
                pages.append({"name": inst["name"],
                              "url": f"{inst['url']}/{'movie' if inst['kind'] == 'radarr' else 'series'}/{m['slug']}"})
        arr = {**a, "name": pages[0]["name"] if pages else "", "url": pages[0]["url"] if pages else "", "pages": pages}
    # « Supprimer » dans la fiche : une instance qui a le titre autorise la suppression (Réglages › Suppression)
    can_delete = bool(a) and bool({s for s, _i, _t in a["all"]} & delete.allowed(cfg))
    return {**it, "arr": arr, "can_delete": can_delete, "display": _display(it), "status": s, "redhead": matches, "target": target,
            "applied_count": len(db.active_history(item_id)), "badges_redo": redo,
            "repose": repose_state({item_id: it}).get(item_id), "links": _links(it, cfg),
            "media": stats.media_files(it, cfg), "score": stats.title_score(it, cfg)}


_SID_TRY = {"at": 0.0}


def _server_id(cfg: dict) -> str | None:
    """Identifiant du serveur multimédia : lu au scan ; s'il manque (aucun scan depuis la mise à jour), lu ici,
    une fois, puis gardé. Un échec ne réessaie pas avant 10 minutes."""
    sid = db.meta_get("server_id")
    if sid or not cfg.get("emby_url") or time.time() - _SID_TRY["at"] < 600:
        return sid
    _SID_TRY["at"] = time.time()
    try:
        sid = deps.make_emby(cfg).server_id()
    except Exception:  # noqa: BLE001 : serveur injoignable ; la fiche s'affiche sans ce lien
        return None
    if sid:
        db.meta_set("server_id", sid)
    return sid


def _server_link(inst: dict, sid: str | None, rid: str) -> dict | None:
    base, kind = (inst.get("url") or "").rstrip("/"), inst["kind"]
    if not (base and sid):
        return None
    iid = urllib.parse.quote(str(rid), safe="")
    return {"name": inst["name"], "url": (
        f"{base}/web/index.html#!/server/{sid}/details?key=%2Flibrary%2Fmetadata%2F{iid}" if kind == "plex"
        else f"{base}/web/#/details?id={iid}&serverId={sid}" if kind == "jellyfin"
        else f"{base}/web/index.html#!/item?id={iid}&serverId={sid}")}


def _links(it: dict, cfg: dict) -> dict:
    """Liens de la fiche vers le titre dans chaque serveur multimédia qui l'a, et dans Seerr ; ids : l'identifiant du
    titre dans chacun de ces serveurs."""
    out = {}
    home, rid = servers.split(it["id"])
    ids = db.meta_get("server_ids") or {}
    places = [(home, rid)] + [(m["server"], m["rid"]) for m in db.mirrors(it["id"])]
    links = []
    out["ids"] = [{"name": inst["name"], "id": str(r)} for sid, r in places if (inst := servers.get(sid, cfg))]
    for sid, r in places:
        inst = servers.get(sid, cfg)
        if inst:
            link = _server_link(inst, _server_id(cfg) if sid == servers.PRIMARY else ids.get(sid), r)
            if link:
                links.append(link)
    if links:
        out["server"], out["servers"] = links[0], links
    seerr, tmdb = (cfg.get("seerr_url") or "").rstrip("/"), it.get("tmdb")
    if seerr and cfg.get("seerr_key") and str(tmdb or "").isdigit() and it["type"] in ("Movie", "Series"):
        out["seerr"] = f"{seerr}/{'movie' if it['type'] == 'Movie' else 'tv'}/{int(tmdb)}"
    return out


@router.get("/api/items/{item_id}/neighbors")
def item_neighbors(item_id: str, type: str = "", library: list[str] = Query([]), q: str = "",
                   status: list[str] = Query([]), xstatus: bool = False, missing: bool = False, new: bool = False,
                   badges: bool = False, notmdb: bool = False, repose: bool = False, sort: str = "alpha",
                   tag: list[str] = Query([]), xtag: bool = False, notag: list[str] = Query([]), res: list[str] = Query([]),
                   hdr: list[str] = Query([]), vcodec: list[str] = Query([]), acodec: list[str] = Query([]),
                   version: list[str] = Query([]), lang: list[str] = Query([]), sub: list[str] = Query([]),
                   gb: list[str] = Query([]), year: list[str] = Query([]), genre: list[str] = Query([]),
                   note: list[str] = Query([]), plat: list[str] = Query([]), fit: list[str] = Query([]),
                   score: list[str] = Query([]), reco: list[str] = Query([])):
    """Titres précédent et suivant dans la liste filtrée (même ordre que la grille, toutes pages confondues).
    Le titre ouvert reste dans la liste même s'il ne passe plus le filtre (statut changé après un enregistrement)."""
    by_id = _by_id()
    if item_id not in by_id:
        raise HTTPException(404, tr("Titre inconnu"))
    f = _filters(type, library, q, status, xstatus, tag, xtag, _file_params(res, hdr, vcodec, acodec, version, lang, sub, gb, year, genre, note, plat, fit, score, reco),
                 notag=notag, missing=missing, new=new, badges=badges, notmdb=notmdb, repose=repose, sort=sort)
    idx = tags.index(by_id) if f.tags or f.notags else None
    if (sort == "size" or f.gb or f.plat) and idx is None:
        idx = _tag_index(by_id, f)
    fidx = stats.filter_index(by_id, idx, config.load()) if f.file_on() or sort in ("size", "excess") else None
    # Comme la grille : sans les saisons (sauf type=Season), mais la saison ouverte depuis sa série y reste.
    seq = [it for it, _s, _m, lib_ok, flags_ok, status_ok in _walk(by_id, f, keep_id=item_id, tag_idx=idx, none=tags.NONE,
                                                                    file_idx=fidx, sizes=_order_sizes(sort, by_id, fidx, idx))
           if lib_ok and flags_ok and status_ok and (it["type"] != "Season" or type == "Season" or it["id"] == item_id)
           and (it["type"] != "BoxSet" or type == "BoxSet" or it["id"] == item_id)]
    i = next(n for n, it in enumerate(seq) if it["id"] == item_id)

    def pack(j: int):
        return {"id": seq[j]["id"], "display": _display(seq[j]), "year": seq[j]["year"]} if 0 <= j < len(seq) else None

    return {"prev": pack(i - 1), "next": pack(i + 1), "position": i + 1, "total": len(seq)}


@router.get("/api/items/{item_id}/seasons")
def item_seasons(item_id: str):
    """Saisons d'une série, par numéro (pour poser la même affiche sur la série et toutes ses saisons)."""
    by_id = _by_id()
    it = by_id.get(item_id)
    if not it or it["type"] != "Series":
        raise HTTPException(404, tr("Série inconnue"))
    applied, decided = db.applied_item_ids(), db.decisions()
    rows = [s for s in by_id.values() if s["type"] == "Season" and s["parent_id"] == item_id]
    rows.sort(key=lambda s: (s["idx"] is None, s["idx"] if s["idx"] is not None else 0, s["name"]))
    return [{"id": s["id"], "name": s["name"], "idx": s["idx"], "display": _display(s),
             "status": _status(s, by_id, applied, decided)[0]} for s in rows]


@router.get("/api/coverage")
def coverage():
    """Par bibliothèque : titres remplacés par Postero, à traiter (dont ceux qui ont une affiche importée),
    ignorés, et sans affiche dans Emby. Avec les derniers scans d'Emby."""
    by_id = _by_id()
    applied, decided = db.applied_item_ids(), db.decisions()
    keys = ("total", "done", "todo", "redhead", "ignored", "missing")
    libs: dict[str, dict] = {}
    total = dict.fromkeys(keys, 0)
    for it in by_id.values():
        s, _ = _status(it, by_id, applied, decided)
        row = libs.setdefault(it["library"], {"library": it["library"], **dict.fromkeys(keys, 0)})
        for r in (row, total):
            r["total"] += 1
            r[s] += 1
            r["todo"] += s == "redhead"  # « À traiter » comprend les titres qui ont une affiche importée
            r["missing"] += not it["has_primary"]
    return {"libraries": sorted(libs.values(), key=lambda r: r["library"].casefold()), "total": total,
            "last_scan": db.meta_get("last_scan"), "next_scan": _next_scan(), "scans": db.scans()}


class DecisionIn(BaseModel):
    status: Literal["ignored", "todo"]


@router.get("/api/items/{item_id}/file")
def file_detail(item_id: str, path: str = Query(..., max_length=4096)):
    """Détail de l'analyse d'un fichier du titre (fenêtre de la fiche) ; un chemin qui n'est pas à ce titre : 404."""
    it = _by_id().get(item_id)
    if not it or it["type"] not in ("Movie", "Series"):
        raise HTTPException(404, tr("Titre inconnu : lancer un scan"))
    r = stats.file_detail(it, path, config.load())
    if r is None:
        raise HTTPException(404, tr("Fichier inconnu : relire le titre"))
    return r


@router.post("/api/items/{item_id}/reanalyse")
def reanalyse(item_id: str):
    """Relit les fichiers d'un seul titre (après un remplacement, ou pour vérifier une valeur) : ffprobe sur chacun."""
    it = _by_id().get(item_id)
    if not it or it["type"] not in ("Movie", "Series"):
        raise HTTPException(404, tr("Titre inconnu : lancer un scan"))
    r = analysis.run_one(it)
    journal.log("scan", "analysis_one", {"id": item_id, "title": journal.title_of(item_id), **{k: r[k] for k in ("files", "errors")}})
    return r


@router.post("/api/items/{item_id}/decision")
def decision(item_id: str, body: DecisionIn):
    db.set_decision(item_id, "ignored" if body.status == "ignored" else None)
    journal.log("title", "ignore" if body.status == "ignored" else "unignore", {"id": item_id, "title": journal.title_of(item_id)})
    return {"ok": True}


def _tmdb_kind(it: dict) -> str:
    return {"Movie": "movie", "BoxSet": "collection"}.get(it["type"], "tv")


def _tmdb_base(it: dict, by_id: dict) -> dict:
    """Le titre qui porte la correspondance TMDB : la série pour une saison (choix du 15 décembre 2026)."""
    return (by_id.get(it.get("parent_id") or "") or it) if it["type"] == "Season" else it


def _tmdb_name(tm, kind: str, tid: int) -> dict:
    """Nom et année d'un numéro TMDB pour l'encart de la fiche, gardés 30 jours (une requête au plus)."""
    key = f"{kind}:{tid}"
    hit = db.tmdb_name_get(key)
    if hit is None:
        try:
            d = tm.details(kind, tid)
        except (ValueError, httpx.HTTPError):
            return {"title": "", "year": None}
        hit = {"title": d["title"], "year": d["year"]}
        db.tmdb_name_set(key, hit["title"], hit["year"])
    return hit


@router.get("/api/items/{item_id}/candidates")
def candidates(item_id: str, languages: str = ""):
    by_id = _by_id()
    it = by_id.get(item_id)
    if not it:
        raise HTTPException(404, tr("Titre inconnu"))
    cfg = config.load()
    series = by_id.get(it.get("parent_id") or "") if it["type"] == "Season" else None
    res = {"redhead": INDEX.match(it, series), "tmdb": [], "logos": [], "tmdb_error": None, "tmdb_id": None,
           "tmdb_enabled": bool(cfg["tmdb_enabled"]), "match": None}
    if not cfg["tmdb_enabled"]:  # TMDB coupé dans les Réglages : aucune requête (ni affiches ni logos)
        return res
    base = series or it
    kind = _tmdb_kind(it)
    # Correspondance montrée dans la fiche : d'après Emby, choisie à la main, devinée d'après le titre, ou aucune.
    match = {"id": None, "title": "", "year": None, "source": "none", "emby": base.get("tmdb_emby"),
             "kind": kind, "series": it["type"] == "Season",
             "query": _collection_query(base["name"]) if kind == "collection" else base["name"],
             "query_year": None if kind == "collection" else base.get("year")}
    res["match"] = match
    known = False  # correspondance connue (même « aucune ») avant une éventuelle erreur
    try:
        tm = deps.make_tmdb(cfg)
        tid = base.get("tmdb")
        if tid and base.get("tmdb_manual"):
            match.update(source="manual", title=base.get("tmdb_title") or "", year=base.get("tmdb_year"))
        elif tid:
            match.update(source="emby", **_tmdb_name(tm, kind, tid))
        else:
            found = tm.search(kind, match["query"], match["query_year"])
            tid = found[0]["id"] if found else None
            res["tmdb_guess"] = bool(tid)
            if tid:
                b = brief(found[0])
                match.update(source="guess", title=b["title"], year=b["year"])
        match["id"] = res["tmdb_id"] = tid
        known = True
        if tid:
            langs = config.tmdb_languages(languages or cfg["tmdb_languages"])
            data = tm.images(kind, tid, it.get("idx") if it["type"] == "Season" else None, langs)
            res["tmdb"] = posters_from(data, langs, cfg["tmdb_min_width"], cfg["tmdb_sort"])
            res["tmdb_min_width"] = cfg["tmdb_min_width"]
            res["tmdb_sort"] = cfg["tmdb_sort"]
            # Logos du titre (ceux de la série pour une saison : TMDB n'en a pas par saison, une requête de plus).
            try:
                res["logos"] = logos_from(tm.images(kind, tid, None, langs) if it["type"] == "Season" else data, langs)
            except httpx.HTTPError:
                res["logos"] = []
    except (ValueError, httpx.HTTPError) as e:
        res["tmdb_error"] = public(e)
        if not known:  # clé absente ou TMDB injoignable avant de savoir : pas d'encart
            res["match"] = None
    return res


class SimilarCand(BaseModel):
    source: Literal["tmdb", "fanart"]
    ref: str


class SimilarIn(BaseModel):
    cands: list[SimilarCand]


@router.post("/api/items/{item_id}/similar")
def similar_scores(item_id: str, body: SimilarIn):
    """Ressemblance des affiches proposées avec l'affiche actuelle du titre (similar.py) : une petite image lue
    par proposition la première fois, rien ensuite."""
    by_id = _by_id()
    it = by_id.get(item_id)
    if not it:
        raise HTTPException(404, tr("Titre inconnu"))
    return similar.rank(it, by_id, [(c.source, c.ref) for c in body.cands], config.load())


@router.get("/api/items/{item_id}/tmdb/search")
def tmdb_search(item_id: str, q: str = "", year: int | None = None):
    """Recherche TMDB tapée dans la fiche, pour corriger la correspondance d'un titre (une requête par recherche).
    Pour une saison, on cherche la série."""
    by_id = _by_id()
    it = by_id.get(item_id)
    if not it:
        raise HTTPException(404, tr("Titre inconnu"))
    cfg = config.load()
    if not cfg["tmdb_enabled"]:
        raise UserError(tr("TMDB est coupé dans les Réglages"))
    q = q.strip()[:200]
    if not q:
        raise UserError(tr("Tapez un titre à chercher"))
    kind = _tmdb_kind(it)
    try:
        found = deps.make_tmdb(cfg).search(kind, q, year if kind != "collection" and year and 1800 < year < 2200 else None)
    except httpx.HTTPError as e:
        raise UserError(tr("TMDB ne répond pas : {error}", error=public(e))) from None
    return {"results": [brief(r) for r in found[:12] if isinstance(r.get("id"), int)]}


class TmdbMatchIn(BaseModel):
    tmdb: int | None = None  # None : revenir au numéro d'Emby


@router.post("/api/items/{item_id}/tmdb")
def tmdb_set(item_id: str, body: TmdbMatchIn):
    """Garde le titre TMDB choisi dans la fiche (sur la série pour une saison). Rien n'est écrit dans Emby."""
    by_id = _by_id()
    it = by_id.get(item_id)
    if not it:
        raise HTTPException(404, tr("Titre inconnu"))
    base = _tmdb_base(it, by_id)
    if body.tmdb is None or body.tmdb == base.get("tmdb_emby"):  # celui d'Emby : rien à garder
        db.set_tmdb_match(base["id"], None)
        journal.log("title", "tmdb", {"id": base["id"], "title": journal.title_of(base["id"]), "tmdb": base.get("tmdb_emby"), "reset": True})
        return {"ok": True}
    if body.tmdb <= 0:
        raise UserError(tr("Numéro TMDB invalide"))
    kind = _tmdb_kind(it)
    try:
        d = deps.make_tmdb().details(kind, body.tmdb)  # le numéro existe bien, et son nom pour l'encart
    except httpx.HTTPStatusError as e:
        if e.response.status_code == 404:
            raise UserError(tr("Numéro TMDB inconnu")) from None
        raise UserError(tr("TMDB ne répond pas : {error}", error=e.response.status_code)) from None
    except httpx.HTTPError as e:
        raise UserError(tr("TMDB ne répond pas : {error}", error=public(e))) from None
    db.set_tmdb_match(base["id"], body.tmdb, d["title"], d["year"])
    journal.log("title", "tmdb", {"id": base["id"], "title": journal.title_of(base["id"]), "tmdb": body.tmdb,
                                  "match": f"{d['title']} ({d['year']})" if d.get("year") else d["title"]})
    db.tmdb_name_set(f"{kind}:{body.tmdb}", d["title"], d["year"])
    return {"ok": True}


@router.get("/api/emby-image/{item_id}")
def emby_image(item_id: str = PathParam(pattern=r"^[A-Za-z0-9_-]{1,80}$"), w: int = 200, v: str = ""):
    """Affiche du serveur. v : version de l'affiche (catalog.poster_version) : l'adresse change avec l'affiche, elle
    est gardée une semaine ; sans version, une minute."""
    try:
        srv, rid = deps.server_for(item_id)
        data, _ = srv.get_image(rid, "Primary", max(50, min(w, 1000)))
    except (ValueError, httpx.HTTPError, UserError):
        raise HTTPException(404, tr("Pas d'image")) from None
    ctype = images.sniff(data)
    if not ctype:  # pas une image JPEG, PNG ou WebP (audit SEC-24)
        raise HTTPException(404, tr("Pas d'image"))
    return Response(data, media_type=ctype, headers={"Cache-Control": f"private, max-age={604800 if v else 60}"})


@router.get("/api/items/{item_id}/tpdb")
def item_tpdb(item_id: str, refresh: bool = False, page: int = 1):
    """Recherche ThePosterDB pour un titre, à l'ouverture de sa fiche (jamais en continu).
    page > 1 : « Voir plus », sur clic seulement."""
    cfg = config.load()
    if not cfg["tpdb_enabled"]:
        return {"enabled": False, "results": []}
    by_id = _by_id()
    it = by_id.get(item_id)
    if not it:
        raise HTTPException(404, tr("Titre inconnu"))
    if it["type"] == "BoxSet":  # aucune requête pour une collection : le comportement ThePosterDB reste celui des titres
        return {"enabled": True, "user": cfg["tpdb_user"], "results": [], "unsupported": True,
                "error": tr("ThePosterDB n'est pas interrogé pour les collections.")}
    series = by_id.get(it.get("parent_id") or "") if it["type"] == "Season" else None
    try:
        return {"enabled": True, "user": cfg["tpdb_user"],
                **tpdb.find_for_item(it, series, cfg, refresh, page=max(1, min(page, 50)))}
    except (ValueError, httpx.HTTPError) as e:
        return {"enabled": True, "user": cfg["tpdb_user"], "results": [], "error": public(e)}


tpdb.ON_PAUSE.append(lambda code: notify.error(
    config.load(), tr("ThePosterDB en pause"),
    tr("ThePosterDB a refusé une requête ({code}) : connecteur en pause une heure.", code=code)))


class NotifyTestIn(BaseModel):
    urls: str = ""  # adresses tapées et pas encore enregistrées ; vide : celles des Réglages


@router.post("/api/notify/test")
def notify_test(body: NotifyTestIn):
    targets = notify.urls({"notify_url": body.urls}) or notify.urls(config.load())
    if not targets:
        raise UserError(tr("Aucune adresse de notification"))
    ok, detail = notify._send(targets, tr("Postero : notification de test"),
                              tr("Les notifications de Postero arrivent bien ici."))
    return {"ok": ok, "detail": detail}


@router.get("/api/items/{item_id}/fanart")
def item_fanart(item_id: str, languages: str = "", refresh: bool = False):
    """Affiches Fanart.tv d'un titre, à l'ouverture de sa fiche : une requête (gardée 7 jours).
    Films par numéro TMDB, séries et saisons par numéro TVDB de la série ; ordre des langues des Réglages."""
    cfg = config.load()
    if not (cfg["fanart_enabled"] and cfg["fanart_key"]):  # coupé dans les Réglages ou sans clé : aucune requête
        return {"enabled": False, "results": []}
    by_id = _by_id()
    it = by_id.get(item_id)
    if not it:
        raise HTTPException(404, tr("Titre inconnu"))
    out = {"enabled": True, "results": [], "error": None, "cached": False}
    if it["type"] == "BoxSet":
        return {**out, "error": tr("Fanart.tv n'est pas interrogé pour les collections.")}
    series = by_id.get(it.get("parent_id") or "") if it["type"] == "Season" else None
    base = series or it
    kind, ident = ("movies", base.get("tmdb")) if it["type"] == "Movie" else ("tv", base.get("tvdb"))
    if not ident:
        return {**out, "error": tr("Numéro {id} inconnu dans {server} : Fanart.tv ne peut pas trouver ce titre.",
                                   id="TMDB" if kind == "movies" else "TVDB", server=config.server_name(cfg))}
    langs = config.tmdb_languages(languages or cfg["tmdb_languages"])
    try:
        data, cached = deps.make_fanart(cfg).get(kind, int(ident), refresh)
    except (ValueError, httpx.HTTPError) as e:
        return {**out, "error": public(e)}
    if it["type"] == "Season":
        rows = fanart.posters(data, "seasonposter", langs, it.get("idx"))
    else:
        rows = fanart.posters(data, "movieposter" if kind == "movies" else "tvposter", langs)
    return {**out, "results": rows, "cached": cached}


@router.get("/api/tpdb/image/{pid}")
def tpdb_image(pid: int, w: int = 300):
    data = tpdb.fetch_image(pid, config.load())
    im = open_image(io.BytesIO(data)).convert("RGB")
    im.thumbnail((max(50, min(w, 1000)), 3000))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=82)
    return Response(buf.getvalue(), media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})
