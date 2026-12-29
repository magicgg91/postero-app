"""Suppression de médias (choix de Guillaume du 22 décembre 2026, maquette suppression validée le même jour).

Supprimer un titre, c'est, dans chaque instance de Radarr ou de Sonarr qui l'a et où la suppression est autorisée
(Réglages › Suppression, coupée par défaut) : retirer le titre, effacer ses fichiers et ajouter une exclusion d'import.
La demande Seerr du titre part aussi, si Seerr est autorisé : le titre peut être demandé à nouveau. Une série peut
perdre seulement des saisons : leurs fichiers sont effacés et elles ne sont plus suivies.

Un titre qui porte un tag protégé (keep par défaut) n'est jamais supprimé. Toujours un aperçu d'abord (ce qui part,
la taille libérée, les titres écartés), puis la suppression, notée au journal, sans « Annuler »."""
from . import config, conns, db, deps, tags
from .errors import UserError
from .i18n import tr

ITEMS_KEPT = 500  # titres détaillés dans le journal


def allowed(cfg: dict) -> set[str]:
    """Instances où la suppression est autorisée, parmi celles qui sont configurées."""
    on = set(cfg.get("delete_allowed") or [])
    out = {i for i in tags.configured(cfg) if i in on}
    if "seerr" in on and cfg.get("seerr_url") and cfg.get("seerr_key"):
        out.add("seerr")
    return out


def _targets(item_ids: list[str], seasons: dict, by_id: dict) -> dict[str, list[int] | None]:
    """Titres visés : {série ou film: None (tout) ou [numéros de saison]}. Une saison cochée dans la Médiathèque
    compte pour sa série ; des saisons choisies dans la fiche s'ajoutent."""
    out: dict[str, list[int] | None] = {}
    for i in item_ids:
        it = by_id.get(i)
        if not it:
            continue
        if it["type"] == "Season" and it.get("parent_id") in by_id and it.get("idx") is not None:
            cur = out.get(it["parent_id"], [])
            if cur is not None:
                out[it["parent_id"]] = sorted(set(cur) | {int(it["idx"])})
        elif it["type"] in ("Movie", "Series"):
            out[i] = None
        else:
            out.setdefault(i, None)  # collection : hors Radarr et Sonarr, dit tel quel
    for i, nums in (seasons or {}).items():
        if i in by_id and by_id[i]["type"] == "Series" and out.get(i, []) is not None:
            out[i] = sorted(set(out.get(i) or []) | {int(n) for n in nums})
    return out


def plan(item_ids: list[str], seasons: dict, by_id: dict, cfg: dict | None = None, live: bool = True) -> dict:
    """Ce que ferait la suppression, sans rien changer : titres supprimés (ce qui part, les instances, la taille),
    titres protégés, titres bloqués (instance où la suppression est coupée), titres hors de Radarr et Sonarr.
    live : tailles des saisons relues dans Sonarr."""
    from .catalog import _display  # import tardif : catalog importe tags
    cfg = cfg or config.load()
    ok, protect = allowed(cfg), set(cfg.get("protected_tags") or [])
    want = _targets(item_ids, seasons, by_id)
    idx = tags.index({i: by_id[i] for i in want})
    sizes = {(x["service"], x["arr_id"]): x["size"] for x in db.arr_media()}
    rows, protected, blocked, missing = [], [], [], []
    for i, nums in want.items():
        it, m = by_id[i], idx.get(i)
        name = _display(it)
        if not m:
            missing.append({"id": i, "name": name})
            continue
        hit = sorted(protect & set(m["tags"]))
        if hit:
            protected.append({"id": i, "name": name, "tags": hit})
            continue
        where = [(s, aid) for s, aid, _t in m["all"] if s in ok]
        if not where:
            blocked.append({"id": i, "name": name, "services": [conns.name_of(s, cfg) for s, _a, _t in m["all"]]})
            continue
        size, season_sizes = sum(sizes.get(w, 0) for w in where), {}
        if nums is not None and live:
            for s, aid in where:
                for x in deps.make_arr(s, cfg).seasons(aid):
                    season_sizes[x["season"]] = season_sizes.get(x["season"], 0) + x["size"]
            known = sorted(season_sizes)
            if known and set(known) <= set(nums):
                nums = None  # toutes les saisons : la série entière
            else:
                size = sum(season_sizes.get(n, 0) for n in nums)
        rows.append({"id": i, "name": name, "type": it["type"], "seasons": nums, "size": size,
                     "services": [s for s, _a in where], "names": [conns.name_of(s, cfg) for s, _a in where],
                     "arr": [[s, aid] for s, aid in where], "tmdb": m.get("tmdb") or it.get("tmdb")})
    per: dict[str, int] = {}
    for r in rows:
        for n in r["names"]:
            per[n] = per.get(n, 0) + 1
    seerr = "seerr" in ok and any(r["seasons"] is None for r in rows)
    return {"rows": rows, "size": sum(r["size"] for r in rows), "per": per, "seerr": seerr,
            "protected": protected, "blocked": blocked, "missing": missing, "allowed": sorted(ok)}


