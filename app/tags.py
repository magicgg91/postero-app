"""Tags Radarr et Sonarr (étape 2 de la gestion de médiathèque, cadrage du 22 décembre 2026).

Après chaque scan, une synchronisation de fond relit les films de Radarr et les séries de Sonarr avec leurs tags,
puis pose et retire les tags de plateforme (Réglages > Streaming) d'après les offres par abonnement de TMDB : le
scan fait foi, un tag de plateforme retiré à la main revient si le titre est toujours dispo. Les autres tags
(keep, delete…) ne sont touchés qu'à la main, sur un titre ou en lot.

Un titre d'Emby retrouve son film ou sa série par le numéro TMDB (films) ou TVDB puis TMDB (séries)."""
import contextvars
import logging
import threading
import time

import httpx

from . import config, db, deps, streaming
from .arr import SERVICES, Arr
from .errors import UserError
from .i18n import tr

log = logging.getLogger("postero.tags")
NONE = "__none__"  # filtre « aucun tag »
_KIND = {"radarr": "movie", "sonarr": "tv"}  # sorte de titre chez TMDB
_EMBY = {"radarr": "Movie", "sonarr": "Series"}  # type des titres d'Emby gérés par chaque service
LOCK = threading.Lock()
ITEMS_KEPT = 500  # titres détaillés dans le journal pour une pose en lot (le compte, lui, est entier)


def configured(cfg: dict | None = None) -> list[str]:
    cfg = cfg or config.load()
    return [k for k in SERVICES if cfg.get(k + "_url") and cfg.get(k + "_key")]


def make(kind: str, cfg: dict | None = None) -> Arr:
    cfg = cfg or config.load()
    return deps.make_arr(kind, cfg)


def labels() -> dict[str, dict[int, str]]:
    """Noms des tags de chaque service, relus à la dernière synchronisation : {"radarr": {1: "keep"}}."""
    return db.meta_get("arr_tags") or {}


def index(by_id: dict) -> dict[str, dict]:
    """Titre d'Emby (film ou série) → son film Radarr ou sa série Sonarr : service, numéro, noms des tags,
    taille, adresse de la page."""
    names, out = labels(), {}
    by_key: dict[tuple, dict] = {}
    for m in db.arr_media():
        if m["tmdb"]:
            by_key.setdefault((m["service"], "tmdb", m["tmdb"]), m)
        if m["tvdb"]:
            by_key.setdefault((m["service"], "tvdb", m["tvdb"]), m)
    if not by_key:
        return out
    for it in by_id.values():
        if it["type"] == "Movie":
            m = it.get("tmdb") and by_key.get(("radarr", "tmdb", it["tmdb"]))
        elif it["type"] == "Series":
            m = (it.get("tvdb") and by_key.get(("sonarr", "tvdb", it["tvdb"]))) or (
                it.get("tmdb") and by_key.get(("sonarr", "tmdb", it["tmdb"])))
        else:
            continue
        if m:
            tn = names.get(m["service"], {})
            out[it["id"]] = {"service": m["service"], "arr_id": m["arr_id"], "size": m["size"], "slug": m["slug"], "tmdb": m["tmdb"],
                             "tags": sorted(tn.get(str(t), str(t)) for t in m["tags"])}
    return out


def overview() -> dict:
    """Page Tags : chaque tag (géré par le scan ou à la main) avec son nombre de titres et leur taille, la ligne
    « aucun tag », l'état de la dernière synchronisation et ses changements."""
    cfg = config.load()
    names, auto = labels(), {v: k for k, v in (cfg.get("streaming_tags") or {}).items()}
    rows: dict[str, dict] = {}
    none = {"count": 0, "size": 0}
    total = {"count": 0, "size": 0}
    for m in db.arr_media():
        tn = names.get(m["service"], {})
        total["count"] += 1
        total["size"] += m["size"]
        if not m["tags"]:
            none["count"] += 1
            none["size"] += m["size"]
        for t in m["tags"]:
            label = tn.get(str(t), str(t))
            r = rows.setdefault(label, {"label": label, "count": 0, "size": 0, "services": []})
            r["count"] += 1
            r["size"] += m["size"]
            if m["service"] not in r["services"]:
                r["services"].append(m["service"])
    # Tags sans titre : ils existent dans un service, ou sont attendus pour une plateforme
    for tn in names.values():
        for label in tn.values():
            rows.setdefault(label, {"label": label, "count": 0, "size": 0, "services": []})
    for label in auto:
        rows.setdefault(label, {"label": label, "count": 0, "size": 0, "services": []})
    out = []
    for r in rows.values():
        p = auto.get(r["label"])
        out.append({**r, "auto": streaming.PLATFORMS[p][0] if p in streaming.PLATFORMS else None})
    out.sort(key=lambda r: (r["auto"] is None, -r["count"], r["label"]))
    return {"services": {k: k in configured(cfg) for k in SERVICES}, "tags": out, "none": none, "total": total,
            "include": cfg.get("recoverable_include") or [], "exclude": cfg.get("recoverable_exclude") or [],
            "sync": db.meta_get("tags_sync") or {}, "running": LOCK.locked()}


