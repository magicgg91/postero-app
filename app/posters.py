"""Affiches : sources, rendu, écriture dans la médiathèque, journal et sauvegardes."""
import io
import time
from pathlib import Path
from typing import Literal

import httpx
from PIL import Image
from pydantic import BaseModel

from . import badges, config, db, deps, fanart, manual, paths, render, repose, servers, tls, tpdb
from .catalog import _display, _import_path
from .deps import STATIC, _cache
from .emby import Emby
from .errors import UserError
from .i18n import tr
from .images import open_image
from .tmdb import IMG, PATH_RE


def _preset_style(style: dict) -> dict:
    """Un modèle garde les réglages des textes (police, taille, couleur…), jamais leur contenu, ni le logo
    d'un titre (chaque titre prend le sien)."""
    if isinstance(style, dict) and isinstance(style.get("texts"), list):
        style = {**style, "texts": [{k: v for k, v in t.items() if k != "text"} if isinstance(t, dict) else t
                                    for t in style["texts"]]}
    if isinstance(style, dict) and isinstance(style.get("logo"), dict) and style["logo"].get("ref"):
        style = {**style, "logo": {**style["logo"], "ref": ""}}
    return style


class Source(BaseModel):
    kind: Literal["tmdb", "import", "emby", "tpdb", "manual", "fanart", "sample"]
    ref: str = ""


# Affiche et logo d'exemple livrés avec Postero (Réglages › Modèles de style) : aperçus seulement,
# jamais posés sur un titre.
SAMPLE_POSTER = STATIC / "sample-poster.jpg"
SAMPLE_LOGO = STATIC / "sample-logo.png"


def fetch_source(src: Source, cfg: dict) -> bytes:
    key = f"{src.kind}:{src.ref}"
    if src.kind != "emby" and key in _cache:
        _cache.move_to_end(key)
        return _cache[key]
    if src.kind == "tmdb":
        if not PATH_RE.match(src.ref):
            raise UserError(tr("Référence TMDB invalide"))
        r = httpx.get(f"{IMG}original{src.ref}", verify=tls.CONTEXT, timeout=60)
        r.raise_for_status()
        data = r.content
    elif src.kind == "import":
        data = _import_path(src.ref).read_bytes()
    elif src.kind == "manual":
        data = manual.path(src.ref).read_bytes()
    elif src.kind == "fanart":
        data = fanart.fetch_image(src.ref)  # adresse vérifiée : assets.fanart.tv seulement
    elif src.kind == "sample":
        data = SAMPLE_POSTER.read_bytes()
    elif src.kind == "tpdb":
        if not src.ref.isdigit():
            raise UserError(tr("Référence ThePosterDB invalide"))
        data = tpdb.fetch_image(int(src.ref), cfg)
    else:
        if not manual.ID_RE.match(src.ref):  # identifiant Emby : le titre lui-même ou sa série
            raise UserError(tr("Référence Emby invalide"))
        srv, rid = deps.server_for(src.ref, cfg)
        data, _ = srv.get_image(rid, "Primary")
    if src.kind != "emby":
        _cache[key] = data
        while len(_cache) > 16:
            _cache.popitem(last=False)
    return data


def _logo_bytes(style: dict | None, cfg: dict, sample: bool = False) -> bytes | None:
    """Le logo TMDB choisi dans le style (couche « Logo »), s'il est activé ; « sample » : le logo d'exemple,
    pour l'aperçu d'un modèle seulement."""
    lo = (style or {}).get("logo") or {}
    ref = lo.get("ref") or ""
    if not lo.get("enabled") or not ref:
        return None
    if ref == "sample":
        if not sample:
            raise UserError(tr("Le logo d'exemple sert seulement à l'aperçu des modèles"))
        return SAMPLE_LOGO.read_bytes()
    if not PATH_RE.match(ref) or not ref.lower().endswith(".png"):
        raise UserError(tr("Référence de logo invalide"))
    return fetch_source(Source(kind="tmdb", ref=ref), cfg)


def _prepare(data: bytes, style: dict | None, cfg: dict | None = None):
    """Retourne (octets, extension, type MIME) à écrire."""
    if style is not None:
        return render.render(data, style, _logo_bytes(style, cfg or config.load())), ".jpg", "image/jpeg"
    fmt = open_image(io.BytesIO(data)).format
    if fmt == "JPEG":
        return data, ".jpg", "image/jpeg"
    if fmt == "PNG":
        return data, ".png", "image/png"
    return render.render(data, {}), ".jpg", "image/jpeg"


