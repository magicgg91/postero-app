"""Accès Claude (MCP) : serveur MCP intégré, sur /mcp (transport HTTP « streamable », réponses JSON, sans état).

Les mêmes fonctions que l'onglet Activité (activity.py), plus la Médiathèque en lecture. Accès par un jeton créé
dans Réglages › Accès Claude : gardé haché (SHA-256), montré une seule fois, révocable ; en-tête
« Authorization: Bearer … » ou adresse /mcp/<jeton> (connecteurs de claude.ai, qui n'envoient pas d'en-tête).

Écritures en deux appels : le premier décrit ce qui sera fait (summary, effects) et rend un jeton de confirmation
(10 minutes, usage unique, lié à l'outil et aux arguments) ; le second, mêmes arguments plus confirm, l'applique.
Un jeton « lecture seule » refuse toute écriture. Chaque écriture va au journal, notée « Claude (MCP) »."""
import datetime as dt
import hashlib
import hmac
import json
import secrets
import threading
import time
from collections.abc import Callable

import httpx

from . import activity, catalog, config, db, stats, tags
from .changelog import VERSION
from .errors import UserError
from .i18n import tr

KEY = "mcp_token"
PROTOCOLS = ("2025-06-18", "2025-03-26", "2024-11-05")
CONFIRM_TTL = 600
_LOCK = threading.Lock()
_PENDING: dict[str, tuple[str, str, float]] = {}  # jeton de confirmation -> (outil, arguments, échéance)


