"""Routes : remplir en lot (TMDB et Fanart.tv ; jamais ThePosterDB)."""
import time
from collections import OrderedDict
from typing import Literal

import httpx
from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, Field

from .. import config, db, deps, fanart, paths, render, similar
from ..catalog import TYPES, _by_id, _collection_query, _display, _full_quality, _libraries, _status
from ..deps import BgJob
from ..errors import UserError
from ..i18n import tr
from ..posters import Source, _apply_item
from ..tmdb import IMG, PATH_RE, logos_from, posters_from

router = APIRouter()



# Page « Lot » : on choisit des titres (type, médiathèques, statut) et la façon de chercher, l'analyse cherche
# en tâche de fond des affiches pour chacun, puis on coche celles à poser. Rien n'est écrit avant la pose,
# qui passe par _apply_item (sauvegarde de l'ancienne affiche, journal), comme une affiche posée depuis la fiche.
# ThePosterDB n'est jamais interrogé ici : sa règle (une recherche à l'ouverture d'un titre) reste celle de la fiche.
LOT_ENGINES = ("tmdb", "fanart", "both")
LOT_LANGS = ("settings", "null", "fr", "en")
LOT_MAX = 12  # propositions gardées par titre
LOT_SIMILAR = 20  # « La plus proche de l'actuelle » : propositions de la première langue classées par ressemblance
FANART_SIZE = (1000, 1426)  # Fanart.tv ne donne pas la taille : ses affiches font 1000 × 1426
LOT_ANALYSE = BgJob("analyse en lot")
LOT_JOB = BgJob("pose en lot")
LOT: dict = {"params": None, "rows": {}, "order": []}


class LotParams(BaseModel):
    type: Literal["Movie", "Series", "Season", "BoxSet"] = "Movie"
    libraries: list[str] = []
    status: Literal["todo", "missing", "all"] = "todo"
    engine: Literal["tmdb", "fanart", "both"] = "tmdb"
    language: Literal["settings", "null", "fr", "en"] = "settings"
    min_width: int = 0
    pick: Literal["rating", "similar"] = "rating"  # affiche proposée en premier : la mieux notée ou la plus proche de l'actuelle
    logo: bool = False  # le modèle choisi pose un logo : chercher le logo TMDB de chaque titre
    badges: bool = False  # le modèle choisi pose des badges : avec Plex, lire la qualité complète de chaque film
    preset: str = ""  # nom du modèle choisi, gardé pour la revue (le style est calculé par l'interface)
    ids: list[str] = Field([], max_length=20000)  # sélection de la Médiathèque : ces titres-là, tous types confondus


class SelectionIn(BaseModel):
    ids: list[str] = Field(max_length=20000)
    status: Literal["todo", "missing", "all"] = "all"


def _lot_keep(it: dict, s: str, status: str) -> bool:
    """Statut du lot : « À traiter » (avec les titres qui ont une affiche importée), « Sans affiche Emby », « Tous ».
    Les titres ignorés n'y sont jamais."""
    if s == "ignored":
        return False
    if status == "todo":
        return s in ("todo", "redhead")
    if status == "missing":
        return not it["has_primary"]
    return True


def _lot_titles(by_id: dict, p: LotParams) -> list[dict]:
    applied, decided = db.applied_item_ids(), db.decisions()
    if p.ids:
        return [by_id[i] for i in dict.fromkeys(p.ids) if i in by_id
                and _lot_keep(by_id[i], _status(by_id[i], by_id, applied, decided)[0], p.status)]
    libs = set(p.libraries)
    return [it for it in by_id.values() if it["type"] == p.type and (not libs or it["library"] in libs)
            and _lot_keep(it, _status(it, by_id, applied, decided)[0], p.status)]


def _lot_row(it: dict) -> dict:
    """Ce que l'interface garde d'un titre : de quoi le nommer et lui appliquer un modèle (nom, saison, qualité)."""
    return {k: it.get(k) for k in ("id", "type", "name", "series_name", "idx", "year", "quality", "has_primary", "library")} | {
        "display": _display(it)}


def _lot_engines(cfg: dict, engine: str, kind: str) -> tuple[bool, bool]:
    use_tmdb = engine in ("tmdb", "both") and bool(cfg["tmdb_enabled"] and cfg["tmdb_key"])
    use_fanart = engine in ("fanart", "both") and bool(cfg["fanart_enabled"] and cfg["fanart_key"]) and kind != "BoxSet"
    return use_tmdb, use_fanart


