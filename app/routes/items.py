"""Routes : scan, liste et fiche des titres, propositions des sources (TMDB, ThePosterDB, Fanart.tv)."""
import io
from typing import Literal

import httpx
from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel

from .. import config, db, deps, fanart, notify, paths, tpdb
from ..badges import state as badges_state  # « badges » est aussi un paramètre de la liste
from ..catalog import (
    NEW_DAYS,
    SCAN_LOCK,
    TYPES,
    VIDEO_KINDS,
    Filters,
    _by_id,
    _collection_query,
    _display,
    _full_quality,
    _is_new,
    _keep,
    _libraries,
    _next_scan,
    _read_libraries,
    _scan,
    _season_badges,
    _status,
    _walk,
)
from ..errors import UserError
from ..images import open_image
from ..importer import INDEX
from ..tmdb import logos_from, posters_from

router = APIRouter()



@router.post("/api/scan")
def scan():
    with SCAN_LOCK:  # un seul scan à la fois (bouton et scan automatique)
        r = _scan()
        r.pop("new", None)
        r["badges_new"] = len(r["badges_new"])
        return r


@router.get("/api/items")
def list_items(type: str = "", library: str = "", q: str = "", status: str = "all", missing: bool = False,
               new: bool = False, badges: bool = False, sort: str = "alpha", limit: int = 60, offset: int = 0):
    by_id = _by_id()
    # Les saisons ne sont pas une catégorie (choix du 9 décembre 2026) : la grille d'une médiathèque de séries
    # ne montre que les séries, les saisons sont comptées à côté (« 310 · 1 599 saisons ») et s'ouvrent depuis
    # la fiche de leur série. type=Season les liste encore (ancien lien, API).
    f = Filters(type="" if type != "Season" else type, library=library, q=q, status=status, missing=missing, new=new,
                badges=badges, sort=sort)
    redo = badges_state(by_id)
    out = []
    # Compteurs de la barre latérale, chacun avec les autres filtres : par statut, par médiathèque (sans le type :
    # toutes les catégories restent dans le panneau), saisons par médiathèque, et pour les cases « sans affiche »
    # et « nouveaux » (sans compter ces deux cases elles-mêmes).
    counts = {"todo": 0, "redhead": 0, "done": 0, "ignored": 0, "all": 0, "missing": 0, "new": 0, "badges": 0}
    lib_counts: dict[str, int] = {}
    lib_seasons: dict[str, int] = {}
    for it, s, matches, lib_ok, flags_ok, status_ok in _walk(by_id, f, redo=redo):
        season = it["type"] == "Season" and type != "Season"
        if flags_ok and status_ok:
            c = lib_seasons if season else lib_counts
            c[it["library"]] = c.get(it["library"], 0) + 1
        if season or not lib_ok or (type and it["type"] != type):
            continue
        if status_ok:
            counts["missing"] += not it["has_primary"]
            counts["new"] += _is_new(it)
            counts["badges"] += it["id"] in redo
        if not flags_ok:
            continue
        for k in ("todo", "redhead", "done", "ignored", "all"):
            counts[k] += _keep(s, k)
        if status_ok:
            out.append({**it, "display": _display(it), "status": s, "redhead": len(matches), "new": _is_new(it),
                        "badges_redo": it["id"] in redo})
    page = out[offset: offset + limit]
    _season_badges(page, by_id)
    return {"total": len(out), "items": page, **_libraries(by_id), "counts": counts, "lib_counts": lib_counts,
            "lib_seasons": lib_seasons, "new_days": NEW_DAYS, "last_scan": db.meta_get("last_scan")}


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


@router.get("/api/items/{item_id}")
def item_detail(item_id: str):
    by_id = _by_id()
    it = by_id.get(item_id)
    if not it:
        raise HTTPException(404, "Titre inconnu : lancer un scan")
    cfg = config.load()
    it = by_id[item_id] = _full_quality(it, cfg)
    applied, decided = db.applied_item_ids(), db.decisions()
    s, matches = _status(it, by_id, applied, decided)
    target = None
    try:
        if it["type"] == "BoxSet":
            raise LookupError(f"Collection {config.server_name(cfg)} : l'affiche est envoyée par l'API "
                              f"{config.server_de(cfg)} seulement (pas de fichier), "
                              "avec une sauvegarde de l'affiche actuelle.")
        t = paths.target_for(it, by_id, cfg["path_map"], cfg["movie_naming"], cfg["server_kind"])
        target = {"dir": str(t["dir"]), "file": t["base"] + ".jpg", "reason": t["reason"], "dir_exists": t["dir"].is_dir()}
    except ValueError as e:
        target = {"error": str(e)}
    except LookupError as e:
        target = {"api_only": str(e)}
    redo = badges_state({item_id: it}, cfg).get(item_id)
    return {**it, "display": _display(it), "status": s, "redhead": matches, "target": target,
            "applied_count": len(db.active_history(item_id)), "badges_redo": redo}


@router.get("/api/items/{item_id}/neighbors")
def item_neighbors(item_id: str, type: str = "", library: str = "", q: str = "", status: str = "all",
                   missing: bool = False, new: bool = False, badges: bool = False, sort: str = "alpha"):
    """Titres précédent et suivant dans la liste filtrée (même ordre que la grille, toutes pages confondues).
    Le titre ouvert reste dans la liste même s'il ne passe plus le filtre (statut changé après un enregistrement)."""
    by_id = _by_id()
    if item_id not in by_id:
        raise HTTPException(404, "Titre inconnu")
    f = Filters(type=type, library=library, q=q, status=status, missing=missing, new=new, badges=badges, sort=sort)
    # Comme la grille : sans les saisons (sauf type=Season), mais la saison ouverte depuis sa série y reste.
    seq = [it for it, _s, _m, lib_ok, flags_ok, status_ok in _walk(by_id, f, keep_id=item_id)
           if lib_ok and flags_ok and status_ok and (it["type"] != "Season" or type == "Season" or it["id"] == item_id)]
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
        raise HTTPException(404, "Série inconnue")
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