def _retouches(style: dict | None) -> list[str]:
    """Les retouches d'une affiche posée, pour le journal (liste vide : affiche posée telle quelle)."""
    if not style:
        return []
    on = lambda k: bool({**render.DEFAULT_STYLE.get(k, {}), **(style.get(k) or {})}.get("enabled"))  # noqa: E731
    texts = [t for t in style.get("texts") or [] if isinstance(t, dict) and t.get("enabled") is not False
             and str(t.get("text") or "").strip()]
    out = [label for k, label in (("frame", "cadre"), ("gradient", "dégradé"), ("logo", "logo")) if on(k)]
    if texts[1 if on("logo") and texts else 0:]:
        out.append("texte")
    out += [label for k, label in (("season", "numéro de saison"), ("badges", "badges")) if on(k)]
    return out


def _apply_item(it: dict, by_id: dict, source: Source, style: dict | None, mode: str, dry: bool, cfg: dict,
                data: bytes | None = None, carry: dict | None = None) -> dict:
    """Pose une affiche sur un titre (ou, en simulation, dit ce qui serait écrit). data : l'image d'origine déjà
    lue (badges à refaire : la copie gardée à la pose), sinon elle est lue à la source. carry : affiche reposée
    telle qu'elle était écrite (« À reposer ») ; le journal reprend les retouches et le suivi des badges de cette
    pose-là."""
    if source.kind == "sample":
        raise UserError(tr("L'affiche d'exemple ne se pose pas sur un titre"))
    fresh = data is None
    data = fetch_source(source, cfg) if fresh else data
    out, ext, ctype = _prepare(data, style, cfg)
    if it["type"] == "BoxSet":
        mode = "api"  # une collection n'a pas de dossier dans la médiathèque : seulement l'API, avec sauvegarde
    if servers.split(it["id"])[0] != servers.PRIMARY:
        mode = "api"  # titre d'un serveur ajouté seulement : ses chemins ne sont pas ceux du principal
    do_file, do_api = mode in ("file", "both"), mode in ("api", "both")

    kind = deps.item_server_kind(it["id"], cfg)  # type du serveur qui donne ce titre
    rid = servers.split(it["id"])[1]
    mirrors = db.mirrors(it["id"])  # le même titre sur d'autres serveurs : l'affiche y est posée aussi
    target = None
    if do_file:
        target = paths.target_for(it, by_id, cfg["path_map"], cfg["movie_naming"], kind)
    if dry:
        return {"dry_run": True, "plan": _dry_plan(mode, out, ext, ctype, target, do_api, kind, rid, mirrors, cfg)}

    backup_dir = config.DATA_DIR / "backups" / it["id"]
    detail: dict = {"file": None, "emby_backup": None, "api": False, "had_primary": it["has_primary"], "retouches": _retouches(style)}
    emby = deps.server_for(it["id"], cfg)[0] if (do_api or cfg["refresh_after"]) else None
    before = None  # l'affiche d'avant, telle qu'Emby la montrait, pour la miniature du journal
    if it["has_primary"] and not do_api:  # en mode API, l'image complète est lue plus bas pour la sauvegarde
        try:
            before = (emby or deps.server_for(it["id"], cfg)[0]).get_image(rid, "Primary", THUMB[0])[0]
        except (ValueError, httpx.HTTPError):
            pass
    if do_file:
        detail["file"] = paths.write_poster(target, out, ext, backup_dir)
        if before is None and detail["file"]["backups"]:
            before = Path(detail["file"]["backups"][0]["backup"]).read_bytes()
    if do_api:
        before = _api_write(emby, rid, out, ctype, backup_dir, detail) or before
    _after_write(emby, rid, do_api and kind == "plex", cfg, detail)
    if mirrors:
        detail["servers"] = [_pose_on(m, out, ctype, backup_dir, cfg) for m in mirrors]
    if carry is None:
        detail.update(badges.on_apply(it, data, style, fresh))  # badges de qualité : de quoi les refaire
    else:
        detail.update({k: carry[k] for k in ("retouches", "badges", "style", "source_copy", "badges_ref") if k in carry},
                      reposed=True)
    hid = _record(it, source, mode, detail, out, ext, before, None if carry is not None else data)
    return {"dry_run": False, "history_id": hid, "detail": detail}


