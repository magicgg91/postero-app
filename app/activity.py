"""Activité (reprise d'arr-mcp, décisions de Guillaume du 22 décembre 2026) : file de téléchargement, historique,
partage, calendrier, manquants, demandes Seerr, santé, liste noire, indexeurs, ajout d'un titre, choix d'une sortie,
suivi, diagnostic et import manuel guidé.

Une couche par service (arr.py, transmission.py, qbittorrent.py, rutorrent.py, sabnzbd.py, nzbget.py) ; ce module les réunit pour l'interface et pour le serveur MCP
(mcp.py), qui appellent les mêmes fonctions. Un service qui ne répond pas n'empêche pas les autres : il est nommé
dans « degraded ». Chaque écriture est notée au journal (sans clé ni mot de passe)."""
import datetime as dt
import logging
import re
import threading
import time
import unicodedata

import httpx

from . import arrivals, config, conns, db, deps, discover, journal
from .catalog import _by_id, _why
from .errors import UserError
from .i18n import tr

EVENTS = {"grabbed": "grabbed", "downloadFolderImported": "imported", "movieFileImported": "imported",
          "episodeFileImported": "imported", "downloadFailed": "failed", "importFailed": "failed",
          "downloadIgnored": "ignored", "movieFileDeleted": "deleted", "episodeFileDeleted": "deleted",
          "movieFileRenamed": "renamed", "episodeFileRenamed": "renamed", "movieFolderImported": "imported"}
_TITLES: dict[tuple[str, int], dict] = {}  # titres des demandes Seerr, gardés en mémoire
_LOCK = threading.Lock()
log = logging.getLogger(__name__)


# --- outils ---------------------------------------------------------------------------------------------------
def _cfg(cfg: dict | None) -> dict:
    return cfg or config.load()


def _fail(degraded: list, name: str, e: Exception) -> None:
    degraded.append({"service": name, "detail": str(e) if isinstance(e, UserError) else _why(e)})


def _instances(cfg: dict, kind: str | None = None) -> list[dict]:
    return [i for i in conns.instances(cfg) if not kind or i["kind"] == kind]


def _arr(iid: str, cfg: dict | None = None):
    cfg = _cfg(cfg)
    if not any(i["id"] == iid for i in conns.instances(cfg)):
        raise UserError(tr("Connexion introuvable"))
    return deps.make_arr(iid, cfg)


# Clients de téléchargement : même interface (ping, torrents, stop, start, remove, limits, set_limits, free_space)
CLIENTS = {"transmission": "Transmission", "qbittorrent": "qBittorrent", "rutorrent": "ruTorrent",
           "sabnzbd": "SABnzbd", "nzbget": "NZBGet"}
NZB = ("sabnzbd", "nzbget")  # clients newsgroup (demande du 25 décembre 2026) : pas de partage


def _clients(cfg: dict) -> list[str]:
    """Clients de téléchargement renseignés, dans l'ordre de CLIENTS."""
    return [k for k in CLIENTS if cfg.get(k + "_url")]


def _client(cid: str, cfg: dict):
    if cid not in CLIENTS or not cfg.get(cid + "_url"):
        raise UserError(tr("{name} n'est pas configuré", name=CLIENTS.get(cid, cid)))
    return deps.make_client(cid, cfg)


def _has(cfg: dict, svc: str) -> bool:
    if svc in CLIENTS:
        return bool(cfg.get(svc + "_url"))
    return bool(cfg.get(svc + "_url") and cfg.get(svc + "_key"))


def _norm(name: str) -> str:
    """Nom comparable : sans casse, accents, ponctuation ni espaces (« Spider-Man: No Way Home » → « spidermannowayhome »)."""
    name = name.replace("%", " percent ").replace("&", " and ")  # « 100% Wolf » : « 100.Percent.Wolf »
    return re.sub(r"[^0-9a-z]", "", unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().casefold())


def _index() -> dict:
    """Titres de la Médiathèque par numéro TMDB (films) et TVDB (séries), et par nom (et année pour un film) pour
    les téléchargements que seul le client connaît (en partage) : affiche et fiche dans Postero."""
    out: dict = {}
    for i in _by_id().values():
        # Nom affiché et titre original : le serveur affiche souvent le titre français (« Piège de cristal »), le nom
        # du téléchargement porte le titre original (« Die.Hard.1988 ») ; retour du 26 décembre 2026.
        names = [n for n in dict.fromkeys([i.get("name"), i.get("original")]) if n]
        if i["type"] == "Movie":
            if i.get("tmdb"):
                out[("tmdb", int(i["tmdb"]))] = i["id"]
            for n in names if i.get("year") else []:
                out.setdefault(("movie", _norm(n), int(i["year"])), i["id"])
        elif i["type"] == "Series":
            if i.get("tvdb"):
                out[("tvdb", int(i["tvdb"]))] = i["id"]
            for n in names:
                out.setdefault(("series", _norm(n)), i["id"])
                if i.get("year"):  # « Doctor Who (2005) » dans le nom du téléchargement
                    out.setdefault(("series", _norm(n) + str(i["year"])), i["id"])
    return out


def _arr_names(cfg: dict) -> dict:
    """Titres de Radarr et de Sonarr (relevés à la synchronisation des tags), mêmes clés que _index : un
    téléchargement en partage dont le titre n'est pas trouvé dans la médiathèque l'est par son service, d'où sa
    fiche (par le numéro TMDB ou TVDB) ou sa fiche minimale et son affiche."""
    kinds = {i["id"]: i["kind"] for i in _instances(cfg)}
    out: dict = {}
    rows = db.arr_media()
    # Titre principal de chaque service d'abord, puis titres originaux et autres titres (« Emergency Declaration »
    # quand Radarr affiche « Défense d'atterrir ») : un autre titre ne prend jamais la place d'un titre principal
    for alt in (False, True):
        for m in rows:
            kind = kinds.get(m["service"])
            if not kind:
                continue
            ref = {"instance": m["service"], "arr_id": int(m["arr_id"]), "tmdb": m.get("tmdb") or None,
                   "tvdb": m.get("tvdb") or None if kind == "sonarr" else None}
            for t in {_norm(n) for n in (m.get("names") or [] if alt else [m.get("title") or ""])} - {""}:
                if kind == "radarr" and m.get("year"):
                    out.setdefault(("movie", t, int(m["year"])), ref)
                elif kind == "sonarr":
                    out.setdefault(("series", t), ref)
                    if m.get("year"):
                        out.setdefault(("series", t + str(m["year"])), ref)
    return out


def _by_name(name: str, idx: dict) -> str | None:
    """Fiche d'un téléchargement d'après son nom : « Alien.Romulus.2024.2160p » (film et année),
    « The.Bear.S03E02.1080p » ou « Doctor.Who.2005.S01 » (série)."""
    return next((idx[k] for k in _name_keys(name) if k in idx), None)


def _name_keys(name: str) -> list[tuple]:
    """Clés possibles d'un nom de téléchargement, de la plus sûre à la moins sûre."""
    m = re.match(r"(.+?)[ ._]+S\d\d(?:E\d\d)?\b", name, re.I)
    if m:
        t = re.sub(r"[ ._(\[]+((?:19|20)\d\d)[ ._)\]]*$", r" \1", m.group(1))
        return [("series", _norm(t)), ("series", _norm(re.sub(r" (?:19|20)\d\d$", "", t)))]
    m = re.match(r"(.+?)[ ._(\[]+((?:19|20)\d\d)(?:[ ._)\]]|$)", name)
    if m:
        y = int(m.group(2))  # l'année du nom diffère parfois d'un an de celle du serveur
        return [("movie", _norm(m.group(1)), y + d) for d in (0, -1, 1)]
    return []


def _link(row: dict, idx: dict) -> dict:
    """Fiche du titre dans la Médiathèque (item) ; sinon, affiche gardée par Radarr ou Sonarr (poster)."""
    key = ("tmdb", row["tmdb"]) if row.get("tmdb") and not row.get("tvdb") else ("tvdb", row.get("tvdb"))
    row["item"] = idx.get(key) if key[1] else None
    row["poster"] = (f"/api/activity/poster/{row['instance']}/{row['arr_id']}"
                     if not row["item"] and row.get("instance") and row.get("arr_id") else "")
    return row


def _media(inst: dict | None, title: str = "") -> str:
    """movie ou series : d'après le service (Radarr, Sonarr), sinon d'après le nom (S01E02)."""
    if inst:
        return "movie" if inst["kind"] == "radarr" else "series"
    return "series" if re.search(r"\bS\d{1,2}(E\d{1,3})?\b", title, re.I) else "movie"


