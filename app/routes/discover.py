"""Routes : page Rechercher (titres par TMDB, « Demander » par Seerr ; trackers par Prowlarr). Voir discover.py."""
from typing import Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from .. import discover

router = APIRouter()


@router.get("/api/discover/titles")
def titles(q: str = Query("", max_length=200), kind: Literal["all", "movie", "tv"] = "all"):
    return discover.titles(q, kind)


@router.get("/api/discover/title/{kind}/{tmdb}")
def title(kind: Literal["movie", "tv"], tmdb: int):
    return discover.detail(kind, tmdb)


class Ask(BaseModel):
    kind: Literal["movie", "tv"]
    tmdb: int = Field(gt=0)
    seasons: list[int] | None = Field(default=None, max_length=200)
    title: str = Field(default="", max_length=300)
    server: int | None = Field(default=None, ge=0)
    folder: str = Field(default="", max_length=1000)
    profile: int | None = Field(default=None, ge=0)


@router.post("/api/discover/request")
def ask(body: Ask):
    return discover.request(body.kind, body.tmdb, body.seasons, body.title, server=body.server, folder=body.folder, profile=body.profile)


@router.get("/api/discover/destinations")
def destinations(kind: Literal["movie", "tv"]):
    return discover.destinations(kind)


@router.get("/api/discover/trackers")
def trackers(q: str = Query("", max_length=200), kind: Literal["all", "movie", "tv"] = "all", indexer: int | None = None):
    return discover.trackers(q, kind, indexer)


class Grab(BaseModel):
    guid: str = Field(min_length=1, max_length=2000)
    indexer_id: int = Field(gt=0)
    title: str = Field(default="", max_length=300)


@router.post("/api/discover/trackers/grab")
def grab(body: Grab):
    return discover.grab(body.guid, body.indexer_id, body.title)
