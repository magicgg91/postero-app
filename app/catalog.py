"""Titres du serveur multimédia : scan, statut de chaque titre, filtres et tri de la grille."""
import json
import re
import threading
import time
from pathlib import Path

import httpx
from fastapi import HTTPException
from pydantic import BaseModel

from . import analysis, badges, config, cron, db, deps, notify, repose, servers, stats, tags
from .deps import _cache, log
from .errors import UserError
from .i18n import tr
from .importer import INDEX


def _public(cfg: dict | None = None) -> dict:
    """Réglages pour le navigateur, avec l'état du scan (dernier passage, prochain passage automatique)."""
    out = config.public(cfg)
    out["scan"] = {"last": db.meta_get("last_scan"), "auto_error": db.meta_get("auto_scan_error"), "next": _next_scan(out)}
    return out


def _due_at(cfg: dict, last: float | None) -> float | None:
    """Heure du scan automatique qui suit le dernier : planning cron s'il y en a un, sinon toutes les N heures ;
    None si le scan automatique est coupé."""
    base = time.time() if last is None else last  # jamais scanné : 0, le scan est dû tout de suite
    if cfg.get("scan_cron"):
        try:
            return cron.next_after(cfg["scan_cron"], base)
        except ValueError:
            return None
    every = cfg["scan_every"]
    return base + every * 3600 if every else None


def _next_scan(cfg: dict | None = None) -> float | None:
    """Prochain scan automatique (jamais avant maintenant), ou None si le scan automatique est coupé."""
    at = _due_at(cfg or config.load(), db.meta_get("last_scan"))
    return None if at is None else max(at, time.time())


def _why(e: Exception) -> str:
    """Cause d'un échec de connexion, en quelques mots."""
    if isinstance(e, httpx.HTTPStatusError):
        code = e.response.status_code
        if code in (401, 403):
            return tr("clé refusée ({code})", code=code)
        if code == 404:
            return tr("adresse introuvable (404)")
        return tr("erreur {code} du serveur", code=code)
    if isinstance(e, httpx.TimeoutException):
        return tr("pas de réponse")
    if isinstance(e, httpx.ConnectError):
        return tr("serveur injoignable")
    if isinstance(e, httpx.InvalidURL | httpx.UnsupportedProtocol):
        return tr("adresse invalide")
    msg = str(e) or type(e).__name__
    if "non renseignée" in msg or " not set" in msg:  # le service est déjà nommé à côté (message déjà traduit)
        return tr("URL non renseignée") if "URL" in msg.split()[:2] else tr("clé non renseignée")
    if "refusée" in msg or " rejected" in msg:
        return tr("clé refusée")
    return msg


def _quality(it: dict) -> list[str]:
    """Badges de qualité d'un film, d'après ses flux dans Emby : 4K, HDR, DV (Dolby Vision), ATMOS."""
    if it.get("Type") != "Movie":
        return []
    out = set()
    for st in it.get("MediaStreams") or []:
        kind = (st.get("Type") or "").lower()
        text = " ".join(str(st.get(k) or "") for k in (
            "DisplayTitle", "Title", "VideoRange", "VideoRangeType", "ExtendedVideoType", "ExtendedVideoSubType",
            "ExtendedVideoSubTypeDescription", "Profile", "Codec")).lower()
        if kind == "video":
            if (st.get("Width") or 0) >= 3800 or (st.get("Height") or 0) >= 2100 or re.search(r"\b(4k|2160p|uhd)\b", text):
                out.add("4K")
            if re.search(r"dolby ?vision|\bdovi\b", text):
                out.add("DV")
            if re.search(r"\bhdr|\bhlg\b", text):
                out.add("HDR")
        elif kind == "audio" and "atmos" in text:
            out.add("ATMOS")
    return [q for q in ("4K", "HDR", "DV", "ATMOS") if q in out]