def seasons_of(item_id: str, by_id: dict, cfg: dict | None = None) -> list[dict]:
    """Saisons d'une série, avec leur taille (toutes ses instances de Sonarr), pour le choix dans la fiche."""
    cfg = cfg or config.load()
    m = tags.index({item_id: by_id[item_id]}).get(item_id) if item_id in by_id else None
    if not m or by_id[item_id]["type"] != "Series":
        return []
    out: dict[int, int] = {}
    for s, aid, _t in m["all"]:
        for x in deps.make_arr(s, cfg).seasons(aid):
            out[x["season"]] = out.get(x["season"], 0) + x["size"]
    return [{"season": n, "size": out[n]} for n in sorted(out)]


def run(item_ids: list[str], seasons: dict, by_id: dict) -> dict:
    """Supprime ce que montre l'aperçu (recalculé ici : un tag protégé posé entre-temps est respecté)."""
    cfg = config.load()
    p = plan(item_ids, seasons, by_id, cfg)
    if not p["rows"]:
        raise UserError(tr("Rien à supprimer"))
    gone_items, gone_seasons, gone_arr, done, failed = [], {}, [], [], []
    freed = 0
    seerr = deps.make_seerr(cfg) if p["seerr"] else None
    for r in p["rows"]:
        try:
            for s, aid in r["arr"]:
                arr = deps.make_arr(s, cfg)
                if r["seasons"] is None:
                    arr.delete_media(aid)
                    gone_arr.append((s, aid))
                else:
                    arr.delete_seasons(aid, r["seasons"])
        except Exception as e:  # noqa: BLE001 : le titre suivant est tenté, l'erreur est dite
            failed.append([r["name"], str(e) if isinstance(e, UserError) else tr("{name} n'a pas répondu", name=", ".join(r["names"]))])
            continue
        freed += r["size"]
        what = "film" if r["type"] == "Movie" else "series" if r["seasons"] is None else "seasons"
        done.append([r["name"], what, r["seasons"] or [], ", ".join(r["names"])])
        if r["seasons"] is None:
            gone_items.append(r["id"])
            if seerr and r["tmdb"]:
                try:
                    seerr.forget_media("movie" if r["type"] == "Movie" else "tv", r["tmdb"])
                except Exception:  # noqa: BLE001 : la demande reste, le titre est bien supprimé
                    failed.append([r["name"], tr("demande Seerr gardée (Seerr n'a pas répondu)")])
        else:
            gone_seasons[r["id"]] = r["seasons"]
    db.media_forget(gone_items, gone_seasons, gone_arr)
    if done or failed:
        done.sort(key=lambda x: x[0].casefold())
        db.add_event("action", "delete_media", {"count": len(done), "bytes": freed, "items": done[:ITEMS_KEPT],
                                                "failed": failed[:ITEMS_KEPT], "protected": len(p["protected"]),
                                                "seerr": bool(seerr)})
    return {"done": len(done), "bytes": freed, "failed": failed}