def _platform_tags(cfg: dict, service: str, arr: Arr, media: list[dict], sources: list) -> list[dict]:
    """Pose et retire les tags de plateforme d'un service ; renvoie les changements faits. sources : [(nom, client)]
    de la dispo en streaming (TMDB, Seerr)."""
    mapping = cfg.get("streaming_tags") or {}
    if not mapping or not sources:
        return []
    country = cfg.get("streaming_country") or "FR"
    want: dict[str, set[int]] = {label: set() for label in mapping.values()}
    known: set[int] = set()  # titres dont l'offre est connue (sans réponse de TMDB, on ne retire rien)
    for m in media:
        if deps.BgJob.STOP.is_set():
            return []
        if not m["tmdb"]:
            continue
        names = streaming.offers([c for _, c in sources], _KIND[service], m["tmdb"], country)
        if names is None:
            continue
        known.add(m["id"])
        for p in streaming.platforms_of(names):
            if p in mapping:
                want[mapping[p]].add(m["id"])
    if media and not known:
        raise UserError(tr("{src} : pas de réponse, tags de plateforme inchangés", src=" / ".join(n for n, _ in sources)))
    titles = {m["id"]: m["title"] for m in media}
    changes = []
    for label, ids in want.items():
        tag_id = next((i for i, n in arr.tags().items() if n == label), None)
        if tag_id is None:
            if not ids:
                continue
            tag_id = arr.create_tag(label)
        has = {m["id"] for m in media if tag_id in m["tags"]}
        add, remove = sorted(ids - has), sorted((has - ids) & known)
        arr.edit_tags(add, [tag_id], True)
        arr.edit_tags(remove, [tag_id], False)
        for m in media:
            if m["id"] in add:
                m["tags"].append(tag_id)
            elif m["id"] in remove:
                m["tags"].remove(tag_id)
        for op, ids_ in (("+", add), ("-", remove)):
            if ids_:
                changes.append({"service": service, "tag": label, "op": op, "count": len(ids_),
                                "titles": sorted(titles[i] for i in ids_)[:8]})
    return changes


def sync() -> dict:
    """Relit Radarr et Sonarr, pose les tags de plateforme, garde le résultat pour la page Tags."""
    from .catalog import _why  # import tardif : catalog importe ce module
    cfg = config.load()
    t0, changes, errors = time.time(), [], []
    names = labels()
    sources = deps.stream_sources(cfg) if cfg.get("streaming_tags") else []
    if cfg.get("streaming_tags") and not sources:
        errors.append(tr("Tags de plateforme : TMDB ou Seerr à connecter (Réglages › Connexions)"))
    for service in SERVICES:
        if service not in configured(cfg):
            db.arr_clear(service)
            names.pop(service, None)
            continue
        try:
            arr = make(service, cfg)
            media = arr.media()
            try:
                changes += _platform_tags(cfg, service, arr, media, sources)
            except (ValueError, httpx.HTTPError) as e:
                errors.append(f"{SERVICES[service]} : {_why(e)}")
            names[service] = {str(k): v for k, v in arr.tags().items()}
            db.arr_replace(service, media)
        except (ValueError, httpx.HTTPError) as e:
            errors.append(f"{SERVICES[service]} : {_why(e)}")
    db.meta_set("arr_tags", names)
    state = {"at": t0, "duration": round(time.time() - t0, 1), "changes": changes, "error": " ; ".join(errors) or None}
    db.meta_set("tags_sync", state)
    if changes:
        db.add_event("tags", "platform", {"changes": changes})
    return state


def start() -> bool:
    """Synchronisation en tâche de fond (après un scan, ou le bouton de la page Tags) ; une seule à la fois."""
    if not configured() or LOCK.locked():
        return False

    def run():
        with LOCK:
            try:
                sync()
            except Exception:
                log.exception("Synchronisation des tags")

    ctx = contextvars.copy_context()  # tags de plateforme : posés par le scan automatique ou par vous
    threading.Thread(target=ctx.run, args=(run,), name="tags-sync", daemon=True).start()
    return True