def _row(it: dict, library: str) -> dict:
    pi = it.get("ProviderIds") or {}
    tmdb = next((v for k, v in pi.items() if k.lower() == "tmdb"), None)
    tvdb = next((v for k, v in pi.items() if k.lower() == "tvdb"), None)
    is_season = it["Type"] == "Season"
    parent = (it.get("SeriesId") if is_season else None) or it.get("ParentId") or ""
    return {
        "id": str(it["Id"]),
        "type": it["Type"],
        "name": it.get("Name") or "",
        "original": it.get("OriginalTitle") or "",
        "year": it.get("ProductionYear"),
        "path": it.get("Path") or "",
        "tmdb": int(tmdb) if str(tmdb or "").isdigit() else None,
        "tvdb": int(tvdb) if str(tvdb or "").isdigit() else None,
        "parent_id": str(parent),
        "idx": it.get("IndexNumber"),
        "library": library,
        "series_name": it.get("SeriesName") or it.get("Name") or "",
        "has_primary": 1 if (it.get("ImageTags") or {}).get("Primary") else 0,
        "ptag": str((it.get("ImageTags") or {}).get("Primary") or ""),  # change quand l'affiche change
        "added": it.get("DateCreated") or "",
        "genres": "|".join(g for g in it.get("Genres") or [] if isinstance(g, str)),
        "rating": round(float(it["CommunityRating"]), 1) if isinstance(it.get("CommunityRating"), int | float) else None,
        "quality": ",".join(_quality(it)),
        "qkey": it.get("_qkey") or "",  # Plex : signature des fichiers du film, pour sa qualité complète
        # Fiche technique lue dans les flux (films) : statistiques sans analyse des fichiers
        "tech": json.dumps(analysis.from_streams(it["MediaStreams"])) if it["Type"] == "Movie" and it.get("MediaStreams") else "",
    }


def _full_quality(it: dict, cfg: dict | None = None) -> dict:
    """Plex : le scan ne lit que la liste (4K seulement). HDR, Dolby Vision et Atmos sont lus dans la fiche du film
    quand il le faut (titre ouvert, lot avec badges), une fois, puis gardés tant que ses fichiers ne changent pas."""
    cfg = cfg or config.load()
    if deps.item_server_kind(it["id"], cfg) != "plex" or it.get("type") != "Movie" or not it.get("qkey") \
            or it.get("qdone") == it["qkey"]:
        return it
    try:
        srv, rid = deps.server_for(it["id"], cfg)
        q = ",".join(_quality({"Type": "Movie", "MediaStreams": srv.streams_of(rid)}))
    except (httpx.HTTPError, ValueError, AttributeError):
        return it  # serveur injoignable : la qualité de la liste reste, relue à la prochaine ouverture
    db.set_quality(it["id"], q, it["qkey"])
    return {**it, "quality": q, "qdone": it["qkey"]}


SCAN_LOCK = threading.Lock()
# Types de titres dont Postero sait poser l'affiche, dans l'ordre des filtres. Tout le reste (médiathèques, leurs noms,
# leur contenu, les types présents) vient d'Emby à chaque scan.
TYPES = ("Movie", "Series", "Season", "BoxSet")


def _read_libraries(emby) -> list[dict]:
    """Médiathèques d'Emby et leur type (movies, tvshows, boxsets, playlists…), gardés pour Réglages > Emby :
    lus à chaque scan et dès le test de la connexion, avant tout scan."""
    libs = emby.libraries()
    if not isinstance(libs, list):
        raise UserError(tr("Réponse inattendue {de} pour les médiathèques", de=config.server_de(),
                           name=config.server_name()))
    db.meta_set("libraries", [lib.get("Name", "") for lib in libs])
    db.meta_set("library_kinds", {lib.get("Name", ""): (lib.get("CollectionType") or "").lower() for lib in libs})
    # Dossiers de chaque médiathèque : rapprochés des dossiers de Radarr et Sonarr à l'ajout d'un titre
    db.meta_set("library_paths", {lib.get("Name", ""): [str(x) for x in lib.get("Locations") or []] for lib in libs})
    try:
        sid = emby.server_id()
    except Exception:  # noqa: BLE001 : seulement pour un lien de la fiche, jamais un échec du scan
        sid = None
    if sid:
        db.meta_set("server_id", sid)
    return libs


def _keys(r: dict) -> list[tuple]:
    """Clés de rapprochement d'un titre entre deux serveurs, de la plus sûre à la moins sûre."""
    t = r["type"]
    out = []
    if t in ("Movie", "Series"):
        if r.get("tmdb"):
            out.append(("tmdb", t, r["tmdb"]))
        if r.get("tvdb"):
            out.append(("tvdb", t, r["tvdb"]))
    if t in ("Movie", "Series", "BoxSet") and r.get("name"):
        out.append(("name", t, r["name"].casefold(), r.get("year") if t != "BoxSet" else None))
    return out


