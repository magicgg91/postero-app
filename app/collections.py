"""Collections (maquette 8 validée le 23 décembre 2026) : sous-menu de Médiathèque, la liste des collections, puis
une collection avec ses titres comme dans Emby ou Seerr ; ajout et retrait de titres par l'API du serveur.

Les titres d'une collection sont lus sur le serveur (une requête par collection, gardées dix minutes, relues après
un scan ou un changement). Chaque changement est noté au Journal avec la liste d'avant (sauvegarde) et s'annule
depuis le Journal. Plex : lecture seule."""
import datetime as dt
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from . import config, db, deps, journal, servers
from .catalog import _by_id, _display
from .errors import UserError
from .i18n import tr

TTL = 600
_CACHE: dict = {"ts": 0.0, "key": None, "members": {}}
_LOCK = threading.Lock()


def _fetch(cids: list[str], cfg: dict) -> dict[str, list[str] | None]:
    """Titres de chaque collection, sur son serveur ; None quand le serveur n'a pas répondu."""
    clients: dict[str, object] = {}

    def one(cid: str):
        sid, rid = servers.split(cid)
        try:
            with _LOCK:
                if sid not in clients:
                    clients[sid] = deps.make_server(sid, cfg)
            return cid, [servers.item_id(sid, x) for x in clients[sid].children(rid)]
        except Exception:  # noqa: BLE001 - un serveur muet ne bloque pas les autres collections
            return cid, None

    with ThreadPoolExecutor(8) as ex:
        return dict(ex.map(one, cids))


def members(by_id: dict, cfg: dict | None = None, fresh: bool = False) -> dict[str, list[str] | None]:
    cfg = cfg or config.load()
    boxes = sorted(i["id"] for i in by_id.values() if i["type"] == "BoxSet")
    key = (tuple(boxes), db.meta_get("last_scan"))
    if not fresh and _CACHE["key"] == key and time.time() - _CACHE["ts"] < TTL:
        return _CACHE["members"]
    out = _fetch(boxes, cfg)
    _CACHE.update(ts=time.time(), key=key, members=out)
    return out


def forget() -> None:
    _CACHE.update(ts=0.0, key=None, members={})


def _brief(it: dict) -> dict:
    return {"id": it["id"], "title": _display(it), "year": it.get("year"), "type": it["type"],
            "poster": bool(it.get("has_primary"))}


def listing() -> dict:
    by_id = _by_id()
    m = members(by_id)
    out = []
    for it in by_id.values():
        if it["type"] != "BoxSet":
            continue
        ids = [i for i in m.get(it["id"]) or [] if i in by_id]
        years = [by_id[i]["year"] for i in ids if by_id[i].get("year")]
        # Page comme la Médiathèque (retour du 23/12) : années, ajout, affiche, et les noms des titres pour la recherche
        out.append({"id": it["id"], "title": _display(it), "count": len(ids) if m.get(it["id"]) is not None else None,
                    "kinds": sorted({by_id[i]["type"] for i in ids}),
                    "years": [min(years), max(years)] if years else None, "added": it.get("added") or "",
                    "poster": bool(it.get("has_primary")), "names": [_display(by_id[i]) for i in ids]})
    out.sort(key=lambda r: r["title"].casefold())
    return {"items": out, "total": len(out)}


def _box(by_id: dict, cid: str) -> dict:
    it = by_id.get(cid)
    if not it or it["type"] != "BoxSet":
        raise UserError(tr("Collection introuvable"))
    return it


