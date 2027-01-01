"""Routes : Activité (file, historique, partage, calendrier, manquants, demandes, santé, liste noire, indexeurs) et
actions sur un titre (ajout, recherche, sorties, suivi, diagnostic, import manuel). Voir activity.py."""
import re
from typing import Literal

import httpx
from fastapi import APIRouter, HTTPException, Path, Query, Response
from pydantic import BaseModel, Field

from .. import activity, images
from ..errors import UserError
from ..i18n import tr

router = APIRouter()
ID = r"^[a-z0-9:_.-]{1,120}$"


@router.get("/api/activity/services")
def services():
    return activity.services()


@router.get("/api/activity/queue")
def queue():
    return activity.queue()


class QueueAct(BaseModel):
    id: str | None = Field(default=None, pattern=ID)
    resume: bool = False
    blocklist: bool = False


@router.post("/api/activity/queue/pause")
def queue_pause(body: QueueAct):
    """Pause (ou reprise, resume) d'un téléchargement ; sans id, tous."""
    return activity.pause(body.id, body.resume)


@router.post("/api/activity/queue/remove")
def queue_remove(body: QueueAct):
    return activity.remove(body.id or "", body.blocklist)


class QueueMove(BaseModel):
    id: str = Field(pattern=ID)
    path: str = Field(min_length=1, max_length=1000)


@router.post("/api/activity/queue/move")
def queue_move(body: QueueMove):
    return activity.move(body.id, body.path)


@router.get("/api/activity/queue/tags")
def queue_tags(id: str = Query(pattern=ID)):
    return activity.tags_info(id)


class QueueTags(BaseModel):
    id: str = Field(pattern=ID)
    tags: list[str] = Field(max_length=20)


@router.post("/api/activity/queue/tags")
def queue_set_tags(body: QueueTags):
    return activity.set_tags(body.id, body.tags)


class QueueBulk(BaseModel):
    action: Literal["pause", "resume", "remove", "move", "tags"]
    ids: list[str] = Field(min_length=1, max_length=200)
    blocklist: bool = False
    path: str = Field(default="", max_length=1000)
    add: list[str] = Field(default=[], max_length=20)
    drop: list[str] = Field(default=[], max_length=50)


@router.post("/api/activity/queue/bulk")
def queue_bulk(body: QueueBulk):
    """Une action sur plusieurs téléchargements à la fois."""
    if any(not re.fullmatch(ID, i) for i in body.ids):
        raise HTTPException(422, "id")
    return activity.bulk(body.action, body.ids, body.blocklist, body.path, body.add, body.drop)


@router.post("/api/activity/queue/force")
def queue_force(body: QueueAct):
    return activity.force(body.id or "")


@router.get("/api/activity/queue/clean")
def clean_preview():
    return {"items": activity.clean_plan()}


@router.post("/api/activity/queue/clean")
def clean_run():
    return activity.clean()


@router.get("/api/activity/history")
def history(n: int = 20):
    return activity.history(max(1, min(n, 100)))


@router.get("/api/activity/seed")
def seed():
    return activity.seed()


class SeedIn(BaseModel):
    ratio: float | None = None
    idle: int | None = None
    client: str = ""


@router.put("/api/activity/seed")
def set_seed(body: SeedIn):
    return activity.set_seed(body.ratio, body.idle, body.client)


@router.get("/api/activity/calendar")
def calendar(start: str, end: str):
    return activity.calendar(start, end)


@router.get("/api/activity/missing")
def missing(kind: Literal["all", "movie", "series"] = "all", when: Literal["aired", "upcoming"] = "aired",
            sort: Literal["recent", "old", "title", "title_desc", "kind", "kind_desc", "count", "count_desc", "by", "by_desc"] = "recent",
            page: int = 1, per: int = 50, fresh: bool = False, q: str = Query("", max_length=100)):
    return activity.missing(kind, when, sort, max(1, page), max(1, min(per, 200)), fresh, q=q)