def _scan_extras(rows: dict[str, dict]) -> None:
    """Lit chaque serveur ajouté et rapproche ses titres de ceux déjà lus : un titre déjà connu n'est pas doublé
    (rapprochement gardé : son affiche sera posée là aussi) ; un titre que ce serveur est seul à avoir est ajouté
    (« server-2_<identifiant> »). Un serveur injoignable ne fait pas échouer le scan : ses titres d'avant restent."""
    scans = db.meta_get("server_scans") or {}
    names, kinds = list(db.meta_get("libraries") or []), dict(db.meta_get("library_kinds") or {})
    sids = db.meta_get("server_ids") or {}
    for inst in servers.extras():
        sid = inst["id"]
        if not (inst["url"] and inst["key"]):
            continue
        try:
            found = _read_server(inst, names, kinds, sids)
        except Exception as e:  # noqa: BLE001 : ce serveur seulement ; ses titres d'avant restent
            log.warning("Scan de %s : %s", inst["name"], e)
            pre = sid + "_"
            for r in db.all_items():
                if r["id"].startswith(pre):
                    rows.setdefault(r["id"], {**r, "tmdb": r.get("tmdb_emby", r["tmdb"])})
            scans[sid] = {**scans.get(sid, {}), "error": _why(e), "at": time.time()}
            continue
        pairs, mine = _match_server(sid, found, rows)
        db.mirrors_set(sid, pairs)
        scans[sid] = {"at": time.time(), "count": mine, "error": None}
    db.meta_set("server_scans", scans)
    db.meta_set("server_ids", sids)
    db.meta_set("libraries", names)
    db.meta_set("library_kinds", kinds)


def _read_server(inst: dict, names: list, kinds: dict, sids: dict) -> dict[str, dict]:
    """Titres d'un serveur ajouté, par identifiant ; ses médiathèques s'ajoutent à la liste (names, kinds)."""
    srv = deps.make_server(inst["id"])
    libs = srv.libraries()
    if not isinstance(libs, list):
        raise UserError(tr("Réponse inattendue {de} pour les médiathèques", de=inst["name"], name=inst["name"]))
    found: dict[str, dict] = {}
    for lib in libs:
        name, parent = lib.get("Name", ""), lib.get("ItemId") or lib.get("Id")
        if name not in kinds:
            names.append(name)
            kinds[name] = (lib.get("CollectionType") or "").lower()
        if parent:
            for it in srv.items(",".join(TYPES), parent_id=parent, streams=True):
                found.setdefault(str(it["Id"]), _row(it, name))
    try:
        sids[inst["id"]] = srv.server_id()
    except Exception:  # noqa: BLE001 : seulement pour le lien de la fiche
        pass
    return found


def _match_server(sid: str, found: dict[str, dict], rows: dict[str, dict]) -> tuple[list[tuple[str, str]], int]:
    """Rapproche les titres d'un serveur ajouté de ceux déjà lus ; rend les rapprochements et le nombre de titres."""
    index: dict[tuple, str] = {}
    for r in rows.values():
        for k in _keys(r):
            index.setdefault(k, r["id"])
    pairs: list[tuple[str, str]] = []
    taken: set[str] = set()  # titres déjà rapprochés d'un titre de ce serveur (un doublon sur ce serveur reste à part)
    series: dict[str, str] = {}  # série de ce serveur → titre retenu
    mine = 0

    def place(rid: str, r: dict, cid: str | None, extra: dict) -> str:
        if cid is None or cid in taken:
            cid = servers.item_id(sid, rid)
            rows[cid] = {**r, "id": cid, **extra}
        else:
            pairs.append((cid, rid))
            taken.add(cid)
        return cid

    for rid, r in found.items():
        if r["type"] == "Season":
            continue
        cid = place(rid, r, next((index[k] for k in _keys(r) if k in index), None), {})
        if r["type"] == "Series":
            series[rid] = cid
        mine += r["type"] in ("Movie", "Series")
    seasons = {(r["parent_id"], r["idx"]): r["id"] for r in rows.values() if r["type"] == "Season"}
    for rid, r in found.items():
        if r["type"] != "Season":
            continue
        parent = series.get(r["parent_id"], servers.item_id(sid, r["parent_id"]))
        place(rid, r, seasons.get((parent, r["idx"])) if r["idx"] is not None else None, {"parent_id": parent})
    return pairs, mine


