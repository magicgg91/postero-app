"""Page Statistiques : répartition des films et des séries (médiathèque, résolution, codecs, langues audio, plateforme),
en taille ou en nombre, et historique relevé à chaque scan. Données : analysis (fiches techniques), Radarr et Sonarr
(taille quand les fichiers ne sont pas analysés), offres de streaming gardées par la synchronisation des tags."""
import json
import re
import threading
import time
from urllib.parse import urlencode
from collections import Counter

from . import analysis, config, db, genre_names, score, streaming, tags

# Anneaux de la page Statistiques ; avec genre et tag (des barres : un titre en a plusieurs), ce sont aussi ses
# filtres croisés (maquette statx du 22 décembre 2026).
RINGS = ("library", "res", "hdr", "vcodec", "acodec", "langs", "platform", "gb", "fit", "decade", "note", "level")
FILTERS = RINGS + ("genre", "tag", "added", "posted")  # added, posted : une barre de l'évolution (jour ou mois)
ORDER = {"res": ["4K", "1080p", "720p", "SD"], "langs": ["MULTI", "VF", "VO"], "level": ["5", "4", "3", "2", "1"],
         "hdr": ["Dolby Vision", "HDR10+", "HDR10", "HLG", "HDR", "SDR"], "gb": ["lt5", "5-20", "20-50", "50-100", "gt100"],
         "fit": ["over", "ok"], "note": ["8", "7", "6", "lt6", "none"],
         "decade": [str(y) for y in range(2030, 1960, -10)] + ["old", "none"]}
UNKNOWN = "?"  # valeur inconnue (fichier non lu) : tranche grise « Inconnu » dans la page
OFFERS_MAX_AGE = 30 * 86400


def _offers(it: dict, cfg: dict, tmdb_id=None, kept: dict | None = None) -> list[str] | None:
    """Noms des offres d'un titre gardées par la synchronisation des tags ; None quand elles n'ont pas été lues
    (titre absent de Radarr et Sonarr, ni TMDB ni Seerr). tmdb_id : numéro de Radarr ou Sonarr, si le serveur
    multimédia n'en a pas. kept : toutes les offres gardées (db.stream_all), lues une fois pour toute une liste."""
    key = _offer_key(it, cfg, tmdb_id)
    if not key:
        return None
    return kept.get(key) if kept is not None else db.stream_get(key, OFFERS_MAX_AGE)


def _offer_key(it: dict, cfg: dict, tmdb_id=None) -> str | None:
    """Clé des offres gardées d'un titre (streaming_cache), None sans numéro TMDB."""
    tmdb_id = it.get("tmdb") or tmdb_id
    if not tmdb_id:
        return None
    return f"{'movie' if it['type'] == 'Movie' else 'tv'}:{int(tmdb_id)}:{cfg.get('streaming_country') or 'FR'}"


def _platform(names: list[str] | None, plats: dict) -> str | None:
    """Première plateforme connue d'un titre (ordre de Réglages › Streaming), « Autres » pour une offre non suivie,
    « Aucune » sans offre ; None quand l'offre n'a pas été lue."""
    if names is None:
        return None
    if not names:
        return "none"
    found = streaming.platforms_of(names, plats)
    return next((plats[k][0] for k in plats if k in found), "other")


_TITLES_CACHE: dict = {}
TITLES_TTL = 600  # au plus 10 min : les offres de streaming gardées finissent par expirer


def _titles_key(cfg: dict) -> tuple:
    """Clé du cache des titres : la version des données (db.data_gen : toute écriture qui compte, de ce processus ou
    d'un autre ; ni le Journal ni les relevés de fond) et les réglages qui comptent."""
    conf = json.dumps({k: cfg.get(k) for k in ("skip_libraries", "size_targets", "streaming_country",
                                                     "streaming_extra", "score_enabled", "score_points", "score_rules",
                                                     "score_custom", "reco_enabled")},
                      sort_keys=True, default=str)
    return db.data_gen(), conf


def titles(cfg: dict | None = None) -> list[dict]:
    """Films et séries avec leur taille, leurs fichiers et leurs valeurs (la plus fréquente des épisodes d'une série).
    Gardés tant que la base et les réglages n'ont pas changé : un clic sur un filtre des Statistiques ne relit rien.
    La liste rendue est partagée : ne pas la modifier."""
    cfg = cfg or config.load()
    key = _titles_key(cfg)
    with _TITLES_LOCK:
        hit = _fresh(_TITLES_CACHE, key) and time.time() - _TITLES_CACHE["ts"] < TITLES_TTL
        if hit:
            return _TITLES_CACHE["rows"]
        out = _titles(cfg)
        _TITLES_CACHE.update(key=key, ts=time.time(), at=time.time(), rows=out)
        return out


_SHARED_CACHE: dict = {}
ANALYSIS_STALE = 120  # analyse en cours : les fiches lues changent la base ; les caches ne sont refaits qu'une fois par 2 min


def _fresh(cache: dict, key) -> bool:
    """Cache utilisable : même clé ; ou, pendant l'analyse des fichiers, calculé il y a moins de 2 min : sinon chaque
    paquet de fiches lues ferait tout recalculer, et la navigation ralentirait le temps de l'analyse (retours du
    23 et du 26 décembre 2026). À la fin de l'analyse, la clé a changé : un seul calcul."""
    if "key" not in cache:
        return False
    if cache["key"] == key:
        return True
    st, now = analysis.STATE, time.time()
    return bool(st["running"]) and now - cache.get("at", 0) < ANALYSIS_STALE
# Un seul calcul à la fois pour chaque cache : des requêtes simultanées (Médiathèque, couverture, fiche) attendent le
# premier au lieu de refaire chacune le même travail, ce qui ralentissait tout le serveur.
_SHARED_LOCK, _FILE_LOCK, _TITLES_LOCK = threading.Lock(), threading.Lock(), threading.Lock()


def shared_files(all_items: list[dict] | None = None) -> dict[str, list[dict]]:
    """Fichiers analysés de chaque titre. Le serveur peut garder deux entrées pour un même dossier (dossier vu par deux
    médiathèques, doublon) : l'analyse range chaque fichier sous une seule ; les autres entrées du dossier les reprennent.
    Gardés tant que fichiers et scan n'ont pas changé. Le dictionnaire rendu est partagé : ne pas le modifier."""
    key = (str(config.DATA_DIR), db.files_version(), db.meta_get("last_scan"))
    with _SHARED_LOCK:
        if _fresh(_SHARED_CACHE, key):
            return _SHARED_CACHE["files"]
        files = _shared_files(all_items)
        _SHARED_CACHE.update(key=key, files=files, at=time.time())
        return files


def _shared_files(all_items: list[dict] | None) -> dict[str, list[dict]]:
    files = db.files_by_item()
    groups: dict[tuple, list[str]] = {}
    for it in all_items if all_items is not None else db.all_items():
        if it["type"] in ("Movie", "Series") and it.get("path"):
            groups.setdefault((it["type"], it["path"].rstrip("/\\")), []).append(it["id"])
    for ids in groups.values():
        if len(ids) > 1:
            merged = list({f["path"]: f for i in ids for f in files.get(i, [])}.values())
            if merged:
                files.update(dict.fromkeys(ids, merged))
    return files