@router.get("/api/activity/poster/{instance}/{arr_id}")
def poster(instance: str = Path(pattern=r"^[a-z0-9-]{1,40}$"), arr_id: int = Path(ge=1)):
    """Affiche d'un titre pas encore dans la médiathèque, gardée par Radarr ou Sonarr."""
    try:
        data, _ = activity.poster(instance, arr_id)
    except (ValueError, httpx.HTTPError, UserError):
        raise HTTPException(404, tr("Pas d'image")) from None
    ctype = images.sniff(data)
    if not ctype:  # pas une image JPEG, PNG ou WebP, quel que soit le type annoncé (audit SEC-24)
        raise HTTPException(404, tr("Pas d'image"))
    return Response(data, media_type=ctype, headers={"Cache-Control": "private, max-age=86400"})


class SearchIn(BaseModel):
    instance: str | None = Field(default=None, pattern=ID)
    arr_id: int | None = None
    episode_ids: list[int] = Field(default_factory=list, max_length=500)
    season: int | None = Field(default=None, ge=0, le=999)


@router.post("/api/activity/search")
def search(body: SearchIn):
    return activity.search(body.instance, body.arr_id, body.episode_ids, season=body.season)


@router.get("/api/activity/requests")
def requests():
    return activity.requests()


class AnswerIn(BaseModel):
    action: str = Field(pattern=r"^(approve|decline|delete)$")


@router.post("/api/activity/requests/{rid}")
def answer(rid: int, body: AnswerIn):
    return activity.answer(rid, body.action)


@router.get("/api/activity/health")
def health():
    return activity.health()


@router.get("/api/activity/blocklist")
def blocklist():
    return activity.blocklist()


@router.delete("/api/activity/blocklist/{bid}")
def unblock(bid: str):
    return activity.unblock(bid)


@router.get("/api/activity/indexers")
def indexers():
    return activity.indexers()


@router.post("/api/activity/indexers/{iid}/test")
def test_indexer(iid: int):
    return activity.test_indexer(iid)


@router.get("/api/activity/lookup")
def lookup(instance: str, term: str):
    return activity.lookup(instance, term)


class AddIn(BaseModel):
    instance: str = Field(pattern=ID)
    ref: int
    root: str = Field(max_length=500)
    profile: int
    monitored: bool = True
    search: bool = True


@router.post("/api/activity/add")
def add(body: AddIn):
    return activity.add(body.instance, body.ref, body.root, body.profile, body.monitored, body.search)


@router.get("/api/activity/releases")
def releases(instance: str, arr_id: int | None = None, episode_id: int | None = None, season: int | None = None,
             episode: int | None = None):
    return activity.releases(instance, arr_id, episode_id, season, episode=episode)


class GrabIn(BaseModel):
    instance: str = Field(pattern=ID)
    guid: str = Field(max_length=2000)
    indexer_id: int
    title: str = Field(default="", max_length=500)


@router.post("/api/activity/grab")
def grab(body: GrabIn):
    return activity.grab(body.instance, body.guid, body.indexer_id, body.title)


class MonitorIn(BaseModel):
    instance: str = Field(pattern=ID)
    arr_id: int
    on: bool
    season: int | None = None
    episode_ids: list[int] = Field(default_factory=list, max_length=5000)
    label: str = Field(default="", max_length=40)


@router.post("/api/activity/monitor")
def monitor(body: MonitorIn):
    return activity.monitor(body.instance, body.arr_id, body.on, season=body.season, episode_ids=body.episode_ids, label=body.label)


@router.get("/api/activity/parts")
def parts(instance: str = Query(pattern=ID), arr_id: int = Query()):
    return activity.parts(instance, arr_id)


@router.get("/api/activity/title")
def title(instance: str | None = None, arr_id: int | None = None, kind: Literal["movie", "series"] | None = None,
          tmdb: int | None = None, tvdb: int | None = None):
    return activity.title(instance, arr_id, kind, tmdb, tvdb)


@router.get("/api/activity/diagnose")
def diagnose(instance: str, arr_id: int):
    return activity.diagnose(instance, arr_id)


@router.get("/api/activity/import")
def import_candidates(id: str):
    return activity.import_candidates(id)


class ImportFile(BaseModel):
    path: str = Field(max_length=4000)
    arr_id: int | None = None
    episode_ids: list[int] = Field(default_factory=list, max_length=200)


class ImportIn(BaseModel):
    id: str = Field(pattern=ID)
    files: list[ImportFile] = Field(max_length=200)


@router.post("/api/activity/import")
def manual_import(body: ImportIn):
    return activity.manual_import(body.id, [f.model_dump() for f in body.files])