def _dedupe(rows: dict[str, dict]) -> None:
    """Un dossier, un titre : Emby peut renvoyer deux entrées pour un même dossier dans une médiathèque (une série vide
    à côté de la vraie, « La casa de papel » chez Guillaume, alors que son interface n'en montre qu'une). On garde
    celle qui a des saisons, puis des fichiers analysés, puis une affiche, puis la plus récente ; ses doublons et leurs
    saisons sont retirés."""
    groups: dict[tuple, list[dict]] = {}
    for r in rows.values():
        if r["type"] in ("Movie", "Series") and r["path"]:
            groups.setdefault((r["library"], r["type"], r["path"].rstrip("/\\")), []).append(r)
    dups = [g for g in groups.values() if len(g) > 1]
    if not dups:
        return
    seasons: dict[str, int] = {}
    for r in rows.values():
        if r["type"] == "Season":
            seasons[r["parent_id"]] = seasons.get(r["parent_id"], 0) + 1
    files = db.files_by_item()
    for g in dups:
        g.sort(key=lambda r: (seasons.get(r["id"], 0), len(files.get(r["id"], [])), r["has_primary"],
                              int(r["id"]) if r["id"].isdigit() else 0), reverse=True)
        for r in g[1:]:
            log.info("Scan : %s (%s) en double dans « %s », entrée %s gardée", r["name"], r["id"], r["library"], g[0]["id"])
            del rows[r["id"]]
            for sid in [k for k, s in rows.items() if s["type"] == "Season" and s["parent_id"] == r["id"]]:
                del rows[sid]


def _scan(auto: bool = False):
    """Relit les bibliothèques d'Emby. Chaque scan, réussi ou non, est noté (durée, titres ajoutés et retirés)."""
    t0 = time.time()
    try:
        emby = deps.make_emby()
        rows: dict[str, dict] = {}
        names: list[str] = []  # médiathèques d'Emby, dans son ordre
        kinds: dict[str, str] = {}  # leur type dans Emby (movies, tvshows, boxsets, playlists…)
        boxsets = None  # médiathèque des collections d'Emby
        # Chaque médiathèque est interrogée sur tous les types connus : son contenu dit ce qu'elle est.
        # Celles qui n'en ont aucun (vidéos perso, listes de lecture, musique…) sont signalées « non gérées ».
        for lib in _read_libraries(emby):
            name, parent = lib.get("Name", ""), lib.get("ItemId") or lib.get("Id")
            names.append(name)
            kinds[name] = (lib.get("CollectionType") or "").lower()
            if (lib.get("CollectionType") or "").lower() == "boxsets":
                boxsets = name
            if not parent:
                continue
            for it in emby.items(",".join(TYPES), parent_id=parent, streams=True):
                rows.setdefault(str(it["Id"]), _row(it, name))
        # Collections (sagas) : toujours dans la médiathèque des collections d'Emby, même vues dans une autre.
        for r in rows.values():
            if r["type"] == "BoxSet" and boxsets:
                r["library"] = boxsets
        _dedupe(rows)
        _scan_extras(rows)  # serveurs ajoutés : titres rapprochés, ou ajoutés s'ils sont seuls à les avoir
        before = {i["id"] for i in db.all_items()}
        db.replace_items(list(rows.values()))
    except Exception as e:
        db.add_scan(t0, time.time() - t0, None, None, None, str(e) or type(e).__name__, auto)
        raise
    db.add_scan(t0, time.time() - t0, len(rows), len(rows.keys() - before), len(before - rows.keys()), None, auto)
    db.meta_set("last_scan", time.time())
    counts = {}
    for r in rows.values():
        counts[r["type"]] = counts.get(r["type"], 0) + 1
    new = [{**rows[i], "display": _display(rows[i])} for i in rows.keys() - before] if before else []
    new.sort(key=lambda r: r["display"].casefold())
    try:
        redo = badges.after_scan(config.load())
    except Exception:  # le scan est fait : les badges à refaire seront revus au prochain
        log.exception("Badges à refaire")
        redo = []
    try:
        replaced = repose.after_scan(config.load(), emby)
    except Exception:  # le scan est fait : les affiches remplacées seront revues au prochain
        log.exception("Affiches à reposer")
        replaced = []
    tags.start()  # Radarr et Sonarr : titres, tags et tags de plateforme relus en tâche de fond
    try:
        stats.snapshot()  # historique des statistiques : un relevé par jour, refait par l'analyse des fichiers
    except Exception:
        log.exception("Relevé des statistiques")
    analysis.start()  # analyse des fichiers (option des Réglages) en tâche de fond
    return {"total": len(rows), "counts": counts, "new": new, "badges_new": redo, "repose_new": replaced}