def _titles(cfg: dict) -> list[dict]:
    skip = set(cfg.get("skip_libraries") or [])
    every = db.all_items()
    items = [i for i in every if i["type"] in ("Movie", "Series") and i["library"] not in skip]
    files = shared_files(every)
    arr = tags.index({i["id"]: i for i in items})
    targets = cfg.get("size_targets") or {}
    plats = streaming.platforms(cfg)
    kept = db.stream_all(OFFERS_MAX_AGE)
    points, rules = score.settings(cfg)
    custom = score.custom(cfg)
    scoring = bool(cfg.get("score_enabled", True))
    advising = cfg.get("reco_enabled", True) is not False  # Réglages › Recommandations : « Proposer des recommandations »
    ignored = reco_ignored()
    # Affiches posées par titre (saisons comprises), un jour par affiche : barres et filtre de l'évolution
    parent = {i["id"]: i.get("parent_id") for i in every if i["type"] == "Season"}
    posted: dict[str, list[str]] = {}
    for h in db.all_history():
        posted.setdefault(parent.get(h["item_id"]) or h["item_id"], []).append(time.strftime("%Y-%m-%d", time.localtime(h["ts"])))
    out = []
    for it in items:
        a = arr.get(it["id"])
        fs = [f for f in files.get(it["id"], []) if f["tech"] and "error" not in f["tech"]]
        if fs:
            techs = [f["tech"] for f in fs]
            tech = {k: analysis.dominant(t.get(k) for t in techs) for k in ("res", "vcodec", "acodec", "hdr", "ch")}
            tech["langs"] = analysis.dominant(analysis.langs_simple(t.get("langs")) for t in techs)
            tech["atmos"] = any(t.get("atmos") for t in techs)
            size, nfiles = sum(f["size"] or 0 for f in files.get(it["id"], [])), len(files.get(it["id"], []))
            rates = [t["bitrate"] for t in techs if t.get("bitrate")]
            kbps = round(sum(rates) / len(rates) / 1000) if rates else None
            frsub = any("fr" in analysis.lang_codes(t.get("subs")) for t in techs)
        else:
            kbps = frsub = None
            raw = json.loads(it.get("tech") or "{}") if it.get("tech") else {}
            tech = {**raw, "langs": analysis.langs_simple(raw.get("langs"))} if raw else {}
            size, nfiles = (a["size"] or None) if a else None, None
        sc = score.for_title(it, files.get(it["id"], []), None if fs else raw, size, points, rules, targets, custom) if scoring else None
        if sc and not advising:
            sc = {**sc, "recs": []}
        ign = ignored.get(it["id"])
        if sc and ign:  # recommandations ignorées en connaissance de cause (retour du 23/12) : hors des comptes
            skip = lambda r, ign=ign: "*" in ign or r["id"] in ign  # noqa: E731
            sc = {**sc, "recs": [r for r in sc["recs"] if not skip(r)], "ignored": [r for r in sc["recs"] if skip(r)]}
        names = _offers(it, cfg, a and a.get("tmdb"), kept)
        found = streaming.platforms_of(names or [], plats)
        hdr = tech.get("hdr") or ("SDR" if tech.get("res") else None)
        judged = fit([(f["tech"].get("res"), f["tech"].get("vcodec"), f["size"] or 0) for f in fs],
                     "movie" if it["type"] == "Movie" else "episode", targets)[0]
        out.append({"id": it["id"], "type": it["type"], "library": it["library"] or "", "size": size, "files": nfiles,
                    "res": tech.get("res"), "vcodec": tech.get("vcodec"), "acodec": tech.get("acodec"),
                    "langs": tech.get("langs"), "hdr": hdr, "platform": _platform(names, plats),
                    "gb": _gb(size), "fit": judged, "decade": _decade(it.get("year")), "note": _note(it.get("rating")),
                    "genre": sorted({genre_names.canon(g) for g in (it.get("genres") or "").split("|") if g}),
                    "platforms": [k for k in plats if k in found], "offers_read": names is not None,
                    "name": it.get("name") or "", "year": it.get("year"), "tags": a["tags"] if a else [],
                    "service": a["service"] if a else None, "arr": [a["service"], a["arr_id"]] if a else None,
                    "added": (it.get("added") or "")[:7], "added_day": (it.get("added") or "")[:10],
                    "posted": posted.get(it["id"], []), "kbps": kbps, "frsub": frsub,
                    "ch": tech.get("ch"), "atmos": bool(tech.get("atmos")),
                    "score": sc["score"] if sc else None, "level": str(sc["level"]) if sc else "none",
                    "reco": sorted({r["type"] for r in sc["recs"]}) if sc else [],
                    "quality": sc})
    return out


# Filtres de « + filtre » dans la Médiathèque : Fichier (dont gb, la taille par tranche), Titre (year : décennie,
# genre, note : note du public), Gestion (plat : plateformes de streaming).
FILE_KEYS = ("res", "hdr", "vcodec", "acodec", "version", "lang", "sub", "gb", "year", "genre", "note", "plat", "fit", "score", "reco")
GB = ((5e9, "lt5"), (20e9, "5-20"), (50e9, "20-50"), (100e9, "50-100"))
_FILE_CACHE: dict = {}


def file_index(by_id: dict) -> dict[str, dict]:
    """Fiche technique de chaque film et série, pour les filtres Fichier de la Médiathèque : résolution, HDR (SDR
    quand la résolution est connue sans HDR), codecs, version (VF, VO, MULTI) : la valeur la plus fréquente des
    fichiers, comme les Statistiques ; langues audio et sous-titres : toutes celles des fichiers (« none » : aucun
    sous-titre ; None : sous-titres inconnus, fichier non analysé). Gardée tant que fichiers et scan n'ont pas changé."""
    key = (str(config.DATA_DIR), db.files_version(), db.meta_get("last_scan"), len(by_id))
    with _FILE_LOCK:
        if not _fresh(_FILE_CACHE, key) or _FILE_CACHE["key"][3] != key[3]:  # pas d'autres titres
            _FILE_CACHE.update(key=key, idx=_file_index(by_id), at=time.time())
        return _FILE_CACHE["idx"]


def _file_index(by_id: dict) -> dict[str, dict]:
    files = shared_files()
    out: dict[str, dict] = {}
    for it in by_id.values():
        if it["type"] not in ("Movie", "Series"):
            continue
        techs = [f["tech"] for f in files.get(it["id"], []) if f["tech"] and "error" not in f["tech"]]
        if techs:
            t = {k: analysis.dominant(x.get(k) for x in techs) for k in ("res", "vcodec", "acodec", "hdr")}
            t["size"] = sum(f["size"] or 0 for f in files.get(it["id"], [])) or None
            t["version"] = analysis.dominant(analysis.langs_simple(x.get("langs")) for x in techs)
            t["lang"] = set().union(*(analysis.lang_codes(x.get("langs")) for x in techs))
            t["sub"] = set().union(*(analysis.lang_codes(x.get("subs")) for x in techs)) or {"none"}
            if "fr" not in t["sub"]:
                t["sub"].add("nofr")  # « Sans français » : la carte Sous-titres français des Statistiques y mène
            t["atmos"] = any(x.get("atmos") for x in techs)
            t["files"] = [(f["tech"].get("res"), f["tech"].get("vcodec"), f["size"] or 0)
                          for f in files.get(it["id"], []) if f["tech"] and "error" not in f["tech"]]
        else:
            try:
                raw = json.loads(it.get("tech") or "{}") if it.get("tech") else {}
            except ValueError:
                raw = {}
            if not raw:
                continue
            t = {k: raw.get(k) for k in ("res", "vcodec", "acodec", "hdr")}
            t["version"] = analysis.langs_simple(raw.get("langs"))
            t["lang"], t["sub"], t["size"] = analysis.lang_codes(raw.get("langs")), None, None
            t["atmos"] = bool(raw.get("atmos"))
        if t.get("res") and not t.get("hdr"):
            t["hdr"] = "SDR"
        out[it["id"]] = t
    return out


