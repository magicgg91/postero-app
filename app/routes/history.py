"""Routes : journal global et journal des affiches, restauration, import en lot, sauvegardes et titres disparus."""
import time
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Path
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from .. import config, db, deps, journal, manual, paths
from ..catalog import Filters, _by_id, _display, _walk
from ..deps import BgJob
from ..errors import UserError
from ..i18n import tr
from ..posters import (
    Source,
    _apply_item,
    _backup_paths,
    _files_size,
    _in_place,
    _orphans,
    _prunable,
    _refresh,
    _restore_item,
    _save_thumb,
    _thumb_from_emby,
    _thumb_path,
    _thumb_source,
    _undo,
)

router = APIRouter()
# Numéro d'opération du journal : un entier SQLite (un nombre trop grand donnait une erreur 500, audit SEC-33)
HID = Annotated[int, Path(ge=1, le=2 ** 62)]



def _enrich(rows: list[dict]) -> list[dict]:
    """Médiathèque, type et miniatures disponibles de chaque affiche posée."""
    by_id = _by_id()
    for r in rows:
        it = by_id.get(r["item_id"])
        r["library"], r["type"] = (it["library"], it["type"]) if it else (None, None)
        r["thumbs"] = {w: _thumb_path(r, w).is_file() or _thumb_source(r, w) is not None
                       for w in ("before", "after")}
        if not r["thumbs"]["after"] and r["detail"].get("api"):
            r["thumbs"]["after"] = _in_place(r)  # lue chez Emby à la première demande
    return rows


@router.get("/api/history")
def get_history(item: str = ""):
    """Le journal des affiches (5 000 entrées au plus) ; item : seulement les entrées de ce titre (fiche du titre)."""
    rows = db.history(5000)
    if item:
        rows = [r for r in rows if r["item_id"] == item]
    return _enrich(rows)


@router.get("/api/journal")
def get_journal(days: int = 30):
    """Journal global des N derniers jours (un an au plus) : tags, actions, réglages, scans et affiches posées."""
    days = max(1, min(days, db.EVENTS_DAYS))
    out = journal.feed(days)
    since = time.time() - days * 86400
    for h in _enrich([h for h in db.history(5000) if h["ts"] >= since]):
        out.append({"id": f"h{h['id']}", "hid": h["id"], "ts": h["ts"], "kind": "poster", "action": "apply",
                    "actor": h.get("actor") or "user", "item_id": h["item_id"], "name": h["name"], "source": h["source"],
                    "mode": h["mode"], "detail": h["detail"], "library": h["library"], "type": h["type"],
                    "thumbs": h["thumbs"], "undone": h["restored"] or None,
                    "can_undo": not h["restored"] and not h["detail"].get("pruned")})
    out.sort(key=lambda r: r["ts"], reverse=True)
    return out


@router.post("/api/journal/{eid}/undo")
def journal_undo(eid: int):
    """« Annuler » d'une entrée de tags : les titres reviennent comme avant."""
    return journal.undo(eid)


@router.get("/api/history/{hid}/thumb/{which}")
def history_thumb(hid: HID, which: Literal["before", "after"]):
    h = db.get_history(hid)
    if not h:
        raise HTTPException(404, tr("Entrée inconnue"))
    p = _thumb_path(h, which)
    if not p.is_file():
        src = _thumb_source(h, which)
        data = src.read_bytes() if src else (_thumb_from_emby(h) if which == "after" else None)
        if not data or not _save_thumb(h, which, data):
            raise HTTPException(404, tr("Pas de miniature"))
    return FileResponse(p, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})


@router.post("/api/history/{hid}/restore")
def restore(hid: HID):
    h = db.get_history(hid)
    if not h:
        raise HTTPException(404, tr("Entrée inconnue"))
    if h["restored"]:
        raise UserError(tr("Déjà restaurée"))
    if h["detail"].get("pruned"):
        raise UserError(tr("Les sauvegardes de cette entrée ont été supprimées par un nettoyage : "
                           "« Revenir à l'origine », sur la page du titre, remet toujours l'affiche d'avant Postero"))
    cfg = config.load()
    emby = deps.make_emby(cfg) if (h["detail"].get("emby_backup") or cfg["refresh_after"]) else None
    _undo(h, cfg, emby)
    _refresh(h["item_id"], cfg, emby)
    return {"ok": True}