class AutoScan:
    """Scan automatique d'Emby toutes les N heures (Réglages, désactivé par défaut). Vérifie chaque minute
    si le dernier scan, automatique ou manuel, est assez ancien ; une erreur est gardée pour les Réglages."""

    def __init__(self):
        self.stop = threading.Event()
        self.thread: threading.Thread | None = None

    def start(self) -> None:
        if self.thread and self.thread.is_alive():
            return
        self.stop.clear()
        self.thread = threading.Thread(target=self._loop, name="postero-auto-scan", daemon=True)
        self.thread.start()

    def due(self, now: float | None = None) -> bool:
        last = max(db.meta_get("last_scan") or 0, db.meta_get("auto_scan_try") or 0)
        at = _due_at(config.load(), last)
        return at is not None and (now or time.time()) >= at

    def run_once(self) -> bool:
        """Lance le scan s'il est dû ; True si un scan a eu lieu."""
        if not self.due() or not SCAN_LOCK.acquire(blocking=False):
            return False
        try:
            r = _scan(auto=True)
            db.meta_set("auto_scan_error", None)
            cfg = config.load()  # pas de notification pour une médiathèque coupée
            notify.new_titles(cfg, [n for n in r["new"] if n["library"] not in set(cfg.get("skip_libraries") or [])])
            notify.badges_redo(cfg, r["badges_new"])
            notify.repose(cfg, r["repose_new"])
            return True
        except Exception as e:  # Emby injoignable, clé refusée… : on réessaiera au prochain passage
            msg = str(e) or type(e).__name__
            if not db.meta_get("auto_scan_error"):  # une seule notification jusqu'au prochain scan réussi
                title = tr("scan automatique {de} raté", de=config.server_de(), name=config.server_name())
                notify.error(config.load(), title, msg)
            db.meta_set("auto_scan_error", {"at": time.time(), "message": msg})
            db.meta_set("auto_scan_try", time.time())  # pas de nouvel essai avant la prochaine échéance
            log.warning("Scan automatique d'Emby impossible : %s", e)
            return False
        finally:
            SCAN_LOCK.release()

    def _loop(self) -> None:
        db.ACTOR.set("scan")  # journal : ce que lance le scan automatique est noté « scan auto »
        while not self.stop.wait(60):
            try:
                self.run_once()
            except Exception:  # la boucle ne doit jamais s'arrêter
                log.exception("Scan automatique")


AUTO = AutoScan()


def _by_id(skipped: bool = False):
    """Titres connus, sans ceux des dossiers exclus (variable EXCLUDE_DIRS et réglages) ni des médiathèques
    coupées dans Réglages > Emby (skipped=True les garde) : appliqué à la lecture, un changement de règle
    prend effet tout de suite, sans nouveau scan."""
    cfg = config.load()
    rules = config.exclude_rules(cfg)
    skip = set() if skipped else set(cfg.get("skip_libraries") or [])
    return {i["id"]: i for i in db.all_items()
            if i["library"] not in skip and not (rules and config.excluded(i["path"], rules))}


def poster_version(rows: list[dict]) -> None:
    """Ajoute pv à chaque titre : version de son affiche (étiquette d'image du serveur, dernière affiche posée par
    Postero). L'interface la met dans l'adresse de l'affiche, gardée alors une semaine par le navigateur ; elle change
    au scan qui suit un changement fait sur le serveur, et à chaque affiche posée ou annulée dans Postero."""
    marks = db.poster_marks([r["id"] for r in rows])
    for r in rows:
        tag, mark = r.get("ptag") or "", marks.get(r["id"], "")
        r["pv"] = f"{tag}.{mark}" if tag or mark else ""