def _gb(size) -> str | None:
    if not size:
        return None
    return next((k for limit, k in GB if size < limit), "gt100")


def _decade(year) -> str:
    if not year:
        return "none"
    return "old" if year < 1970 else str(year // 10 * 10)


def _note(rating) -> str:
    if rating is None:
        return "none"
    return "8" if rating >= 8 else "7" if rating >= 7 else "6" if rating >= 6 else "lt6"


def fit(files: list | None, kind: str, targets: dict) -> tuple[str | None, int]:
    """Taille attendue (Réglages › Analyse des fichiers) : « over » si un fichier dépasse la taille réglée pour sa
    résolution et son codec, « ok » si tous ceux qui en ont une la respectent ; None : aucun fichier jugé. Et
    l'excédent total, en octets."""
    cells = (targets or {}).get(kind) or {}
    judged, excess = 0, 0
    for res, codec, size in files or []:
        gb = cells.get(f"{res}|{codec}")
        if gb is None or not size:
            continue
        judged += 1
        excess += max(0, size - int(gb * 1e9))
    if not judged:
        return None, 0
    return ("over" if excess else "ok"), excess


_FIDX_CACHE: dict = {}
_FIDX_LOCK = threading.Lock()


def filter_index(by_id: dict, tag_idx: dict | None, cfg: dict) -> dict[str, dict]:
    """Fiche de chaque film et série pour les filtres de « + filtre » : celle de file_index, plus la taille par
    tranche, la décennie, les genres, la note par tranche et les plateformes (None : offre jamais lue).
    Gardée tant que la base et les réglages n'ont pas changé (au plus 10 min, comme les titres) : chaque appui sur un
    filtre de la Médiathèque la refaisait (vidéo du 24 décembre 2026). Le dictionnaire rendu est partagé : ne pas le modifier."""
    key = (_titles_key(cfg), db.files_version(), len(by_id), tag_idx is None, len(tag_idx or ()))
    with _FIDX_LOCK:
        if _fresh(_FIDX_CACHE, key) and time.time() - _FIDX_CACHE["ts"] < TITLES_TTL:
            return _FIDX_CACHE["idx"]
        out = _filter_index(by_id, tag_idx, cfg)
        _FIDX_CACHE.update(key=key, ts=time.time(), at=time.time(), idx=out)
        return out


def _filter_index(by_id: dict, tag_idx: dict | None, cfg: dict) -> dict[str, dict]:
    fidx = file_index(by_id)
    offers = db.stream_all(OFFERS_MAX_AGE)
    country = cfg.get("streaming_country") or "FR"
    targets = cfg.get("size_targets") or {}
    plats = streaming.platforms(cfg)
    scores = {r["id"]: r for r in titles(cfg)} if cfg.get("score_enabled", True) else {}
    out: dict[str, dict] = {}
    for it in by_id.values():
        if it["type"] not in ("Movie", "Series"):
            continue
        t = dict(fidx.get(it["id"]) or {})
        sc = scores.get(it["id"])
        if sc and sc["score"] is not None:
            t["score"], t["reco"], t["score_n"] = sc["level"], set(sc["reco"]) or {"none"}, sc["score"]
        a = (tag_idx or {}).get(it["id"])
        t["size"] = t.get("size") or (a["size"] if a and a.get("size") else None)
        t["gb"] = _gb(t["size"])
        t["year"] = _decade(it.get("year"))
        t["genre"] = {genre_names.canon(g) for g in (it.get("genres") or "").split("|") if g} or {"none"}
        t["note"] = _note(it.get("rating"))
        tmdb = it.get("tmdb") or (a and a.get("tmdb"))
        names = offers.get(f"{'movie' if it['type'] == 'Movie' else 'tv'}:{int(tmdb)}:{country}") if tmdb else None
        t["plat"] = None if names is None else streaming.platforms_of(names, plats) or {"none"}
        t["fit"], t["excess"] = fit(t.get("files"), "movie" if it["type"] == "Movie" else "episode", targets)
        out[it["id"]] = t
    return out


def page_extra(page: list[dict], fidx: dict, tag_idx: dict | None, cfg: dict) -> None:
    """Colonnes de la vue Tableau pour les titres d'une page : résolution, taille (fichiers analysés, sinon Radarr ou
    Sonarr), tags et plateformes de streaming (offres gardées par la synchronisation des tags)."""
    keys = {it["id"]: _offer_key(it, cfg, ((tag_idx or {}).get(it["id"]) or {}).get("tmdb")) for it in page
            if it["type"] in ("Movie", "Series")}
    kept = db.stream_many([k for k in keys.values() if k], OFFERS_MAX_AGE)
    plats = streaming.platforms(cfg)
    for it in page:
        t, a = fidx.get(it["parent_id"] if it["type"] == "Season" else it["id"]) or {}, (tag_idx or {}).get(it["id"])
        it["res"] = t.get("res")
        it["score"] = t.get("score_n")  # score de qualité (Médiathèque : pastille de l'affiche, colonne du tableau)
        # Badges des vignettes (choix dans Affichage, deux au plus) : HDR, version, codecs, Atmos, taille hors cible.
        it["hdr"], it["version"], it["vcodec"], it["acodec"] = t.get("hdr"), t.get("version"), t.get("vcodec"), t.get("acodec")
        it["atmos"], it["over"] = bool(t.get("atmos")), t.get("fit") == "over"
        it["size"] = t.get("size") or (a["size"] if a and a.get("size") else None)
        it["tags"] = a["tags"] if a else None
        it["platforms"] = None
        if it["type"] in ("Movie", "Series"):
            names = kept.get(keys[it["id"]]) if keys.get(it["id"]) else None
            if names is not None:
                found = streaming.platforms_of(names, plats)
                it["platforms"] = [plats[k][0] for k in plats if k in found]


def size_of(it: dict, fidx: dict, tag_idx: dict | None):
    t, a = fidx.get(it["id"]) or {}, (tag_idx or {}).get(it["id"])
    return t.get("size") or (a["size"] if a and a.get("size") else None)


FILE_ORDER = {"res": ORDER["res"], "version": ORDER["langs"], "hdr": ORDER["hdr"],
              "gb": ["lt5", "5-20", "20-50", "50-100", "gt100"], "note": ["8", "7", "6", "lt6"],
              "year": [str(y) for y in range(2100, 1960, -10)] + ["old"], "plat": list(streaming.PLATFORMS),
              "fit": ["over", "ok"], "score": ["5", "4", "3", "2", "1"],
              "reco": ["quality", "space", "languages", "series", "none"]}


def file_counts(counters: dict[str, Counter]) -> dict[str, dict[str, int]]:
    """Valeurs de chaque filtre Fichier avec leur nombre de titres : ordre fixe (résolution, HDR, version), sinon du
    plus fréquent au moins fréquent ; « none » (aucun sous-titre) en dernier."""
    out = {}
    for k in FILE_KEYS:
        c = counters.get(k) or Counter()
        order = FILE_ORDER.get(k)
        keys = sorted(c, key=lambda v: (v == "?", v == "none", order.index(v) if order and v in order else len(order or []),
                                        -c[v], str(v)))
        out[k] = {v: c[v] for v in keys}
    return out


def _ring(rows: list[dict], key: str, by: str) -> list[dict]:
    weight = (lambda r: r["size"] or 0) if by == "size" else (lambda r: 1)
    c: Counter = Counter()
    n: Counter = Counter()  # nombre de titres et taille de chaque tranche, quelle que soit la mesure (retour du 23/12)
    sz: Counter = Counter()
    for r in rows:
        if (key in ("platform", "fit") and r[key] is None) or (key == "level" and r[key] == "none"):
            continue  # offre jamais lue, taille non jugée, sans score : hors de l'anneau (et non « Aucune »)
        k = r.get(key) or UNKNOWN
        c[k] += weight(r)
        n[k] += 1
        sz[k] += r["size"] or 0
    total = sum(c.values())
    if not total:
        return []
    order = ORDER.get(key)
    keys = sorted(c, key=lambda k: (k == UNKNOWN, k in ("other", "none"),
                                    order.index(k) if order and k in order else len(order or []), -c[k], str(k)))
    return [{"key": k, "value": c[k], "pct": c[k] / total, "n": n[k], "size": sz[k]} for k in keys if c[k] or n[k]]


def _values(r: dict, key: str) -> set:
    """Valeurs d'un titre pour un filtre croisé : une seule pour un anneau (« ? » : inconnue), plusieurs pour les
    genres et les tags (« none », tags.NONE : aucun) ; aucune pour une offre jamais lue ou un titre hors Radarr et Sonarr."""
    if key == "tag":
        return (set(r["tags"]) or {tags.NONE}) if r.get("service") else set()
    if key == "genre":
        return set(r["genre"]) or {"none"}
    if key in ("platform", "fit"):
        return set() if r[key] is None else {r[key]}
    if key == "level":
        return set() if r[key] == "none" else {r[key]}
    if key == "added":  # le jour ou le mois d'une barre de l'évolution
        return {r["added_day"], r["added_day"][:7]} if r.get("added_day") else set()
    if key == "posted":
        return {x for d in r.get("posted") or [] for x in (d, d[:7])}
    return {r.get(key) or UNKNOWN}


def _filtered(rows: list[dict], filters: dict[str, list[str]], skip: str | None = None) -> list[dict]:
    """Titres qui passent tous les filtres (une des valeurs choisies de chacun), sauf celui de skip : un graphique
    filtré garde toutes ses valeurs, les autres sont recalculés."""
    active = [(k, set(v)) for k, v in filters.items() if v and k != skip]
    return [r for r in rows if all(_values(r, k) & v for k, v in active)] if active else rows


def genre_bars(rows: list[dict], by: str) -> dict:
    """Carte « Genres » : un titre en a plusieurs, donc des barres ; « none » : sans genre."""
    c: dict[str, dict] = {}
    for r in rows:
        for g in r["genre"] or ["none"]:
            d = c.setdefault(g, {"label": g, "count": 0, "size": 0})
            d["count"] += 1
            d["size"] += r["size"] or 0
    key = "size" if by == "size" else "count"
    return {"bars": sorted(c.values(), key=lambda d: (d["label"] == "none", -d[key], -d["count"], d["label"]))}


def _added(rows: list[dict]) -> list[dict] | None:
    """Ajouts par mois (12 derniers) : titres et taille (choix Titres / Taille de la carte, retour du 24 décembre 2026)."""
    months = _months()
    added = Counter(r["added"] for r in rows if r.get("added") in months)
    added_size: Counter = Counter()
    for r in rows:
        if r.get("added") in months:
            added_size[r["added"]] += r["size"] or 0
    return [{"month": m, "n": added.get(m, 0), "size": added_size.get(m, 0)} for m in months] if added else None


def overview(kind: str = "all", by: str = "size", filters: dict | None = None) -> dict:
    rows = titles()
    if kind in ("Movie", "Series"):
        rows = [r for r in rows if r["type"] == kind]
    sized = sum(1 for r in rows if r["size"])
    if by == "size" and not sized:
        by = "count"  # aucune taille connue (ni Radarr, Sonarr, ni analyse) : en nombre
    flt = {k: [str(x) for x in v][:50] for k, v in (filters or {}).items() if k in FILTERS and isinstance(v, list) and v}
    sel = _filtered(rows, flt)
    today = time.strftime("%Y-%m-%d")
    if not any(p["day"] == today and "ind" in (p.get("all") or {}) for p in db.history_points()[-1:]):
        try:  # nouveaux indicateurs : le relevé du jour sans attendre le prochain scan
            snapshot()
        except Exception:  # noqa: BLE001 : les Statistiques s'affichent sans
            pass
    platform_known = sum(1 for r in sel if r["platform"] is not None)
    return {"kind": kind, "by": by, "filters": flt, "titles": len(sel), "size": sum(r["size"] or 0 for r in sel),
            "all_titles": len(rows), "all_size": sum(r["size"] or 0 for r in rows), "sized": sized,
            "files": sum(r["files"] or 0 for r in sel),
            "analysed": sum(1 for r in rows if r["files"]), "tech_known": sum(1 for r in rows if r["res"]),
            "platform_known": platform_known,
            "rings": {k: _ring(_filtered(rows, flt, k), k, by) for k in RINGS},
            "genres": genre_bars(_filtered(rows, flt, "genre"), by),
            "plat_keys": {v[0]: k for k, v in streaming.platforms().items()},
            "analysis": analysis.status(), "analysis_enabled": bool(config.load().get("analysis_enabled")),
            "history": db.history_points(), "flows": flows(rows, flt), "libraries": db.meta_get("libraries") or [],
            "tags": tag_bars(_filtered(rows, flt, "tag"), by), "more": {**more(sel), "added": _added(_filtered(rows, flt, "added"))}, "tiles": stat_tiles(sel),
            "notech": [{"id": r["id"], "name": r["name"], "year": r["year"], "type": r["type"]}
                       for r in sorted((r for r in sel if not r["res"]), key=lambda r: r["name"].casefold())][:200]}


def stat_tiles(sel: list[dict]) -> dict:
    """Tuiles des Statistiques (retour du 23/12 : réduites à ce que les graphiques ne montrent pas, et calculées sur
    les titres retenus : type et filtres des graphiques)."""
    from .catalog import _by_id, _status

    cfg = config.load()
    by_id = _by_id()
    applied, decided = db.applied_item_ids(), db.decisions()
    todo = missing = 0
    for r in sel:
        it = by_id.get(r["id"])
        if it:
            todo += _status(it, by_id, applied, decided)[0] in ("todo", "redhead")
            missing += not it["has_primary"]
    known = [r for r in sel if r["size"]]
    scored = [r for r in sel if r.get("score") is not None]
    notag = [r for r in sel if r.get("service") and not r["tags"]]
    subs = [k for k in streaming.platforms(cfg) if k in (cfg.get("streaming_tags") or {})]
    return {"types": {t: sum(1 for r in sel if r["type"] == t) for t in ("Movie", "Series")},
            "size": {"size": sum(r["size"] for r in known), "known": len(known), "total": len(sel)},
            "rec": {**recoverable(sel, rules(cfg)), "plat": subs, "notag": cfg.get("protected_tags") or []} if subs else None,
            "todo": todo, "missing": missing,
            "notag": {"count": len(notag), "size": sum(r["size"] or 0 for r in notag)} if tags.configured() else None,
            "score": {"avg": round(sum(r["score"] for r in scored) / len(scored)), "scored": len(scored), "total": len(sel)}
            if scored and cfg.get("score_enabled", True) else None}


def _months(n: int = 12) -> list[str]:
    y, m = time.localtime().tm_year, time.localtime().tm_mon
    out = []
    for _ in range(n):
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y - 1, 12) if m == 1 else (y, m - 1)
    return out[::-1]


