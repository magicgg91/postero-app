"""Routes : badges de qualité à refaire (voir app/badges.py)."""
import copy

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from .. import badges, config, db, paths
from ..catalog import _by_id, _display, _full_quality
from ..deps import BgJob
from ..errors import UserError
from ..i18n import tr
from ..posters import Source, _apply_item

router = APIRouter()
BADGES_JOB = BgJob("badges à refaire")


@router.get("/api/badges")
def badges_list():
    """Films aux badges à refaire : ceux qui se refont d'un clic, ceux à refaire à la main (affiches posées avant
    le suivi des badges), et l'avancement de la tâche."""
    by_id = _by_id()
    rows = [{"id": i, "display": _display(by_id[i]), **r} for i, r in badges.state(by_id).items()]
    rows.sort(key=lambda r: r["display"].casefold())
    return {"redo": [r for r in rows if r["redo"]], "manual": [r for r in rows if not r["redo"]],
            "state": BADGES_JOB.snapshot(), "dry_run": config.load()["dry_run"]}


def _redo_one(it: dict, by_id: dict, hid: int, cfg: dict, dry: bool) -> dict:
    """Refait l'affiche d'un film : même image d'origine (copie gardée à la pose), même style, badges d'après sa
    qualité actuelle ; même mode d'écriture, avec la sauvegarde habituelle de l'affiche en place."""
    h = db.get_history(hid)
    if not h or h["restored"] or not isinstance(h["detail"].get("style"), dict):
        raise UserError(tr("Cette affiche ne se refait pas d'un clic : posez-la de nouveau depuis sa fiche"))
    p = badges.copy_path(it["id"])
    if not p.is_file():
        raise UserError(tr("L'image d'origine de cette affiche n'est plus là : posez-la de nouveau depuis sa fiche"))
    it = by_id[it["id"]] = _full_quality(it, cfg)
    style = copy.deepcopy(h["detail"]["style"])
    b = style.get("badges") or {}
    style["badges"] = {**b, "items": badges.wanted(it.get("quality"), b)}
    kind, _, ref = h["source"].partition(":")
    return _apply_item(it, by_id, Source(kind=kind, ref=ref), style, h["mode"], dry, cfg, data=p.read_bytes())


class RedoIn(BaseModel):
    ids: list[str] | None = None  # None : tous les films qui se refont d'un clic
    dry_run: bool | None = None


@router.post("/api/badges/redo")
def badges_redo(body: RedoIn):
    cfg = config.load()
    by_id = _by_id()
    flagged = {i: r for i, r in badges.state(by_id, cfg).items() if r["redo"]}
    ids = list(flagged) if body.ids is None else [i for i in body.ids if i in flagged]
    todo = sorted(({"id": i, "name": _display(by_id[i]), "hid": flagged[i]["hid"]} for i in ids),
                  key=lambda t: t["name"].casefold())
    if not todo:
        raise UserError(tr("Aucune affiche à refaire") if body.ids is None
                        else tr("Les badges de cette affiche sont déjà à jour, ou elle se refait à la main"))
    dry = cfg["dry_run"] if body.dry_run is None else body.dry_run
    if dry:
        plan = []
        for t in todo:
            row = {"name": t["name"], "written": badges.labels(flagged[t["id"]]["written"]),
                   "wanted": badges.labels(flagged[t["id"]]["wanted"])}
            h = db.get_history(t["hid"])
            if h and h["mode"] in ("file", "both"):
                try:
                    tg = paths.target_for(by_id[t["id"]], by_id, cfg["path_map"], cfg["movie_naming"], cfg["server_kind"])
                    row["target"] = str(tg["dir"] / tg["base"]) + ".*"
                except ValueError as e:
                    row["error"] = str(e)
            plan.append(row)
        return {"dry_run": True, "titles": len(todo), "plan": plan}
    if len(todo) == 1 and body.ids is not None:  # depuis la fiche : tout de suite, l'erreur éventuelle en réponse
        if BADGES_JOB.snapshot()["running"]:
            raise HTTPException(409, tr("Une tâche de ce genre est déjà en cours"))
        return {"dry_run": False, **_redo_one(by_id[todo[0]["id"]], by_id, todo[0]["hid"], cfg, False)}
    BADGES_JOB.start("", todo, lambda t: bool(_redo_one(by_id[t["id"]], by_id, t["hid"], cfg, False)))
    return {"dry_run": False, "started": True, "titles": len(todo)}