def _display(it: dict) -> str:
    if it["type"] == "Season":
        return f"{it['series_name']} — {it['name']}"
    return it["name"]


def _status(it, by_id, applied, decided):
    series = by_id.get(it.get("parent_id") or "") if it["type"] == "Season" else None
    matches = INDEX.match(it, series)
    if decided.get(it["id"]) == "ignored":
        s = "ignored"
    elif it["id"] in applied:
        s = "done"
    elif matches:
        s = "redhead"
    else:
        s = "todo"
    return s, matches


def _keep(s: str, want: str) -> bool:
    """Le statut s passe-t-il le filtre want ? « À traiter » comprend les titres qui ont une affiche importée."""
    return want == "all" or s == want or (want == "todo" and s == "redhead")


NEW_DAYS = 7  # un titre apparu au scan depuis moins de 7 jours est « nouveau »
SORTS = ("alpha", "added", "year", "year_asc", "size", "excess")


def _no_tmdb(it: dict) -> bool:
    """Film, série ou collection sans numéro TMDB (Emby ne l'a pas, et aucun n'a été choisi dans la fiche)."""
    return it["type"] != "Season" and not it.get("tmdb")


def _is_new(it: dict) -> bool:
    return (it.get("first_seen") or 0) > time.time() - NEW_DAYS * 86400


def _year(it: dict, by_id: dict):
    y = it.get("year")
    if not y and it["type"] == "Season":  # une saison sans année prend celle de sa série
        y = (by_id.get(it.get("parent_id") or "") or {}).get("year")
    return y


def _sorted(items: list[dict], sort: str, by_id: dict, sizes: dict | None = None) -> list[dict]:
    """Ordre de la grille. La base rend l'ordre alphabétique ; les autres tris sont stables (à égalité, alphabétique).
    size : les plus gros d'abord (sizes : taille par titre ; une saison prend celle de sa série), sans taille à la fin ;
    excess : de même avec l'excédent sur la taille attendue (sizes : excédent par titre)."""
    if sort in ("size", "excess"):
        sz = lambda it: (sizes or {}).get(it["parent_id"] if it["type"] == "Season" else it["id"]) or 0  # noqa: E731
        return sorted(items, key=sz, reverse=True)
    if sort == "added":  # ajout récent d'abord (date d'ajout dans Emby)
        return sorted(items, key=lambda it: it.get("added") or "", reverse=True)
    if sort == "year":  # année récente d'abord, titres sans année à la fin
        return sorted(items, key=lambda it: (_year(it, by_id) is not None, _year(it, by_id) or 0), reverse=True)
    if sort == "year_asc":
        return sorted(items, key=lambda it: (_year(it, by_id) is None, _year(it, by_id) or 0))
    return items


class Filters(BaseModel):
    """Filtres de la Médiathèque (refonte du 22 décembre 2026). Les filtres se cumulent (ET) ; dans un même filtre,
    plusieurs valeurs cochées passent si l'une d'elles passe, ou, avec « Exclure », si aucune ne passe."""
    type: str = ""
    library: list[str] = []  # médiathèques d'Emby (vide : toutes)
    q: str = ""
    status: list[str] = []  # état de l'affiche : todo, redhead, done, ignored (vide : tous)
    xstatus: bool = False  # exclure ces états
    tags: list[str] = []  # avec l'un de ces tags Radarr / Sonarr (tags.NONE : aucun tag)
    notags: list[str] = []  # sans aucun de ces tags
    xtag: bool = False  # ancien « Exclure » : repris dans notags (_filters)
    missing: bool = False  # sans affiche dans Emby
    new: bool = False  # apparus depuis NEW_DAYS jours
    badges: bool = False  # badges de qualité à refaire
    notmdb: bool = False  # sans correspondance TMDB (ni dans Emby, ni choisie dans la fiche)
    repose: bool = False  # affiche de Postero remplacée depuis par le serveur
    # Fichier (analyse des fichiers, ou flux lus par le scan pour les films) : stats.FILE_KEYS
    res: list[str] = []
    hdr: list[str] = []
    vcodec: list[str] = []
    acodec: list[str] = []
    version: list[str] = []
    lang: list[str] = []
    sub: list[str] = []
    gb: list[str] = []  # taille par tranche (stats.GB)
    year: list[str] = []  # décennie (« old » : avant 1970, « none » : sans année)
    genre: list[str] = []
    note: list[str] = []  # note du public : 8, 7, 6 (et plus), lt6, none
    plat: list[str] = []  # plateformes de streaming (« none » : aucune)
    fit: list[str] = []  # taille attendue : over (trop gros), ok (dans la cible)
    score: list[str] = []  # niveau du score de qualité : 5 (81 à 100) à 1 (0 à 20)
    reco: list[str] = []  # type de recommandation : quality, space, languages, data, series (« none » : aucune)
    sort: str = "alpha"

    def file_on(self) -> bool:
        return any(getattr(self, k) for k in FILE_KEYS)