def run_files(item_id: str, seasons: list[int] | None, episodes: list[list[int]] | None, search: bool, by_id: dict,
              monitor: bool = False) -> dict:
    """Efface les fichiers d'un titre sans le retirer de Radarr ni de Sonarr (retour du 26 décembre 2026), dans chaque
    instance qui l'a et où la suppression est autorisée : le film ; pour une série, tout, des saisons ou des épisodes.
    Pas de sauvegarde ici : la corbeille de Radarr et de Sonarr les garde (choix de Guillaume). search : chercher une
    autre version ensuite. monitor : remettre le titre en suivi (« Remplacer » des Recommandations, choix du 28
    décembre 2026). Un titre protégé n'est jamais touché."""
    cfg = config.load()
    p = plan([item_id], {}, by_id, cfg, live=False)
    if not p["rows"]:
        if p["protected"]:
            raise UserError(tr("Titre protégé par le tag {tags}", tags=", ".join(p["protected"][0]["tags"])))
        if p["blocked"]:
            raise UserError(tr("Suppression coupée pour {svc}", svc=", ".join(p["blocked"][0]["services"])))
        raise UserError(tr("Titre hors de Radarr et Sonarr"))
    r = p["rows"][0]
    eps = [[int(a), int(b)] for a, b in episodes or []]
    nums = sorted({int(n) for n in seasons or []})
    freed, failed, found = 0, [], False
    for s, aid in r["arr"]:
        arr = deps.make_arr(s, cfg)
        try:
            size, ids = arr.delete_files(aid, nums, eps)
            freed += size
            found = found or bool(size or ids)
            if monitor and (size or ids):
                arr.set_monitored(aid, True)
                if ids:
                    arr.set_episodes_monitored(ids, True)
            if search and (ids or arr.kind == "radarr"):
                arr.search(aid) if arr.kind == "radarr" else arr.search(episode_ids=ids)
        except Exception as e:  # noqa: BLE001 : l'instance suivante est tentée, l'erreur est dite
            failed.append(str(e) if isinstance(e, UserError) else tr("{name} n'a pas répondu", name=conns.name_of(s, cfg)))
    if not found and not failed:
        raise UserError(tr("Aucun fichier à supprimer"))
    what = "film" if r["type"] == "Movie" else "episodes" if eps else "seasons" if nums else "series"
    db.add_event("action", "delete_files", {"name": r["name"], "what": what, "seasons": nums,
                                            "episodes": [f"S{a:02d}E{b:02d}" for a, b in eps][:ITEMS_KEPT], "bytes": freed,
                                            "services": ", ".join(r["names"]), "search": bool(search), "failed": failed,
                                            "monitor": bool(monitor)})
    return {"bytes": freed, "failed": failed, "search": bool(search)}


def replace_info(item_id: str, by_id: dict) -> dict:
    """Fenêtre « Remplacer » : instance, profil de qualité, ou la raison qui l'empêche (suppression coupée, titre
    protégé, hors de Radarr et Sonarr)."""
    cfg = config.load()
    p = plan([item_id], {}, by_id, cfg, live=False)
    if not p["rows"]:
        why = (tr("Titre protégé par le tag {tags}", tags=", ".join(p["protected"][0]["tags"])) if p["protected"]
               else tr("Suppression coupée pour {svc}", svc=", ".join(p["blocked"][0]["services"])) if p["blocked"]
               else tr("Titre hors de Radarr et Sonarr"))
        return {"ok": False, "why": why}
    s, aid = p["rows"][0]["arr"][0]
    try:
        profile = deps.make_arr(s, cfg).profile_name(aid)
    except Exception:  # noqa: BLE001 : le profil n'est qu'une indication
        profile = ""
    return {"ok": True, "service": conns.name_of(s, cfg), "kind": "radarr" if s.startswith("radarr") else "sonarr",
            "profile": profile, "path": (by_id.get(item_id) or {}).get("path") or ""}


def forget_instance(iid: str) -> None:
    """Instance supprimée : elle sort des instances autorisées (une instance ajoutée plus tard sous le même
    identifiant ne l'est pas d'office)."""
    cfg = config.load()
    cur = cfg.get("delete_allowed") or []
    if iid in cur:
        config.save({"delete_allowed": [x for x in cur if x != iid]})
