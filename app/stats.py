"""Page Statistiques : répartition des films et des séries (médiathèque, résolution, codecs, langues audio, plateforme),
en taille ou en nombre, et historique relevé à chaque scan. Données : analysis (fiches techniques), Radarr et Sonarr
(taille quand les fichiers ne sont pas analysés), offres de streaming gardées par la synchronisation des tags."""
import json
import time
from collections import Counter

from . import analysis, config, db, streaming, tags

RINGS = ("library", "res", "vcodec", "acodec", "langs", "platform")
ORDER = {"res": ["4K", "1080p", "720p", "SD"], "langs": ["MULTI", "VF", "VO"]}
UNKNOWN = "?"  # valeur inconnue (fichier non lu) : tranche grise « Inconnu » dans la page
OFFERS_MAX_AGE = 30 * 86400


def _platform(it: dict, cfg: dict) -> str | None:
    """Première plateforme connue d'un titre (ordre de Réglages › Streaming), « Autres » pour une offre non suivie,
    « Aucune » sans offre ; None quand l'offre n'a pas été lue (titre absent de Radarr et Sonarr, pas de clé TMDB)."""
    if not it.get("tmdb"):
        return None
    kind = "movie" if it["type"] == "Movie" else "tv"
    names = db.stream_get(f"{kind}:{int(it['tmdb'])}:{cfg.get('streaming_country') or 'FR'}", OFFERS_MAX_AGE)
    if names is None:
        return None
    if not names:
        return "none"
    found = streaming.platforms_of(names)
    return next((streaming.PLATFORMS[k][0] for k in streaming.PLATFORMS if k in found), "other")


def titles(cfg: dict | None = None) -> list[dict]:
    """Films et séries avec leur taille, leurs fichiers et leurs valeurs (la plus fréquente des épisodes d'une série)."""
    cfg = cfg or config.load()
    skip = set(cfg.get("skip_libraries") or [])
    items = [i for i in db.all_items() if i["type"] in ("Movie", "Series") and i["library"] not in skip]
    files = db.files_by_item()
    arr = tags.index({i["id"]: i for i in items})
    out = []
    for it in items:
        fs = [f for f in files.get(it["id"], []) if f["tech"] and "error" not in f["tech"]]
        if fs:
            techs = [f["tech"] for f in fs]
            tech = {k: analysis.dominant(t.get(k) for t in techs) for k in ("res", "vcodec", "acodec", "hdr")}
            tech["langs"] = analysis.dominant(analysis.langs_simple(t.get("langs")) for t in techs)
            size, nfiles = sum(f["size"] or 0 for f in files.get(it["id"], [])), len(files.get(it["id"], []))
        else:
            raw = json.loads(it.get("tech") or "{}") if it.get("tech") else {}
            tech = {**raw, "langs": analysis.langs_simple(raw.get("langs"))} if raw else {}
            a = arr.get(it["id"])
            size, nfiles = (a["size"] or None) if a else None, None
        out.append({"id": it["id"], "type": it["type"], "library": it["library"] or "", "size": size, "files": nfiles,
                    "res": tech.get("res"), "vcodec": tech.get("vcodec"), "acodec": tech.get("acodec"),
                    "langs": tech.get("langs"), "hdr": tech.get("hdr"), "platform": _platform(it, cfg)})
    return out


def _ring(rows: list[dict], key: str, by: str) -> list[dict]:
    weight = (lambda r: r["size"] or 0) if by == "size" else (lambda r: 1)
    c: Counter = Counter()
    for r in rows:
        if key == "platform" and r["platform"] is None:
            continue  # offre jamais lue : hors de l'anneau (et non « Aucune »)
        c[r.get(key) or UNKNOWN] += weight(r)
    total = sum(c.values())
    if not total:
        return []
    order = ORDER.get(key)
    keys = sorted(c, key=lambda k: (k == UNKNOWN, k in ("other", "none"),
                                    order.index(k) if order and k in order else len(order or []), -c[k], str(k)))
    return [{"key": k, "value": c[k], "pct": c[k] / total} for k in keys]


def overview(kind: str = "all", by: str = "size") -> dict:
    rows = titles()
    if kind in ("Movie", "Series"):
        rows = [r for r in rows if r["type"] == kind]
    sized = sum(1 for r in rows if r["size"])
    if by == "size" and not sized:
        by = "count"  # aucune taille connue (ni Radarr, Sonarr, ni analyse) : en nombre
    platform_known = sum(1 for r in rows if r["platform"] is not None)
    return {"kind": kind, "by": by, "titles": len(rows), "size": sum(r["size"] or 0 for r in rows), "sized": sized,
            "files": sum(r["files"] or 0 for r in rows),
            "analysed": sum(1 for r in rows if r["files"]), "tech_known": sum(1 for r in rows if r["res"]),
            "platform_known": platform_known,
            "rings": {k: _ring(rows, k, by) for k in RINGS},
            "analysis": analysis.status(), "analysis_enabled": bool(config.load().get("analysis_enabled")),
            "history": db.history_points(), "libraries": db.meta_get("libraries") or []}


def snapshot() -> dict:
    """Relevé du jour (un par jour, le dernier gagne) : titres, taille et fichiers, pour tout, les films, les séries."""
    rows = titles()
    data = {}
    for kind in ("all", "Movie", "Series"):
        part = [r for r in rows if kind == "all" or r["type"] == kind]
        data[kind] = {"n": len(part), "size": sum(r["size"] or 0 for r in part), "files": sum(r["files"] or 0 for r in part)}
    now = time.time()
    db.history_put(time.strftime("%Y-%m-%d", time.localtime(now)), now, data)
    return data
