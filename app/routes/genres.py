"""Routes : Réglages › Genres (maquette 3). Voir genres.py."""
from fastapi import APIRouter
from pydantic import BaseModel, Field

from .. import genres

router = APIRouter()


@router.get("/api/genres")
def listing():
    return genres.listing()


class Pair(BaseModel):
    src: str = Field(min_length=1, max_length=120)
    dst: str = Field(min_length=1, max_length=120)


@router.post("/api/genres/merge")
def merge(body: Pair):
    return genres.merge(body.src, body.dst)


@router.get("/api/genres/progress")
def progress():
    """Avancement de la fusion en cours : running, src, dst, done (titres traités), total."""
    return genres.progress()


@router.post("/api/genres/ignore")
def ignore(body: Pair):
    return genres.ignore(body.src, body.dst)