def detail(cid: str) -> dict:
    """Une collection : ses titres par année, et, avec une clé TMDB, les films de la saga qui manquent."""
    cfg = config.load()
    by_id = _by_id()
    box = _box(by_id, cid)
    got = members(by_id, cfg).get(cid)
    if got is None:
        got = members(by_id, cfg, fresh=True).get(cid)
    if got is None:
        raise UserError(tr("Le serveur multimédia ne répond pas"))
    items = sorted((_brief(by_id[i]) for i in got if i in by_id), key=lambda r: (r["year"] or 9999, r["title"].casefold()))
    missing = []
    if cfg.get("tmdb_key") and box.get("tmdb"):
        have = {str(by_id[i].get("tmdb")) for i in got if i in by_id and by_id[i].get("tmdb")}
        have |= {str(i.get("tmdb")) for i in by_id.values() if i["type"] == "Movie" and i.get("tmdb")}
        today = dt.date.today().isoformat()
        try:
            parts = deps.make_tmdb(cfg).collection_parts(int(box["tmdb"]))
        except Exception:  # noqa: BLE001 - TMDB muet : la collection s'affiche sans les manquants
            parts = []
        for p in parts:
            if str(p.get("id")) in have:
                continue
            date = p.get("release_date") or ""
            missing.append({"tmdb": p.get("id"), "title": p.get("title") or "", "year": int(date[:4]) if date[:4].isdigit() else None,
                            "released": bool(date) and date <= today,
                            "poster": f"https://image.tmdb.org/t/p/w342{p['poster_path']}" if p.get("poster_path") else None})
        missing.sort(key=lambda r: (r["year"] or 9999, r["title"].casefold()))
    seerr = bool(cfg.get("seerr_url") and cfg.get("seerr_key"))
    if seerr and missing:
        _seerr_states(missing, cfg)
    sid, _ = servers.split(cid)
    return {"id": cid, "title": _display(box), "items": items, "missing": missing,
            "editable": servers.kind_of(sid, cfg) != "plex", "seerr": seerr}


def _seerr_states(missing: list[dict], cfg: dict) -> None:
    """État de chaque film manquant dans Seerr (retour du 26 décembre 2026 : « Demander » sur un film déjà demandé
    finissait en erreur 409) : requested (demande en attente ou en cours), in (là pour Seerr), sinon vide."""
    s = deps.make_seerr(cfg)

    def one(m: dict) -> str:
        try:
            mi = s.detail("movie", int(m["tmdb"])).get("mediaInfo") or {}
        except Exception:  # noqa: BLE001 - Seerr muet : le bouton reste, Seerr dira lui-même s'il refuse
            return ""
        st = int(mi.get("status") or 0)
        if st >= 4:
            return "in"
        if st in (2, 3) or any(int(r.get("status") or 0) in (1, 2) for r in mi.get("requests") or []):
            return "requested"
        return ""
    with ThreadPoolExecutor(max_workers=min(6, len(missing))) as ex:
        for m, st in zip(missing, ex.map(one, missing), strict=True):
            m["state"] = st


def candidates(cid: str, q: str = "") -> dict:
    """Titres de la médiathèque (films et séries du même serveur) qui ne sont pas dans la collection."""
    by_id = _by_id()
    _box(by_id, cid)
    sid, _ = servers.split(cid)
    inside = set(members(by_id).get(cid) or [])
    qn = q.casefold().strip()
    rows = [_brief(it) for it in by_id.values() if it["type"] in ("Movie", "Series") and it["id"] not in inside
            and servers.split(it["id"])[0] == sid
            and (not qn or qn in _display(it).casefold() or qn in (it.get("original") or "").casefold())]
    rows.sort(key=lambda r: (r["title"].casefold(), r["year"] or 0))
    return {"items": rows[:60], "total": len(rows)}


def change(cid: str, add: list[str], remove: list[str], record: bool = True) -> dict:
    """Ajoute et retire des titres ; la liste d'avant est gardée au Journal (sauvegarde), d'où « Annuler »."""
    cfg = config.load()
    by_id = _by_id(skipped=True)
    box = _box(by_id, cid)
    sid, rid = servers.split(cid)
    add, remove = list(dict.fromkeys(add)), list(dict.fromkeys(remove))
    for i in add + remove:
        it = by_id.get(i)
        if not it or it["type"] not in ("Movie", "Series") or servers.split(i)[0] != sid:
            raise UserError(tr("Titre introuvable"))
    srv = deps.make_server(sid, cfg)
    before = [servers.item_id(sid, x) for x in srv.children(rid)]  # sauvegarde : la collection telle qu'elle était
    add = [i for i in add if i not in before]
    remove = [i for i in remove if i in before]
    if not add and not remove:
        return {"ok": True, "changed": 0}
    srv.collection_edit(rid, [servers.split(i)[1] for i in add], True)
    srv.collection_edit(rid, [servers.split(i)[1] for i in remove], False)
    forget()
    if record:
        journal.log("collections", "edit", {"id": cid, "title": _display(box)[:200],
                                            "added": [_display(by_id[i])[:120] for i in add],
                                            "removed": [_display(by_id[i])[:120] for i in remove], "before": len(before)},
                    undo={"op": "collection", "id": cid, "add": remove, "remove": add, "before": before})
    return {"ok": True, "changed": len(add) + len(remove)}