@router.post("/api/items/{item_id}/restore-original")
def restore_original(item_id: str):
    """Revient à l'affiche d'avant Postero : annule toutes les opérations non annulées, de la plus récente à la plus ancienne."""
    if not db.active_history(item_id):
        raise UserError(tr("Aucune affiche posée par Postero à annuler pour ce titre"))
    return {"ok": True, "restored": _restore_item(item_id, config.load())}


# Revient à l'affiche d'avant Postero pour tous les titres d'une bibliothèque (ou de toutes), en tâche de fond.
# En mode simulation, rien n'est écrit : la réponse dit seulement ce qui serait fait.
RESTORE_JOB = BgJob("restauration")


def _restorable(library: str) -> list[dict]:
    """Titres de la bibliothèque (toutes si vide) qui ont au moins une affiche posée par Postero non annulée.
    Les titres des dossiers exclus et ceux qui ont disparu d'Emby n'y sont pas."""
    by_id = _by_id()
    active: dict[str, int] = {}
    for h in db.all_history():
        if not h["restored"]:
            active[h["item_id"]] = active.get(h["item_id"], 0) + 1
    return [{"id": i, "name": _display(by_id[i]), "entries": n} for i, n in active.items()
            if i in by_id and (not library or by_id[i]["library"] == library)]


@router.get("/api/restore-all")
def restore_all_info(library: str = ""):
    todo = _restorable(library)
    return {"library": library, "titles": len(todo), "entries": sum(t["entries"] for t in todo),
            "dry_run": config.load()["dry_run"], "state": RESTORE_JOB.snapshot(), "libraries": db.libraries()}


class LibraryJobIn(BaseModel):
    library: str = ""
    dry_run: bool | None = None


@router.post("/api/restore-all")
def restore_all(body: LibraryJobIn):
    cfg = config.load()
    todo = _restorable(body.library)
    dry = cfg["dry_run"] if body.dry_run is None else body.dry_run
    if dry:
        return {"dry_run": True, "titles": len(todo), "entries": sum(t["entries"] for t in todo),
                "names": sorted(t["name"] for t in todo)[:50]}
    if not todo:
        raise UserError(tr("Aucune affiche posée par Postero à annuler dans cette médiathèque"))
    emby = deps.make_emby(cfg) if cfg["refresh_after"] else None
    RESTORE_JOB.start(body.library, todo, lambda t: _restore_item(t["id"], cfg, emby))
    journal.log("action", "restore_all", {"library": body.library, "count": len(todo)})
    return {"dry_run": False, "started": True, "titles": len(todo)}


# Applique d'un coup, telles quelles, les affiches importées qui correspondent à un seul fichier.
IMPORT_JOB = BgJob("import en lot")


class ImportBatchIn(LibraryJobIn):
    ids: list[str] = Field([], max_length=20000)  # sélection de la Médiathèque (source « Importées ») : ces titres-là


def _batch_plan(library: str, ids: list[str] | None = None) -> tuple[list[dict], list[dict], dict]:
    """(à poser, laissés de côté, titres) : titres « avec affiche importée » de la bibliothèque, ou de la sélection
    (ids). Un titre qui a plusieurs affiches importées possibles est laissé de côté, à choisir à la main."""
    by_id = _by_id()
    todo, skipped = [], []
    keep = set(ids) if ids else None
    for it, s, matches, lib_ok, _f, _st in _walk(by_id, Filters(library=[library] if library else [], status=["redhead"])):
        # Une série sélectionnée emmène ses saisons (la Médiathèque ne montre pas les saisons).
        if not lib_ok or s != "redhead" or (keep is not None and it["id"] not in keep and it.get("parent_id") not in keep):
            continue
        row = {"id": it["id"], "name": _display(it)}
        if len(matches) == 1:
            todo.append({**row, "rel": matches[0]["rel"]})
        else:
            skipped.append({**row, "count": len(matches), "files": [m["rel"] for m in matches][:5]})
    return todo, skipped, by_id


@router.get("/api/import/batch")
def import_batch_info(library: str = ""):
    todo, skipped, _ = _batch_plan(library)
    return {"library": library, "titles": len(todo), "skipped": len(skipped), "dry_run": config.load()["dry_run"],
            "state": IMPORT_JOB.snapshot(), "libraries": db.libraries()}