def _secs(left: str) -> int | None:
    """Reste annoncé par Radarr ou Sonarr (« 01:02:03 », « 1.02:03:04 ») en secondes."""
    m = re.fullmatch(r"(?:(\d+)\.)?(\d+):(\d\d):(\d\d)(?:\.\d+)?", left or "")
    if not m:
        return None
    d, h, mi, se = (int(x or 0) for x in m.groups())
    return ((d * 24 + h) * 60 + mi) * 60 + se


def poster(instance: str, arr_id: int, cfg: dict | None = None) -> tuple[bytes, str]:
    return _arr(instance, cfg).poster(int(arr_id))


def services(cfg: dict | None = None) -> dict:
    """Ce qui est connecté, pour les menus : instances de Radarr et Sonarr, Seerr, Prowlarr, clients de
    téléchargement (Transmission, qBittorrent, ruTorrent, SABnzbd, NZBGet)."""
    cfg = _cfg(cfg)
    return {"arr": [{"id": i["id"], "kind": i["kind"], "name": i["name"]} for i in _instances(cfg)],
            "seerr": _has(cfg, "seerr"), "prowlarr": _has(cfg, "prowlarr"),
            "clients": [{"id": k, "name": CLIENTS[k]} for k in _clients(cfg)]}


# --- file ---------------------------------------------------------------------------------------------------------
def _state(q: dict | None, t: dict | None) -> str:
    """downloading, queued, paused, blocked (import bloqué), failed, seeding, done."""
    if q:
        if q["tracked"] == "error" or q["status"] in ("failed", "warning") and q["tracked"] != "warning":
            return "failed"
        if q["state"] in ("importblocked", "importpending", "importfailed") or (q["tracked"] == "warning" and q["progress"] >= 1):
            return "blocked"
        if q["state"] == "importing":
            return "importing"
    if t:
        if t["error"]:
            return "failed"
        if t["status"] == "stopped":
            return "done" if t["finished"] or (t["progress"] >= 1 and not q) else "paused"
        if t["status"] in ("seed", "seed_wait"):
            return "seeding"
        if t["status"] in ("download_wait", "check_wait", "check"):
            return "queued"
        return "downloading"
    if q and q["status"] in ("queued", "delay", "paused"):
        return "paused" if q["status"] == "paused" else "queued"
    return "downloading" if q and q["progress"] < 1 else "blocked" if q else "done"


def _pretty(name: str) -> str:
    """Nom lisible d'un torrent : « Alien.Romulus.2024.2160p.UHD » → « Alien Romulus (2024) »."""
    m = re.match(r"(.+?)[ ._(\[]+((?:19|20)\d\d)(?:[ ._)\]]|$)", name)
    if m and m.group(1).strip(" ._-"):
        return f"{m.group(1).replace('.', ' ').replace('_', ' ').strip(' -')} ({m.group(2)})"
    m = re.match(r"(.+?)[ ._]+(S\d\d(?:E\d\d)?)", name, re.I)
    if m:
        return f"{m.group(1).replace('.', ' ').replace('_', ' ').strip(' -')} {m.group(2).upper()}"
    return name


def queue(cfg: dict | None = None) -> dict:
    """La file : téléchargements suivis par Radarr et Sonarr, réunis avec ceux des clients (Transmission,
    qBittorrent, ruTorrent, SABnzbd, NZBGet) par leur empreinte ou leur identifiant ; les torrents que personne ne suit (déjà importés, en partage)
    suivent."""
    cfg = _cfg(cfg)
    degraded: list = []
    rows: list[dict] = []
    for i in _instances(cfg):
        try:
            for q in deps.make_arr(i["id"], cfg).queue():
                rows.append({"q": q, "inst": i})
        except (ValueError, httpx.HTTPError) as e:
            _fail(degraded, i["name"], e)
    torrents: dict[str, dict] = {}
    clients = []
    for cid in _clients(cfg):
        try:
            c = deps.make_client(cid, cfg)
            for t in c.torrents():
                torrents.setdefault(t["hash"], {**t, "client": cid})
            lim = c.limits()
            clients.append({"id": cid, "name": CLIENTS[cid], "dir": lim["dir"],
                            "free": c.free_space(lim["dir"]) if lim["dir"] else None})
        except (ValueError, httpx.HTTPError) as e:
            _fail(degraded, CLIENTS[cid], e)
    idx, names = _index(), None
    out, seen = [], set()
    # Repli newsgroup (retour du 30 décembre 2026 : épisodes NZBGet sans client dans la file) : sans l'identifiant
    # attendu, le nom du NZB, qui est celui de la sortie
    nzb_names = {_norm_rel(t["name"]): t for t in torrents.values() if t["client"] in NZB and t["name"]}
    for r in rows:
        q, inst = r["q"], r["inst"]
        t = torrents.get(q["download_id"].lower())
        if not t and q.get("protocol") == "usenet" and q["release"]:
            t = nzb_names.get(_norm_rel(q["release"]))
        if t:
            seen.add(t["hash"])
        eta = t["eta"] if t and t["eta"] >= 0 else None
        if eta is None and q["progress"] < 1:
            eta = _secs(q["timeleft"])
        it = {"id": f"{inst['id']}:{q['id']}", "instance": inst["id"], "by": inst["name"], "title": q["title"], "media": _media(inst),
              "release": q["release"], "quality": q["quality"], "size": q["size"],
              "progress": t["progress"] if t else q["progress"], "rate": t["rate"] if t else 0,
              "eta": eta, "timeleft": q["timeleft"], "ratio": t["ratio"] if t else None,
              "hash": t["hash"] if t else q["download_id"].lower(), "client": t["client"] if t else "", "state": _state(q, t),
              "dir": t["dir"] if t else "", "movable": bool(t) and t["client"] in MOVABLE,
              "delayed": not t and q["status"] == "delay",
              "messages": q["messages"] or ([q["error"]] if q["error"] else []) or ([t["error"]] if t and t["error"] else []),
              "arr_id": q["arr_id"], "tmdb": q["tmdb"], "tvdb": q["tvdb"], "download_id": q["download_id"],
              "episode_ids": q["episode_ids"], "tracked": True,
              "added": (t.get("added") if t else 0) or q.get("added") or None, "tags": t.get("tags", []) if t else [],
              "proto": _proto(t["client"] if t else "", q.get("protocol") or "")}
        out.append(_link(it, idx))
    for h, t in torrents.items():
        if h in seen:
            continue
        item = _by_name(t["name"], idx)
        if not item:  # pas dans la médiathèque sous ce nom : Radarr ou Sonarr le connaît peut-être
            names = _arr_names(cfg) if names is None else names
            ref = _by_name(t["name"], names)
        out.append({"id": f"t:{h}", "instance": "", "by": CLIENTS[t["client"]], "client": t["client"], "title": _pretty(t["name"]),
                    "release": t["name"], "media": _media(None, t["name"]), "poster": "",
                    "quality": "", "size": t["size"], "progress": t["progress"], "rate": t["rate"],
                    "eta": t["eta"] if t["eta"] >= 0 else None, "timeleft": "", "ratio": t["ratio"], "hash": h,
                    "state": _state(None, t), "messages": [t["error"]] if t["error"] else [], "arr_id": None,
                    "dir": t["dir"], "movable": t["client"] in MOVABLE,
                    "tmdb": None, "tvdb": None, "item": item, "download_id": "", "episode_ids": [], "tracked": False,
                    "added": t.get("added") or None, "tags": t.get("tags", []), "proto": _proto(t["client"])})
        if not item and ref:
            out[-1] = _link({**out[-1], **ref}, idx)
    order = {"blocked": 0, "failed": 1, "importing": 2, "downloading": 3, "queued": 4, "paused": 5, "seeding": 6, "done": 7}
    out.sort(key=lambda x: (order.get(x["state"], 9), -(x["rate"] or 0), x["title"].lower()))
    return {"items": out, "client": clients[0] if clients else None, "clients": clients, "degraded": degraded,
            "services": services(cfg)}


def _proto(client: str, protocol: str = "") -> str:
    """Torrent ou NZB (maquette du 1er janvier 2027 : une icône par téléchargement, les deux se comportent autrement)."""
    if client:
        return "nzb" if client in NZB else "torrent"
    return {"usenet": "nzb", "torrent": "torrent"}.get(protocol, "")


