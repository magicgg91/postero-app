"""Routes : affiches remplacées par le serveur, à reposer (voir app/repose.py)."""
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from .. import config, db, journal, paths, repose
from ..catalog import _by_id, _display
from ..deps import BgJob
from ..errors import UserError
from ..i18n import tr

router = APIRouter()
REPOSE_JOB = BgJob("affiches à reposer")


@router.get("/api/repose")
def repose_list():
    """Titres « À reposer » : ceux qui se reposent d'un clic, ceux à reposer à la main, et l'avancement."""
    by_id = _by_id()
    rows = [{"id": i, "display": _display(by_id[i]), **r} for i, r in repose.state(by_id).items()]
    rows.sort(key=lambda r: r["display"].casefold())
    return {"redo": [r for r in rows if r["redo"]], "manual": [r for r in rows if not r["redo"]],
            "state": REPOSE_JOB.snapshot(), "dry_run": config.load()["dry_run"]}


class ReposeIn(BaseModel):
    ids: list[str] | None = None  # None : tous les titres qui se reposent d'un clic
    dry_run: bool | None = None


@router.post("/api/repose")
def repose_redo(body: ReposeIn):
    cfg = config.load()
    by_id = _by_id()
    flagged = {i: r for i, r in repose.state(by_id).items() if r["redo"]}
    ids = list(flagged) if body.ids is None else [i for i in body.ids if i in flagged]
    todo = sorted(({"id": i, "name": _display(by_id[i]), "hid": flagged[i]["hid"]} for i in ids),
                  key=lambda t: t["name"].casefold())
    if not todo:
        raise UserError(tr("Aucune affiche à reposer") if body.ids is None
                        else tr("Cette affiche n'est pas à reposer, ou elle se repose à la main"))
    dry = cfg["dry_run"] if body.dry_run is None else body.dry_run
    if dry:
        plan = []
        for t in todo:
            row = {"name": t["name"]}
            h = db.get_history(t["hid"])
            if h and h["mode"] in ("file", "both") and by_id[t["id"]]["type"] != "BoxSet":
                try:
                    tg = paths.target_for(by_id[t["id"]], by_id, cfg["path_map"], cfg["movie_naming"], cfg["server_kind"])
                    row["target"] = str(tg["dir"] / tg["base"]) + ".*"
                except ValueError as e:
                    row["error"] = str(e)
            plan.append(row)
        return {"dry_run": True, "titles": len(todo), "plan": plan}
    if len(todo) == 1 and body.ids is not None:  # depuis la fiche : tout de suite, l'erreur éventuelle en réponse
        if REPOSE_JOB.snapshot()["running"]:
            raise HTTPException(409, tr("Une tâche de ce genre est déjà en cours"))
        return {"dry_run": False, **repose.repose_one(by_id[todo[0]["id"]], by_id, todo[0]["hid"], cfg, False)}
    REPOSE_JOB.start("", todo, lambda t: bool(repose.repose_one(by_id[t["id"]], by_id, t["hid"], cfg, False)))
    return {"dry_run": False, "started": True, "titles": len(todo)}


@router.post("/api/items/{item_id}/repose/keep")
def repose_keep(item_id: str):
    """« Garder celle d'Emby » : le titre sort du filtre « À reposer » jusqu'à sa prochaine pose."""
    if item_id not in _by_id():
        raise HTTPException(404, tr("Titre inconnu"))
    repose.keep(item_id)
    journal.log("title", "keep", {"id": item_id, "title": journal.title_of(item_id)})
    return {"ok": True}