STATUSES = ("todo", "redhead", "done", "ignored")
FILE_KEYS = ("res", "hdr", "vcodec", "acodec", "version", "lang", "sub", "gb", "year", "genre", "note", "plat", "fit", "score", "reco")
# Filtres Fichier qui ont aussi la valeur « ? » : inconnue (fichier non analysé, taille inconnue), comme « Inconnu »
# dans les Statistiques
UNKNOWN_KEYS = ("res", "hdr", "vcodec", "acodec", "version", "gb")


def file_fails(it: dict, f: Filters, file_idx: dict | None) -> list[str]:
    """Filtres Fichier que le titre ne passe pas. Un titre sans fiche technique (collection, fichier non lu) ne passe
    aucun filtre Fichier ; une saison suit sa série."""
    keys = [k for k in FILE_KEYS if getattr(f, k)]
    if not keys:
        return []
    t = (file_idx or {}).get(it["parent_id"] if it["type"] == "Season" else it["id"])
    if t is None:
        return keys
    out = []
    for k in keys:
        v, want = t.get(k), set(getattr(f, k))
        hit = (not v and "?" in want and k in UNKNOWN_KEYS) or (bool(v) and (bool(v & want) if isinstance(v, set) else v in want))
        if not hit:
            out.append(k)
    return out


def status_list(values: list[str]) -> list[str]:
    """Paramètre status de l'adresse : une ou plusieurs valeurs (« todo,done » ou status répété) ; « all » : tous."""
    out = [v for x in values for v in x.split(",") if v in STATUSES]
    return list(dict.fromkeys(out))


def _status_ok(s: str, f: Filters) -> bool:
    if not f.status:
        return True
    hit = any(_keep(s, w) for w in f.status)
    return not hit if f.xstatus else hit


def _tag_ok(it: dict, f: Filters, tag_idx: dict | None, none: str) -> bool:
    """Tags : seuls les titres connus de Radarr ou Sonarr passent un filtre de tag (une saison suit sa série)."""
    if not (f.tags or f.notags):
        return True
    a = (tag_idx or {}).get(it["parent_id"] if it["type"] == "Season" else it["id"])
    if a is None:
        return False
    def has(t: str) -> bool:
        return (not a["tags"]) if t == none else t in a["tags"]
    return (not f.tags or any(has(t) for t in f.tags)) and not any(has(t) for t in f.notags)


