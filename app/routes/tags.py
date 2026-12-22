"""Routes : tags Radarr et Sonarr (page Tags, création, ajout et retrait sur des titres, synchronisation)."""
from fastapi import APIRouter
from pydantic import BaseModel, Field

from .. import tags
from ..catalog import _by_id

router = APIRouter()


@router.get("/api/tags")
def tags_overview():
    return tags.overview()


class TagIn(BaseModel):
    label: str = Field(max_length=40)


@router.post("/api/tags")
def tag_create(body: TagIn):
    return {"label": tags.create(body.label), **tags.overview()}


class ApplyIn(BaseModel):
    items: list[str] = Field(max_length=20000)
    label: str = Field(max_length=40)
    add: bool = True


@router.put("/api/tags/{label}")
def tag_rename(label: str, body: TagIn):
    """Renomme un tag dans Radarr et Sonarr (page Tags)."""
    return {"label": tags.rename(label, body.label), **tags.overview()}


@router.delete("/api/tags/{label}")
def tag_delete(label: str):
    """Supprime un tag : retiré de ses titres, puis supprimé dans Radarr et Sonarr (page Tags)."""
    return {**tags.delete(label), **tags.overview()}


@router.post("/api/tags/apply")
def tag_apply(body: ApplyIn):
    """Ajoute ou retire un tag sur des titres d'Emby (fiche d'un titre, sélection de la Médiathèque)."""
    return tags.apply(body.items, body.label, body.add, _by_id())


@router.post("/api/tags/preview")
def tag_preview(body: ApplyIn):
    """Ce que ferait l'ajout ou le retrait d'un tag sur une sélection, sans rien changer."""
    return tags.preview(body.items, body.label, body.add, _by_id())


@router.post("/api/tags/sync")
def tag_sync():
    """Relit Radarr et Sonarr et pose les tags de plateforme, en tâche de fond (comme après un scan)."""
    return {"started": tags.start(), **tags.overview()}