def _norm_rel(name: str) -> str:
    """Nom de sortie comparable : sans extension .nzb, en minuscules, lettres et chiffres seulement."""
    return re.sub(r"[^a-z0-9]", "", re.sub(r"\.nzb$", "", name.strip().lower()))


def _find(qid: str, cfg: dict, items: list | None = None) -> dict:
    for it in queue(cfg)["items"] if items is None else items:
        if it["id"] == qid:
            return it
    raise UserError(tr("Téléchargement introuvable (déjà terminé ?)"))


def _ref(it: dict) -> dict:
    """De quoi ouvrir la fiche depuis le Journal (retour du 27 décembre 2026 : « repris » ne s'ouvrait pas)."""
    return {k: it[k] for k in ("item", "instance", "arr_id") if it.get(k)}


def pause(qid: str | None = None, resume: bool = False, cfg: dict | None = None, items: list | None = None) -> dict:
    """Met en pause (ou reprend) un téléchargement ; sans identifiant, tous."""
    cfg = _cfg(cfg)
    if not _clients(cfg):
        raise UserError(tr("Aucun client de téléchargement connecté"))
    title, ref = "", {}
    if qid:
        it = _find(qid, cfg, items)
        ref = _ref(it)
        if not it["client"]:
            raise UserError(tr("Ce téléchargement n'est dans aucun client de téléchargement connecté"))
        c = _client(it["client"], cfg)
        (c.start if resume else c.stop)([it["hash"]])
        title = it["title"]
    else:
        for cid in _clients(cfg):
            c = deps.make_client(cid, cfg)
            (c.start if resume else c.stop)(None)
    journal.log("activity", "resume" if resume else "pause", {"title": title or "*", **ref})
    return {"ok": True}


def remove(qid: str, blocklist: bool = False, cfg: dict | None = None, items: list | None = None) -> dict:
    """Retire un téléchargement, fichiers téléchargés compris ; blocklist : la sortie passe en liste noire et le
    service en cherche une autre."""
    cfg = _cfg(cfg)
    it = _find(qid, cfg, items)
    if it["tracked"]:
        deps.make_arr(it["instance"], cfg).queue_remove(int(qid.rsplit(":", 1)[1]), blocklist=blocklist)
    else:
        _client(it["client"], cfg).remove([it["hash"]], delete_data=True)
    journal.log("activity", "remove", {"title": it["title"], "by": it["by"], "blocklist": bool(blocklist), **_ref(it)})
    return {"ok": True, "title": it["title"]}


# Changer le chemin d'un téléchargement (carte du 28 décembre 2026) : les clients qui déplacent eux-mêmes les fichiers.
# ruTorrent (sans greffon), SABnzbd et NZBGet ne le permettent pas (étude dans le dépôt privé).
MOVABLE = ("transmission", "qbittorrent")


def _check_path(path: str) -> str:
    path = (path or "").strip()
    if not re.fullmatch(r"(/|[A-Za-z]:[\\/])[^\x00]*", path) or ".." in re.split(r"[\\/]", path) or len(path) > 1000:
        raise UserError(tr("Chemin invalide : un dossier complet, depuis la racine"))
    return path


def _same_dir(a: str, b: str) -> bool:
    return (a or "").rstrip("/\\") == (b or "").rstrip("/\\")


def move(qid: str, path: str, cfg: dict | None = None, items: list | None = None) -> dict:
    """Déplace les fichiers d'un torrent dans un autre dossier, par son client ; Radarr et Sonarr relisent le chemin
    au client et importent depuis le nouveau dossier."""
    cfg = _cfg(cfg)
    path = _check_path(path)
    it = _find(qid, cfg, items)
    if not it.get("movable"):
        raise UserError(tr("{name} ne sait pas déplacer ce téléchargement", name=it["by"]))
    if _same_dir(path, it.get("dir") or ""):
        return {"ok": True, "title": it["title"], "dir": it["dir"], "done": True}
    done = _move_many(it["client"], [it], path, cfg)
    return {"ok": True, "title": it["title"], "dir": path, "done": done}


def _move_many(cid: str, its: list[dict], path: str, cfg: dict) -> bool:
    """Une seule demande au client pour tous ces torrents (retour du 1er janvier 2027 : une demande par torrent, l'une
    après l'autre, et Transmission, occupé par la première jusqu'à la fin du déplacement, perdait les suivantes). Une
    entrée au Journal par torrent ; si le client déplace encore, la fin est guettée et notée à son tour."""
    entries = {it["hash"]: {"title": it["title"], "by": CLIENTS[cid], "from": it.get("dir") or "", "to": path, **_ref(it)} for it in its}
    # La fenêtre se ferme avant la réponse (retour du 30 décembre 2026) : l'issue, échec compris, va au Journal
    try:
        done = bool(_client(cid, cfg).move(list(entries), path))  # False : le client déplace encore les fichiers
    except httpx.HTTPStatusError as e:
        e.what = its[0]["title"] if len(its) == 1 else ", ".join(it["title"] for it in its)  # noté au Journal par le gestionnaire des refus
        raise
    except (UserError, httpx.HTTPError) as e:
        for entry in entries.values():
            journal.safe("activity", "move", {**entry, "error": str(e) or type(e).__name__})
        raise
    for entry in entries.values():
        journal.log("activity", "move", {**entry, "done": done})
    if not done:
        _watch_move(cid, entries, path, cfg)
    return done


# Fin d'un déplacement (retour du 1er janvier 2027 : « en cours » ne disait pas quand c'était fini) : le client est
# relu de temps en temps ; un torrent dont le dossier est le nouveau, et qui n'est plus en train de bouger, est noté
# « déplacé » au Journal. Transmission ne change le dossier qu'une fois les fichiers arrivés.
MOVE_POLL, MOVE_WATCH = 20.0, 6 * 3600.0


def _watch_move(cid: str, entries: dict, path: str, cfg: dict) -> None:
    left, actor = dict(entries), db.ACTOR.get()

    def run() -> None:
        end = time.monotonic() + MOVE_WATCH
        while left and time.monotonic() < end:
            time.sleep(MOVE_POLL)
            try:
                ts = {t["hash"]: t for t in deps.make_client(cid, cfg).torrents()}
            except (ValueError, httpx.HTTPError):  # occupé à déplacer ou injoignable : plus tard
                continue
            for h in list(left):
                t = ts.get(h)
                if t is None:  # retiré entre-temps
                    left.pop(h)
                elif _same_dir(t.get("dir") or "", path) and t.get("status") != "check":
                    journal.safe("activity", "move", {**left.pop(h), "done": True}, actor=actor)

    threading.Thread(target=run, name="postero-move", daemon=True).start()


# Tags d'un téléchargement (retour du 30 décembre 2026, maquette validée) : la catégorie de NZBGet et de SABnzbd, le
# libellé de ruTorrent (un seul), les tags de qBittorrent et les libellés de Transmission (plusieurs), gérés ensemble.
TAG_RE = re.compile(r"[^\x00-\x1f,]{1,64}")


def tags_info(qid: str, cfg: dict | None = None) -> dict:
    """Ce que la fenêtre « Tags » propose : un seul ou plusieurs, les tags connus du client (avec le dossier final
    d'une catégorie newsgroup) et ceux du téléchargement."""
    cfg = _cfg(cfg)
    it = _find(qid, cfg)
    if not it.get("client"):
        raise UserError(tr("Ce téléchargement n'est plus chez le client"))
    info = _client(it["client"], cfg).tag_info()
    names = {o["name"] for o in info["options"]}
    opts = info["options"] + [{"name": n, "dir": ""} for n in it.get("tags") or [] if n not in names]
    return {"client": CLIENTS[it["client"]], "multi": info["multi"], "options": opts, "none_dir": info.get("none_dir", ""),
            "current": it.get("tags") or [], "title": it["title"]}


def set_tags(qid: str, tags: list[str], cfg: dict | None = None, items: list | None = None) -> dict:
    cfg = _cfg(cfg)
    clean = list(dict.fromkeys(t.strip() for t in tags if t and t.strip()))
    if any(not TAG_RE.fullmatch(t) for t in clean):
        raise UserError(tr("Tag invalide : 64 caractères au plus, sans virgule"))
    it = _find(qid, cfg, items)
    if not it.get("client"):
        raise UserError(tr("Ce téléchargement n'est plus chez le client"))
    c = _client(it["client"], cfg)
    if len(clean) > 1 and not c.tag_info()["multi"]:
        raise UserError(tr("{name} n'accepte qu'un tag par téléchargement", name=CLIENTS[it["client"]]))
    c.set_tags(it["hash"], clean)
    journal.log("activity", "tags", {"title": it["title"], "by": CLIENTS[it["client"]], "from": it.get("tags") or [], "to": clean, **_ref(it)})
    return {"ok": True, "title": it["title"], "tags": clean}