def preview(item_ids: list[str], label: str, add: bool, by_id: dict) -> dict:
    """Aperçu d'un tag en lot : titres changés par service, titres qui l'ont déjà (ou ne l'ont pas, pour un retrait),
    titres hors de Radarr et Sonarr ; platform : le tag est posé par la synchronisation des plateformes."""
    label = config.tag_label(label)
    if not label:
        raise UserError(tr("Nom de tag invalide : minuscules, chiffres et tirets"))
    idx = index({i: by_id[i] for i in item_ids if i in by_id})
    per: dict[str, int] = {}
    same = 0
    for i in item_ids:
        m = idx.get(i)
        if not m:
            continue
        if (label in m["tags"]) == add:
            same += 1
        else:
            per[m["service"]] = per.get(m["service"], 0) + 1
    mapping = config.load().get("streaming_tags") or {}
    return {"label": label, "change": per, "same": same, "missing": len(item_ids) - sum(per.values()) - same,
            "platform": label in mapping.values()}


def apply(item_ids: list[str], label: str, add: bool, by_id: dict) -> dict:
    """Ajoute ou retire un tag sur des titres d'Emby, chacun dans son service ; le tag est créé au besoin."""
    label = config.tag_label(label)
    if not label:
        raise UserError(tr("Nom de tag invalide : minuscules, chiffres et tirets"))
    idx = index({i: by_id[i] for i in item_ids if i in by_id})
    per: dict[str, list[int]] = {}
    for i in item_ids:
        if i in idx:
            per.setdefault(idx[i]["service"], []).append(idx[i]["arr_id"])
    cfg, names, done = config.load(), labels(), 0
    rows = {(m["service"], m["arr_id"]): m for m in db.arr_media()}
    from .catalog import _display  # import tardif : catalog importe ce module
    tag_ids = {s: next((k for k, v in names.get(s, {}).items() if v == label), None) for s in per}
    items, changed = [], {}
    for i in item_ids:
        m = idx.get(i)
        name = _display(by_id[i]) if i in by_id else i
        if not m:
            items.append([name, "", "missing"])
            continue
        tid = tag_ids.get(m["service"])
        has = tid is not None and int(tid) in rows.get((m["service"], m["arr_id"]), {}).get("tags", [])
        if has == add:
            items.append([name, m["service"], "same"])
        else:
            items.append([name, m["service"], "done"])
            changed.setdefault(m["service"], []).append(m["arr_id"])
    for service, ids in per.items():
        arr = make(service, cfg)
        tn = arr.tags()
        tag_id = next((k for k, v in tn.items() if v == label), None)
        if tag_id is None:
            if not add:
                continue
            tag_id = arr.create_tag(label)
            tn[tag_id] = label
        arr.edit_tags(ids, [tag_id], add)
        names[service] = {str(k): v for k, v in tn.items()}
        upd = {}
        for i in ids:
            cur = [t for t in rows[(service, i)]["tags"] if t != tag_id] + ([tag_id] if add else [])
            upd[i] = sorted(cur)
        db.arr_set_tags(service, upd)
        done += len(ids)
    db.meta_set("arr_tags", names)
    if changed:
        counts = {s: sum(1 for x in items if x[2] == s) for s in ("done", "same", "missing")}
        items.sort(key=lambda x: (x[2] != "done", x[0].casefold()))
        db.add_event("tags", "apply", {"label": label, "add": add, "counts": counts, "items": items[:ITEMS_KEPT]},
                     {"op": "tags", "label": label, "add": not add, "ids": changed})
    return {"done": done, "missing": len(item_ids) - done}


def set_on(label: str, ids: dict[str, list[int]], add: bool) -> None:
    """Pose ou retire un tag sur des titres de Radarr et Sonarr ({service: [numéros]}) : « Annuler » du journal."""
    cfg, names = config.load(), labels()
    rows = {(m["service"], m["arr_id"]): m for m in db.arr_media()}
    for service, arr_ids in ids.items():
        if service not in configured(cfg):
            raise UserError(tr("{name} n'est plus configuré", name=SERVICES.get(service, service)))
        arr = make(service, cfg)
        tn = arr.tags()
        tag_id = next((k for k, v in tn.items() if v == label), None)
        if tag_id is None:
            if not add:
                continue
            tag_id = arr.create_tag(label)  # tag supprimé entre-temps : recréé
            tn[tag_id] = label
        arr.edit_tags(arr_ids, [tag_id], add)
        names[service] = {str(k): v for k, v in tn.items()}
        db.arr_set_tags(service, {i: sorted([t for t in rows[(service, i)]["tags"] if t != tag_id] + ([tag_id] if add else []))
                                  for i in arr_ids if (service, i) in rows})
    db.meta_set("arr_tags", names)