def more(rows: list[dict]) -> dict:
    """Cartes de la maquette 7 (validée le 23 décembre 2026), pour les titres retenus (type, filtres) : séries
    complètes, incomplètes ou partielles (Sonarr), profil de qualité atteint (Radarr, Sonarr), ajouts par mois, plus
    gros titres, débit moyen par résolution (films analysés), sous-titres français des titres en VO."""
    health = db.meta_get("arr_health") or {}

    def h(r):
        return ((health.get(r["arr"][0]) or {}).get("items") or {}).get(str(r["arr"][1])) if r.get("arr") else None

    series = Counter()
    for r in rows:
        x = h(r) if r["type"] == "Series" else None
        if x and "aired" in x:
            series["gone" if x["gone"] else "full" if x["have"] >= x["aired"] else "some"] += 1
    films = Counter()
    for r in rows:
        x = h(r) if r["type"] == "Movie" else None
        if x and x.get("file"):
            films["below" if x.get("cutoff") else "met"] += 1
    # Épisodes : Sonarr ne dit « sous la qualité voulue » que pour toute l'instance (Wanted › Cutoff Unmet)
    have = sum(int(x.get("have") or 0) for sv in health.values() for x in (sv.get("items") or {}).values() if x and "have" in x)
    unmet = [sv["cutoff"] for sv in health.values() if sv.get("cutoff") is not None
             and any(x and "have" in x for x in (sv.get("items") or {}).values())]
    episodes = {"met": max(0, have - sum(unmet)), "below": sum(unmet)} if unmet else None
    biggest = sorted((r for r in rows if r["size"]), key=lambda r: -r["size"])[:8]
    rate: dict[str, list[int]] = {}
    for r in rows:
        if r["type"] == "Movie" and r.get("kbps") and r.get("res"):
            rate.setdefault(r["res"], []).append(r["kbps"])
    vo = [r for r in rows if r.get("langs") == "VO" and r.get("frsub") is not None]
    return {"series": dict(series) if series else None,
            "profile": {"films": dict(films) if films else None, "episodes": episodes} if films or episodes else None,
            "added": _added(rows),
            "biggest": [{"id": r["id"], "name": r["name"], "year": r["year"], "size": r["size"]} for r in biggest],
            "bitrate": [{"res": k, "kbps": round(sum(rate[k]) / len(rate[k])), "n": len(rate[k])} for k in ORDER["res"] if k in rate],
            "frsub": {"with": sum(1 for r in vo if r["frsub"]), "without": sum(1 for r in vo if not r["frsub"])} if vo else None}