def _walk(by_id: dict, f: Filters, keep_id: str | None = None, redo: dict | None = None,
          replaced: dict | None = None, tag_idx: dict | None = None, none: str = "", file_idx: dict | None = None,
          sizes: dict | None = None):
    """Parcourt les titres dans l'ordre de la grille et donne, pour chacun qui passe le type et la recherche :
    (titre, statut, affiches importées, passe la bibliothèque, passe les cases et les tags, passe le statut).
    keep_id : ce titre passe toujours (fiche ouverte dont le statut a changé). redo : films aux badges à refaire
    (badges.state), lus ici si la case est cochée. replaced : titres « À reposer » (repose.state), de même.
    tag_idx : tags.index, si un filtre de tag est demandé (none : la valeur « aucun tag »). file_idx : stats.file_index,
    si un filtre Fichier est demandé."""
    applied, decided = db.applied_item_ids(), db.decisions()
    if f.badges and redo is None:
        redo = badges.state(by_id)
    if f.repose and replaced is None:
        replaced = repose.state(by_id)
    qn = f.q.lower().strip()
    libs = set(f.library)
    for it in _sorted(list(by_id.values()), f.sort if f.sort in SORTS else "alpha", by_id, sizes):
        keep = it["id"] == keep_id
        if not keep and f.type and it["type"] != f.type:
            continue
        if not keep and qn and qn not in _display(it).lower() and qn not in (it["original"] or "").lower():
            continue
        s, matches = _status(it, by_id, applied, decided)
        lib_ok = keep or not libs or it["library"] in libs
        flags_ok = keep or ((not f.missing or not it["has_primary"]) and (not f.new or _is_new(it))
                            and (not f.badges or it["id"] in redo) and (not f.notmdb or _no_tmdb(it))
                            and (not f.repose or it["id"] in replaced) and _tag_ok(it, f, tag_idx, none)
                            and not file_fails(it, f, file_idx))
        yield it, s, matches, lib_ok, flags_ok, keep or _status_ok(s, f)


def _season_badges(page: list[dict], by_id: dict):
    """Pour chaque série de la page : ses saisons et celles qui restent à traiter (badge de la vignette), et ses
    épisodes présents sur ceux sortis d'après Sonarr (eps, barre de la vignette, choix B du 27 décembre 2026)."""
    series = {it["id"]: it for it in page if it["type"] == "Series"}
    if not series:
        return
    health = db.meta_get("arr_health") or {}
    for iid, a in tags.index(series).items():
        svc, aid = a["all"][0][0], a["all"][0][1]
        x = ((health.get(svc) or {}).get("items") or {}).get(str(aid)) or {}
        if int(x.get("aired") or 0) > 0:
            series[iid]["eps"] = [int(x.get("have") or 0), int(x["aired"])]
    applied, decided = db.applied_item_ids(), db.decisions()
    for it in series.values():
        it["seasons"], it["seasons_todo"] = 0, 0
    for s in by_id.values():
        if s["type"] == "Season" and s["parent_id"] in series:
            it = series[s["parent_id"]]
            it["seasons"] += 1
            it["seasons_todo"] += _keep(_status(s, by_id, applied, decided)[0], "todo")


def _libraries(by_id: dict) -> dict:
    """Médiathèques d'Emby (ordre d'Emby) avec les types qu'elles contiennent, et types présents. Les médiathèques
    non gérées ou coupées n'y sont pas : elles sont listées dans Réglages > Emby (/api/emby/libraries)."""
    kinds: dict[str, set] = {}
    for it in by_id.values():
        kinds.setdefault(it["library"], set()).add(it["type"])
    order = db.meta_get("libraries") or []
    names = [n for n in order if n in kinds] + sorted((n for n in kinds if n not in order), key=str.casefold)
    present = set().union(*kinds.values()) if kinds else set()
    return {"libraries": names, "lib_types": {n: [t for t in TYPES if t in kinds[n]] for n in names},
            "types": [t for t in TYPES if t in present and t != "Season"]}


VIDEO_KINDS = ("movies", "tvshows", "boxsets", "mixed", "")  # types d'Emby qui peuvent contenir films ou séries


def _collection_query(name: str) -> str:
    """« Dune - Saga », « Alien Collection » : TMDB cherche mieux sans le mot « collection » ou « saga »."""
    q = re.sub(r"(?i)[\s:–—-]*\b(collection|saga|la saga|trilogie|trilogy|anthologie)\b[\s:–—-]*", " ", name).strip()
    return q or name


def _import_path(rel: str) -> Path:
    root = Path(config.load()["import_dir"]).resolve()
    p = (root / rel).resolve()
    try:
        p.relative_to(root)
    except ValueError:
        raise UserError(tr("Chemin d'import invalide")) from None
    if not p.is_file():
        raise UserError(tr("Fichier d'import introuvable"))
    return p


def _forget_imports() -> None:
    """Un fichier d'import remplacé sous le même nom ne doit pas resservir l'ancienne image gardée en mémoire."""
    for k in [k for k in _cache if k.startswith("import:")]:
        del _cache[k]


def _known_item(item_id: str) -> dict:
    it = _by_id().get(item_id)
    if not it:
        raise HTTPException(404, tr("Titre inconnu"))
    return it