@router.get("/api/lot/options")
def lot_options(type: str = "Movie", libraries: str = "", status: str = "todo"):
    """Compteurs de la page Lot : titres par type, médiathèques qui contiennent le type choisi, titres par statut
    pour la sélection, et trois titres de la sélection (avec une affiche dans Emby) pour l'aperçu du modèle."""
    cfg = config.load()
    by_id = _by_id()
    applied, decided = db.applied_item_ids(), db.decisions()
    libs = {x for x in libraries.split("|") if x}
    types, lib_n, counts, sample = {t: 0 for t in TYPES}, {}, {"todo": 0, "missing": 0, "all": 0}, []
    for it in by_id.values():
        s = _status(it, by_id, applied, decided)[0]
        if s == "ignored":
            continue
        types[it["type"]] = types.get(it["type"], 0) + 1
        if it["type"] != type:
            continue
        lib_n[it["library"]] = lib_n.get(it["library"], 0) + 1
        if libs and it["library"] not in libs:
            continue
        for k in counts:
            counts[k] += _lot_keep(it, s, k)
        if _lot_keep(it, s, status) and it["has_primary"] and len(sample) < 3:
            sample.append(_lot_row(it))
    order = _libraries(by_id)["libraries"]
    use_tmdb, use_fanart = _lot_engines(cfg, "both", type)
    return {"types": {t: n for t, n in types.items() if n}, "libraries": [{"name": n, "n": lib_n[n]} for n in order if n in lib_n],
            "counts": counts, "sample": sample, "tmdb": use_tmdb, "fanart": use_fanart,
            "fanart_collections": type != "BoxSet", "languages": config.tmdb_languages(cfg["tmdb_languages"]),
            "min_width": cfg["tmdb_min_width"], "dry_run": cfg["dry_run"], "write_mode": cfg["write_mode"]}


@router.post("/api/lot/options")
def lot_selection(body: SelectionIn):
    """Compteurs de la page Lot pour une sélection de la Médiathèque (bouton « Affiches » de la sélection)."""
    cfg = config.load()
    by_id = _by_id()
    applied, decided = db.applied_item_ids(), db.decisions()
    counts, sample, kinds = {"todo": 0, "missing": 0, "all": 0}, [], set()
    for i in dict.fromkeys(body.ids):
        it = by_id.get(i)
        if not it:
            continue
        s = _status(it, by_id, applied, decided)[0]
        if s == "ignored":
            continue
        kinds.add(it["type"])
        for k in counts:
            counts[k] += _lot_keep(it, s, k)
        if _lot_keep(it, s, body.status) and it["has_primary"] and len(sample) < 3:
            sample.append(_lot_row(it))
    use_tmdb, use_fanart = _lot_engines(cfg, "both", "BoxSet" if kinds == {"BoxSet"} else "Movie")
    return {"types": {}, "libraries": [], "counts": counts, "sample": sample, "tmdb": use_tmdb, "fanart": use_fanart,
            "fanart_collections": kinds != {"BoxSet"}, "languages": config.tmdb_languages(cfg["tmdb_languages"]),
            "min_width": cfg["tmdb_min_width"], "dry_run": cfg["dry_run"], "write_mode": cfg["write_mode"]}


def _lot_similar(it: dict, by_id: dict, cands: list[dict], cfg: dict) -> None:
    """« La plus proche de l'actuelle » : les propositions de la première langue (LOT_SIMILAR au plus) passent dans
    l'ordre de ressemblance avec l'affiche actuelle du titre (similar.py), les autres gardent leur place."""
    if not cands:
        return
    head = [c for c in cands if c["lang"] == cands[0]["lang"]][:LOT_SIMILAR]
    r = similar.rank(it, by_id, [(c["source"], c["ref"]) for c in head], cfg)
    if not r["scores"]:
        return
    for c in head:
        if c["ref"] in r["scores"]:
            c["sim"] = r["scores"][c["ref"]]
    head.sort(key=lambda c: -c.get("sim", -1))
    cands[:len(head)] = head