def tag_bars(rows: list[dict], by: str) -> dict | None:
    """Carte « Tags » des Statistiques : nombre de titres et taille par tag (un titre en porte plusieurs : des
    barres, pas un anneau), et les titres de Radarr et Sonarr sans tag. None : ni Radarr ni Sonarr."""
    if not tags.configured():
        return None
    cfg = config.load()
    auto = {v: k for k, v in (cfg.get("streaming_tags") or {}).items()}
    c: dict[str, dict] = {}
    none = {"count": 0, "size": 0}
    for r in rows:
        if not r.get("service"):
            continue
        for t in r["tags"] or [None]:
            d = none if t is None else c.setdefault(t, {"label": t, "count": 0, "size": 0})
            d["count"] += 1
            d["size"] += r["size"] or 0
    key = "size" if by == "size" else "count"
    out = sorted(c.values(), key=lambda d: (-d[key], -d["count"], d["label"]))
    plats = streaming.platforms(cfg)
    for d in out:
        p = auto.get(d["label"])
        d["auto"] = plats[p][0] if p in plats else None
    return {"tags": out, "none": none, "protected": cfg.get("protected_tags") or []}


def rules(cfg: dict) -> dict:
    """Règles de la place récupérable : mes plateformes (Réglages › Streaming) et sans tag protégé (Réglages ›
    Suppression). Les mêmes que le filtre « Place récupérable » de la Médiathèque."""
    return {"subs": set(cfg.get("streaming_tags") or {}), "exclude": cfg.get("protected_tags") or []}


def why_recoverable(r: dict, ru: dict) -> list[str]:
    """Plateformes abonnées qui rendent un titre récupérable ; vide s'il n'y est pas, ou s'il porte un tag protégé."""
    if set(r["tags"]) & set(ru["exclude"]):
        return []
    return [p for p in r["platforms"] if p in ru["subs"]]


def recoverable(rows: list[dict], ru: dict) -> dict:
    part = [r for r in rows if why_recoverable(r, ru)]
    return {"n": len(part), "size": sum(r["size"] or 0 for r in part)}


def streaming_info() -> dict:
    """Réglages › Streaming : place récupérable, sources des offres connectées, tags connus (saisie des tags)."""
    cfg = config.load()
    rows = titles(cfg)
    return {"recoverable": recoverable(rows, rules(cfg)),
            "sources": [n for n, ok in (("TMDB", cfg.get("tmdb_key")), ("Seerr", cfg.get("seerr_url") and cfg.get("seerr_key"))) if ok],
            "tags": sorted({t for r in rows for t in r["tags"]})}


def recoverable_query(cfg: dict) -> str | None:
    """Adresse du filtre « Place récupérable » de la Médiathèque : mes plateformes, sans tag protégé ; None sans
    abonnement."""
    subs = [k for k in streaming.platforms(cfg) if k in (cfg.get("streaming_tags") or {})]
    if not subs:
        return None
    return urlencode([("status", "all")] + [("plat", k) for k in subs] + [("notag", t) for t in cfg.get("protected_tags") or []])


# Évolution de la médiathèque (carte du 28 décembre 2026, décisions de Guillaume) : chaque relevé du jour garde aussi
# ces indicateurs (« ind »), pour tout, les films et les séries ; les relevés plus anciens n'en ont pas, leurs courbes
# commencent au premier relevé qui les a. Une part a deux mesures : titres (n) et taille (size).
SCORE_BANDS = {"weak": ("1", "2"), "mid": ("3",), "good": ("4", "5")}


def _part(rows: list[dict], keep) -> dict:
    sel = [r for r in rows if keep(r)]
    return {"n": len(sel), "size": sum(r["size"] or 0 for r in sel)}


def _missing(health: dict, kind: str) -> int:
    """Titres manquants d'après Radarr (film suivi, sorti, sans fichier) et Sonarr (série dont des épisodes sortis
    n'ont pas de fichier), relus à la synchronisation des tags."""
    n = 0
    for service, sv in health.items():
        radarr = str(service).startswith("radarr")
        if (kind == "Movie" and not radarr) or (kind == "Series" and radarr):
            continue
        for x in (sv.get("items") or {}).values():
            if not x:
                continue
            if radarr:
                n += not x.get("file") and x.get("avail", True) and x.get("mon", True)
            else:
                n += int(x.get("aired") or 0) > int(x.get("have") or 0)
    return n


