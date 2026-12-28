"""Route : chiffres de l'accueil (tuiles, courbes, dernières affiches posées) et compteurs du menu."""
import re
import time
from collections import Counter

from fastapi import APIRouter
from pydantic import BaseModel, Field

from .. import config, db, stats, tags
from ..badges import state as badges_state
from ..catalog import NEW_DAYS, TYPES, _by_id, _is_new, _next_scan, _status
from ..repose import state as repose_state
from ..i18n import tr

router = APIRouter()
MONTHS = 12  # courbes des tuiles : les 12 derniers mois, le mois en cours compris
RECENT_DAYS = 30  # « +14 ce mois » : sur les 30 derniers jours
RECENT_POSTED = 6  # dernières affiches posées affichées sous les tuiles
DAILY = 365  # évolutions des tuiles (7 jours, 30 jours, 3 mois ou 12 mois, au choix par tuile) : un compte par jour
PERIODS = (7, 30, 90, 365)


def _months(now: float) -> list[str]:
    """Les MONTHS derniers mois, du plus ancien au mois en cours, au format AAAA-MM."""
    t = time.gmtime(now)
    y, m = t.tm_year, t.tm_mon
    out = []
    for _ in range(MONTHS):
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y - 1, 12) if m == 1 else (y, m - 1)
    return out[::-1]


def _daily(days: list[str], now: float) -> list[int]:
    """Nombre d'ajouts par jour (AAAA-MM-JJ, UTC) sur les DAILY derniers jours, du plus ancien à aujourd'hui."""
    per = Counter(days)
    return [per.get(time.strftime("%Y-%m-%d", time.gmtime(now - (DAILY - 1 - i) * 86400)), 0) for i in range(DAILY)]


def _day(ts: float) -> str:
    return time.strftime("%Y-%m-%d", time.gmtime(ts)) if ts else ""


def _cumulative(dates: list[str], months: list[str]) -> list[int]:
    """Nombre de titres à la fin de chaque mois, d'après leur date d'ajout (AAAA-MM-JJ…). Un titre sans date
    compte depuis toujours."""
    per = Counter(d[:7] for d in dates if d)
    base = sum(1 for d in dates if not d or d[:7] < months[0])
    out, n = [], base
    for mo in months:
        n += per.get(mo, 0)
        out.append(n)
    return out


@router.get("/api/home")
def home():
    """Accueil : titres par type, affiches par statut (sans les saisons, comme la grille), titres ajoutés et
    affiches posées sur 12 mois, nombre de titres par médiathèque, dernières affiches posées."""
    now = time.time()
    by_id = _by_id()
    applied, decided = db.applied_item_ids(), db.decisions()
    redo, replaced = badges_state(by_id), repose_state(by_id)
    months = _months(now)
    since = time.strftime("%Y-%m-%d", time.gmtime(now - RECENT_DAYS * 86400))
    types = dict.fromkeys(TYPES, 0)
    status = {"todo": 0, "redhead": 0, "done": 0, "ignored": 0}
    flags = {"missing": 0, "new": 0, "badges": 0, "repose": 0}
    libs: Counter = Counter()
    added: dict[str, list[str]] = {"Movie": [], "Series": []}
    for it in by_id.values():
        types[it["type"]] = types.get(it["type"], 0) + 1
        if it["type"] in added:
            added[it["type"]].append(it.get("added") or "")
        if it["type"] == "Season":
            continue
        s, _ = _status(it, by_id, applied, decided)
        status[s] += 1
        libs[it["library"]] += 1
        flags["missing"] += not it["has_primary"]
        flags["new"] += _is_new(it)
        flags["badges"] += it["id"] in redo
        flags["repose"] += it["id"] in replaced
    hist = db.all_history()
    # Épisodes : fichiers vidéo des séries vus par l'analyse, datés de leur fichier (arrivée sur le disque)
    eps = [_day(m) for i, m in db.file_dates() if by_id.get(i, {}).get("type") == "Series"]
    posted = Counter(time.strftime("%Y-%m", time.gmtime(h["ts"])) for h in hist)
    order = db.meta_get("libraries") or []
    names = [n for n in order if n in libs] + sorted((n for n in libs if n not in order), key=str.casefold)
    recent = [{"id": h["id"], "item_id": h["item_id"], "name": h["name"], "ts": h["ts"], "source": h["source"]}
              for h in reversed(hist) if not h["restored"] and h["item_id"] in by_id][:RECENT_POSTED]
    return {
        "types": types,
        "status": status,
        **flags,
        "new_days": NEW_DAYS,
        "added": {k: {"spark": _cumulative(v, months), "recent": sum(1 for d in v if d and d[:10] >= since)}
                  for k, v in added.items()},
        "posted": {"spark": [posted.get(mo, 0) for mo in months],
                   "recent": sum(1 for h in hist if h["ts"] >= now - RECENT_DAYS * 86400)},
        "months": months,
        # Évolutions au choix par tuile (retour du 28 décembre 2026 : « 7 j par défaut, et laisser le choix ») :
        # ajouts par jour sur 365 jours ; l'interface en tire le nombre et la courbe de la période choisie.
        "daily": {"Movie": _daily([d[:10] for d in added["Movie"] if d], now),
                  "Series": _daily([d[:10] for d in added["Series"] if d], now),
                  "episodes": _daily(eps, now), "episodes_total": len(eps),
                  "posted": _daily([_day(h["ts"]) for h in hist], now), "posted_total": len(hist)},
        "libraries": [{"name": n, "count": libs[n]} for n in names],
        "recent": recent,
        "last_scan": db.meta_get("last_scan"),
        "next_scan": _next_scan(),
        "tags": _tags(),
        **_storage(),
        "layout": _layout(),
        "tabbar": db.meta_get("tabbar"),
    }


