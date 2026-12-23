"""Affiches remplacées par le serveur après Postero : « À reposer ».

Choix de Guillaume du 15 décembre 2026 (carte « Affiches écrasées par Emby ») : statut et filtre « À reposer »,
bouton « Reposer » en lot (même affiche, mêmes retouches) ; dans la fiche, « Reposer cette affiche » ou
« Garder celle d'Emby ».
- à la pose, Postero garde une copie de l'affiche écrite (data/posed/<titre>/), et note l'étiquette de l'image
  du serveur (ImageTags.Primary, qui change avec l'image) ;
- au scan, une étiquette qui a changé fait comparer l'image du serveur à la miniature « après » du journal
  (empreinte dHash 16 × 16) : une image différente signale le titre « À reposer ». Une étiquette inchangée ne
  coûte rien, ni requête ni calcul ;
- les affiches posées avant cette version sont suivies à partir de leur premier scan (étiquette de ce scan
  prise comme référence, sans comparaison) ; elles se reposent d'un clic si le fichier écrit dans la médiathèque
  est encore le leur, sinon à la main.
"""
import io
import logging
import re
import time
from pathlib import Path

import httpx
from PIL import Image

from . import config, db, deps
from .errors import UserError
from .i18n import tr

log = logging.getLogger("postero")

HASH = 16  # empreinte de 16 × 16 = 256 bits
# Écart (part des bits) au-delà duquel l'image du serveur n'est plus celle de Postero. Mesuré le 15 décembre 2026 :
# la même affiche réduite et réencodée par le serveur reste sous 7 % ; une autre affiche est vers 40 % ; l'image
# d'origine sans les retouches de Postero va de 5 % (dégradé seul) à 25 % (cadre, dégradé et texte).
LIMIT = 0.2
SAME_FILE = 0.1  # fichier de la médiathèque encore celui de Postero (repli des affiches d'avant cette version)


def dhash(data: bytes) -> int:
    im = Image.open(io.BytesIO(data))
    im.draft("L", (HASH * 4, HASH * 4))  # JPEG : décodage réduit, bien plus rapide
    px = im.convert("L").resize((HASH + 1, HASH), Image.Resampling.LANCZOS).tobytes()
    bits = 0
    for y in range(HASH):
        row = px[y * (HASH + 1):(y + 1) * (HASH + 1)]
        for x in range(HASH):
            bits = bits << 1 | (row[x] > row[x + 1])
    return bits


def distance(a: bytes, b: bytes) -> float:
    return bin(dhash(a) ^ dhash(b)).count("1") / (HASH * HASH)


def copy_dir(item_id: str) -> Path:
    return config.DATA_DIR / "posed" / re.sub(r"[^\w-]", "_", item_id)


def copy_file(item_id: str) -> Path | None:
    d = copy_dir(item_id)
    return next((p for p in sorted(d.glob("poster.*")) if p.is_file()), None) if d.is_dir() else None


def on_apply(it: dict, hid: int, out: bytes, ext: str) -> None:
    """Après une pose : copie de l'affiche écrite (une par titre, celle de la dernière pose) et suivi de l'image
    du serveur, qui doit d'abord changer (« wait ») pour devenir celle de Postero."""
    d = copy_dir(it["id"])
    d.mkdir(parents=True, exist_ok=True)
    for p in d.glob("poster.*"):
        p.unlink()
    (d / f"poster{ext}").write_bytes(out)
    db.watch_set(it["id"], hid, it.get("ptag") or "", None, "wait")


def drop_copy(h: dict) -> None:
    """Opération annulée : le titre n'est plus suivi, et sa copie ne sert plus si c'était la dernière pose."""
    if db.applied_entries().get(h["item_id"]) is None:
        d = copy_dir(h["item_id"])
        for p in d.glob("*") if d.is_dir() else []:
            p.unlink()
        if d.is_dir():
            d.rmdir()
        db.watch_delete(h["item_id"])


def _after_thumb(hid: int) -> bytes | None:
    from .posters import _thumb_path  # posters importe ce module

    h = db.get_history(hid)
    p = _thumb_path(h, "after") if h else None
    return p.read_bytes() if p and p.is_file() else None


