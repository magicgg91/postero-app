"""Page Rechercher (maquette 2 validée par Guillaume le 23 décembre 2026).

Titres : recherche d'un film ou d'une série chez TMDB (par Seerr si Postero n'a pas de clé TMDB), fiche de découverte,
« Demander ». Seerr n'est qu'un intermédiaire pour la demande et son état, isolé dans _seerr() et request() : Postero
pourrait un jour s'en passer (Guillaume, 23 décembre 2026) ; il suffira de remplacer ces deux points.

Trackers : recherche libre sur les indexeurs de Prowlarr ; « Télécharger » envoie la sortie au client de
téléchargement par défaut de Prowlarr. Chaque envoi est noté au journal."""
import datetime as dt
import re
import time
import unicodedata

import httpx

from . import config, db, deps, journal
from .catalog import _by_id, _why
from .errors import UserError
from .i18n import tr
from .tmdb import IMG, PATH_RE

KINDS = ("all", "movie", "tv")
# Catégories Newznab : 2000 films, 5000 séries ; sous-catégories (SD, HD, UHD) d'après les deux derniers chiffres.
CATS = {"movie": [2000], "tv": [5000], "all": [2000, 5000]}
CAT_NAMES = {1: "Consoles", 2: "Films", 3: "Musique", 4: "Logiciels", 5: "Séries", 6: "Adultes", 7: "Livres", 8: "Autres"}
CAT_SUB = {30: "SD", 40: "HD", 45: "UHD", 50: "BluRay", 60: "3D", 70: "Docs", 80: "Anime"}
# État d'un titre dans Seerr (mediaInfo.status) : 2 en attente, 3 en cours, 4 en partie là, 5 là.
REQUESTED, PARTIAL, AVAILABLE = (2, 3), 4, 5


def _cfg(cfg: dict | None) -> dict:
    return cfg or config.load()


def _seerr(cfg: dict):
    if not (cfg.get("seerr_url") and cfg.get("seerr_key")):
        raise UserError(tr("Seerr n'est pas branché (Réglages › Connexions)"))
    return deps.make_seerr(cfg)


def _poster(path: str, w: int = 342) -> str:
    return f"{IMG}w{w}{path}" if path and PATH_RE.match(path) else ""


def _year(d: dict):
    date = d.get("release_date") or d.get("first_air_date") or d.get("releaseDate") or d.get("firstAirDate") or ""
    return int(date[:4]) if date[:4].isdigit() else None


def _library() -> dict:
    """Titres de la médiathèque par (movie|tv, numéro TMDB) : numéro de la fiche dans Postero."""
    out: dict = {}
    for i in _by_id().values():
        if i.get("tmdb") and i["type"] in ("Movie", "Series"):
            out.setdefault(("movie" if i["type"] == "Movie" else "tv", int(i["tmdb"])), i["id"])
    return out


def _known() -> dict:
    """Titres déjà dans Radarr (films) ou Sonarr (séries), par (movie|tv, numéro TMDB) : déjà demandés."""
    out: dict = {}
    for m in db.arr_media():
        if m.get("tmdb"):
            out[("movie" if str(m["service"]).startswith("radarr") else "tv", int(m["tmdb"]))] = 2
    return out


def _row(r: dict, kind: str) -> dict:
    return {"kind": kind, "tmdb": int(r["id"]), "title": r.get("title") or r.get("name") or "",
            "original": r.get("original_title") or r.get("original_name") or r.get("originalTitle") or r.get("originalName") or "",
            "year": _year(r), "poster": _poster(r.get("poster_path") or r.get("posterPath") or ""),
            "overview": (r.get("overview") or "")[:400]}


def titles(q: str, kind: str = "all", cfg: dict | None = None) -> dict:
    """Films et séries qui répondent à q, les plus connus d'abord, avec leur état : dans la médiathèque (item),
    demandé (requested) ou rien."""
    cfg, q = _cfg(cfg), (q or "").strip()
    if kind not in KINDS:
        raise UserError(tr("Type inconnu"))
    if len(q) < 2:
        return {"items": [], "source": ""}
    s = _seerr(cfg)
    status: dict = {}
    if cfg.get("tmdb_key"):
        source, t = "TMDB", deps.make_tmdb(cfg)
        kinds = ("movie", "tv") if kind == "all" else (kind,)
        found = [(r, k) for k in kinds for r in t.search(k, q)]
        found.sort(key=lambda x: -float(x[0].get("popularity") or 0))
        # Déjà demandé (retour du 28 décembre 2026 : « Demander » restait sur un titre déjà demandé) : une demande de
        # Seerr encore valable (en attente, acceptée, terminée), ou le titre déjà dans Radarr ou Sonarr.
        status.update(_known())
        try:
            for r in s.requests(200):
                if r["tmdb"] and r["status"] in ("pending", "approved", "completed"):
                    status.setdefault((r["kind"], int(r["tmdb"])), 2)
        except (UserError, httpx.HTTPError):
            pass
    else:
        source = "Seerr"
        found = [(r, r["mediaType"]) for r in s.search(q) if kind == "all" or r["mediaType"] == kind]
        for r, k in found:
            st = (r.get("mediaInfo") or {}).get("status")
            if st:
                status[(k, int(r["id"]))] = int(st)
    lib, out = _library(), []
    for r, k in found[:40]:
        row = _row(r, k)
        st = status.get((k, row["tmdb"]), 0)
        row["item"] = lib.get((k, row["tmdb"]))
        row["state"] = "in" if row["item"] or st == AVAILABLE else "requested" if st in REQUESTED else "partial" if st == PARTIAL else ""
        out.append(row)
    return {"items": out, "source": source}