def _dry_plan(mode, out, ext, ctype, target, do_api, kind, rid, mirrors, cfg) -> dict:
    """Simulation : ce qui serait écrit (fichier, envoi au serveur, autres serveurs)."""
    plan = {"mode": mode, "bytes": len(out)}
    if target:
        plan.update(
            file=str(target["dir"] / (target["base"] + ext)),
            reason=target["reason"],
            dir_exists=target["dir"].is_dir(),
            conflicts=[str(p) for p in paths.existing_conflicts(target)],
        )
    if do_api:
        plan["api"] = (f"POST /library/metadata/{rid}/posters ({ctype})" if kind == "plex"
                       else f"POST /Items/{rid}/Images/Primary ({ctype})")
        if kind == "plex" and cfg["plex_lock"]:
            plan["lock"] = True
    if mirrors:
        plan["servers"] = [servers.name_of(m["server"], cfg) for m in mirrors]
    return plan


def _api_write(emby, rid: str, out: bytes, ctype: str, backup_dir: Path, detail: dict) -> bytes | None:
    """Envoi au serveur, après la sauvegarde de son affiche actuelle (rendue, pour la miniature « avant »)."""
    old = None
    try:
        old, old_type = emby.get_image(rid, "Primary")
        bp = paths.backup_path(backup_dir, f"emby-primary{'.png' if 'png' in old_type else '.jpg'}")
        bp.write_bytes(old)
        detail["emby_backup"] = str(bp)
    except httpx.HTTPError:
        pass  # pas d'image actuelle à sauvegarder
    emby.put_image(rid, out, ctype)
    detail["api"] = True
    return old


def _after_write(emby, rid: str, plex_api: bool, cfg: dict, detail: dict) -> None:
    """Actualisation du titre sur le serveur, puis (Plex) verrou de l'affiche envoyée : posé après l'actualisation,
    qui ne la remplace donc plus. Levé au retour."""
    detail["refreshed"] = False
    if cfg["refresh_after"] and emby:
        try:
            emby.refresh(rid)
            detail["refreshed"] = True
        except httpx.HTTPError:
            pass
    if plex_api and cfg["plex_lock"]:
        try:
            emby.lock_poster(rid, True)
            detail["locked"] = True
        except (ValueError, httpx.HTTPError):
            detail["locked"] = False


def _record(it: dict, source: Source, mode: str, detail: dict, out: bytes, ext: str, before: bytes | None,
            source_data: bytes | None) -> int:
    """Journal de la pose, copie pour « À reposer », miniatures avant, après et source (sans retouches)."""
    hid = db.add_history(it["id"], _display(it), f"{source.kind}:{source.ref}", mode, detail)
    h = db.get_history(hid)
    repose.on_apply(it, hid, out, ext)  # copie de l'affiche écrite, suivi de l'image du serveur
    _save_thumb(h, "after", out)
    if before is not None:
        _save_thumb(h, "before", before)
    if source_data is not None:
        _save_thumb(h, "source", source_data)  # image d'origine, sans retouches : référence de la ressemblance
    db.set_has_primary(it["id"], 1)  # le titre a maintenant une affiche (filtre « sans affiche »)
    return hid


def _pose_on(m: dict, out: bytes, ctype: str, backup_dir: Path, cfg: dict) -> dict:
    """Pose l'affiche sur un autre serveur qui a le titre (choix de Guillaume : sur tous, avec la sauvegarde de
    l'ancienne sur chacun). Un serveur injoignable n'empêche pas la pose : l'échec est noté dans le journal."""
    d = {"server": m["server"], "rid": m["rid"], "name": servers.name_of(m["server"], cfg), "backup": None, "ok": False}
    try:
        srv = deps.make_server(m["server"], cfg)
        try:
            old, old_type = srv.get_image(m["rid"], "Primary")
            bp = paths.backup_path(backup_dir, f"{m['server']}-primary{'.png' if 'png' in old_type else '.jpg'}")
            bp.write_bytes(old)
            d["backup"] = str(bp)
        except httpx.HTTPError:
            pass  # pas d'image actuelle à sauvegarder
        srv.put_image(m["rid"], out, ctype)
        d["ok"] = True
        if cfg["refresh_after"]:
            try:
                srv.refresh(m["rid"])
            except httpx.HTTPError:
                pass
        if srv.kind == "plex" and cfg["plex_lock"]:
            try:
                srv.lock_poster(m["rid"], True)
                d["locked"] = True
            except (ValueError, httpx.HTTPError):
                pass
    except (ValueError, OSError, httpx.HTTPError, UserError) as e:
        d["error"] = str(e)[:200] or type(e).__name__
    return d


