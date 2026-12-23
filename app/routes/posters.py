"""Routes : polices, modèles de style, aperçu et pose d'une affiche."""
from typing import Literal

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel

from .. import config, db, fonts, journal, render
from ..catalog import _by_id
from ..errors import UserError
from ..i18n import tr
from ..posters import Source, _apply_item, _logo_bytes, _preset_style, fetch_source

router = APIRouter()



@router.get("/api/fonts")
def list_fonts():
    return sorted(fonts.available())


@router.get("/api/presets")
def list_presets():
    # Les modèles enregistrés avant cette règle peuvent encore contenir un texte : il n'est pas renvoyé.
    return {n: _preset_style(s) for n, s in db.presets().items()}


@router.put("/api/presets/{name}")
def put_preset(name: str, style: dict):
    n = name.strip()[:60]
    known = n in db.presets()
    db.save_preset(n, _preset_style(style))
    journal.log("settings", "preset", {"name": n, "state": "changed" if known else "added"})
    return {"ok": True}


@router.delete("/api/presets/{name}")
def del_preset(name: str):
    if name in db.presets():
        db.delete_preset(name)
        journal.log("settings", "preset", {"name": name, "state": "removed"})
    return {"ok": True}


class PresetRename(BaseModel):
    name: str


@router.post("/api/presets/{name}/rename")
def rename_preset(name: str, body: PresetRename):
    new = body.name.strip()[:60]
    if not new:
        raise UserError(tr("Nom du modèle attendu"))
    if not db.rename_preset(name, new):
        raise UserError(tr("Aucun modèle « {name} »", name=name) if name not in db.presets()
                        else tr("Un modèle porte déjà le nom « {name} »", name=new))
    journal.log("settings", "preset", {"name": new, "old": name, "state": "renamed"})
    return {"ok": True}


class PreviewIn(BaseModel):
    source: Source
    style: dict = {}


@router.post("/api/preview")
def preview(body: PreviewIn):
    cfg = config.load()
    data = fetch_source(body.source, cfg)
    logo = _logo_bytes(body.style, cfg, sample=body.source.kind == "sample")
    return Response(render.thumbnail(render.render(data, body.style, logo)), media_type="image/jpeg")


class ApplyIn(BaseModel):
    item_id: str
    source: Source
    style: dict | None = None  # None = affiche telle quelle
    mode: Literal["file", "api", "both"] | None = None
    dry_run: bool | None = None


@router.post("/api/apply")
def apply(body: ApplyIn):
    cfg = config.load()
    by_id = _by_id()
    it = by_id.get(body.item_id)
    if not it:
        raise HTTPException(404, tr("Titre inconnu"))
    dry = cfg["dry_run"] if body.dry_run is None else body.dry_run
    return _apply_item(it, by_id, body.source, body.style, body.mode or cfg["write_mode"], dry, cfg)