# Plusieurs téléchargements à la fois (maquette du 1er janvier 2027) : la file lue une fois, puis chaque téléchargement
# comme s'il était seul (une entrée au Journal par téléchargement). Ceux que l'action ne concerne pas sont passés :
# déjà en pause, un NZB pour « Changer le chemin », sans client.
BULK = ("pause", "resume", "remove", "move", "tags")


def bulk(action: str, ids: list[str], blocklist: bool = False, path: str = "", add: list[str] | None = None,
         drop: list[str] | None = None, cfg: dict | None = None) -> dict:
    """action : pause, resume, remove (blocklist pour ceux que Radarr ou Sonarr suivent), move (path) ou tags (add
    et drop ; un client à un seul tag prend le premier de add, ou aucun)."""
    if action not in BULK:
        raise UserError(tr("Action inconnue"))
    cfg = _cfg(cfg)
    items = queue(cfg)["items"]
    by_id = {i["id"]: i for i in items}
    chosen = [by_id[q] for q in dict.fromkeys(ids) if q in by_id]
    multi = True
    if action == "tags":
        cids = {i["client"] for i in chosen if i.get("client")}
        if len(cids) > 1:
            raise UserError(tr("Tags : un seul client de téléchargement à la fois"))
        multi = bool(cids) and _client(next(iter(cids)), cfg).tag_info()["multi"]
    done, errors, skipped = 0, [], len(ids) - len(chosen)
    if action == "move":
        path = _check_path(path)
        go = [it for it in chosen if it.get("movable") and not _same_dir(path, it.get("dir") or "")]
        skipped += len(chosen) - len(go)
        for cid in dict.fromkeys(it["client"] for it in go):
            group = [it for it in go if it["client"] == cid]
            try:
                _move_many(cid, group, path, cfg)
                done += len(group)
            except (UserError, httpx.HTTPError) as e:
                if isinstance(e, httpx.HTTPStatusError):
                    for it in group:
                        journal.safe("activity", "move", {"title": it["title"], "by": it["by"], "error": str(e), **_ref(it)})
                errors += [{"title": it["title"], "error": str(e) or type(e).__name__} for it in group]
        return {"ok": not errors, "done": done, "skipped": skipped, "errors": errors}
    for it in chosen:
        st = it["state"]
        if (action in ("pause", "resume") and (not it["client"] or st == "done" or (st == "paused") == (action == "pause"))
                or action == "tags" and not it.get("client")):
            skipped += 1
            continue
        try:
            if action in ("pause", "resume"):
                pause(it["id"], action == "resume", cfg, items)
            elif action == "remove":
                remove(it["id"], blocklist and it["tracked"], cfg, items)
            else:
                cur = it.get("tags") or []
                new = [t for t in cur if t not in (drop or [])] + [t for t in add or [] if t not in cur] if multi else (add or [])[:1]
                set_tags(it["id"], new, cfg, items)
            done += 1
        except (UserError, httpx.HTTPError) as e:
            if isinstance(e, httpx.HTTPStatusError):
                journal.safe("activity", action, {"title": it["title"], "by": it["by"], "error": str(e), **_ref(it)})
            errors.append({"title": it["title"], "error": str(e) or type(e).__name__})
    return {"ok": not errors, "done": done, "skipped": skipped, "errors": errors}


def force(qid: str, cfg: dict | None = None) -> dict:
    """Envoie tout de suite au client un téléchargement temporisé par Radarr ou Sonarr (retour du 27 décembre 2026)."""
    cfg = _cfg(cfg)
    it = _find(qid, cfg)
    if not it.get("delayed"):
        raise UserError(tr("Ce téléchargement n'est pas temporisé"))
    deps.make_arr(it["instance"], cfg).queue_grab(int(qid.rsplit(":", 1)[1]))
    journal.log("activity", "force", {"title": it["title"], "by": it["by"], **_ref(it)})
    return {"ok": True, "title": it["title"]}


def clean_plan(cfg: dict | None = None) -> list[dict]:
    """Ce que « Nettoyer » retirerait : téléchargements en échec (une autre sortie sera cherchée) et torrents
    terminés que personne ne suit plus (partage fini)."""
    return [{"id": it["id"], "title": it["title"], "by": it["by"], "state": it["state"]}
            for it in queue(cfg)["items"] if it["state"] == "failed" or (it["state"] == "done" and not it["tracked"])]


def clean(cfg: dict | None = None) -> dict:
    cfg = _cfg(cfg)
    done, errors = [], []
    for p in clean_plan(cfg):
        try:
            remove(p["id"], blocklist=p["state"] == "failed", cfg=cfg)
            done.append(p["title"])
        except (ValueError, httpx.HTTPError) as e:
            errors.append({"title": p["title"], "detail": str(e) if isinstance(e, UserError) else _why(e)})
    return {"removed": done, "errors": errors}


def history(n: int = 20, cfg: dict | None = None) -> dict:
    """Derniers événements de Radarr et Sonarr réunis : importé, échec, récupéré, supprimé."""
    cfg = _cfg(cfg)
    degraded: list = []
    out = []
    idx = _index()
    for i in _instances(cfg):
        try:
            for h in deps.make_arr(i["id"], cfg).history(n):
                h["event"] = EVENTS.get(h["event"], h["event"])
                out.append(_link({**h, "instance": i["id"], "by": i["name"]}, idx))
        except (ValueError, httpx.HTTPError) as e:
            _fail(degraded, i["name"], e)
    out.sort(key=lambda h: h["date"], reverse=True)
    return {"items": out[:n], "degraded": degraded}


# Journal : ce que Radarr et Sonarr font, seuls ou à la demande (demande du 26 décembre 2026, la tuile
# « Historique récent » de la File retirée). Relevé toutes les 5 minutes ; au premier relevé d'une instance, ses
# 30 derniers jours ; ensuite ce qui suit le dernier événement vu. Une sortie que Postero a déjà notée
# (« Sortie envoyée au téléchargement ») n'est pas notée une seconde fois quand Radarr ou Sonarr la récupère.
JOURNAL_EVERY, JOURNAL_FIRST_DAYS = 300, 30