def _unpose_on(d: dict, cfg: dict) -> None:
    """Retour sur un autre serveur : l'affiche d'avant renvoyée (sauvegardée à la pose), verrou levé."""
    if not d.get("ok"):
        return
    try:
        srv = deps.make_server(d["server"], cfg)
        if d.get("backup") and Path(d["backup"]).exists():
            p = Path(d["backup"])
            srv.put_image(d["rid"], p.read_bytes(), "image/png" if p.suffix == ".png" else "image/jpeg")
        if d.get("locked"):
            srv.lock_poster(d["rid"], False)
        if cfg["refresh_after"]:
            srv.refresh(d["rid"])
    except (ValueError, OSError, httpx.HTTPError, UserError, AttributeError):
        pass  # serveur supprimé ou injoignable : rien d'autre à faire


THUMB = (200, 300)  # miniatures avant / après du journal (et image d'origine, ressemblance), dans data/thumbs


def _thumb_path(h: dict, which: str) -> Path:
    # L'heure de l'entrée dans le nom : un numéro réutilisé (base remise à zéro) ne montre pas une ancienne image.
    return config.DATA_DIR / "thumbs" / f"{h['id']}-{int(h['ts'] * 1000)}-{which}.jpg"


def _save_thumb(h: dict, which: str, data: bytes) -> bool:
    try:
        im = open_image(io.BytesIO(data))
        im.thumbnail(THUMB)
        if im.mode != "RGB":
            im = im.convert("RGB")
        p = _thumb_path(h, which)
        p.parent.mkdir(parents=True, exist_ok=True)
        im.save(p, "JPEG", quality=82)
        return True
    except (OSError, ValueError, Image.DecompressionBombError):
        return False


def _in_place(h: dict) -> bool:
    """L'affiche de cette entrée est encore celle du titre : entrée non annulée et la plus récente du titre."""
    latest = db.active_history(h["item_id"])
    return not h["restored"] and bool(latest) and latest[0]["id"] == h["id"]


def _thumb_source(h: dict, which: str) -> Path | None:
    """Entrées d'avant les miniatures : l'image d'avant vient des sauvegardes, celle d'après du fichier écrit,
    tant qu'il est encore en place."""
    d = h["detail"]
    if which == "before":
        cands = [d.get("emby_backup")] + [b["backup"] for b in (d.get("file") or {}).get("backups", [])]
    else:
        cands = [(d.get("file") or {}).get("written")] if _in_place(h) else []
    return next((Path(c) for c in cands if c and Path(c).is_file()), None)


def _thumb_from_emby(h: dict) -> bytes | None:
    """Entrée d'avant les miniatures, envoyée à Emby et toujours en place : l'image d'après est celle d'Emby."""
    if not (h["detail"].get("api") and _in_place(h)):
        return None
    try:
        srv, rid = deps.server_for(h["item_id"])
        return srv.get_image(rid, "Primary", THUMB[0])[0]
    except (ValueError, httpx.HTTPError):
        return None


def _undo(h: dict, cfg: dict, emby: Emby | None) -> None:
    """Annule une opération du journal : fichier écrit retiré, images d'avant remises, image Emby d'avant renvoyée."""
    d = h["detail"]
    if d.get("file"):
        paths.undo_write(d["file"])
    if d.get("emby_backup") and Path(d["emby_backup"]).exists():
        p = Path(d["emby_backup"])
        srv, rid = deps.server_for(h["item_id"], cfg, emby)
        srv.put_image(rid, p.read_bytes(), "image/png" if p.suffix == ".png" else "image/jpeg")
    if d.get("locked"):  # Plex : l'affiche d'avant n'était pas verrouillée par Postero
        try:
            srv, rid = deps.server_for(h["item_id"], cfg, emby)
            srv.lock_poster(rid, False)
        except (ValueError, httpx.HTTPError, AttributeError, UserError):
            pass
    for m in d.get("servers") or []:  # les autres serveurs du titre
        _unpose_on(m, cfg)
    db.mark_restored(h["id"])
    badges.drop_copy(h)
    repose.drop_copy(h)
    if "had_primary" in d:  # annulé du plus récent au plus ancien : on finit sur l'état d'avant Postero
        db.set_has_primary(h["item_id"], d["had_primary"])