def indicators(rows: list[dict], health: dict, kind: str, todo: set[str]) -> dict:
    """Indicateurs d'un relevé : recommandations (par type), score (moyenne, niveaux), image et son (4K, HDR, HEVC ou AV1,
    Atmos ou multicanal), langues (VF ou MULTI, sous-titres français), place (trop gros, tailles moyennes), affiches à
    choisir et titres manquants."""
    known = [r for r in rows if r["res"]]
    scored = [r for r in rows if r.get("score") is not None]
    recs = Counter(x["type"] for r in rows if r.get("quality") for x in r["quality"]["recs"])
    with_recs = [r for r in rows if r.get("quality") and r["quality"]["recs"]]
    films = [r["size"] for r in rows if r["type"] == "Movie" and r["size"]]
    eps = [(r["size"], r["files"]) for r in rows if r["type"] == "Series" and r["size"] and r["files"]]
    return {
        "known": _part(rows, lambda r: r["res"]),
        "reco": {"count": sum(recs.values()), "by": dict(recs), "n": len(with_recs), "size": sum(r["size"] or 0 for r in with_recs)},
        "score": {"avg": round(sum(r["score"] for r in scored) / len(scored), 1) if scored else None, "scored": len(scored),
                  **{k: sum(1 for r in scored if r["level"] in v) for k, v in SCORE_BANDS.items()}},
        "uhd": _part(known, lambda r: r["res"] == "4K"),
        "hdr": _part(known, lambda r: r["hdr"] not in (None, "SDR")),
        "hevc": _part(known, lambda r: r["vcodec"] in ("H.265", "AV1")),
        "snd": _part(rows, lambda r: r.get("atmos") or r.get("ch") in ("5.1", "7.1")),
        "sndk": _part(rows, lambda r: r.get("ch") or r.get("acodec")),
        "vf": _part(rows, lambda r: r["langs"] in ("VF", "MULTI")),
        "langk": _part(rows, lambda r: r["langs"]),
        "frsub": _part(rows, lambda r: r.get("frsub")),
        "subk": _part(rows, lambda r: r.get("frsub") is not None),
        "over": _part(rows, lambda r: r["fit"] == "over"),
        "avg": {"movie": round(sum(films) / len(films)) if films else None,
                "episode": round(sum(s for s, _ in eps) / sum(f for _, f in eps)) if eps else None},
        "todo": sum(1 for r in rows if r["id"] in todo),
        "missing": _missing(health, kind),
    }


def _todo_ids() -> set[str]:
    """Titres dont l'affiche reste à choisir (À remplacer, comme l'Accueil)."""
    from .catalog import _by_id, _status  # import tardif : catalog importe ce module
    by_id = _by_id()
    applied, decided = db.applied_item_ids(), db.decisions()
    return {i for i, it in by_id.items() if it["type"] in ("Movie", "Series")
            and _status(it, by_id, applied, decided)[0] in ("todo", "redhead")}


def flows(rows: list[dict], flt: dict | None = None) -> dict:
    """Affiches posées et titres ajoutés, par jour (AAAA-MM-JJ) : barres de l'évolution, par jour sur 30 jours et par
    mois au-delà. Chaque série suit les filtres de la page sauf le sien : la barre choisie garde ses voisines."""
    flt = flt or {}
    posted = Counter(d for r in _filtered(rows, flt, "posted") for d in r.get("posted") or [])
    added = Counter(r["added_day"] for r in _filtered(rows, flt, "added") if r.get("added_day"))
    return {"posted": dict(posted), "added": dict(added)}


def snapshot() -> dict:
    """Relevé du jour (un par jour, le dernier gagne) : titres, taille, fichiers, place récupérable et indicateurs de
    l'évolution, pour tout, les films, les séries."""
    cfg = config.load()
    rows = titles(cfg)
    ru = rules(cfg)
    health = db.meta_get("arr_health") or {}
    try:
        todo = _todo_ids()
    except Exception:  # noqa: BLE001 : le relevé garde le reste
        todo = set()
    data = {}
    for kind in ("all", "Movie", "Series"):
        part = [r for r in rows if kind == "all" or r["type"] == kind]
        data[kind] = {"n": len(part), "size": sum(r["size"] or 0 for r in part), "files": sum(r["files"] or 0 for r in part),
                      "rec": recoverable(part, ru), "ind": indicators(part, health, kind, todo)}
    now = time.time()
    before = _titles_key(cfg)
    db.history_put(time.strftime("%Y-%m-%d", time.localtime(now)), now, data)
    if _TITLES_CACHE.get("key") == before:  # le relevé ne change pas les titres : le cache reste bon après le scan
        _TITLES_CACHE["key"] = _titles_key(cfg)
    return data


def warm() -> None:
    """Prépare les titres des Statistiques en tâche de fond (au démarrage) : la page s'ouvre tout de suite."""
    try:
        titles()
        from .catalog import _by_id  # import tardif : catalog importe ce module

        file_index(_by_id())  # filtres Fichier de la Médiathèque, avec les mêmes titres que ses requêtes
    except Exception:  # noqa: BLE001 : seulement une avance ; la page refera le calcul
        pass


# --- Fiche du média (maquette B du 22 décembre 2026) : la fiche technique de chaque fichier, par saison ---------------
_SE = re.compile(r"[Ss](\d{1,2})[ ._-]?[Ee](\d{1,3})")
_SEASON_DIR = re.compile(r"(?:season|saison|staffel|temporada|stagione)[ ._-]*(\d{1,3})", re.I)


def season_episode(path: str) -> tuple[int | None, int | None]:
    """Saison et épisode d'un fichier d'après son nom (S01E02), sinon la saison d'après son dossier (Season 1)."""
    name = path.replace("\\", "/").rsplit("/", 1)[-1]
    m = _SE.search(name)
    if m:
        return int(m.group(1)), int(m.group(2))
    m = _SEASON_DIR.search(path.replace("\\", "/").rsplit("/", 1)[0].rsplit("/", 1)[-1])
    return (int(m.group(1)), None) if m else (None, None)


def _range(values) -> list:
    vs = [v for v in values if v]
    return [min(vs), max(vs)] if vs else []


def _summary(fs: list[dict]) -> dict:
    """Résumé d'un groupe de fichiers : la valeur la plus fréquente, les autres avec leur nombre de fichiers ; langues
    et sous-titres : toutes celles des fichiers ; taille et durée : le total ; taille attendue : fichiers trop gros."""
    out: dict = {"count": len(fs), "size": sum(f["size"] or 0 for f in fs),
                 "duration": sum(f.get("duration") or 0 for f in fs) or None,
                 "bitrate": _range(f.get("bitrate") for f in fs),
                 "langs": sorted(set().union(*(set(f.get("langs") or []) for f in fs))),
                 "subs": sorted(set().union(*(set(f.get("subs") or []) for f in fs))),
                 "over": sum(1 for f in fs if f.get("fit") == "over"), "judged": sum(1 for f in fs if f.get("fit")),
                 "excess": sum(f.get("excess") or 0 for f in fs)}
    for k in ("res", "hdr", "vcodec", "acodec", "ch", "version"):
        c = Counter(f.get(k) for f in fs if f.get(k))
        top = c.most_common(1)[0][0] if c else None
        out[k] = top
        out[k + "_other"] = [[v, n] for v, n in c.most_common() if v != top]
    return out