def _lot_candidates(it: dict, by_id: dict, p: LotParams, cfg: dict, tm, fa) -> dict:
    """Affiches proposées pour un titre : TMDB (une recherche si Emby n'a pas son numéro, puis ses images) et
    Fanart.tv (une requête, gardée 7 jours), dans l'ordre des langues ; les plus étroites que la largeur minimale
    sont écartées. Pour un modèle à logo, le premier logo TMDB du titre (celui de la série pour une saison)."""
    series = by_id.get(it.get("parent_id") or "") if it["type"] == "Season" else None
    base = series or it
    langs = config.tmdb_languages(cfg["tmdb_languages"]) if p.language == "settings" else p.language
    rank = {c: i for i, c in enumerate(langs.split(","))}
    cands, logo, errors = [], "", []
    if tm:
        kind = {"Movie": "movie", "BoxSet": "collection"}.get(it["type"], "tv")
        try:
            tid = base.get("tmdb")
            if not tid:
                found = tm.search(kind, _collection_query(base["name"]) if kind == "collection" else base["name"],
                                  None if kind == "collection" else base.get("year"))
                tid = found[0]["id"] if found else None
            if tid:
                data = tm.images(kind, tid, it.get("idx") if it["type"] == "Season" else None, langs)
                for x in posters_from(data, langs, 0, cfg["tmdb_sort"]):
                    lang = "null" if x["lang"] == "sans texte" else x["lang"]
                    if (x["width"] or 0) >= p.min_width and lang in rank:
                        cands.append({"source": "tmdb", "ref": x["file_path"], "thumb": x["thumb"], "lang": lang,
                                      "width": x["width"], "height": x["height"]})
                if p.logo:
                    logos = logos_from(tm.images(kind, tid, None, langs) if it["type"] == "Season" else data, langs)
                    logo = logos[0]["file_path"] if logos else ""
            else:
                errors.append(tr("TMDB : aucune correspondance"))
        except (ValueError, httpx.HTTPError) as e:
            errors.append(tr("TMDB : {error}", error=str(e) or type(e).__name__))
    if fa and FANART_SIZE[0] >= p.min_width:
        fkind, ident = ("movies", base.get("tmdb")) if it["type"] == "Movie" else ("tv", base.get("tvdb"))
        if ident:
            try:
                data, _ = fa.get(fkind, int(ident))
                field = "seasonposter" if it["type"] == "Season" else ("movieposter" if fkind == "movies" else "tvposter")
                for x in fanart.posters(data, field, langs, it.get("idx") if it["type"] == "Season" else None):
                    if x["known"]:
                        cands.append({"source": "fanart", "ref": x["url"], "thumb": x["thumb"], "lang": x["lang"],
                                      "width": FANART_SIZE[0], "height": FANART_SIZE[1]})
            except (ValueError, httpx.HTTPError) as e:
                errors.append(tr("Fanart.tv : {error}", error=str(e) or type(e).__name__))
    cands.sort(key=lambda c: rank.get(c["lang"], len(rank)))  # tri stable : TMDB avant Fanart.tv à langue égale
    if p.pick == "similar":
        _lot_similar(it, by_id, cands, cfg)
    return {**_lot_row(it), "cands": cands[:LOT_MAX], "logo": logo, "errors": errors, "posted": False}


@router.post("/api/lot/analyse")
def lot_analyse(p: LotParams):
    if LOT_JOB.snapshot()["running"]:
        raise HTTPException(409, tr("Une pose en lot est en cours : attendez qu'elle se termine"))
    cfg = config.load()
    use_tmdb, use_fanart = _lot_engines(cfg, p.engine, p.type if not p.ids else "Movie")
    if not (use_tmdb or use_fanart):
        raise UserError(tr("Aucun moteur disponible : activez TMDB ou Fanart.tv (avec sa clé) dans les Réglages")
                        if p.type != "BoxSet" or p.engine != "fanart"
                        else tr("Fanart.tv n'a pas d'affiches de collections"))
    by_id = _by_id()
    todo = _lot_titles(by_id, p)
    if not todo:
        raise UserError(tr("Aucun titre ne correspond à ces critères"))
    tm = deps.make_tmdb(cfg) if use_tmdb else None
    fa = deps.make_fanart(cfg) if use_fanart else None
    with LOT_ANALYSE.lock:
        if LOT_ANALYSE.state["running"]:
            raise HTTPException(409, tr("Une analyse est déjà en cours"))
        LOT.update(params=p.model_dump() | {"tmdb": use_tmdb, "fanart": use_fanart}, rows={}, order=[])

    def work(t):
        it = _full_quality(t["it"], cfg) if p.badges else t["it"]
        row = _lot_candidates(it, by_id, p, cfg, tm, fa)
        with LOT_ANALYSE.lock:
            LOT["rows"][it["id"]] = row
            LOT["order"].append(it["id"])
        time.sleep(0.05)  # TMDB et Fanart.tv : pas de rafale
        return len(row["cands"])

    LOT_ANALYSE.start("", [{"name": _display(it), "it": it} for it in todo], work)
    return {"started": True, "titles": len(todo)}