def _refresh(item_id: str, cfg: dict, emby: Emby | None) -> None:
    if not cfg["refresh_after"]:
        return
    try:
        srv, rid = deps.server_for(item_id, cfg, emby)
        srv.refresh(rid)
    except (httpx.HTTPError, UserError):
        pass


def _restore_item(item_id: str, cfg: dict, emby: Emby | None = None) -> int:
    """Annule toutes les opérations non annulées d'un titre, de la plus récente à la plus ancienne."""
    entries = db.active_history(item_id)
    if not entries:
        return 0
    if emby is None and (cfg["refresh_after"] or any(h["detail"].get("emby_backup") for h in entries)):
        emby = deps.make_emby(cfg)
    for h in entries:
        _undo(h, cfg, emby)
    _refresh(item_id, cfg, emby)
    return len(entries)


# Chaque écriture garde l'affiche d'avant dans data/backups. Le nettoyage retire celles des entrées anciennes,
# sauf, pour chaque titre, celles de sa première entrée et de sa plus ancienne entrée non annulée :
# « Revenir à l'origine » remet toujours l'affiche d'avant Postero.
def _backup_paths(h: dict) -> list[Path]:
    d = h["detail"]
    out = [d.get("emby_backup")] + [b["backup"] for b in (d.get("file") or {}).get("backups", [])]
    return [Path(p) for p in out if p]


def _prunable(days: int) -> list[dict]:
    rows = db.all_history()
    by_item: dict[str, list[dict]] = {}
    for r in rows:  # une seule passe (le journal peut compter des dizaines de milliers d'entrées)
        by_item.setdefault(r["item_id"], []).append(r)
    keep: set[int] = set()
    for mine in by_item.values():
        keep.add(mine[0]["id"])
        active = [r for r in mine if not r["restored"]]
        if active:
            keep.add(active[0]["id"])
    limit = time.time() - days * 86400
    return [r for r in rows if r["id"] not in keep and r["ts"] < limit and not r["detail"].get("pruned")
            and any(p.is_file() for p in _backup_paths(r))]


def _files_size(paths: list[Path]) -> tuple[int, int]:
    files = [p for p in paths if p.is_file()]
    return len(files), sum(p.stat().st_size for p in files)


def _orphans() -> dict:
    """Ce que Postero garde pour des titres qui ne sont plus dans Emby (au dernier scan) : entrées du journal,
    sauvegardes, miniatures, images ajoutées, décisions, correspondances TMDB. Les titres des dossiers exclus
    ne sont pas orphelins."""
    items = db.all_items()
    if not items:
        return {"scanned": False, "orphans": []}
    known = {i["id"] for i in items}
    names = {_display(i).casefold() for i in items}
    found: dict[str, dict] = {}

    def entry(item_id: str) -> dict:
        return found.setdefault(item_id, {"item_id": item_id, "name": "", "last": 0.0, "entries": 0, "paths": []})

    for h in db.all_history():
        if h["item_id"] in known:
            continue
        e = entry(h["item_id"])
        e["entries"] += 1
        e["name"], e["last"] = h["name"], max(e["last"], h["ts"])
        e["paths"] += [_thumb_path(h, w) for w in ("before", "after")]
    for sub in ("backups", "manual", "posed"):
        d = config.DATA_DIR / sub
        for p in (d.iterdir() if d.is_dir() else []):
            if p.is_dir() and p.name not in known:
                entry(p.name)["paths"] += list(p.rglob("*"))
    for item_id in [*db.decisions(), *db.tmdb_match_ids()]:
        if item_id not in known:
            entry(item_id)
    out = []
    for e in found.values():
        files, size = _files_size(e.pop("paths"))
        e.update(files=files, bytes=size, name=e["name"] or tr("Titre inconnu"),
                 same_name=bool(e["name"]) and e["name"].casefold() in names)
        out.append(e)
    out.sort(key=lambda e: -e["last"])
    return {"scanned": True, "orphans": out}
