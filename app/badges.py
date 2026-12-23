"""Badges de qualité à refaire.

Les badges (4K, HDR, Dolby Vision, Atmos) sont écrits dans l'image : un film qui change de qualité plus tard
(passé en 4K, en Dolby Vision…) garde les anciens. Choix de Guillaume du 13 décembre 2026 :
- à la pose d'une affiche avec badges, le journal garde le style complet et les badges écrits, et data/sources
  une copie de l'image d'origine recadrée (1000 × 1500, avant retouches) : l'affiche se refait à l'identique,
  sans nouvelle requête (ThePosterDB compris) ;
- au scan, les badges écrits sont comparés à ceux que le film devrait porter : un écart (badge en plus ou en
  moins) le signale « Badges à refaire » ;
- les affiches posées avant cette version n'ont ni style ni badges notés : la qualité de leur premier scan sert
  de référence, et un changement les signale ; elles se refont à la main (fiche) ou avec un modèle.
"""
import re
from pathlib import Path

from . import config, db, render
from .i18n import tr

ORDER = ("4K", "HDR", "DV", "ATMOS")
SHOW = {"4K": "show_4k", "HDR": "show_hdr", "DV": "show_dv", "ATMOS": "show_atmos"}
LABEL = {"4K": "4K", "HDR": "HDR", "DV": "Dolby Vision", "ATMOS": "Atmos"}


def _q(value) -> list[str]:
    items = value.split(",") if isinstance(value, str) else (value or [])
    return [k for k in ORDER if k in items]


def wanted(quality, b: dict) -> list[str]:
    """Badges qu'un film doit porter : sa qualité, limitée aux badges cochés dans le style ; Dolby Vision
    remplace HDR. Même règle que qualityBadges dans app.js."""
    q = [k for k in _q(quality) if b.get(SHOW[k], True)]
    return [k for k in q if k != "HDR"] if "DV" in q else q


def complete(it: dict, cfg: dict) -> bool:
    """Plex : tant que la fiche du film n'a pas été lue pour ses fichiers actuels, seule la 4K est connue."""
    from . import deps  # import tardif : deps importe beaucoup
    return deps.item_server_kind(it["id"], cfg) != "plex" or not it.get("qkey") or it.get("qdone") == it["qkey"]


def _differ(a: list[str], b: list[str], full: bool) -> bool:
    return a != b if full else ("4K" in a) != ("4K" in b)


def copy_path(item_id: str) -> Path:
    return config.DATA_DIR / "sources" / (re.sub(r"[^\w-]", "_", item_id) + ".jpg")


def on_apply(it: dict, data: bytes, style: dict | None, fresh: bool = True) -> dict:
    """Après la pose : ce que le journal garde pour suivre les badges, avec la copie de l'image d'origine
    (fresh=False : l'image vient déjà de cette copie, elle n'est pas réécrite). Rien pour une affiche sans badges,
    dont l'ancienne copie est retirée."""
    p = copy_path(it["id"])
    b = (style or {}).get("badges") if isinstance(style, dict) else None
    if it.get("type") != "Movie" or not isinstance(b, dict) or not b.get("enabled"):
        p.unlink(missing_ok=True)
        return {}
    if fresh or not p.is_file():
        p.parent.mkdir(parents=True, exist_ok=True)
        render.fitted(data).save(p, "JPEG", quality=render.QUALITY)
    return {"badges": _q(b.get("items")), "style": style, "source_copy": p.name}


def drop_copy(h: dict) -> None:
    """Opération annulée : sa copie de l'image d'origine ne sert plus (sauf si une affiche posée après elle,
    toujours en place, a la sienne : une seule copie par film, celle de la dernière pose)."""
    if h["detail"].get("source_copy") and not any(
            e["id"] > h["id"] and e["detail"].get("source_copy") for e in db.active_history(h["item_id"])):
        copy_path(h["item_id"]).unlink(missing_ok=True)


def state(by_id: dict, cfg: dict | None = None) -> dict[str, dict]:
    """Films dont l'affiche porte des badges qui ne correspondent plus à leur qualité :
    {id: {hid, written, wanted, redo}}. redo : refaisable d'un clic (style et image d'origine gardés) ;
    sinon (affiche posée avant cette version) à refaire à la main."""
    cfg = cfg or config.load()
    out: dict[str, dict] = {}
    for h in db.badge_entries():
        it = by_id.get(h["item_id"])
        if not it or it["type"] != "Movie":
            continue
        d, full, now = h["detail"], complete(it, cfg), _q(it.get("quality"))
        if "badges" in d and isinstance(d.get("style"), dict):
            written = _q(d["badges"])
            want = wanted(now, d["style"].get("badges") or {})
            if _differ(written, want, full):
                if not full:  # Plex sans la fiche : seule la 4K a changé
                    want = _q((["4K"] if "4K" in now else []) + [k for k in written if k != "4K"])
                out[it["id"]] = {"hid": h["id"], "written": written, "wanted": want,
                                 "redo": copy_path(it["id"]).is_file()}
        elif "badges" in (d.get("retouches") or []) and d.get("badges_ref") is not None:
            ref = _q(d["badges_ref"])
            if _differ(ref, now, full):
                out[it["id"]] = {"hid": h["id"], "written": None, "was": ref, "now": now, "redo": False}
    return out


def after_scan(cfg: dict) -> list[dict]:
    """Après un scan : relit la qualité complète des films suivis quand Plex ne la donne pas (fichiers changés),
    note la référence des affiches posées avant cette version, et rend les films nouvellement signalés."""
    from .catalog import _by_id, _display, _full_quality  # catalog appelle cette fonction

    by_id = _by_id()
    for h in db.badge_entries():
        it = by_id.get(h["item_id"])
        if not it or it["type"] != "Movie":
            continue
        if not complete(it, cfg):
            it = by_id[it["id"]] = _full_quality(it, cfg)  # une requête, seulement pour ce film
        d = h["detail"]
        if "badges" not in d and "badges" in (d.get("retouches") or []) and d.get("badges_ref") is None \
                and complete(it, cfg):
            d["badges_ref"] = ",".join(_q(it.get("quality")))
            db.set_history_detail(h["id"], d)
    flagged = state(by_id, cfg)
    before = set(db.meta_get("badges_flagged") or [])
    db.meta_set("badges_flagged", sorted(flagged))
    rows = [{"id": i, "display": _display(by_id[i])} for i in flagged if i not in before]
    return sorted(rows, key=lambda r: r["display"].casefold())


def labels(keys: list[str] | None) -> str:
    return " · ".join(LABEL[k] for k in keys or []) or tr("aucun badge")