SCORE_TILES = ("score:avg", "score:types", "score:reco", "score:low", "score:high")


def _layout() -> dict | None:
    """Disposition enregistrée ; une fois, le groupe « Qualité » (tuiles du score, PR du 23 décembre 2026) y est
    ajouté à la fin s'il n'a aucune de ses tuiles : sans cela, un accueil déjà personnalisé ne les montrerait pas."""
    layout = db.meta_get("home_layout")
    if layout and not db.meta_get("home_score_tiles"):
        have = {t["id"] for g in layout.get("groups") or [] for t in g.get("tiles") or []}
        if not have & set(SCORE_TILES):
            layout["groups"].append({"name": tr("Qualité"), "tiles": [{"id": t, "size": "n"} for t in SCORE_TILES]})
            db.meta_set("home_layout", layout)
        db.meta_set("home_score_tiles", True)
    return layout


def _storage() -> dict:
    """Tuiles Taille totale et Récupérable : taille des films et séries (fichiers analysés, sinon Radarr et Sonarr) ;
    place récupérable (mes plateformes, sans tag protégé), None sans abonnement."""
    cfg = config.load()
    rows = stats.titles(cfg)
    known = [r for r in rows if r["size"]]
    rec = stats.recoverable(rows, stats.rules(cfg)) if cfg.get("streaming_tags") else None
    return {"size": {"size": sum(r["size"] for r in known), "known": len(known), "total": len(rows)}, "rec": rec,
            "score": stats.score_summary(rows, cfg)}


# Accueil personnalisable (maquette edit, décisions de Guillaume du 22 décembre 2026) : groupes renommables, tuiles
# dans l'ordre, deux tailles. Gardé dans la base ; sans disposition enregistrée, l'interface prend celle par défaut.
TILE_ID = re.compile(r"[a-z0-9][a-z0-9:_-]{0,40}")


class TileIn(BaseModel):
    id: str
    size: str = "n"
    w: int | None = None  # largeur en colonnes (1 à 4, retour du 28 décembre 2026) ; remplace size
    days: int | None = None  # période de l'évolution (7, 30, 90 ou 365 jours) ; absente : 7 jours


class GroupIn(BaseModel):
    name: str = Field("", max_length=60)
    tiles: list[TileIn] = Field(default_factory=list, max_length=60)


class LayoutIn(BaseModel):
    groups: list[GroupIn] = Field(max_length=20)


@router.put("/api/home/layout")
def home_layout_put(body: LayoutIn):
    """Enregistre la disposition de l'accueil : identifiants de tuile inconnus de forme écartés, doublons retirés
    (la première place gagne), largeur de 1 à 4 colonnes (sinon l'ancienne taille « n » ou « l »), période de l'évolution (gardée seulement si ce n'est pas 7 jours)."""
    seen: set[str] = set()
    groups = []
    for g in body.groups:
        tiles = []
        for t in g.tiles:
            if TILE_ID.fullmatch(t.id) and t.id not in seen:
                seen.add(t.id)
                tile = {"id": t.id, "w": t.w} if t.w in (1, 2, 3, 4) else {"id": t.id, "size": "l" if t.size == "l" else "n"}
                if t.days in PERIODS and t.days != PERIODS[0]:
                    tile["days"] = t.days
                tiles.append(tile)
        groups.append({"name": " ".join(g.name.split())[:40], "tiles": tiles})
    layout = {"groups": groups}
    db.meta_set("home_layout", layout)
    db.meta_set("home_score_tiles", True)  # disposition choisie avec les tuiles du score connues : rien à ajouter
    return {"layout": layout}


@router.delete("/api/home/layout")
def home_layout_reset():
    """« Revenir au défaut » : la disposition enregistrée est oubliée."""
    db.meta_set("home_layout", None)
    return {"layout": None}


# Barre du bas sur téléphone (maquette du 23 décembre 2026, choix de Guillaume) : 5 pages au plus, puis « Plus ».
# Gardée dans la base ; sans choix enregistré, l'interface prend les premières pages montrées.
TAB_PAGES = ("home", "lib", "collections", "missing", "search", "activity", "stats", "reco", "history", "health", "settings")
TAB_MAX = 5


class TabbarIn(BaseModel):
    pages: list[str] = Field(max_length=len(TAB_PAGES))


@router.put("/api/home/tabbar")
def tabbar_put(body: TabbarIn):
    """Enregistre les pages de la barre du bas, dans l'ordre : pages inconnues et doublons écartés, 5 au plus."""
    pages = list(dict.fromkeys(p for p in body.pages if p in TAB_PAGES))[:TAB_MAX]
    db.meta_set("tabbar", pages)
    return {"tabbar": pages}


@router.delete("/api/home/tabbar")
def tabbar_reset():
    """« Revenir au défaut » : le choix enregistré est oublié."""
    db.meta_set("tabbar", None)
    return {"tabbar": None}


def _tags() -> dict | None:
    """Tuiles des tags (Radarr ou Sonarr configuré) : titres sans aucun tag, et marqués delete."""
    if not tags.configured():
        return None
    o = tags.overview()
    delete = next((t for t in o["tags"] if t["label"] == "delete"), None)
    return {"none": o["none"], "total": o["total"], "delete": {"count": delete["count"], "size": delete["size"]} if delete else None}