def detail(kind: str, tmdb: int, cfg: dict | None = None) -> dict:
    """Fiche de découverte : résumé, genres, note, saisons (et pour chacune : là, demandée ou libre), et le service
    où Seerr enverra la demande (nom, profil, dossier)."""
    cfg = _cfg(cfg)
    if kind not in ("movie", "tv"):
        raise UserError(tr("Type inconnu"))
    s = _seerr(cfg)
    d = s.detail(kind, tmdb)
    if cfg.get("tmdb_key"):
        try:
            d = {**deps.make_tmdb(cfg)._get(f"/{kind}/{int(tmdb)}", language="fr-FR"), "mediaInfo": d.get("mediaInfo")}
        except (UserError, httpx.HTTPError):
            pass
    mi = d.get("mediaInfo") or {}
    have = {int(x.get("seasonNumber") or 0): int(x.get("status") or 0) for x in mi.get("seasons") or []}
    for r in mi.get("requests") or []:
        if int(r.get("status") or 0) in (1, 2):
            for x in r.get("seasons") or []:
                have.setdefault(int(x.get("seasonNumber") or 0), 2)
    seasons = []
    for x in d.get("seasons") or []:
        n = int(x.get("season_number", x.get("seasonNumber")) or 0)
        if n > 0:
            st = have.get(n, 0)
            seasons.append({"n": n, "episodes": int(x.get("episode_count", x.get("episodeCount")) or 0),
                            "state": "in" if st == AVAILABLE else "requested" if st in REQUESTED or st == 1 else "partial" if st == PARTIAL else ""})
    st = int(mi.get("status") or 0)
    try:
        server = s.default_server(kind)
    except (UserError, httpx.HTTPError):
        server = {}
    row = _row({**d, "id": tmdb}, kind)
    row["item"] = _library().get((kind, int(tmdb)))
    row["state"] = "in" if row["item"] or st == AVAILABLE else "requested" if st in REQUESTED else "partial" if st == PARTIAL else ""
    rating = d.get("vote_average", d.get("voteAverage"))
    return {**row, "genres": [g.get("name") or "" for g in d.get("genres") or []][:4],
            "rating": round(float(rating), 1) if rating else None,
            "runtime": d.get("runtime") or None, "network": ((d.get("networks") or [{}])[0] or {}).get("name") or "",
            "seasons": seasons, "server": server}


# --- médiathèque de destination (carte du 28 décembre 2026) ---------------------------------------------------------
# Les dossiers racines de Radarr et Sonarr, vus par Seerr, chacun nommé d'après la médiathèque du serveur multimédia qui
# a un dossier du même nom (les chemins diffèrent d'un conteneur à l'autre : seul le dernier dossier est comparé).
_DEST: dict[str, tuple[float, list]] = {}
DEST_TTL = 300


def _fold(t: str) -> str:
    t = unicodedata.normalize("NFD", t or "")
    return re.sub(r"[^a-z0-9]+", "", "".join(c for c in t if not unicodedata.combining(c)).lower())


def _leaf(path: str) -> str:
    return re.split(r"[\\/]", (path or "").rstrip("/\\"))[-1]


def _label(folder: str, libs: dict) -> str:
    leaf = _fold(_leaf(folder))
    for name, paths in libs.items():
        if leaf and any(_fold(_leaf(p)) == leaf for p in paths):
            return name
    for name in libs:
        if leaf and _fold(name) == leaf:
            return name
    return _leaf(folder) or folder


def destinations(kind: str, cfg: dict | None = None) -> dict:
    """Médiathèques où envoyer une demande : une seule, la question ne se pose pas."""
    if kind not in ("movie", "tv"):
        raise UserError(tr("Type inconnu"))
    cfg = _cfg(cfg)
    if not (cfg.get("seerr_url") and cfg.get("seerr_key")):
        return {"items": []}
    hit = _DEST.get(kind)
    if hit and time.monotonic() - hit[0] < DEST_TTL:
        rows = hit[1]
    else:
        try:
            rows = _seerr(cfg).destinations(kind)
        except (UserError, httpx.HTTPError):
            rows = []
        _DEST[kind] = (time.monotonic(), rows)
    libs = db.meta_get("library_paths") or {}
    out = [{**r, "label": _label(r["folder"], libs)} for r in rows]
    for r in out:  # même nom deux fois (deux services) : le service en plus
        if sum(1 for x in out if x["label"] == r["label"]) > 1:
            r["label"] = f"{r['label']} · {r['service']}" if r["service"] else f"{r['label']} · {r['folder']}"
    return {"items": out}