def score_summary(rows: list[dict], cfg: dict) -> dict | None:
    """Tuiles de score de l'Accueil : score moyen (tout, films, séries), titres aux plus bas et plus hauts scores,
    nombre de titres par type de recommandation. None : score coupé dans les Réglages."""
    if not cfg.get("score_enabled", True):
        return None
    scored = [r for r in rows if r.get("score") is not None]
    avg = lambda rs: round(sum(r["score"] for r in rs) / len(rs)) if rs else None  # noqa: E731
    short = lambda r: {"id": r["id"], "name": r["name"], "year": r["year"], "type": r["type"], "score": r["score"]}  # noqa: E731
    by = sorted(scored, key=lambda r: (r["score"], r["name"].casefold()))
    reco = Counter(t for r in scored for t in r["reco"])
    return {"avg": avg(scored), "movies": avg([r for r in scored if r["type"] == "Movie"]),
            "series": avg([r for r in scored if r["type"] == "Series"]), "scored": len(scored), "total": len(rows),
            "lowest": [short(r) for r in by[:5]], "highest": [short(r) for r in sorted(scored, key=lambda r: (-r["score"], r["name"].casefold()))[:5]],
            "reco": {t: reco[t] for t in score.TYPES}, "to_improve": sum(1 for r in scored if r["reco"]),
            "levels": {lv: sum(1 for r in scored if r["level"] == lv) for lv in ORDER["level"]}}


def reco_ignored() -> dict[str, list[str]]:
    """Recommandations ignorées : {titre: [règles]} ; « * » : toutes celles du titre."""
    d = db.meta_get("reco_ignored") or {}
    return {k: list(v) for k, v in d.items() if isinstance(v, list)} if isinstance(d, dict) else {}


def reco_ignore(item_id: str, rule: str | None, on: bool) -> dict:
    """Ignore (on) ou reprend une recommandation d'un titre ; rule None : toutes celles du titre."""
    from . import journal
    from .catalog import _by_id
    from .errors import UserError
    from .i18n import tr

    it = _by_id().get(item_id)
    if not it or it["type"] not in ("Movie", "Series"):
        raise UserError(tr("Titre inconnu"))
    mine = {r["id"]: r for r in score.custom()}
    if rule is not None and rule not in score.RULES and rule not in mine:
        raise UserError(tr("Recommandation inconnue"))
    key = rule or "*"
    d = reco_ignored()
    cur = set(d.get(item_id) or [])
    if on:
        cur = {"*"} if key == "*" else cur | {key}
    else:
        cur = set() if key == "*" else cur - {key, "*"}
    if cur:
        d[item_id] = sorted(cur)
    else:
        d.pop(item_id, None)
    db.meta_set("reco_ignored", d)
    journal.log("title", "reco_ignore" if on else "reco_restore", {"id": item_id, "title": it["name"], "rule": rule,
                                                                   "type": (score.RULES.get(rule) or mine.get(rule) or {}).get("type") if rule else None})
    return {"ok": True}


def recommendations(cfg: dict | None = None) -> dict:
    """Page Recommandations (retour du 23/12) : chaque film ou série qui a au moins une recommandation, avec son score
    et les textes (langue de la requête), la plus urgente d'abord ; et le nombre de titres par type."""
    cfg = cfg or config.load()
    if not cfg.get("score_enabled", True) or cfg.get("reco_enabled", True) is False:
        return {"enabled": False, "score": bool(cfg.get("score_enabled", True)), "items": [], "counts": {}, "total": 0, "ignored": 0}
    rank = lambda r: (r["prio"], score.TYPE_RANK[r["type"]], r["sev"])  # noqa: E731
    items, unread = [], 0
    for r in titles(cfg):
        sc = r.get("quality")
        if not sc or not sc["facts"].get("analysed"):
            unread += 1
        if not sc or not (sc.get("recs") or sc.get("ignored")):
            continue
        recs = sorted(sc["recs"], key=rank, reverse=True)
        one = lambda x: {"rule": x["id"], "type": x["type"], "sev": x["sev"], "text": score.text(x),  # noqa: E731
                         "seasons": x.get("seasons")}
        items.append({"id": r["id"], "name": r["name"], "year": r["year"], "type": r["type"], "score": sc["score"], "arr": r["arr"],
                      "tech": [r["res"], r["vcodec"], r["langs"]],
                      "level": sc["level"], "parts": sc.get("parts"), "size": r["size"], "prio": max((x["prio"] for x in recs), default=0),
                      "sev": max((x["sev"] for x in recs), default=0), "recs": [one(x) for x in recs],
                      "ignored": [one(x) for x in sorted(sc.get("ignored") or [], key=rank, reverse=True)]})
    items.sort(key=lambda i: (-i["prio"], -i["sev"], i["score"] if i["score"] is not None else 101, i["name"].casefold()))
    counts = Counter(t for i in items for t in {x["type"] for x in i["recs"]})
    return {"enabled": True, "items": items, "total": sum(1 for i in items if i["recs"]), "unanalysed": unread,
            "analysis": bool(cfg.get("analysis_enabled")),
            "ignored": sum(1 for i in items if i["ignored"]), "counts": {t: counts[t] for t in score.TYPES}}


def rule_counts(cfg: dict | None = None) -> dict[str, int]:
    """Titres touchés par chaque règle (Réglages › Recommandations), recommandations ignorées comprises."""
    cfg = cfg or config.load()
    out: Counter = Counter()
    for r in titles(cfg):
        sc = r.get("quality")
        if sc:
            out.update({x["id"] for x in (sc.get("recs") or []) + (sc.get("ignored") or [])})
    return dict(out)


def rule_preview(rule, cfg: dict | None = None) -> dict:
    """Titres que toucherait une règle créée, d'après les valeurs connues de chaque titre (avant le tri des trois
    recommandations par titre)."""
    cfg = cfg or config.load()
    rs = score.clean_custom([{**rule, "on": True}] if isinstance(rule, dict) else [])
    if not rs:
        return {"count": 0, "names": []}
    hits = sorted((r for r in titles(cfg) if r.get("quality") and score.custom_match(rs[0], r["quality"]["facts"], r["type"])),
                  key=lambda r: (r["quality"]["score"], r["name"].casefold()))
    return {"count": len(hits), "names": [r["name"] for r in hits[:5]]}


def title_score(it: dict, cfg: dict) -> dict | None:
    """Score d'un film ou d'une série pour sa fiche : total, niveau, parties, saisons et recommandations (textes dans
    la langue de la requête). None : score coupé, ou rien de connu sur ses fichiers."""
    if it["type"] not in ("Movie", "Series") or not cfg.get("score_enabled", True):
        return None
    row = next((r for r in titles(cfg) if r["id"] == it["id"]), None)
    sc = row and row.get("quality")
    if not sc:
        return None
    def one(r):
        return {"rule": r["id"], "type": r["type"], "text": score.text(r), "seasons": r.get("seasons")}
    return {k: sc[k] for k in ("score", "level", "parts", "detail", "size_status", "keys")} | {
        "seasons": [{k: s.get(k) for k in ("season", "score", "level", "parts", "res", "vcodec", "ch", "version", "count")}
                    for s in sc["seasons"]], "recs": [one(r) for r in sc["recs"]],
        "ignored": [one(r) for r in sc.get("ignored") or []]}


