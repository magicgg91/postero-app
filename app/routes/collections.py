"""Routes : page Collections (sous-menu de Médiathèque, maquette 8). Voir collections.py."""
from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from .. import collections

router = APIRouter()


@router.get("/api/collections")
def listing():
    return collections.listing()


@router.get("/api/collections/{cid}")
def detail(cid: str):
    return collections.detail(cid)


@router.get("/api/collections/{cid}/candidates")
def candidates(cid: str, q: str = Query("", max_length=200)):
    return collections.candidates(cid, q)


class Change(BaseModel):
    add: list[str] = Field(default_factory=list, max_length=500)
    remove: list[str] = Field(default_factory=list, max_length=500)


@router.post("/api/collections/{cid}/items")
def change(cid: str, body: Change):
    return collections.change(cid, body.add, body.remove)
