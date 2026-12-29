"""Routes : page Statistiques et analyse des fichiers (Réglages › Scan et médiathèques)."""
import json
from typing import Literal

from fastapi import APIRouter, Body, Query
from pydantic import BaseModel, Field

from .. import analysis, config, deps, genre_names, score, stats, streaming

router = APIRouter()


@router.get("/api/stats")
def stats_overview(kind: Literal["all", "Movie", "Series"] = "all", by: Literal["size", "count"] = "size",
                   filters: str = ""):
    """filters : filtres croisés de la page, en JSON ({"res": ["4K"], "platform": ["Netflix"]})."""
    try:
        flt = json.loads(filters) if filters else {}
        if isinstance(flt, dict) and isinstance(flt.get("genre"), list):
            flt["genre"] = [genre_names.canon(g) if isinstance(g, str) else g for g in flt["genre"]]
    except ValueError:
        flt = {}
    return stats.overview(kind, by, flt if isinstance(flt, dict) else {})


@router.get("/api/recommendations")
def recommendations():
    """Page Recommandations : titres à améliorer, leurs recommandations et le nombre de titres par type."""
    return stats.recommendations()


class RecoIgnoreIn(BaseModel):
    id: str = Field(min_length=1, max_length=80)
    rule: str | None = Field(None, max_length=60)
    on: bool = True


@router.post("/api/recommendations/ignore")
def recommendations_ignore(body: RecoIgnoreIn):
    """« Je suis au courant, j'ignore » : une recommandation d'un titre (rule), ou toutes (rule absent) ; on=false
    la reprend."""
    return stats.reco_ignore(body.id, body.rule, body.on)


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


@router.get("/api/streaming/providers")
def streaming_providers(country: str = Query("FR", pattern=r"^[A-Za-z]{2}$")):
    """Réglages › Streaming : toutes les plateformes que TMDB connaît pour le pays (carte du 28 décembre 2026)."""
    return streaming.catalog(deps.stream_sources(config.load()), country.upper())


@router.get("/api/score/settings")
def score_settings():
    """Réglages › Score : barème et règles en vigueur, valeurs par défaut, type et seuils de chaque règle."""
    points, rules = score.settings(config.load())
    return {"points": points, "rules": rules, "default_points": score.defaults(), "default_rules": score.rule_defaults(),
            "meta": {k: {"type": r["type"], "params": list(r.get("params", {}))} for k, r in score.RULES.items()},
            "limits": score.LIMITS, "custom": score.custom(), "counts": stats.rule_counts(),
            "crit": {k: {"ops": list(o), "values": list(v)} for k, (o, v) in score.CRIT.items()}}


@router.post("/api/score/preview")
def score_preview(body: dict = Body(...)):
    """« Créer une règle » : titres que la règle toucherait aujourd'hui (nombre et premiers noms)."""
    return stats.rule_preview(body)
