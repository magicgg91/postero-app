"""Routes : page Statistiques et analyse des fichiers (Réglages › Scan et médiathèques)."""
import json
from typing import Literal

from fastapi import APIRouter

from .. import analysis, config, score, stats

router = APIRouter()


@router.get("/api/stats")
def stats_overview(kind: Literal["all", "Movie", "Series"] = "all", by: Literal["size", "count"] = "size",
                   filters: str = ""):
    """filters : filtres croisés de la page, en JSON ({"res": ["4K"], "platform": ["Netflix"]})."""
    try:
        flt = json.loads(filters) if filters else {}
    except ValueError:
        flt = {}
    return stats.overview(kind, by, flt if isinstance(flt, dict) else {})


@router.get("/api/recommendations")
def recommendations():
    """Page Recommandations : titres à améliorer, leurs recommandations et le nombre de titres par type."""
    return stats.recommendations()


@router.get("/api/analysis")
def analysis_status():
    return analysis.status()


@router.post("/api/analysis")
def analysis_run():
    """Analyse des fichiers tout de suite, même si l'option n'est pas cochée (bouton des Réglages)."""
    return {"started": analysis.start(force=True), **analysis.status()}


@router.get("/api/streaming")
def streaming_info():
    """Réglages › Streaming : place récupérable, sources des offres, tags connus. (La page Streaming est devenue
    le filtre « Place récupérable » de la Médiathèque, PR 96.)"""
    return stats.streaming_info()


@router.get("/api/score/settings")
def score_settings():
    """Réglages › Score : barème et règles en vigueur, valeurs par défaut, type et seuils de chaque règle."""
    points, rules = score.settings(config.load())
    return {"points": points, "rules": rules, "default_points": score.defaults(), "default_rules": score.rule_defaults(),
            "meta": {k: {"type": r["type"], "params": list(r.get("params", {}))} for k, r in score.RULES.items()},
            "limits": score.LIMITS}