def _when(iso: str) -> float | None:
    try:
        return dt.datetime.fromisoformat(str(iso).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def journal_sync(cfg: dict | None = None, now: float | None = None) -> int:
    """Note au Journal les nouveaux événements de chaque instance ; rend le nombre d'entrées ajoutées."""
    cfg = _cfg(cfg)
    now = now or time.time()
    seen: dict = db.meta_get("arr_journal") or {}
    grabs = {e["detail"].get("release") for e in db.events(now - 86400) if e["kind"] == "activity" and e["action"] == "grab"}
    rows, idx = [], None
    for i in _instances(cfg):
        last = seen.get(i["id"])
        try:
            hist = deps.make_arr(i["id"], cfg).history(1000 if last is None else 200)
        except (ValueError, httpx.HTTPError):
            continue  # instance injoignable : on reprendra au prochain relevé
        for h in hist:
            ev, ts = EVENTS.get(h["event"]), _when(h["date"])
            if not ev or ts is None or (h["id"] <= last if last is not None else ts < now - JOURNAL_FIRST_DAYS * 86400):
                continue
            if ev == "grabbed" and h["release"] in grabs:
                continue
            idx = idx if idx is not None else _index()
            d = {"event": ev, "title": h["title"], "release": h["release"], "reason": h["reason"], "instance": i["id"], "by": i["name"],
                 "arr_id": h.get("arr_id")}  # fiche minimale depuis le Journal (26 décembre 2026)
            if (item := _link({**h, "instance": i["id"]}, idx)["item"]):
                d["item"] = item
            elif ev == "imported" and ts >= now - 86400:  # pas encore dans la Médiathèque : suivi jusqu'à son arrivée
                try:
                    arrivals.note(i["id"], "movie" if i["kind"] == "radarr" else "series", h.get("arr_id"), h["title"],
                                  h.get("tmdb"), h.get("tvdb"), ts)
                except Exception:  # noqa: BLE001 : le Journal est noté quoi qu'il arrive
                    log.exception("Suivi de l'import de %s", h["title"])
            rows.append((ts, "activity", "arr", i["kind"], d))
        seen[i["id"]] = max([h["id"] for h in hist], default=last or 0)
    rows.sort(key=lambda r: r[0])
    db.add_events_at(rows)
    db.meta_set("arr_journal", seen)
    return len(rows)


def journal_loop(stop: threading.Event) -> None:
    """Chaque minute : titres importés attendus sur le serveur (arrivals.py) ; toutes les 5 minutes : le Journal.
    Premier relevé une minute après le démarrage."""
    last = 0.0
    while not stop.wait(60):
        if time.monotonic() - last >= JOURNAL_EVERY - 1:
            last = time.monotonic()
            try:
                journal_sync()
            except Exception:  # la boucle ne doit jamais s'arrêter
                log.exception("Relevé de l'historique de Radarr et Sonarr")
        try:
            arrivals.check()
        except Exception:  # la boucle ne doit jamais s'arrêter
            log.exception("Titres importés attendus sur le serveur")


def seed(cfg: dict | None = None) -> dict:
    """Partage : limites de chaque client de téléchargement (celles de ruTorrent ne se règlent pas d'ici) et
    indexeurs privés de Prowlarr (ceux qui exigent souvent un ratio)."""
    cfg = _cfg(cfg)
    degraded: list = []
    out: dict = {"limits": [], "private": None}
    for cid in (k for k in _clients(cfg) if k not in NZB):
        try:
            out["limits"].append({"client": cid, "name": CLIENTS[cid], **deps.make_client(cid, cfg).limits()})
        except (ValueError, httpx.HTTPError) as e:
            _fail(degraded, CLIENTS[cid], e)
    if _has(cfg, "prowlarr"):
        try:
            out["private"] = sum(1 for i in deps.make_prowlarr(cfg).indexers() if i["enabled"] and i["privacy"] == "private")
        except (ValueError, httpx.HTTPError) as e:
            _fail(degraded, "Prowlarr", e)
    out["degraded"] = degraded
    return out


def set_seed(ratio: float | None, idle: int | None, client: str = "", cfg: dict | None = None) -> dict:
    """Limites de partage d'un client (Transmission ou qBittorrent) : ratio (0,1 à 100) et minutes d'inactivité
    (1 à 525 600) ; None : sans. client : son identifiant, facultatif quand un seul client les règle."""
    cfg = _cfg(cfg)
    if not client:
        ok = [k for k in _clients(cfg) if k != "rutorrent" and k not in NZB]
        if len(ok) != 1:
            raise UserError(tr("Client de téléchargement à préciser : {list}", list=", ".join(ok) or "—"))
        client = ok[0]
    if client in NZB:
        raise UserError(tr("Pas de partage avec {name}", name=CLIENTS[client]))
    if ratio is not None and not 0.1 <= float(ratio) <= 100:
        raise UserError(tr("Ratio entre 0,1 et 100"))
    if idle is not None and not 1 <= int(idle) <= 525600:
        raise UserError(tr("Durée entre 1 minute et un an"))
    _client(client, cfg).set_limits(ratio, idle)
    journal.log("activity", "seed", {"ratio": ratio, "idle": idle, "client": CLIENTS[client]})
    return seed(cfg)


# --- calendrier et manquants -------------------------------------------------------------------------------------
def calendar(start: str, end: str, cfg: dict | None = None) -> dict:
    """Sorties suivies entre deux dates (62 jours au plus) : épisodes, films en salle, en numérique, en disque."""
    cfg = _cfg(cfg)
    try:
        a, b = dt.date.fromisoformat(start), dt.date.fromisoformat(end)
    except ValueError:
        raise UserError(tr("Date invalide")) from None
    if b < a or (b - a).days > 62:
        raise UserError(tr("Période de 62 jours au plus"))
    degraded: list = []
    out = []
    idx = _index()
    for i in _instances(cfg):
        try:
            for r in deps.make_arr(i["id"], cfg).calendar(a.isoformat(), b.isoformat()):
                out.append(_link({**r, "instance": i["id"], "by": i["name"], "media": _media(i)}, idx))
        except (ValueError, httpx.HTTPError) as e:
            _fail(degraded, i["name"], e)
    out.sort(key=lambda r: (r["date"], r["title"]))
    return {"items": out, "degraded": degraded}


_MISS: dict[tuple[str, str], tuple[float, list, int]] = {}  # manquants par instance, gardés deux minutes
MISS_TTL = 120


def _missing_rows(i: dict, cfg: dict, fresh: bool = False) -> tuple[list, int]:
    key = (i["id"], i["url"])
    hit = _MISS.get(key)
    if hit and not fresh and time.time() - hit[0] < MISS_TTL:
        return hit[1], hit[2]
    rows, n = deps.make_arr(i["id"], cfg).missing()
    _MISS[key] = (time.time(), rows, n)
    return rows, n


def missing(kind: str = "all", when: str = "aired", sort: str = "recent", page: int = 1, per: int = 50,
            fresh: bool = False, cfg: dict | None = None, q: str = "") -> dict:
    """Suivis sans fichier, toutes instances réunies : un film par ligne, les épisodes d'une série réunis sur la
    ligne de la série (episodes). kind : all, movie, series ; when : aired (déjà sortis) ou upcoming (pas encore
    sortis, surtout des films que Radarr compte aussi) ; sort : recent, old (date), title, kind, count, by et
    leur forme _desc (ordre inverse) ; per 0 : tout ; q : texte cherché dans le titre (26 décembre 2026).
    counts : films, épisodes, séries et à venir, pour les filtres."""
    cfg = _cfg(cfg)
    degraded: list = []
    idx = _index()
    groups: dict = {}
    counts = {"movie": 0, "episodes": 0, "series": 0, "upcoming": 0}
    for i in _instances(cfg):
        try:
            rows, _n = _missing_rows(i, cfg, fresh)
        except (ValueError, httpx.HTTPError) as e:
            _fail(degraded, i["name"], e)
            continue
        for r in rows:
            up = not r.get("available", True)
            counts["upcoming"] += up
            if (when == "upcoming") != up:
                continue
            if i["kind"] == "radarr":
                counts["movie"] += 1
                groups[(i["id"], "m", r["arr_id"])] = _link({**r, "instance": i["id"], "by": i["name"], "media": "movie",
                                                            "count": 1, "episodes": []}, idx)
                continue
            counts["episodes"] += 1
            g = groups.get((i["id"], "s", r["arr_id"]))
            if not g:
                counts["series"] += 1
                g = groups[(i["id"], "s", r["arr_id"])] = _link({
                    "title": r.get("series") or r["title"], "year": r.get("year"), "date": r["date"], "first": r["date"],
                    "instance": i["id"], "by": i["name"], "media": "series", "arr_id": r["arr_id"], "tmdb": r.get("tmdb"),
                    "tvdb": r.get("tvdb"), "available": r.get("available", True), "count": 0, "episodes": [], "episode_ids": []}, idx)
            g["count"] += 1
            g["episode_ids"] += r["episode_ids"]
            g["date"], g["first"] = max(g["date"], r["date"]), min(g["first"], r["date"])
            g["episodes"].append({"id": r["episode_ids"][0], "season": r.get("season"), "episode": r.get("episode"),
                                  "name": r.get("name") or "", "date": r["date"]})
    nq = _norm(q or "")
    items = [g for g in groups.values() if (kind == "all" or g["media"] == kind) and (not nq or nq in _norm(g["title"] or ""))]
    # Épisodes sortis de la série d'après Sonarr (« 13 / 28 ép. », choix B du 27 décembre 2026)
    health = db.meta_get("arr_health") or {}
    for g in items:
        if g["media"] == "series":
            x = ((health.get(g["instance"]) or {}).get("items") or {}).get(str(g["arr_id"])) or {}
            g["aired"] = max(int(x.get("aired") or 0), g["count"])
    for g in items:
        g["episodes"].sort(key=lambda e: (e["season"] or 0, e["episode"] or 0), reverse=True)
        g["seasons"] = sorted({e["season"] for e in g["episodes"] if e["season"] is not None})
    if sort in ("recent", "old"):
        items.sort(key=lambda g: g.get("date") or "", reverse=(sort == "recent") != (when == "upcoming"))
    else:
        # Tri sur les titres de colonne (demande du 26 décembre 2026) : titre, type, nombre manquant, Par ; à égalité, le
        # plus récent d'abord, puis le titre.
        col, desc = sort.removesuffix("_desc"), sort.endswith("_desc")
        items.sort(key=lambda g: g["title"].lower())
        items.sort(key=lambda g: g.get("date") or "", reverse=True)
        key = {"title": lambda g: g["title"].lower(), "kind": lambda g: g["media"], "count": lambda g: g["count"],
               "by": lambda g: (g.get("by") or "").lower()}.get(col, lambda g: g["title"].lower())
        items.sort(key=key, reverse=desc)
    n = len(items)
    # Ce qui est montré après le type et la recherche, pour le nombre du titre (retour du 28 décembre 2026)
    shown = {"movie": sum(1 for g in items if g["media"] == "movie"),
             "episodes": sum(g["count"] for g in items if g["media"] == "series"),
             "series": sum(1 for g in items if g["media"] == "series")}
    page = max(1, int(page))
    if per:
        items = items[(page - 1) * per: page * per]
    return {"items": items, "groups": n, "page": page, "per": per, "counts": counts, "shown": shown,
            "total": counts["movie"] + counts["episodes"], "degraded": degraded}


def search(instance: str | None = None, arr_id: int | None = None, episode_ids: list[int] | None = None,
           cfg: dict | None = None, season: int | None = None) -> dict:
    """Lance une recherche : un titre, des épisodes ; sans titre, tous les manquants (d'une instance, ou de toutes)."""
    cfg = _cfg(cfg)
    targets = [instance] if instance else [i["id"] for i in _instances(cfg)]
    if not targets:
        raise UserError(tr("Aucun Radarr ni Sonarr connecté"))
    for iid in targets:
        _arr(iid, cfg).search(arr_id, episode_ids, season if instance else None)
    journal.log("activity", "search", {"instance": instance or "*", "arr_id": arr_id, "episodes": len(episode_ids or []),
                                       **({"season": season} if season is not None and instance else {})})
    return {"ok": True, "instances": len(targets)}


# --- demandes Seerr ---------------------------------------------------------------------------------------------
def requests(cfg: dict | None = None) -> dict:
    cfg = _cfg(cfg)
    if not _has(cfg, "seerr"):
        return {"items": [], "degraded": [], "set": False}
    degraded: list = []
    out = []
    try:
        s = deps.make_seerr(cfg)
        idx = _index()
        for r in s.requests(50):
            key = (r["kind"], int(r["tmdb"] or 0))
            with _LOCK:
                info = _TITLES.get(key)
            if info is None and r["tmdb"]:
                try:
                    info = s.title_of(*key)
                    with _LOCK:
                        _TITLES[key] = info
                except httpx.HTTPError:
                    info = None
            info = info or {"title": f"TMDB {r['tmdb']}", "year": None}
            item = (idx.get(("tmdb", int(r["tmdb"]))) if r["kind"] == "movie" and r["tmdb"]
                    else idx.get(("tvdb", int(r["tvdb"]))) if r["kind"] == "tv" and r.get("tvdb") else None)
            if not item and info.get("year"):  # numéro absent ou différent dans la médiathèque : par le nom et l'année
                t, y = _norm(info["title"]), int(info["year"])
                item = idx.get(("movie", t, y)) if r["kind"] == "movie" else idx.get(("series", t + str(y))) or idx.get(("series", t))
            # Affiche TMDB donnée par Seerr, celle de la fiche minimale (retour du 26 décembre 2026)
            out.append({**r, "title": info["title"], "year": info.get("year"), "item": item,
                        "poster": "" if item else discover._poster(info.get("poster") or "")})
    except (ValueError, httpx.HTTPError) as e:
        _fail(degraded, "Seerr", e)
    return {"items": out, "degraded": degraded, "set": True}


def answer(rid: int, action: str, cfg: dict | None = None) -> dict:
    """Accepte (approve), refuse (decline) ou supprime (delete) une demande Seerr."""
    if action not in ("approve", "decline", "delete"):
        raise UserError(tr("Action inconnue"))
    deps.make_seerr(_cfg(cfg)).request_action(int(rid), action)
    journal.log("activity", "request", {"id": int(rid), "answer": action})
    return {"ok": True}


# --- santé ----------------------------------------------------------------------------------------------------------
class _Health:
    """État de la page Santé, rempli service par service (découpé, audit QUAL-04)."""

    def __init__(self):
        self.svcs, self.alerts, self.disks = [], [], {}

    def one(self, sid: str, name: str, make, extra=None) -> None:
        """Une ligne par service ; ce qui suit la réponse (alertes, disques) en échec devient une alerte, jamais
        une seconde ligne."""
        try:
            c = make()
            info = c.ping()
        except (ValueError, httpx.HTTPError) as e:
            self.svcs.append({"id": sid, "name": name, "ok": False, "detail": str(e) if isinstance(e, UserError) else _why(e)})
            return
        self.svcs.append({"id": sid, "name": name, "ok": True, "version": str(info.get("version") or info.get("Version") or "")})
        if extra:
            try:
                extra(c)
            except (ValueError, httpx.HTTPError) as e:
                self.alerts.append({"level": "warning", "source": name, "service": name, "url": "",
                                    "message": tr("Détails illisibles : {detail}", detail=str(e) if isinstance(e, UserError) else _why(e))})

    def arr_extra(self, name: str, disk: bool = True):
        def f(c):
            self.alerts.extend({**h, "service": name} for h in c.health())
            if disk:  # Prowlarr n'a pas de disques
                for d in c.diskspace():
                    self.disks.setdefault(d["path"], d)
        return f

    def prowlarr(self, c) -> None:
        self.arr_extra("Prowlarr", disk=False)(c)
        self.alerts.extend({"level": "warning", "source": ix["name"], "service": "Prowlarr", "url": "",
                            "message": tr("Indexeur {name} en pause après des échecs", name=ix["name"])}
                           for ix in c.indexers() if ix["enabled"] and ix["disabled_till"])

    def client(self, cid: str):
        def f(c):
            lim = c.limits()
            free = c.free_space(lim["dir"]) if lim["dir"] else None
            if lim["dir"] and free is not None:
                self.disks.setdefault(lim["dir"], {"path": lim["dir"], "label": CLIENTS[cid], "free": free, "total": 0})
        return f


def health(cfg: dict | None = None) -> dict:
    """Services (version, réponse), alertes de Radarr, Sonarr et Prowlarr, disques, indexeurs en panne."""
    cfg = _cfg(cfg)
    h, t0 = _Health(), time.monotonic()
    if cfg.get("emby_url") and cfg.get("emby_key"):
        h.one("emby", config.server_name(cfg), lambda: deps.make_emby(cfg))
    for i in _instances(cfg):
        h.one(i["id"], i["name"], lambda i=i: deps.make_arr(i["id"], cfg), h.arr_extra(i["name"]))
    if _has(cfg, "prowlarr"):
        h.one("prowlarr", "Prowlarr", lambda: deps.make_prowlarr(cfg), h.prowlarr)
    if _has(cfg, "seerr"):
        h.one("seerr", "Seerr", lambda: deps.make_seerr(cfg))
    for cid in _clients(cfg):
        h.one(cid, CLIENTS[cid], lambda cid=cid: deps.make_client(cid, cfg), h.client(cid))
    server = config.server_name(cfg)
    for a in arrivals.late():  # importé depuis plus d'une heure, toujours absent du serveur (carte du 27 décembre 2026)
        h.alerts.append({"level": "warning", "source": a["title"], "service": server, "url": "", "instance": a["instance"], "arr_id": a["arr_id"],
                         "message": tr("{title} importé il y a plus d'une heure, toujours absent de {server}", title=a["title"], server=server)})
    levels = {"error": 0, "warning": 1, "notice": 2}
    h.alerts.sort(key=lambda a: levels.get(a["level"], 3))
    return {"services": h.svcs, "alerts": h.alerts, "disks": sorted(h.disks.values(), key=lambda d: d["path"]),
            "took": round(time.monotonic() - t0, 2)}


# --- liste noire et indexeurs -----------------------------------------------------------------------------------
def blocklist(cfg: dict | None = None) -> dict:
    cfg = _cfg(cfg)
    degraded: list = []
    out = []
    for i in _instances(cfg):
        try:
            out += [{**b, "id": f"{i['id']}:{b['id']}", "instance": i["id"], "by": i["name"]}
                    for b in deps.make_arr(i["id"], cfg).blocklist(50)]
        except (ValueError, httpx.HTTPError) as e:
            _fail(degraded, i["name"], e)
    out.sort(key=lambda b: b["date"], reverse=True)
    return {"items": out, "degraded": degraded}


def unblock(bid: str, cfg: dict | None = None) -> dict:
    """Retire une sortie de la liste noire (elle pourra être récupérée à nouveau)."""
    iid, _, n = str(bid).rpartition(":")
    if not n.isdigit():
        raise UserError(tr("Entrée inconnue"))
    _arr(iid, cfg).blocklist_remove(int(n))
    journal.log("activity", "unblock", {"instance": iid, "id": int(n)})
    return {"ok": True}


def indexers(cfg: dict | None = None) -> dict:
    cfg = _cfg(cfg)
    if not _has(cfg, "prowlarr"):
        return {"items": [], "set": False, "degraded": []}
    try:
        return {"items": deps.make_prowlarr(cfg).indexers(), "set": True, "degraded": []}
    except (ValueError, httpx.HTTPError) as e:
        degraded: list = []
        _fail(degraded, "Prowlarr", e)
        return {"items": [], "set": True, "degraded": degraded}


def test_indexer(iid: int, cfg: dict | None = None) -> dict:
    try:
        deps.make_prowlarr(_cfg(cfg)).test_indexer(int(iid))
        return {"ok": True}
    except UserError as e:
        return {"ok": False, "detail": str(e)}


# --- ajouter, chercher une sortie, suivre ------------------------------------------------------------------------
def lookup(instance: str, term: str, cfg: dict | None = None) -> dict:
    """Titres à ajouter, trouvés par le service ; arr_id renseigné : déjà dans le service."""
    term = " ".join(str(term or "").split())[:100]
    if len(term) < 2:
        raise UserError(tr("Au moins deux caractères"))
    a = _arr(instance, cfg)
    idx = _index()
    rows = []
    for r in a.lookup(term):
        r.pop("raw", None)
        rows.append(_link(r, idx) if r["arr_id"] else {**r, "item": None})
    return {"items": rows, "options": a.options()}


def add(instance: str, ref: int, root: str, profile: int, monitored: bool = True, search_now: bool = True,
        cfg: dict | None = None) -> dict:
    """Ajoute un film (ref : numéro TMDB, Radarr) ou une série (ref : numéro TVDB, Sonarr)."""
    a = _arr(instance, cfg)
    opts = a.options()
    if root not in [r["path"] for r in opts["roots"]]:
        raise UserError(tr("Dossier inconnu"))
    if int(profile) not in [p["id"] for p in opts["profiles"]]:
        raise UserError(tr("Profil inconnu"))
    found = a.lookup(f"{'tmdb' if a.kind == 'radarr' else 'tvdb'}:{int(ref)}")
    if not found:
        raise UserError(tr("Titre introuvable"))
    if found[0]["arr_id"]:
        raise UserError(tr("{title} est déjà dans {name}", title=found[0]["title"], name=a.name))
    r = a.add(found[0]["raw"], root, int(profile), monitored, search_now)
    journal.log("activity", "add", {"title": r["title"], "instance": instance, "arr_id": r["arr_id"] or None, "search": bool(search_now)})
    return r


def releases(instance: str, arr_id: int | None = None, episode_id: int | None = None, season: int | None = None,
             cfg: dict | None = None, episode: int | None = None) -> dict:
    """Recherche interactive : sorties proposées par les indexeurs, dans l'ordre de préférence de Radarr / Sonarr
    (profil de qualité, formats personnalisés), les refusées à la fin. Série : une saison entière, ou un épisode
    donné par son numéro dans la saison (episode) ou par son identifiant Sonarr (episode_id)."""
    a = _arr(instance, cfg)
    seasons: list[int] = []
    if a.kind == "sonarr" and arr_id:
        # boutons Saison 1, Saison 2… de la fenêtre ; sans saison demandée : la plus récente
        seasons = [x["season"] for x in a.seasons(int(arr_id)) if x["season"] > 0]
        if season is None and not episode_id:
            season = seasons[-1] if seasons else 1
    if a.kind == "sonarr" and episode is not None and not episode_id:
        ep = next((e for e in a.episodes(int(arr_id or 0)) if e["season"] == int(season or 0) and e["episode"] == int(episode)), None)
        if not ep:
            raise UserError(tr("Épisode introuvable dans {name}", name=a.name))
        episode_id = ep["id"]
    rows = a.releases(arr_id, episode_id, season)
    rows.sort(key=lambda r: (r["rejected"], r.get("rank", 0)))
    for r in rows:
        r.pop("rank", None)
    return {"items": rows[:400], "total": len(rows), "accepted": sum(1 for r in rows if not r["rejected"]), "by": a.name,
            "seasons": seasons, "season": season}


def grab(instance: str, guid: str, indexer_id: int, title: str = "", cfg: dict | None = None) -> dict:
    """Récupère une sortie choisie : elle part au client de téléchargement."""
    _arr(instance, cfg).grab(guid, int(indexer_id))
    journal.log("activity", "grab", {"instance": instance, "release": str(title)[:200]})
    return {"ok": True}


def monitor(instance: str, arr_id: int, on: bool, cfg: dict | None = None, season: int | None = None,
            episode_ids: list[int] | None = None, label: str = "") -> dict:
    """Suivi d'un titre ; d'une saison ou d'épisodes d'une série (retour du 26 décembre 2026). label : « S01E03 »,
    « saison 2 », pour le journal."""
    a = _arr(instance, cfg)
    if episode_ids and a.kind == "sonarr":
        a.set_episodes_monitored([int(i) for i in episode_ids], bool(on))
    elif season is not None and a.kind == "sonarr":
        a.set_season_monitored(int(arr_id), int(season), bool(on))
    else:
        a.set_monitored(int(arr_id), bool(on))
    journal.log("activity", "monitor", {"instance": instance, "arr_id": int(arr_id), "on": bool(on),
                                        **({"part": str(label)[:40]} if label and (episode_ids or season is not None) else {})})
    return {"ok": True}


def parts(instance: str, arr_id: int, cfg: dict | None = None) -> dict:
    """Fichiers d'un film, saisons et épisodes d'une série, avec leur suivi (fiche : suppression des fichiers, Suivi
    par saison et par épisode)."""
    a = _arr(instance, cfg)
    return {**a.parts(int(arr_id)), "kind": a.kind}


# --- diagnostic ---------------------------------------------------------------------------------------------------
_IDS_RE = re.compile(r"\b(tmdb|tvdb|imdb)(?:id)?[\s:=]*(tt\d+|\d+)", re.I)


def _health_for(health: list[dict], m: dict, has_file: bool) -> list[dict]:
    """Alertes du service utiles au diagnostic d'un titre : celles qui le nomment ; celles du service lui-même
    (indexeur, client de téléchargement…) seulement s'il manque quelque chose. Jamais celles d'autres titres."""
    ours = {str(m.get(k) or "").lower() for k in ("tmdbId", "tvdbId", "imdbId")} - {"", "0"}
    title = (m.get("title") or "").strip().lower()
    out = []
    for h in health:
        if h["level"] not in ("error", "warning"):
            continue
        msg = h["message"] or ""
        ids = {v.lower() for _, v in _IDS_RE.findall(msg)}
        if ids & ours or (title and len(title) > 2 and title in msg.lower()):
            out.append(h)
        elif not ids and not has_file and not re.search(r"(movie|series|collection)", h.get("source") or "", re.I):
            out.append(h)
    return out


# --- fiche minimale ----------------------------------------------------------------------------------------------
def _rating(m: dict) -> float | None:
    r = m.get("ratings") or {}
    v = (r.get("tmdb") or {}).get("value") if isinstance(r.get("tmdb"), dict) else r.get("value")
    return round(float(v), 1) if v else None


def title(instance: str | None = None, arr_id: int | None = None, kind: str | None = None, tmdb: int | None = None,
          tvdb: int | None = None, cfg: dict | None = None) -> dict:
    """Fiche minimale d'un titre pas encore dans la Médiathèque (choix B du 26 décembre 2026) : résumé, affiche, suivi,
    saisons, téléchargements en cours et derniers événements, d'après Radarr ou Sonarr. Un titre désigné par son numéro
    TMDB ou TVDB est cherché dans les services ; s'il n'y est pas encore, la fiche vient de Seerr (source seerr)."""
    cfg = _cfg(cfg)
    if not (instance and arr_id):
        if kind not in ("movie", "series"):
            raise UserError(tr("Type inconnu"))
        for i in _instances(cfg, "radarr" if kind == "movie" else "sonarr"):
            try:
                hit = _arr(i["id"], cfg).find(tmdb=tmdb, tvdb=tvdb if kind == "series" else None)
            except httpx.HTTPError:
                continue
            if hit:
                instance, arr_id = i["id"], int(hit["id"])
                break
        else:
            if tmdb and _has(cfg, "seerr"):
                d = discover.detail("movie" if kind == "movie" else "tv", int(tmdb), cfg)
                return {**d, "media": kind, "source": "seerr", "instance": None, "arr_id": None,
                        "tmdb_url": f"https://www.themoviedb.org/{'movie' if kind == 'movie' else 'tv'}/{int(tmdb)}"}
            raise UserError(tr("Titre introuvable"))
    a = _arr(instance, cfg)
    m = a.item(int(arr_id))
    if not m:
        raise UserError(tr("Titre introuvable"))
    movie = a.kind == "radarr"
    stats = m.get("statistics") or {}
    seasons = [{"n": int(x["seasonNumber"]), "monitored": bool(x.get("monitored")),
                "episodes": int((x.get("statistics") or {}).get("totalEpisodeCount") or 0),
                "missing": max(0, int((x.get("statistics") or {}).get("episodeCount") or 0) - int((x.get("statistics") or {}).get("episodeFileCount") or 0))}
               for x in m.get("seasons") or [] if int(x.get("seasonNumber") or 0) > 0] if not movie else []
    has_file = bool(m.get("hasFile")) if movie else int(stats.get("episodeFileCount") or 0) >= int(stats.get("episodeCount") or 0) > 0
    missing = (0 if has_file or not m.get("isAvailable", True) else 1) if movie else \
        max(0, int(stats.get("episodeCount") or 0) - int(stats.get("episodeFileCount") or 0))
    row = _link({"instance": instance, "arr_id": int(arr_id), "tmdb": m.get("tmdbId") or None,
                 "tvdb": None if movie else m.get("tvdbId") or None}, _index())
    if not row["item"] and (has_file or (not movie and int(stats.get("episodeFileCount") or 0))):
        # Fichier là, titre absent de la Médiathèque : cherché tout de suite sur le serveur (fiche complète s'il y est)
        row["item"] = arrivals.now_for(instance, int(arr_id), "movie" if movie else "series", m.get("title") or "",
                                       row["tmdb"], row["tvdb"])
    overview = m.get("overview") or ""
    tm = m.get("tmdbId")
    if tm and cfg.get("tmdb_key"):  # résumé en français quand TMDB est configuré, comme dans Rechercher
        try:
            overview = deps.make_tmdb(cfg)._get(f"/{'movie' if movie else 'tv'}/{int(tm)}", language="fr-FR").get("overview") or overview
        except (UserError, httpx.HTTPError):
            pass
    try:
        q = [{"id": x["id"], "title": x["title"], "release": x["release"], "progress": x["progress"], "state": x["state"] or x["status"],
              "status": x["status"], "messages": x["messages"]} for x in a.queue() if x["arr_id"] == int(arr_id)]
    except (UserError, httpx.HTTPError):  # la fiche reste sans eux
        q = []
    try:
        hist = a.item_history(int(arr_id), 8)
        for h in hist:
            h["event"] = EVENTS.get(h["event"], h["event"])
    except (UserError, httpx.HTTPError):  # la fiche reste sans eux
        hist = []
    return {"source": "arr", "media": "movie" if movie else "series", "instance": instance, "by": a.name, "arr_id": int(arr_id),
            "title": m.get("title") or "", "year": m.get("year") or None, "overview": overview,
            "genres": [str(g) for g in m.get("genres") or []][:4], "runtime": m.get("runtime") or None, "rating": _rating(m),
            "network": m.get("network") or m.get("studio") or "", "tmdb": tm or None, "tvdb": row["tvdb"],
            "imdb": m.get("imdbId") or None, "monitored": bool(m.get("monitored")), "available": bool(m.get("isAvailable", True)),
            "has_file": has_file, "files": int(stats.get("episodeFileCount") or 0) if not movie else int(has_file),
            "missing": missing, "item": row["item"],
            "poster": f"/api/activity/poster/{instance}/{int(arr_id)}", "page": a.page(m.get("titleSlug") or ""),
            "tmdb_url": f"https://www.themoviedb.org/{'movie' if movie else 'tv'}/{int(tm)}" if tm else "",
            "seasons": seasons, "queue": q, "history": hist}


def diagnose(instance: str, arr_id: int, cfg: dict | None = None) -> dict:
    """Pourquoi un titre n'est pas là : suivi, fichier, file, derniers événements, alertes du service."""
    cfg = _cfg(cfg)
    a = _arr(instance, cfg)
    m = a.item(int(arr_id))
    if not m:
        raise UserError(tr("Titre introuvable"))
    title = m.get("title") or ""
    found: list[dict] = []
    stats = m.get("statistics") or {}
    has_file = bool(m.get("hasFile")) if a.kind == "radarr" else int(stats.get("episodeFileCount") or 0) >= int(stats.get("episodeCount") or 0) > 0
    if not m.get("monitored"):
        found.append({"level": "warning", "text": tr("Non suivi : {name} ne le cherche pas", name=a.name)})
    if has_file:
        found.append({"level": "ok", "text": tr("Fichier présent")})
    elif a.kind == "sonarr":
        n = int(stats.get("episodeCount") or 0) - int(stats.get("episodeFileCount") or 0)
        found.append({"level": "warning", "text": tr("{n} épisodes suivis sans fichier", n=n)})
    elif a.kind == "radarr" and not m.get("isAvailable", True):
        found.append({"level": "info", "text": tr("Pas encore sorti")})
    else:
        found.append({"level": "warning", "text": tr("Aucun fichier")})
    q = [x for x in a.queue() if x["arr_id"] == int(arr_id)]
    for x in q:
        found.append({"level": "warning" if x["tracked"] == "warning" else "info",
                      "text": tr("Dans la file : {title} ({pct} %)", title=x["title"], pct=round(x["progress"] * 100))
                      + (" · " + "; ".join(x["messages"]) if x["messages"] else "")})
    hist = a.item_history(int(arr_id), 10)
    for h in hist:
        h["event"] = EVENTS.get(h["event"], h["event"])
    fails = [h for h in hist if h["event"] == "failed"]
    if fails:
        found.append({"level": "error", "text": tr("Dernier échec : {why}", why=fails[0]["reason"] or fails[0]["release"])})
    for h in _health_for(a.health(), m, has_file):
        found.append({"level": h["level"], "text": f"{a.name} : {h['message']}"})
    return {"title": title, "instance": instance, "by": a.name, "monitored": bool(m.get("monitored")), "has_file": has_file,
            "findings": found, "history": hist, "queue": q}


# --- import manuel guidé -----------------------------------------------------------------------------------------
def import_candidates(qid: str, cfg: dict | None = None) -> dict:
    """Fichiers d'un import bloqué, avec ce que le service propose (titre, épisodes) : à valider avant l'import."""
    cfg = _cfg(cfg)
    it = _find(qid, cfg)
    if not it["tracked"] or not it["download_id"]:
        raise UserError(tr("Import manuel : seulement pour un téléchargement de Radarr ou de Sonarr"))
    a = deps.make_arr(it["instance"], cfg)
    files = a.manual_candidates(it["download_id"])
    for f in files:
        f.pop("quality", None)
        f.pop("languages", None)
        if not f["arr_id"]:
            f["arr_id"], f["title"] = it["arr_id"], it["title"]
    eps = a.episodes(it["arr_id"]) if a.kind == "sonarr" and it["arr_id"] else []
    return {"title": it["title"], "instance": it["instance"], "kind": a.kind, "files": files, "episodes": eps}


def manual_import(qid: str, files: list[dict], cfg: dict | None = None) -> dict:
    """Importe les fichiers validés : chemin, titre (arr_id) et, pour une série, épisodes. Qualité et langues
    reprises de ce que le service a lu, jamais de la page."""
    cfg = _cfg(cfg)
    it = _find(qid, cfg)
    a = deps.make_arr(it["instance"], cfg)
    known = {f["path"]: f for f in a.manual_candidates(it["download_id"])}
    body = []
    for f in files:
        k = known.get(str(f.get("path") or ""))
        if not k:
            raise UserError(tr("Fichier inconnu"))
        aid = int(f.get("arr_id") or k["arr_id"] or it["arr_id"] or 0)
        eps = [int(e) for e in f.get("episode_ids") or []]
        if not aid or (a.kind == "sonarr" and not eps):
            raise UserError(tr("Titre et épisodes à choisir"))
        body.append({"path": k["path"], "arr_id": aid, "episode_ids": eps, "quality": k["quality"], "languages": k["languages"]})
    if not body:
        raise UserError(tr("Aucun fichier choisi"))
    a.manual_import(it["download_id"], body)
    journal.log("activity", "import", {"title": it["title"], "files": len(body), "by": it["by"]})
    return {"ok": True, "files": len(body)}