def _own_files(it: dict) -> list[dict]:
    """Fichiers d'un titre (ceux des autres entrées du même dossier compris), lus pour ce titre seulement : la fiche
    est toujours à jour, sans relire tous les fichiers de la médiathèque."""
    return db.files_of_folder(it["type"], it.get("path") or "", it["id"])


# Détail de l'analyse d'un fichier (maquette A du 25 décembre 2026) : valeurs brutes et retenues, pistes, ce que dit le nom
# du fichier ; pour un film d'un seul fichier, ce que voit le serveur multimédia quand il voit autre chose.
DETAIL_KEYS = ("res", "w", "h", "vcodec", "vraw", "vprofile", "hdr", "transfer", "primaries", "bitrate", "duration", "acodec",
               "ch", "atmos", "audio", "subtitles")


def _same(key: str, name_value, tech: dict) -> bool | None:
    """Le nom du fichier dit-il la même chose que l'analyse ? None : l'analyse ne le dit pas."""
    if key == "source":
        return None
    if key == "version":
        mine = analysis.langs_simple(tech.get("langs"))
    elif key == "atmos":
        return bool(tech.get("atmos"))
    else:
        mine = tech.get(key)
    if key == "hdr":
        return bool(mine) if name_value == "HDR" else (mine == name_value if mine else False)
    return None if not mine else mine == name_value


def file_detail(it: dict, path: str, cfg: dict) -> dict | None:
    rows = [r for r in _own_files(it) if r["path"] == path]
    if not rows:
        return None
    r = rows[0]
    t = r["tech"] or {}
    ok = bool(r["tech"]) and "error" not in t
    name = path.replace("\\", "/").rsplit("/", 1)[-1]
    out: dict = {"path": path, "name": name, "size": r["size"], "mtime": r["mtime"], "at": t.get("at"), "analysed": ok,
                 "error": t.get("error") if r["tech"] and not ok else None, "server": None, "diffs": [],
                 "server_name": config.server_name(cfg)}
    if ok:
        out.update({k: t.get(k) for k in DETAIL_KEYS})
        out["hdr"] = t.get("hdr") or ("SDR" if t.get("res") else None)
        out["langs"] = sorted(analysis.lang_codes(t.get("langs")))
        out["subs"] = sorted(analysis.lang_codes(t.get("subs")))
        out["version"] = analysis.langs_simple(t.get("langs"))
        out["partial"] = "audio" not in t  # analysé avant le 25 décembre 2026 : sans valeurs brutes ni pistes
        for tr in out.get("audio") or []:
            tr["lang"] = analysis.lang_code(tr.get("lang")) if tr.get("lang") else None
        for st in out.get("subtitles") or []:
            st["lang"] = analysis.lang_code(st.get("lang")) if st.get("lang") else None
    out["hints"] = [{**h, "same": _same(h["key"], h["value"], t) if ok else None} for h in analysis.name_hints(name)]
    # Le serveur multimédia ne décrit qu'un fichier par film : comparé seulement quand le film n'en a qu'un.
    if ok and it["type"] == "Movie" and len(_own_files(it)) == 1:
        try:
            raw = json.loads(it.get("tech") or "{}") if it.get("tech") else {}
        except ValueError:
            raw = {}
        if raw:
            srv = {"res": raw.get("res"), "w": raw.get("w"), "h": raw.get("h"), "vcodec": raw.get("vcodec"),
                   "hdr": raw.get("hdr") or ("SDR" if raw.get("res") else None), "acodec": raw.get("acodec"), "ch": raw.get("ch"),
                   "langs": sorted(analysis.lang_codes(raw.get("langs")))}
            out["server"] = srv
            # « HDR » sans précision (certains serveurs) : d'accord avec HDR10, HLG, Dolby Vision…
            same = lambda k: srv[k] == out[k] or (k == "hdr" and srv[k] == "HDR" and out[k] != "SDR")  # noqa: E731
            out["diffs"] = [k for k in ("res", "vcodec", "hdr", "acodec", "ch", "langs") if srv.get(k) and out.get(k) and not same(k)]
    return out


def media_files(it: dict, cfg: dict) -> dict | None:
    """Fichiers d'un film ou d'une série avec leur fiche technique (analyse des fichiers), triés par saison et épisode ;
    le résumé de tout le titre et de chaque saison. Sans analyse : la fiche lue par le serveur multimédia (films)."""
    if it["type"] not in ("Movie", "Series"):
        return None
    kind = "movie" if it["type"] == "Movie" else "episode"
    targets = cfg.get("size_targets") or {}
    rows = _own_files(it)
    files = []
    for r in rows:
        t = r["tech"] or {}
        ok = bool(r["tech"]) and "error" not in t
        s, e = season_episode(r["path"]) if kind == "episode" else (None, None)
        f = {"path": r["path"], "size": r["size"], "season": s, "episode": e, "analysed": ok,
             "error": t.get("error") if r["tech"] and not ok else None}
        if ok:
            f.update({k: t.get(k) for k in ("res", "vcodec", "acodec", "ch", "duration", "bitrate")})
            f["hdr"] = t.get("hdr") or ("SDR" if t.get("res") else None)
            f["langs"] = sorted(analysis.lang_codes(t.get("langs")))
            f["subs"] = sorted(analysis.lang_codes(t.get("subs")))
            f["version"] = analysis.langs_simple(t.get("langs"))
            f["fit"], f["excess"] = fit([(t.get("res"), t.get("vcodec"), r["size"] or 0)], kind, targets)
            cell = (targets.get(kind) or {}).get(f"{t.get('res')}|{t.get('vcodec')}")
            f["target"] = int(cell * 1e9) if cell is not None else None
        files.append(f)
    files.sort(key=lambda f: (f["season"] is None, f["season"] or 0, f["episode"] is None, f["episode"] or 0, f["path"]))
    done = [f for f in files if f["analysed"]]
    out: dict = {"files": files, "analysed": len(done), "summary": _summary(done) if done else None, "seasons": []}
    if done:
        out["summary"]["size"] = sum(f["size"] or 0 for f in files)  # tous les fichiers, analysés ou non
    if not done:
        try:
            raw = json.loads(it.get("tech") or "{}") if it.get("tech") else {}
        except ValueError:
            raw = {}
        if raw:  # fiche du serveur multimédia (films, sans analyse) : pas de taille ni de durée
            langs = sorted(analysis.lang_codes(raw.get("langs")))
            out["summary"] = {**_summary([]), "count": 0, "size": 0, "res": raw.get("res"), "vcodec": raw.get("vcodec"),
                              "acodec": raw.get("acodec"), "hdr": raw.get("hdr") or ("SDR" if raw.get("res") else None),
                              "langs": langs, "version": analysis.langs_simple(raw.get("langs")), "from_server": True}
    if kind == "episode":
        groups: dict = {}
        for f in files:
            groups.setdefault(f["season"], []).append(f)
        out["seasons"] = [{**_summary([f for f in g if f["analysed"]]), "season": s, "files": len(g),
                           "size": sum(f["size"] or 0 for f in g)}
                          for s, g in sorted(groups.items(), key=lambda x: (x[0] is None, x[0] or 0))]
    return out
