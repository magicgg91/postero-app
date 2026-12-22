"""Routes : page Statistiques et analyse des fichiers (Réglages › Scan et médiathèques)."""
from typing import Literal

from fastapi import APIRouter

from .. import analysis, stats

router = APIRouter()


@router.get("/api/stats")
def stats_overview(kind: Literal["all", "Movie", "Series"] = "all", by: Literal["size", "count"] = "size"):
    return stats.overview(kind, by)


@router.get("/api/analysis")
def analysis_status():
    return analysis.status()


@router.post("/api/analysis")
def analysis_run():
    """Analyse des fichiers tout de suite, même si l'option n'est pas cochée (bouton des Réglages)."""
    return {"started": analysis.start(force=True), **analysis.status()}