def request(kind: str, tmdb: int, seasons: list[int] | None = None, title: str = "", cfg: dict | None = None,
            server: int | None = None, folder: str = "", profile: int | None = None) -> dict:
    """« Demander » : Seerr transmet à Radarr ou Sonarr, qui cherchent et téléchargent selon le profil choisi
    (profile, carte du 28 décembre 2026), dans le dossier choisi (server, folder) ; sinon ceux que Seerr prend par défaut."""
    if kind not in ("movie", "tv"):
        raise UserError(tr("Type inconnu"))
    cfg = _cfg(cfg)
    if folder or profile is not None:
        known = [d for d in destinations(kind, cfg)["items"] if d["server"] == server]
        if folder and not any(d["folder"] == folder for d in known):
            raise UserError(tr("Dossier inconnu"))
        if profile is not None and not any(p["id"] == profile for d in known for p in d.get("profiles") or []):
            raise UserError(tr("Profil inconnu"))
    try:
        r = _seerr(cfg).request(kind, int(tmdb), seasons, server if folder or profile is not None else None, folder, profile)
    except httpx.HTTPStatusError as e:
        e.what = title[:200]  # pour le Journal : le titre refusé
        raise
    journal.log("activity", "ask", {"title": title[:200], "kind": kind, "tmdb": int(tmdb),
                                    "seasons": (seasons or "all") if kind == "tv" else None, **({"folder": folder} if folder else {}),
                                    **({"profile": profile} if profile is not None else {})})
    return {"ok": True, "status": int(r.get("status") or 0)}


# --- trackers (Prowlarr) ------------------------------------------------------------------------------------------
def _cat(cats: list) -> str:
    ids = sorted(int(c.get("id") or 0) for c in cats or [] if 1000 <= int(c.get("id") or 0) < 9000)
    if not ids:
        return ""
    i = next((x for x in ids if x % 1000), ids[0])
    name = tr(CAT_NAMES.get(i // 1000, "Autres"))
    return f"{name} {CAT_SUB[i % 1000]}" if i % 1000 in CAT_SUB else name


def _age(r: dict):
    if isinstance(r.get("age"), (int, float)):
        return int(r["age"])
    try:
        t = dt.datetime.fromisoformat(str(r.get("publishDate") or "").replace("Z", "+00:00"))
        return max(0, (dt.datetime.now(dt.timezone.utc) - t).days)
    except ValueError:
        return None


def trackers(q: str, kind: str = "all", indexer: int | None = None, cfg: dict | None = None) -> dict:
    """Sorties trouvées par Prowlarr, celles qui ont le plus de sources d'abord."""
    cfg, q = _cfg(cfg), (q or "").strip()
    if kind not in KINDS:
        raise UserError(tr("Type inconnu"))
    if not (cfg.get("prowlarr_url") and cfg.get("prowlarr_key")):
        raise UserError(tr("Prowlarr n'est pas branché (Réglages › Connexions)"))
    if len(q) < 2:
        return {"items": [], "indexers": 0, "client": ""}
    p = deps.make_prowlarr(cfg)
    try:
        rows = p.search(q, CATS[kind], [int(indexer)] if indexer else None)
    except httpx.HTTPError as e:
        raise UserError(tr("Prowlarr ne répond pas : {why}", why=_why(e))) from None
    out = [{"guid": str(r.get("guid") or ""), "indexer_id": int(r.get("indexerId") or 0), "indexer": r.get("indexer") or "",
            "title": r.get("title") or "", "size": int(r.get("size") or 0), "seeders": r.get("seeders"), "leechers": r.get("leechers"),
            "age": _age(r), "category": _cat(r.get("categories")), "protocol": r.get("protocol") or ""}
           for r in rows if r.get("guid") and r.get("indexerId")]
    out.sort(key=lambda r: -(r["seeders"] or 0))
    try:
        client = p.default_client()
    except (UserError, httpx.HTTPError):
        client = ""
    return {"items": out[:200], "total": len(out), "indexers": len({r["indexer_id"] for r in out}), "client": client}


def grab(guid: str, indexer_id: int, title: str = "", cfg: dict | None = None) -> dict:
    deps.make_prowlarr(_cfg(cfg)).grab(guid, int(indexer_id))
    journal.log("activity", "grab", {"instance": "prowlarr", "indexer_id": int(indexer_id), "release": title[:200]})
    return {"ok": True}
