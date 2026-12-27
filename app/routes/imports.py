"""Routes : affiches importées (dossier d'import) et ajoutées à la main depuis la fiche."""
import io
from pathlib import Path

import httpx
from fastapi import APIRouter, File, Response, UploadFile
from pydantic import BaseModel

from .. import config, journal, manual
from ..catalog import _forget_imports, _import_path, _known_item
from ..deps import _cache
from ..errors import UserError
from ..i18n import tr
from ..images import open_image
from ..importer import EXT as IMPORT_EXT
from ..importer import INDEX

router = APIRouter()



@router.get("/api/import/image")
def import_image(rel: str, w: int = 300):
    p = _import_path(rel)
    im = open_image(p).convert("RGB")
    im.thumbnail((max(50, min(w, 1000)), 3000))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=82)
    return Response(buf.getvalue(), media_type="image/jpeg", headers={"Cache-Control": "private, max-age=300"})


@router.post("/api/import/rescan")
def import_rescan():
    _forget_imports()
    n = INDEX.build(config.load()["import_dir"])
    journal.log("action", "import_rescan", {"count": n})
    return {"count": n}


@router.post("/api/import/upload")
async def import_upload(files: list[UploadFile] = File(...)):
    """Affiches déposées dans le dossier d'import : 25 Mo au plus chacune, et de vraies images JPEG, PNG ou WebP."""
    root = Path(config.load()["import_dir"])
    root.mkdir(parents=True, exist_ok=True)
    saved, refused = 0, []
    for f in files:
        name = Path(f.filename or "").name
        if not name or Path(name).suffix.lower() not in IMPORT_EXT or name.startswith("."):
            refused.append({"name": name or "?", "reason": tr("extension non prise en charge")})
            continue
        data = await f.read(manual.MAX_BYTES + 1)
        try:
            manual.check_image(data)
        except ValueError as e:
            refused.append({"name": name, "reason": str(e)})
            continue
        tmp = root / f".{name}.part"
        tmp.write_bytes(data)
        tmp.replace(root / name)
        saved += 1
    _forget_imports()
    n = INDEX.build(str(root))
    if saved or refused:
        journal.log("action", "import_upload", {"saved": saved, "refused": [r["name"] for r in refused][:20], "count": n})
    return {"saved": saved, "refused": refused, "count": n}


@router.get("/api/import/stats")
def import_stats():
    return {"count": len(INDEX.local), "dir": str(INDEX.root or "")}


@router.get("/api/items/{item_id}/manual")
def manual_list(item_id: str):
    return {"images": manual.list_for(item_id)}


class ManualUrlIn(BaseModel):
    url: str


@router.post("/api/items/{item_id}/manual/url")
def manual_from_url(item_id: str, body: ManualUrlIn):
    _known_item(item_id)
    try:
        data = manual.download(body.url)
    except httpx.HTTPError as e:
        raise UserError(tr("Téléchargement impossible : {error}", error=type(e).__name__)) from None
    r = manual.save(item_id, data)
    journal.log("title", "manual_add", {"id": item_id, "title": journal.title_of(item_id), "from": journal._host(body.url)})
    return r


@router.post("/api/items/{item_id}/manual/upload")
async def manual_upload(item_id: str, file: UploadFile = File(...)):
    _known_item(item_id)
    data = await file.read(manual.MAX_BYTES + 1)
    r = manual.save(item_id, data)
    journal.log("title", "manual_add", {"id": item_id, "title": journal.title_of(item_id), "from": ""})
    return r


@router.delete("/api/manual")
def manual_delete(ref: str):
    manual.remove(ref)
    iid = ref.split("/", 1)[0]
    journal.log("title", "manual_remove", {"id": iid, "title": journal.title_of(iid)})
    for k in [k for k in _cache if k == f"manual:{ref}"]:
        del _cache[k]
    return {"ok": True}


@router.get("/api/manual/image")
def manual_image(ref: str, w: int = 300):
    im = open_image(manual.path(ref)).convert("RGB")
    im.thumbnail((max(50, min(w, 1000)), 3000))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=82)
    return Response(buf.getvalue(), media_type="image/jpeg", headers={"Cache-Control": "private, max-age=300"})