def create(label: str) -> str:
    """Crée un tag dans chaque service configuré."""
    label = config.tag_label(label)
    if not label:
        raise UserError(tr("Nom de tag invalide : minuscules, chiffres et tirets"))
    services = configured()
    if not services:
        raise UserError(tr("Radarr et Sonarr ne sont pas configurés"))
    names = labels()
    for s in services:
        arr = make(s)
        arr.create_tag(label)
        names[s] = {str(k): v for k, v in arr.tags().items()}
    db.meta_set("arr_tags", names)
    db.add_event("tags", "create", {"label": label})
    return label


def _find(label: str) -> list[tuple[str, Arr, int]]:
    """Le tag dans chaque service configuré : (service, client, numéro)."""
    out = []
    for s in configured():
        arr = make(s)
        tid = next((k for k, v in arr.tags().items() if v == label), None)
        if tid is not None:
            out.append((s, arr, tid))
    return out


def _relabel_settings(old: str, new: str | None) -> None:
    """Un tag renommé suit dans les réglages : tag posé pour une plateforme, tags de la place récupérable."""
    cfg = config.load()
    patch = {}
    plat = cfg.get("streaming_tags") or {}
    if new and old in plat.values():
        patch["streaming_tags"] = {k: (new if v == old else v) for k, v in plat.items()}
    for k in ("recoverable_include", "recoverable_exclude"):
        if old in (cfg.get(k) or []) and new:
            patch[k] = [new if t == old else t for t in cfg[k]]
    if patch:
        config.save(patch)


def rename(old: str, new: str, record: bool = True) -> str:
    """Renomme un tag dans Radarr et Sonarr (ses titres le gardent). Refusé si le nouveau nom existe déjà."""
    old, new = config.tag_label(old), config.tag_label(new)
    if not old or not new:
        raise UserError(tr("Nom de tag invalide : minuscules, chiffres et tirets"))
    if old == new:
        return new
    found = _find(old)
    if not found:
        raise UserError(tr("Tag inconnu : {label}", label=old))
    for _s, arr, _tid in found:
        if new in arr.tags().values():
            raise UserError(tr("Le tag {label} existe déjà dans {name}", label=new, name=arr.name))
    names = labels()
    count = sum(1 for m in db.arr_media() for s, _a, tid in found if m["service"] == s and tid in m["tags"])
    for s, arr, tid in found:
        arr.rename_tag(tid, new)
        names[s] = {str(k): v for k, v in arr.tags().items()}
    db.meta_set("arr_tags", names)
    _relabel_settings(old, new)
    if record:
        db.add_event("tags", "rename", {"old": old, "new": new, "count": count, "services": [s for s, _a, _t in found]},
                     {"op": "rename", "from": new, "to": old})
    return new


def delete(label: str) -> dict:
    """Supprime un tag : retiré de ses titres, puis supprimé dans chaque service. Un tag de plateforme revient au
    prochain scan tant que la plateforme est cochée (Réglages › Streaming)."""
    label = config.tag_label(label)
    found = _find(label) if label else []
    if not found:
        raise UserError(tr("Tag inconnu : {label}", label=label))
    names, done, ids = labels(), 0, {}
    rows = db.arr_media()
    for s, arr, tid in found:
        mine = [m for m in rows if m["service"] == s and tid in m["tags"]]
        ids[s] = [m["arr_id"] for m in mine]
        arr.edit_tags([m["arr_id"] for m in mine], [tid], False)
        db.arr_set_tags(s, {m["arr_id"]: [t for t in m["tags"] if t != tid] for m in mine})
        done += len(mine)
        arr.delete_tag(tid)
        names[s] = {str(k): v for k, v in arr.tags().items()}
    db.meta_set("arr_tags", names)
    db.add_event("tags", "delete", {"label": label, "count": done, "services": [s for s, _a, _t in found]},
                 {"op": "recreate", "label": label, "ids": ids})
    return {"label": label, "removed": done}