@router.post("/api/items/{item_id}/decision")
def decision(item_id: str, body: DecisionIn):
    db.set_decision(item_id, "ignored" if body.status == "ignored" else None)
    return {"ok": True}


@router.get("/api/items/{item_id}/candidates")
def candidates(item_id: str, languages: str = ""):
    by_id = _by_id()
    it = by_id.get(item_id)
    if not it:
        raise HTTPException(404, "Titre inconnu")
    cfg = config.load()
    series = by_id.get(it.get("parent_id") or "") if it["type"] == "Season" else None
    res = {"redhead": INDEX.match(it, series), "tmdb": [], "logos": [], "tmdb_error": None, "tmdb_id": None,
           "tmdb_enabled": bool(cfg["tmdb_enabled"])}
    if not cfg["tmdb_enabled"]:  # TMDB coupé dans les Réglages : aucune requête (ni affiches ni logos)
        return res
    base = series or it
    kind = {"Movie": "movie", "BoxSet": "collection"}.get(it["type"], "tv")
    try:
        tm = deps.make_tmdb(cfg)
        tid = base.get("tmdb")
        if not tid:
            found = tm.search(kind, _collection_query(base["name"]) if kind == "collection" else base["name"],
                              None if kind == "collection" else base.get("year"))
            tid = found[0]["id"] if found else None
            res["tmdb_guess"] = bool(tid)
        res["tmdb_id"] = tid
        if tid:
            langs = config.tmdb_languages(languages or cfg["tmdb_languages"])
            data = tm.images(kind, tid, it.get("idx") if it["type"] == "Season" else None, langs)
            res["tmdb"] = posters_from(data, langs, cfg["tmdb_min_width"], cfg["tmdb_sort"])
            res["tmdb_min_width"] = cfg["tmdb_min_width"]
            # Logos du titre (ceux de la série pour une saison : TMDB n'en a pas par saison, une requête de plus).
            try:
                res["logos"] = logos_from(tm.images(kind, tid, None, langs) if it["type"] == "Season" else data, langs)
            except httpx.HTTPError:
                res["logos"] = []
        else:
            res["tmdb_error"] = "Aucune correspondance TMDB"
    except (ValueError, httpx.HTTPError) as e:
        res["tmdb_error"] = str(e) or type(e).__name__
    return res


@router.get("/api/emby-image/{item_id}")
def emby_image(item_id: str, w: int = 200):
    try:
        data, ctype = deps.make_emby().get_image(item_id, "Primary", max(50, min(w, 1000)))
    except (ValueError, httpx.HTTPError):
        raise HTTPException(404, "Pas d'image") from None
    return Response(data, media_type=ctype, headers={"Cache-Control": "max-age=60"})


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
        raise HTTPException(404, "Titre inconnu")
    if it["type"] == "BoxSet":  # aucune requête pour une collection : le comportement ThePosterDB reste celui des titres
        return {"enabled": True, "user": cfg["tpdb_user"], "results": [], "unsupported": True,
                "error": "ThePosterDB n'est pas interrogé pour les collections."}
    series = by_id.get(it.get("parent_id") or "") if it["type"] == "Season" else None
    try:
        return {"enabled": True, "user": cfg["tpdb_user"],
                **tpdb.find_for_item(it, series, cfg, refresh, page=max(1, min(page, 50)))}
    except (ValueError, httpx.HTTPError) as e:
        return {"enabled": True, "user": cfg["tpdb_user"], "results": [], "error": str(e) or type(e).__name__}


tpdb.ON_PAUSE.append(lambda code: notify.error(
    config.load(), "ThePosterDB en pause", f"ThePosterDB a refusé une requête ({code}) : connecteur en pause une heure."))


class NotifyTestIn(BaseModel):
    urls: str = ""  # adresses tapées et pas encore enregistrées ; vide : celles des Réglages


@router.post("/api/notify/test")
def notify_test(body: NotifyTestIn):
    targets = notify.urls({"notify_url": body.urls}) or notify.urls(config.load())
    if not targets:
        raise UserError("Aucune adresse de notification")
    ok, detail = notify._send(targets, "Postero : notification de test", "Les notifications de Postero arrivent bien ici.")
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
        raise HTTPException(404, "Titre inconnu")
    out = {"enabled": True, "results": [], "error": None, "cached": False}
    if it["type"] == "BoxSet":
        return {**out, "error": "Fanart.tv n'est pas interrogé pour les collections."}
    series = by_id.get(it.get("parent_id") or "") if it["type"] == "Season" else None
    base = series or it
    kind, ident = ("movies", base.get("tmdb")) if it["type"] == "Movie" else ("tv", base.get("tvdb"))
    if not ident:
        return {**out, "error": "Numéro " + ("TMDB" if kind == "movies" else "TVDB") + f" inconnu dans {config.server_name(cfg)} : "
                "Fanart.tv ne peut pas trouver ce titre."}
    langs = config.tmdb_languages(languages or cfg["tmdb_languages"])
    try:
        data, cached = deps.make_fanart(cfg).get(kind, int(ident), refresh)
    except (ValueError, httpx.HTTPError) as e:
        return {**out, "error": str(e) or type(e).__name__}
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
    return Response(buf.getvalue(), media_type="image/jpeg", headers={"Cache-Control": "max-age=3600"})
