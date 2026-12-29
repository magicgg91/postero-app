"""Routes : suppression de médias (sélection de la Médiathèque, fiche d'un titre). Aperçu d'abord, puis suppression."""
from fastapi import APIRouter
from pydantic import BaseModel, Field

from .. import delete
from ..catalog import _by_id

router = APIRouter()


class DeleteIn(BaseModel):
    items: list[str] = Field(max_length=20000)
    seasons: dict[str, list[int]] = Field(default_factory=dict)


@router.post("/api/delete/preview")
def delete_preview(body: DeleteIn):
    """Ce que supprimerait la sélection : titres, instances, taille libérée, titres protégés ou bloqués."""
    return delete.plan(body.items, body.seasons, _by_id())


@router.post("/api/delete")
def delete_run(body: DeleteIn):
    """Supprime dans Radarr et Sonarr (fichiers compris) et retire la demande Seerr ; noté au journal."""
    return delete.run(body.items, body.seasons, _by_id())


class FilesIn(BaseModel):
    item: str = Field(max_length=200)
    seasons: list[int] = Field(default_factory=list, max_length=500)
    episodes: list[list[int]] = Field(default_factory=list, max_length=5000)
    search: bool = False
    monitor: bool = False


@router.post("/api/delete/files")
def delete_files(body: FilesIn):
    """Efface des fichiers sans retirer le titre de Radarr ni de Sonarr (la corbeille du service les garde) ; monitor :
    le remettre en suivi (« Remplacer »)."""
    return delete.run_files(body.item, body.seasons, body.episodes, body.search, _by_id(), body.monitor)


@router.get("/api/delete/replace/{item_id}")
def delete_replace(item_id: str):
    """Fenêtre « Remplacer » des Recommandations : instance et profil de qualité, ou ce qui l'empêche."""
    return delete.replace_info(item_id, _by_id())


@router.get("/api/delete/seasons/{item_id}")
def delete_seasons(item_id: str):
    """Saisons d'une série et leur taille dans Sonarr, pour choisir quoi supprimer dans la fiche."""
    return delete.seasons_of(item_id, _by_id())