# --- jeton d'accès ----------------------------------------------------------------------------------------------
def _hash(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def status() -> dict:
    """Pour les Réglages : jamais le jeton ni son empreinte, seulement ses 4 derniers caractères."""
    t = db.meta_get(KEY)
    if not t:
        return {"set": False}
    return {"set": True, "hint": t["hint"], "write": t["write"], "created": t["created"], "used": t.get("used")}


def create(write: bool) -> str:
    """Nouveau jeton (remplace l'ancien) : rendu une seule fois, gardé haché."""
    raw = "pst_" + secrets.token_urlsafe(32)
    db.meta_set(KEY, {"hash": _hash(raw), "hint": raw[-4:], "write": bool(write), "created": time.time(), "used": None})
    with _LOCK:
        _PENDING.clear()
    return raw


def set_write(write: bool) -> None:
    t = db.meta_get(KEY)
    if not t:
        raise UserError(tr("Aucun jeton : créez-en un d'abord"))
    db.meta_set(KEY, {**t, "write": bool(write)})


def revoke() -> None:
    db.meta_set(KEY, None)
    with _LOCK:
        _PENDING.clear()


def check(raw: str) -> dict | None:
    """Le jeton enregistré si raw est le bon (comparaison à temps constant), sinon None."""
    t = db.meta_get(KEY)
    if not t or not raw or not hmac.compare_digest(t["hash"], _hash(raw)):
        return None
    if not t.get("used") or time.time() - t["used"] > 60:  # dernière utilisation, à la minute près
        db.meta_set(KEY, {**t, "used": time.time()})
    return t


# --- outils -------------------------------------------------------------------------------------------------------
class ArgError(ValueError):
    pass


S = {"type": "string"}
N = {"type": "integer"}
B = {"type": "boolean"}
SERVICE = {"type": "string", "description": "Instance de Radarr ou de Sonarr : radarr, sonarr, sonarr-2… (voir stack_health)"}
QUEUE_ID = {"type": "string", "description": "id d'un élément de get_queue (radarr:501, t:<hash>…)"}
WINDOW = {"offset": {**N, "description": "Début de la fenêtre (0 par défaut)"},
          "limit": {**N, "description": "Taille de la fenêtre (50 par défaut, 200 au plus)"}}


def _window(items: list, a: dict, **extra) -> dict:
    off = max(0, int(a.get("offset") or 0))
    lim = max(1, min(200, int(a.get("limit") or 50)))
    page = items[off:off + lim]
    return {"items": page, "total": extra.pop("total", None) or len(items), "returned": len(page), "offset": off,
            "truncated": off + len(page) < len(items), **extra}


# Fiche technique d'un titre dans get_library : valeurs dominantes de ses fichiers (analyse), ou celles du serveur
# multimédia (films, sans analyse) ; langs : MULTI, VF ou VO ; level : niveau du score (1 à 5).
LIB_FILTERS = ("res", "hdr", "vcodec", "acodec", "langs", "level", "reco")
LIB_SORTS = {"title": lambda i, r: (i["name"].lower(), i.get("year") or 0),
             "score": lambda i, r: (r.get("score") is None, r.get("score") or 0, i["name"].lower()),
             "-score": lambda i, r: (r.get("score") is None, -(r.get("score") or 0), i["name"].lower()),
             "size": lambda i, r: (-(r.get("size") or 0), i["name"].lower())}


def _library(a: dict) -> dict:
    q = " ".join(str(a.get("query") or "").lower().split())
    kind = {"film": "Movie", "serie": "Series"}.get(a.get("type") or "")
    by_id = catalog._by_id()
    info = {r["id"]: r for r in stats.titles()}
    want = {k: {str(v).casefold() for v in (a[k] if isinstance(a[k], list) else [a[k]])}
            for k in LIB_FILTERS if a.get(k) not in (None, "", [])}

    def keep(i: dict) -> bool:
        r = info.get(i["id"]) or {}
        for k, vs in want.items():
            have = set(r.get(k) or []) if k == "reco" else {r.get(k)}
            if not {str(h).casefold() for h in have if h} & vs:
                return False
        return True

    rows = [i for i in by_id.values() if i["type"] in ("Movie", "Series") and (not kind or i["type"] == kind)
            and (not q or q in i["name"].lower() or q in (i.get("original") or "").lower()) and keep(i)]
    rows.sort(key=lambda i: LIB_SORTS[a.get("sort") or "title"](i, info.get(i["id"]) or {}))
    out = _window(rows, a)
    links = tags.index({i["id"]: i for i in out["items"]})

    def row(i: dict) -> dict:
        r = info.get(i["id"]) or {}
        return {"id": i["id"], "title": i["name"], "year": i.get("year"), "type": "film" if i["type"] == "Movie" else "serie",
                "tmdb": i.get("tmdb"), "tvdb": i.get("tvdb"), "library": i["library"], "quality": i.get("quality") or "",
                **{k: r.get(k) for k in ("res", "hdr", "vcodec", "acodec", "langs", "size", "files", "score")},
                "level": int(r["level"]) if r.get("level", "none") != "none" else None, "reco": r.get("reco") or [],
                "arr": [{"service": s, "arr_id": n} for s, n, _t in (links.get(i["id"]) or {}).get("all", [])]}
    out["items"] = [row(i) for i in out["items"]]
    if want:
        out["filters"] = {k: sorted(v) for k, v in want.items()}
    return out


def _title(a: dict) -> dict:
    """Fiche d'un titre : résumé technique de ses fichiers, chaque saison, les fichiers d'un film (ou d'une saison
    demandée), score de qualité détaillé et recommandations (textes dans la langue de Postero)."""
    it = catalog._by_id().get(str(a["id"]))
    if not it or it["type"] not in ("Movie", "Series"):
        raise UserError(tr("Titre introuvable (id de get_library)"))
    cfg = config.load()
    m = stats.media_files(it, cfg) or {}
    summary = m.get("summary") or {}
    series = it["type"] == "Series"
    files = m.get("files") or []
    if series:  # une série : ses saisons ; les épisodes d'une saison avec season
        files = [f for f in files if f["season"] == a["season"]] if a.get("season") is not None else []
    keys = ("res", "hdr", "vcodec", "acodec", "version", "langs", "subs", "size", "duration", "bitrate", "count")
    fit = {"too_large_files": summary["over"], "excess": summary["excess"]} if summary.get("judged") else {}
    links = tags.index({it["id"]: it}).get(it["id"]) or {}
    return {"id": it["id"], "title": it["name"], "year": it.get("year"), "type": "serie" if series else "film",
            "library": it["library"], "tmdb": it.get("tmdb"), "tvdb": it.get("tvdb"),
            "analysed_files": m.get("analysed", 0), "from_server": bool(summary.get("from_server")),
            "summary": {k: summary[k] for k in keys if k in summary} | fit,
            "seasons": [{k: s.get(k) for k in ("season", "files", "size", "res", "hdr", "vcodec", "acodec", "version", "langs", "subs")}
                        for s in m.get("seasons") or []],
            "files": [{k: f.get(k) for k in ("path", "size", "season", "episode", "res", "hdr", "vcodec", "acodec", "langs", "subs",
                                             "duration", "bitrate", "fit", "target", "error")} for f in files],
            "score": stats.title_score(it, cfg), "tags": links.get("tags", []),
            "arr": [{"service": s, "arr_id": n} for s, n, _t in links.get("all", [])]}


def _stats(a: dict) -> dict:
    kind = {"film": "Movie", "serie": "Series"}.get(a.get("type") or "", "all")
    o = stats.overview(kind, "count" if a.get("by") == "count" else "size")
    rows = [r for r in stats.titles() if kind == "all" or r["type"] == kind]
    return {"type": a.get("type") or "tout", "by": o["by"], "titles": o["titles"], "size": o["size"], "files": o["files"],
            "analysed_titles": o["analysed"], "analysis_enabled": o["analysis_enabled"],
            "rings": {k: [{"value": x["key"], o["by"]: x["value"], "pct": round(x["pct"] * 100, 1)} for x in v]
                      for k, v in o["rings"].items() if v},
            "score": stats.score_summary(rows, config.load())}


def _calendar(a: dict) -> dict:
    start = a.get("start") or dt.date.today().isoformat()
    end = a.get("end") or (dt.date.fromisoformat(start) + dt.timedelta(days=7)).isoformat()
    r = activity.calendar(start, end)
    return _window(r["items"], a, degraded=r["degraded"], start=start, end=end)


def _queue_title(qid: str) -> str:
    for it in activity.queue()["items"]:
        if it["id"] == qid:
            return f"{it['title']} ({it['by']})"
    raise UserError(tr("Téléchargement introuvable (déjà terminé ?)"))


def _seed_preview(a: dict) -> tuple[str, list[str]]:
    lims = [x for x in activity.seed().get("limits") or [] if x.get("editable")]
    cur = next((x for x in lims if x["client"] == a.get("client")), lims[0] if len(lims) == 1 and not a.get("client") else None)
    if not cur:
        raise UserError(tr("Client de téléchargement à préciser : {list}", list=", ".join(x["client"] for x in lims) or "—"))
    new = {"ratio": a.get("ratio"), "idle": a.get("idle_minutes")}
    fx = [f"ratio : {cur.get('ratio') if cur.get('ratio') is not None else 'sans limite'} → "
          f"{new['ratio'] if new['ratio'] is not None else 'sans limite'}",
          f"inactivité : {cur.get('idle') if cur.get('idle') is not None else 'sans limite'} → "
          f"{str(new['idle']) + ' min' if new['idle'] is not None else 'sans limite'}"]
    return f"Changer les limites de partage de {cur['name']}", fx


def _req_title(rid: int) -> str:
    for r in activity.requests()["items"]:
        if int(r["id"]) == int(rid):
            return f"{r['title']}" + (f" ({r['year']})" if r.get("year") else "") + (f", par {r['by']}" if r.get("by") else "")
    raise UserError(tr("Demande introuvable"))


def _add_preview(a: dict) -> tuple[str, list[str]]:
    found = activity.lookup(a["service"], f"{'tmdb' if activity._arr(a['service']).kind == 'radarr' else 'tvdb'}:{int(a['ref'])}")["items"]
    if not found:
        raise UserError(tr("Titre introuvable"))
    t = found[0]
    if t.get("arr_id"):
        raise UserError(tr("{title} est déjà dans {name}", title=t["title"], name=a["service"]))
    return (f"Ajouter {t['title']}" + (f" ({t['year']})" if t.get("year") else "") + f" à {a['service']}",
            [f"dossier : {a['root_folder']}", f"profil de qualité : {a['quality_profile_id']}",
             "suivi" if a.get("monitored", True) else "non suivi",
             "recherche lancée tout de suite" if a.get("search", True) else "pas de recherche pour l'instant"])


def _import_preview(a: dict) -> tuple[str, list[str]]:
    c = activity.import_candidates(a["queue_id"])
    known = {f["path"] for f in c["files"]}
    fx = []
    for f in a["files"]:
        if f.get("path") not in known:
            raise UserError(tr("Fichier inconnu"))
        fx.append(f"{f['path']} → " + (f"épisodes {f.get('episode_ids')}" if f.get("episode_ids") else f"titre {f.get('arr_id') or 'détecté'}"))
    return f"Importer {len(a['files'])} fichier(s) de {c['title']}", fx


def _search_preview(a: dict) -> tuple[str, list[str]]:
    if a.get("arr_id"):
        what = f"le titre {a['arr_id']}" + (f", {len(a['episode_ids'])} épisode(s)" if a.get("episode_ids") else "")
    else:
        what = "tous les manquants"
    return f"Chercher {what} sur {a.get('service') or 'toutes les instances de Radarr et Sonarr'}", ["requêtes aux indexeurs, téléchargement de ce qui est trouvé"]


TOOLS: dict[str, dict] = {}


def tool(name: str, desc: str, props: dict | None = None, required: tuple = (), write: bool = False,
         destructive: bool = False, preview: Callable | None = None):
    def deco(fn):
        TOOLS[name] = {"fn": fn, "desc": desc, "props": props or {}, "required": required, "write": write,
                       "destructive": destructive, "preview": preview}
        return fn
    return deco


# Lecture
tool("stack_health", "Services connectés (versions, réponse), alertes de Radarr, Sonarr et Prowlarr, disques. "
     "Donne aussi les identifiants d'instance (radarr, sonarr, sonarr-2…) attendus par les autres outils.")(lambda a: activity.health())
tool("get_queue", "File de téléchargement : Radarr et Sonarr réunis avec les clients (Transmission, qBittorrent, ruTorrent, SABnzbd, NZBGet ; "
     "états downloading, queued, paused, blocked, failed, importing, seeding, done), espace libre de chaque client.", {**WINDOW})(
    lambda a: (lambda r: _window(r["items"], a, clients=r["clients"], degraded=r["degraded"]))(activity.queue()))
tool("get_history", "Derniers événements : récupérés, importés, en échec.", {"limit": {**N, "description": "1 à 100 (20 par défaut)"}})(
    lambda a: activity.history(max(1, min(100, int(a.get("limit") or 20)))))
tool("get_seeding", "Limites de partage de chaque client de téléchargement (editable : réglable par set_seed_limits ; "
     "pas celles de ruTorrent ; aucune pour SABnzbd et NZBGet) et nombre d'indexeurs privés.")(lambda a: activity.seed())
tool("get_calendar", "Sorties suivies entre deux dates (AAAA-MM-JJ, 62 jours au plus ; par défaut les 7 prochains jours).",
     {"start": S, "end": S, **WINDOW})(_calendar)
tool("get_wanted", "Suivis sans fichier : un film par ligne, les épisodes d'une série réunis sur sa ligne (episodes, "
     "episode_ids). kind : all, movie, series ; upcoming : true pour ceux pas encore sortis (par défaut, les sortis).",
     {"kind": {"type": "string", "enum": ["all", "movie", "series"]}, "upcoming": {"type": "boolean"}, **WINDOW})(
    lambda a: (lambda r: _window(r["items"], a, total=r["total"], counts=r["counts"], degraded=r["degraded"]))(
        activity.missing(a.get("kind") or "all", "upcoming" if a.get("upcoming") else "aired", per=0)))
tool("get_requests", "Demandes de Seerr (en attente, acceptées, disponibles…).", {**WINDOW})(
    lambda a: (lambda r: _window(r["items"], a, degraded=r["degraded"]))(activity.requests()))
tool("get_indexers", "Indexeurs de Prowlarr : privé ou public, actif, en pause après des échecs.")(lambda a: activity.indexers())
tool("get_blocklist", "Sorties en liste noire de Radarr et Sonarr.", {**WINDOW})(
    lambda a: (lambda r: _window(r["items"], a, degraded=r["degraded"]))(activity.blocklist()))
FILTER = {"type": ["string", "integer", "array"], "items": {"type": ["string", "integer"]}}
tool("get_library", "Médiathèque de Postero (films et séries du serveur multimédia) : id, année, TMDB, TVDB, fiche technique "
     "(res, hdr, vcodec, acodec, langs : MULTI, VF ou VO ; size en octets ; files : fichiers analysés), score de qualité "
     "(0 à 100, level 1 à 5), types de recommandation (reco) et les instances de Radarr ou Sonarr qui ont le titre "
     "(service, arr_id). Filtres facultatifs, une valeur ou une liste : res (4K, 1080p, 720p, SD), hdr, vcodec, acodec, "
     "langs, level, reco (quality, space, languages, data, series). Détail d'un titre : get_title.",
     {"query": {**S, "description": "Texte cherché dans le titre"}, "type": {"type": "string", "enum": ["film", "serie"]},
      **{k: FILTER for k in LIB_FILTERS}, "sort": {"type": "string", "enum": list(LIB_SORTS)}, **WINDOW})(_library)
tool("get_title", "Fiche d'un titre de la médiathèque (id de get_library) : résumé technique de ses fichiers (résolution, "
     "HDR, codecs, langues audio et sous-titres, taille, durée en secondes, débit), chaque saison d'une série (season : "
     "ses épisodes), les fichiers d'un film, le score de qualité détaillé (parts : points et maximum) et ses recommandations.",
     {"id": S, "season": {**N, "description": "Série : les épisodes de cette saison"}}, ("id",))(_title)
tool("get_stats", "Statistiques de la médiathèque : répartition par médiathèque, résolution, HDR, codecs, langues, taille, "
     "taille attendue, décennie, note, plateforme et niveau de score (en taille ou en nombre), et résumé du score "
     "(moyenne, films, séries, plus bas, plus hauts, titres à améliorer par type).",
     {"type": {"type": "string", "enum": ["film", "serie"]}, "by": {"type": "string", "enum": ["size", "count"]}})(_stats)
tool("lookup_media", "Cherche un titre à ajouter dans Radarr (films) ou Sonarr (séries) ; arr_id renseigné : déjà présent. "
     "Rend aussi les dossiers et profils de qualité possibles pour add_media.", {"service": SERVICE, "term": S}, ("service", "term"))(
    lambda a: activity.lookup(a["service"], a["term"]))
tool("get_releases", "Recherche interactive : sorties proposées par les indexeurs pour un film (arr_id), un épisode "
     "(episode_id) ou une saison (arr_id + season). Peut prendre une minute.",
     {"service": SERVICE, "arr_id": N, "episode_id": N, "season": N, **WINDOW}, ("service",))(
    lambda a: (lambda r: _window(r["items"], a, total=r["total"]))(activity.releases(a["service"], a.get("arr_id"), a.get("episode_id"), a.get("season"))))
tool("diagnose", "Pourquoi un titre n'est pas là ou pas lisible : suivi, fichier, file, échecs, alertes du service.",
     {"service": SERVICE, "arr_id": N}, ("service", "arr_id"))(lambda a: activity.diagnose(a["service"], a["arr_id"]))
tool("get_import_candidates", "Fichiers d'un import bloqué et ce que le service y reconnaît (titre, épisodes possibles), "
     "avant manual_import.", {"queue_id": QUEUE_ID}, ("queue_id",))(lambda a: activity.import_candidates(a["queue_id"]))
tool("test_indexer", "Teste un indexeur de Prowlarr (une requête de Prowlarr à l'indexeur).", {"indexer_id": N}, ("indexer_id",))(
    lambda a: activity.test_indexer(a["indexer_id"]))

# Écriture (deux appels)
tool("pause_downloads", "Met en pause (ou reprend, resume) un téléchargement d'un client (Transmission, qBittorrent, "
     "ruTorrent, SABnzbd, NZBGet) ; sans queue_id, tous ceux de tous les clients.",
     {"queue_id": QUEUE_ID, "resume": B}, write=True,
     preview=lambda a: ((("Reprendre " if a.get("resume") else "Mettre en pause ") + (_queue_title(a["queue_id"]) if a.get("queue_id") else "tous les téléchargements")), []))(
    lambda a: activity.pause(a.get("queue_id"), bool(a.get("resume"))))
tool("remove_queue_item", "Retire un téléchargement, fichiers téléchargés compris ; blocklist : la sortie passe en liste "
     "noire et le service en cherche une autre.", {"queue_id": QUEUE_ID, "blocklist": B}, ("queue_id",), write=True, destructive=True,
     preview=lambda a: (f"Retirer {_queue_title(a['queue_id'])} de la file",
                        ["fichiers téléchargés effacés, médiathèque non touchée"] + (["sortie mise en liste noire, une autre sera cherchée"] if a.get("blocklist") else [])))(
    lambda a: activity.remove(a["queue_id"], bool(a.get("blocklist"))))
tool("clean_queue", "Retire les téléchargements en échec (liste noire, autre sortie cherchée) et les torrents terminés "
     "que personne ne suit plus.", write=True, destructive=True,
     preview=lambda a: ("Nettoyer la file", [f"{p['title']} ({p['by']}) : {'échec' if p['state'] == 'failed' else 'partage terminé'}"
                                             for p in activity.clean_plan()] or ["rien à nettoyer"]))(lambda a: activity.clean())
tool("set_seed_limits", "Limites de partage d'un client (Transmission ou qBittorrent) : ratio (0,1 à 100) et minutes sans "
     "envoi (1 à 525600) ; null : sans limite. Les deux sont remplacés. client : facultatif s'il n'y en a qu'un.",
     {"ratio": {"type": ["number", "null"]}, "idle_minutes": {"type": ["integer", "null"]},
      "client": {"type": "string", "enum": ["transmission", "qbittorrent"]}},
     ("ratio", "idle_minutes"), write=True, preview=_seed_preview)(lambda a: activity.set_seed(a["ratio"], a["idle_minutes"], a.get("client") or ""))
tool("trigger_search", "Lance une recherche : un titre (arr_id), des épisodes (episode_ids) ; sans arr_id, tous les manquants "
     "(d'une instance, ou de toutes).", {"service": SERVICE, "arr_id": N, "episode_ids": {"type": "array", "items": N}},
     write=True, preview=_search_preview)(lambda a: activity.search(a.get("service"), a.get("arr_id"), a.get("episode_ids")))
tool("respond_to_request", "Accepte, refuse ou supprime une demande de Seerr.",
     {"request_id": N, "action": {"type": "string", "enum": ["approve", "decline", "delete"]}}, ("request_id", "action"), write=True,
     destructive=True, preview=lambda a: ({"approve": "Accepter", "decline": "Refuser", "delete": "Supprimer"}[a["action"]]
                                          + f" la demande : {_req_title(a['request_id'])}", []))(
    lambda a: activity.answer(a["request_id"], a["action"]))
tool("remove_blocklist_item", "Retire une sortie de la liste noire (id de get_blocklist).", {"blocklist_id": S}, ("blocklist_id",),
     write=True, preview=lambda a: (f"Retirer {a['blocklist_id']} de la liste noire", ["cette sortie pourra être récupérée à nouveau"]))(
    lambda a: activity.unblock(a["blocklist_id"]))
tool("add_media", "Ajoute un film (ref : numéro TMDB, Radarr) ou une série (ref : numéro TVDB, Sonarr). Dossier et profil : "
     "parmi ceux de lookup_media.", {"service": SERVICE, "ref": N, "root_folder": S, "quality_profile_id": N, "monitored": B, "search": B},
     ("service", "ref", "root_folder", "quality_profile_id"), write=True, preview=_add_preview)(
    lambda a: activity.add(a["service"], a["ref"], a["root_folder"], a["quality_profile_id"], a.get("monitored", True), a.get("search", True)))
tool("grab_release", "Récupère une sortie de get_releases (guid, indexer_id) : elle part au client de téléchargement.",
     {"service": SERVICE, "guid": S, "indexer_id": N, "title": S}, ("service", "guid", "indexer_id"), write=True,
     preview=lambda a: (f"Télécharger {a.get('title') or a['guid']}", [f"par {a['service']}, indexeur {a['indexer_id']}"]))(
    lambda a: activity.grab(a["service"], a["guid"], a["indexer_id"], a.get("title") or ""))
tool("set_monitoring", "Suit ou ne suit plus un titre de Radarr ou Sonarr.", {"service": SERVICE, "arr_id": N, "monitored": B},
     ("service", "arr_id", "monitored"), write=True,
     preview=lambda a: ((f"Suivre {a['service']} {a['arr_id']}" if a["monitored"] else f"Ne plus suivre {a['service']} {a['arr_id']}"), []))(
    lambda a: activity.monitor(a["service"], a["arr_id"], a["monitored"]))
tool("manual_import", "Importe les fichiers d'un import bloqué (voir get_import_candidates) : chemin, et pour une série les "
     "episode_ids. Qualité et langues : celles lues par le service.",
     {"queue_id": QUEUE_ID, "files": {"type": "array", "items": {"type": "object", "properties": {"path": S, "arr_id": N, "episode_ids": {"type": "array", "items": N}},
                                                             "required": ["path"], "additionalProperties": False}}},
     ("queue_id", "files"), write=True, preview=_import_preview)(lambda a: activity.manual_import(a["queue_id"], a["files"]))


def _schema(t: dict, write: bool) -> dict:
    props = dict(t["props"])
    if write:
        props["confirm"] = {"type": "string", "description": "Jeton rendu par le premier appel : applique l'écriture"}
        props["dry_run"] = {"type": "boolean", "description": "Décrire seulement, sans jeton de confirmation"}
    return {"type": "object", "properties": props, "required": list(t["required"]), "additionalProperties": False}


def tools_list() -> list[dict]:
    return [{"name": n, "description": t["desc"] + (" Écriture en deux appels (voir confirm)." if t["write"] else ""),
             "inputSchema": _schema(t, t["write"]),
             "annotations": {"readOnlyHint": not t["write"], "destructiveHint": t["destructive"], "openWorldHint": False}}
            for n, t in TOOLS.items()]


_PY = {"string": str, "boolean": bool, "number": (int, float), "array": list, "object": dict, "null": type(None)}


def _ok(v, spec: dict) -> bool:
    types = spec.get("type")
    types = types if isinstance(types, list) else [types]
    for ty in types:
        if ty == "integer" and isinstance(v, int) and not isinstance(v, bool):
            return True
        if ty in _PY and isinstance(v, _PY[ty]) and not (ty == "number" and isinstance(v, bool)):
            if ty == "array" and "items" in spec:
                return all(_ok(x, spec["items"]) for x in v)
            if ty == "object" and "properties" in spec:
                return set(v) <= set(spec["properties"]) and all(k in v for k in spec.get("required", ())) \
                    and all(_ok(v[k], spec["properties"][k]) for k in v)
            return "enum" not in spec or v in spec["enum"]
    return False


def _args(name: str, t: dict, a) -> dict:
    if not isinstance(a, dict):
        raise ArgError("arguments : un objet attendu")
    sch = _schema(t, t["write"])
    extra = set(a) - set(sch["properties"])
    if extra:
        raise ArgError(f"argument(s) inconnu(s) pour {name} : {', '.join(sorted(extra))} ; acceptés : "
                       + (", ".join(sch["properties"]) or "aucun"))
    miss = [k for k in sch["required"] if k not in a]
    if miss:
        raise ArgError(f"argument(s) manquant(s) pour {name} : {', '.join(miss)}")
    for k, v in a.items():
        if not _ok(v, sch["properties"][k]):
            raise ArgError(f"{k} : valeur invalide ({json.dumps(sch['properties'][k], ensure_ascii=False)})")
    return a


def call(name: str, a, can_write: bool) -> dict:
    """Résultat d'un outil (objet JSON) ; UserError ou ArgError : erreur montrée à Claude."""
    t = TOOLS.get(name)
    if not t:
        raise ArgError(f"outil inconnu : {name}")
    a = _args(name, t, a or {})
    if not t["write"]:
        return t["fn"](a)
    if not can_write:
        raise UserError("Jeton en lecture seule : écritures refusées. Pour les permettre : Réglages › Accès Claude (MCP) "
                        "› « Lecture et actions » (réglage mcp_token.write).")
    token = a.pop("confirm", None)
    dry = bool(a.pop("dry_run", False))
    key = json.dumps(a, sort_keys=True, ensure_ascii=False)
    now = time.time()
    if token:
        with _LOCK:
            for k in [k for k, v in _PENDING.items() if v[2] < now]:
                del _PENDING[k]
            p = _PENDING.pop(token, None)
        if not p or p[0] != name or p[1] != key:
            raise UserError("Jeton de confirmation inconnu, expiré ou pour d'autres arguments : refaites le premier appel.")
        return {"applied": True, "result": t["fn"](a)}
    summary, effects = t["preview"](a) if t["preview"] else (name, [])
    out = {"applied": False, "summary": summary, "effects": effects}
    if not dry:
        token = secrets.token_urlsafe(12)
        with _LOCK:
            _PENDING[token] = (name, key, now + CONFIRM_TTL)
        out["confirm"] = token
        out["next"] = "Montrez summary et effects à la personne ; avec son accord, rappelez l'outil avec les mêmes arguments et confirm."
    return out


INSTRUCTIONS = (
    "Postero : médiathèque auto-hébergée (Emby, Jellyfin ou Plex) avec Radarr, Sonarr, Prowlarr, Seerr et un ou plusieurs "
    "clients de téléchargement (Transmission, qBittorrent, ruTorrent, SABnzbd, NZBGet).\n"
    "Lecture : stack_health d'abord (services, alertes, identifiants d'instance radarr, sonarr, sonarr-2…). get_library cherche "
    "et filtre la médiathèque (fiche technique, score de qualité) et donne, par titre, les instances qui l'ont (service, "
    "arr_id) ; get_title détaille un titre (fichiers, saisons, score, recommandations) ; get_stats donne les répartitions. diagnose répond à « pourquoi ce titre "
    "n'est pas là ». Les listes sont des fenêtres : items, total, returned, offset, truncated ; total compte toute la liste. "
    "degraded nomme les services qui n'ont pas répondu : une liste courte peut être une panne.\n"
    "Écriture en deux appels : le premier décrit (summary, effects) et rend confirm ; montrez-le à la personne et, avec son "
    "accord, rappelez avec les mêmes arguments et confirm. applied dit lequel des deux vient d'avoir lieu. Les écritures "
    "prennent un service et un id, jamais un titre. Chaque écriture va au journal de Postero."
)


def _rpc_error(mid, code: int, msg: str) -> dict:
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": msg}}


def handle(msg, entry: dict) -> dict | None:
    """Un message JSON-RPC ; None pour une notification (réponse 202 sans corps)."""
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or not isinstance(msg.get("method"), str):
        return _rpc_error(msg.get("id") if isinstance(msg, dict) else None, -32600, "Requête JSON-RPC invalide")
    mid, method, params = msg.get("id"), msg["method"], msg.get("params") or {}
    if "id" not in msg:
        return None
    if method == "initialize":
        want = params.get("protocolVersion") if isinstance(params, dict) else None
        return {"jsonrpc": "2.0", "id": mid, "result": {
            "protocolVersion": want if want in PROTOCOLS else PROTOCOLS[0],
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "postero", "title": "Postero", "version": str(VERSION)},
            "instructions": INSTRUCTIONS}}
    if method == "ping":
        return {"jsonrpc": "2.0", "id": mid, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": mid, "result": {"tools": tools_list()}}
    if method == "tools/call":
        if not isinstance(params, dict) or not isinstance(params.get("name"), str):
            return _rpc_error(mid, -32602, "params.name attendu")
        if params["name"] not in TOOLS:
            return _rpc_error(mid, -32602, f"outil inconnu : {params['name']}")
        try:
            data, err = call(params["name"], params.get("arguments"), bool(entry.get("write"))), False
        except (UserError, ArgError) as e:
            data, err = {"error": str(e)}, True
        except (httpx.HTTPError, ValueError) as e:
            data, err = {"error": catalog._why(e)}, True
        return {"jsonrpc": "2.0", "id": mid, "result": {
            "content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False, default=str)}],
            "structuredContent": data, "isError": err}}
    return _rpc_error(mid, -32601, f"Méthode inconnue : {method}")