@router.get("/api/lot")
def lot_state(since: int = 0):
    """Paramètres et avancement de l'analyse, propositions (à partir de la n-ième, pour suivre l'analyse en cours)
    et avancement de la pose."""
    with LOT_ANALYSE.lock:
        rows = [LOT["rows"][i] for i in LOT["order"][max(0, since):]]
        posted = [i for i in LOT["order"] if LOT["rows"][i]["posted"]]
        count = len(LOT["order"])
    return {"params": LOT["params"], "analyse": LOT_ANALYSE.snapshot(), "rows": rows, "posted": posted, "count": count,
            "apply": LOT_JOB.snapshot(), "dry_run": config.load()["dry_run"]}


class LotSource(BaseModel):
    kind: Literal["tmdb", "fanart"]  # seulement les moteurs du lot : jamais ThePosterDB
    ref: str


class LotPreviewIn(BaseModel):
    source: LotSource
    style: dict | None = None


_lot_small: OrderedDict[str, bytes] = OrderedDict()


def _lot_image(kind: str, ref: str) -> bytes:
    """Image réduite d'une proposition (ou d'un logo TMDB) pour les aperçus de la revue : bien plus légère que
    l'originale, qui n'est téléchargée qu'à la pose."""
    key = f"{kind}:{ref}"
    if key in _lot_small:
        _lot_small.move_to_end(key)
        return _lot_small[key]
    if kind == "tmdb":
        if not PATH_RE.match(ref):
            raise UserError(tr("Référence TMDB invalide"))
        r = httpx.get(f"{IMG}w500{ref}", timeout=30)
        r.raise_for_status()
        data = r.content
    else:
        if not fanart.URL_RE.match(ref):
            raise UserError(tr("Référence Fanart.tv invalide"))
        r = httpx.get(ref.replace("/fanart/", "/preview/", 1), timeout=30)
        r.raise_for_status()
        data = r.content
    _lot_small[key] = data
    while len(_lot_small) > 96:
        _lot_small.popitem(last=False)
    return data


@router.post("/api/lot/preview")
def lot_preview(body: LotPreviewIn):
    """Aperçu d'une proposition avec le modèle (rendu sur l'image réduite)."""
    data = _lot_image(body.source.kind, body.source.ref)
    lo = (body.style or {}).get("logo") or {}
    logo = None
    if lo.get("enabled") and lo.get("ref"):
        if not PATH_RE.match(lo["ref"]) or not lo["ref"].lower().endswith(".png"):
            raise UserError(tr("Référence de logo invalide"))
        logo = _lot_image("tmdb", lo["ref"])
    out = render.render(data, body.style or {}, logo)
    return Response(render.thumbnail(out, 360), media_type="image/jpeg", headers={"Cache-Control": "max-age=600"})


class LotItemIn(BaseModel):
    id: str
    source: LotSource
    style: dict | None = None  # None : affiche telle quelle


class LotApplyIn(BaseModel):
    items: list[LotItemIn]
    dry_run: bool | None = None


@router.post("/api/lot/apply")
def lot_apply(body: LotApplyIn):
    cfg = config.load()
    by_id = _by_id()
    if LOT_ANALYSE.snapshot()["running"]:
        raise HTTPException(409, tr("L'analyse est encore en cours"))
    todo = [{"id": x.id, "name": _display(by_id[x.id]), "src": x.source, "style": x.style} for x in body.items if x.id in by_id]
    if not todo:
        raise UserError(tr("Aucune affiche cochée"))
    dry = cfg["dry_run"] if body.dry_run is None else body.dry_run
    mode = cfg["write_mode"]
    if dry:
        plan = []
        for t in todo:
            row = {"name": t["name"]}
            if mode in ("file", "both") and by_id[t["id"]]["type"] != "BoxSet":
                try:
                    tg = paths.target_for(by_id[t["id"]], by_id, cfg["path_map"], cfg["movie_naming"], cfg["server_kind"])
                    row["target"] = str(tg["dir"] / tg["base"]) + ".*"
                except ValueError as e:
                    row["error"] = str(e)
            plan.append(row)
        return {"dry_run": True, "mode": mode, "titles": len(todo), "plan": plan}

    def work(t):
        _apply_item(by_id[t["id"]], by_id, Source(kind=t["src"].kind, ref=t["src"].ref), t["style"], mode, False, cfg)
        with LOT_ANALYSE.lock:
            if t["id"] in LOT["rows"]:
                LOT["rows"][t["id"]]["posted"] = True
        return 1

    LOT_JOB.start("", todo, work)
    return {"dry_run": False, "started": True, "titles": len(todo)}