@router.post("/api/import/batch")
def import_batch(body: ImportBatchIn):
    cfg = config.load()
    todo, skipped, by_id = _batch_plan(body.library, body.ids)
    dry = cfg["dry_run"] if body.dry_run is None else body.dry_run
    mode = cfg["write_mode"]
    if dry:
        plan = []
        for t in todo:
            row = {"name": t["name"], "file": t["rel"]}
            if mode in ("file", "both"):
                try:
                    tg = paths.target_for(by_id[t["id"]], by_id, cfg["path_map"], cfg["movie_naming"], cfg["server_kind"])
                    row["target"] = str(tg["dir"] / tg["base"]) + ".*"
                except ValueError as e:
                    row["error"] = str(e)
            plan.append(row)
        return {"dry_run": True, "mode": mode, "titles": len(todo), "plan": plan, "skipped": skipped}
    if not todo:
        raise UserError(tr("Aucune affiche importée à poser pour ces titres") if body.ids
                        else tr("Aucune affiche importée à poser dans cette médiathèque"))

    def work(t):
        _apply_item(by_id[t["id"]], by_id, Source(kind="import", ref=t["rel"]), None, mode, False, cfg)
        return 1

    IMPORT_JOB.start(body.library, todo, work)
    return {"dry_run": False, "started": True, "titles": len(todo), "skipped": len(skipped)}


@router.get("/api/backups")
def backups_stats(older_than_days: int = 0):
    root = config.DATA_DIR / "backups"
    n, size = _files_size(list(root.rglob("*")) if root.is_dir() else [])
    res = {"files": n, "bytes": size}
    if older_than_days > 0:
        entries = _prunable(older_than_days)
        pn, psize = _files_size([p for r in entries for p in _backup_paths(r)])
        res["prunable"] = {"entries": len(entries), "files": pn, "bytes": psize}
    return res


class PruneIn(BaseModel):
    older_than_days: int


@router.post("/api/backups/prune")
def backups_prune(body: PruneIn):
    if body.older_than_days < 30:
        raise UserError(tr("Seules les sauvegardes de plus de 30 jours peuvent être supprimées"))
    files = size = 0
    for r in _prunable(body.older_than_days):
        src = _thumb_source(r, "before")
        if src and not _thumb_path(r, "before").is_file():
            _save_thumb(r, "before", src.read_bytes())  # le journal garde la miniature d'avant
        for p in _backup_paths(r):
            if p.is_file():
                size += p.stat().st_size
                p.unlink()
                files += 1
                if p.parent.is_dir() and not any(p.parent.iterdir()):
                    p.parent.rmdir()
        r["detail"]["pruned"] = time.time()  # « Restaurer » de cette entrée n'est plus possible
        db.set_detail(r["id"], r["detail"])
    if files:
        journal.log("action", "prune", {"files": files, "bytes": size, "days": body.older_than_days})
    return {"files": files, "bytes": size}


@router.get("/api/orphans")
def orphans():
    return _orphans()


class OrphansIn(BaseModel):
    item_ids: list[str]


@router.post("/api/orphans/delete")
def orphans_delete(body: OrphansIn):
    current = {e["item_id"] for e in _orphans()["orphans"]}
    removed = files = size = 0
    history: dict[str, list[dict]] = {}
    for h in db.all_history():  # lu une fois, pas une fois par titre
        history.setdefault(h["item_id"], []).append(h)
    for item_id in body.item_ids:
        if item_id not in current or not manual.ID_RE.match(item_id):
            continue  # n'efface jamais un titre encore présent dans Emby
        for h in history.get(item_id, []):
            for w in ("before", "after"):
                p = _thumb_path(h, w)
                if p.is_file():
                    size += p.stat().st_size
                    p.unlink()
                    files += 1
        for sub in ("backups", "manual", "posed"):
            d = config.DATA_DIR / sub / item_id
            if d.is_dir():
                for p in sorted(d.rglob("*"), reverse=True):
                    if p.is_file():
                        size += p.stat().st_size
                        p.unlink()
                        files += 1
                    else:
                        p.rmdir()
                d.rmdir()
        db.delete_history_for(item_id)
        db.set_decision(item_id, None)
        db.set_tmdb_match(item_id, None)
        db.watch_delete(item_id)
        removed += 1
    if removed:
        journal.log("action", "orphans", {"count": removed, "files": files, "bytes": size})
    return {"removed": removed, "files": files, "bytes": size}