def after_scan(cfg: dict, emby=None) -> list[dict]:
    """Après un scan : compare l'image du serveur à celle de Postero pour chaque titre dont l'étiquette a changé.
    Rend les titres nouvellement signalés « À reposer »."""
    from .catalog import _by_id, _display  # catalog appelle cette fonction

    by_id = _by_id()
    applied, watch = db.applied_entries(), db.watches()
    for item_id in watch.keys() - applied.keys():  # opération annulée hors de Postero (journal vidé…)
        db.watch_delete(item_id)
    flagged, legacy = [], []
    for item_id, hid in applied.items():
        it = by_id.get(item_id)
        if not it:
            continue
        cur, w = it.get("ptag") or "", watch.get(item_id)
        if not w or w["hid"] != hid:  # posée avant cette version : l'image de ce scan sert de référence
            legacy.append((item_id, hid, cur, cur, "ok", None))
            continue
        if w["state"] == "kept" or (w["state"] == "wait" and cur == w["tag_before"]) or cur == w["tag"]:
            continue  # gardée telle quelle, serveur pas encore passé sur l'affiche de Postero, ou rien de changé
        if not it["has_primary"]:
            gone = True
        else:
            after = _after_thumb(hid)
            if after is None:  # pas de miniature pour comparer : la nouvelle image sert de référence
                db.watch_set(item_id, hid, w["tag_before"], cur, "ok")
                continue
            try:
                emby = emby or deps.make_emby(cfg)
                srv, rid = deps.server_for(item_id, cfg, emby)
                gone = distance(srv.get_image(rid, "Primary", 200)[0], after) > LIMIT
            except (ValueError, OSError, httpx.HTTPError):
                continue  # serveur injoignable ou image illisible : revu au prochain scan
        if gone and w["state"] != "replaced":
            flagged.append({"id": item_id, "display": _display(it)})
        db.watch_set(item_id, hid, w["tag_before"], cur, "replaced" if gone else "ok",
                     (w["since"] or time.time()) if gone else None)
    db.watch_set_many(legacy)
    return sorted(flagged, key=lambda r: r["display"].casefold())


def _same_file(h: dict) -> bytes | None:
    """Affiche posée avant les copies : le fichier écrit dans la médiathèque, s'il est encore celui de Postero."""
    written = (h["detail"].get("file") or {}).get("written")
    after = _after_thumb(h["id"])
    if not written or after is None or not Path(written).is_file():
        return None
    data = Path(written).read_bytes()
    try:
        return data if distance(data, after) <= SAME_FILE else None
    except (OSError, ValueError):
        return None


def state(by_id: dict) -> dict[str, dict]:
    """Titres « À reposer » : {id: {hid, since, redo}}. redo : se repose d'un clic (copie gardée, ou fichier
    de la médiathèque encore celui de Postero, vérifié à la pose)."""
    applied = db.applied_entries()
    out = {}
    for item_id, w in db.watches().items():
        if w["state"] == "replaced" and item_id in by_id and applied.get(item_id) == w["hid"]:
            h = db.get_history(w["hid"])
            out[item_id] = {"hid": w["hid"], "since": w["since"],
                            "redo": copy_file(item_id) is not None or bool((h["detail"].get("file") or {}).get("written"))}
    return out


def keep(item_id: str) -> None:
    """« Garder celle d'Emby » : le titre n'est plus signalé, ni suivi jusqu'à sa prochaine pose."""
    w = db.watches().get(item_id)
    if not w or w["state"] != "replaced":
        raise UserError(tr("Cette affiche n'est pas signalée « À reposer »"))
    db.watch_set(item_id, w["hid"], w["tag_before"], w["tag"], "kept")


def repose_one(it: dict, by_id: dict, hid: int, cfg: dict, dry: bool) -> dict:
    """Repose l'affiche de Postero telle qu'elle était écrite (même mode d'écriture, sauvegarde habituelle de
    l'affiche en place). Le journal garde la source et les retouches de la pose d'origine."""
    from .posters import Source, _apply_item  # posters importe ce module

    h = db.get_history(hid)
    if not h or h["restored"]:
        raise UserError(tr("Cette affiche a été annulée entre-temps"))
    p = copy_file(it["id"])
    data = p.read_bytes() if p else _same_file(h)
    if data is None:
        raise UserError(tr("L'affiche de Postero n'est plus gardée pour ce titre : "
                           "posez-la de nouveau depuis sa fiche"))
    kind, _, ref = h["source"].partition(":")
    return _apply_item(it, by_id, Source(kind=kind, ref=ref), None, h["mode"], dry, cfg, data=data, carry=h["detail"])
