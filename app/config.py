"""Réglages persistés dans la base SQLite (DATA_DIR/app.db, table settings ; les variables d'environnement servent
de valeurs par défaut). Choix de Guillaume du 22 décembre 2026 : pas d'autres fichiers que les affiches, le compose et
la base. L'ancien DATA_DIR/settings.json est repris en base au premier chargement, puis supprimé."""
import json
import os
import re
import sqlite3
import threading
from pathlib import Path

DATA_DIR = Path(os.environ.get("DATA_DIR", "/data"))
TMDB_LANGUAGES = "null,fr,en"  # sans texte d'abord, puis français, puis anglais
OLD_TMDB_LANGUAGES = "fr,en,null"  # ancienne valeur par défaut (l'ordre ne comptait pas alors)
SECRET_KEYS = ("emby_key", "tmdb_key", "tpdb_cookie", "fanart_key", "notify_url", "radarr_key", "sonarr_key", "seerr_key",
               "prowlarr_key", "transmission_password", "qbittorrent_password", "rutorrent_password", "nzbget_password",
               "sabnzbd_key")
# Clé de chaque adresse de service : quand l'hôte ou le port de l'adresse change, la clé enregistrée n'y part pas
# sans être retapée (audit SEC-25 du 27 décembre 2026).
URL_SECRETS = {"emby_url": ("emby_key",), "radarr_url": ("radarr_key",), "sonarr_url": ("sonarr_key",),
               "seerr_url": ("seerr_key",), "prowlarr_url": ("prowlarr_key",), "sabnzbd_url": ("sabnzbd_key",),
               **{f"{k}_url": (f"{k}_password",) for k in ("transmission", "qbittorrent", "rutorrent", "nzbget")}}
SERVICE_NAMES = {"radarr": "Radarr", "sonarr": "Sonarr", "seerr": "Seerr", "prowlarr": "Prowlarr",
                 "transmission": "Transmission", "qbittorrent": "qBittorrent", "rutorrent": "ruTorrent",
                 "sabnzbd": "SABnzbd", "nzbget": "NZBGet"}
_lock = threading.RLock()
OLD_FILE = "settings.json"  # ancien emplacement des réglages, avant la base


def _db() -> sqlite3.Connection:
    """Connexion à la base pour les réglages seulement (db.py importe config : pas l'inverse)."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(DATA_DIR / "app.db", timeout=15)
    c.execute("CREATE TABLE IF NOT EXISTS settings(id INTEGER PRIMARY KEY CHECK (id = 1), data TEXT)")
    return c


def _protect() -> None:
    """La base garde les clés des services : lisible par le seul compte de Postero (comme l'ancien fichier)."""
    for name in ("app.db", "app.db-wal", "app.db-shm"):
        try:
            os.chmod(DATA_DIR / name, 0o600)
        except OSError:
            pass


def stored() -> dict | None:
    """Réglages enregistrés (sans les valeurs par défaut), ou None si rien n'a jamais été enregistré. Reprend
    l'ancien settings.json la première fois, puis le supprime."""
    with _lock:
        c = _db()
        try:
            row = c.execute("SELECT data FROM settings WHERE id = 1").fetchone()
            if row is not None:
                try:
                    data = json.loads(row[0])
                except ValueError:
                    data = {}
                return data if isinstance(data, dict) else {}
            old = DATA_DIR / OLD_FILE
            if not old.exists():
                return None
            try:
                data = json.loads(old.read_text("utf-8"))
            except (OSError, ValueError):
                data = {}
            data = data if isinstance(data, dict) else {}
            with c:
                c.execute("INSERT OR REPLACE INTO settings VALUES(1, ?)", (json.dumps(data, ensure_ascii=False),))
            _protect()
            for name in (OLD_FILE, OLD_FILE + ".tmp"):
                try:
                    (DATA_DIR / name).unlink()
                except OSError:
                    pass
            return data
        finally:
            c.close()


# Serveurs multimédias pris en charge (Réglages > Serveur), dans l'ordre des boutons : nom affiché et forme
# « de … » (élision devant une voyelle). Plex viendra s'ajouter ici avec son connecteur.
SERVERS = {"emby": ("Emby", "d'Emby"), "jellyfin": ("Jellyfin", "de Jellyfin"), "plex": ("Plex", "de Plex")}


def server_kind(value) -> str:
    v = str(value or "").strip().lower()
    return v if v in SERVERS else "emby"


def server_name(cfg: dict | None = None) -> str:
    return SERVERS[server_kind((cfg or load()).get("server_kind"))][0]


def server_de(cfg: dict | None = None) -> str:
    return SERVERS[server_kind((cfg or load()).get("server_kind"))][1]


# Tailles attendues par défaut (Go) : film, épisode de série ; résolution|codec vidéo.
SIZE_KINDS = ("movie", "episode")
SIZE_RES = ("4K", "1080p", "720p", "SD")
SIZE_CODECS = ("H.264", "H.265", "AV1")
SIZE_TARGETS = {
    "movie": {"4K|H.264": 40, "4K|H.265": 25, "4K|AV1": 20, "1080p|H.264": 15, "1080p|H.265": 8, "1080p|AV1": 6,
              "720p|H.264": 6, "720p|H.265": 3, "720p|AV1": 2.5, "SD|H.264": 2, "SD|H.265": 1.5, "SD|AV1": 1},
    "episode": {"4K|H.264": 12, "4K|H.265": 8, "4K|AV1": 6, "1080p|H.264": 4, "1080p|H.265": 2.5, "1080p|AV1": 2,
                "720p|H.264": 1.5, "720p|H.265": 1, "720p|AV1": 0.8, "SD|H.264": 0.7, "SD|H.265": 0.5, "SD|AV1": 0.4},
}


def defaults() -> dict:
    return {
        # Serveur multimédia : emby, jellyfin ou plex. Les réglages gardent les noms emby_url et emby_key pour les trois
        # (emby_key : la clé d'API, ou le jeton de Plex).
        "server_kind": server_kind(os.environ.get("MEDIA_SERVER", "emby")),
        "emby_url": os.environ.get("EMBY_URL", ""),
        "emby_key": os.environ.get("EMBY_API_KEY", ""),
        "tmdb_key": os.environ.get("TMDB_API_KEY", ""),
        "fanart_key": os.environ.get("FANART_API_KEY", ""),  # clé personnelle Fanart.tv (facultative)
        # Sources activées (Réglages > Sources) : coupée, une source garde sa clé mais n'est plus interrogée du tout.
        "tmdb_enabled": True,
        "fanart_enabled": True,
        "path_map": [],  # [{"emby": "/mnt/films", "local": "/media/films"}]
        "import_dir": os.environ.get("IMPORT_DIR", "/import"),
        "write_mode": "file",  # file | api | both
        "refresh_after": True,
        "plex_lock": False,  # Plex : verrou de l'affiche envoyée par l'API (une actualisation ne la remplace plus)
        "dry_run": True,  # simulation par défaut au premier lancement
        "tmdb_languages": TMDB_LANGUAGES,  # dans l'ordre d'affichage ; « null » : affiches sans texte
        "tmdb_min_width": 1000,  # largeur minimale des affiches TMDB (px) ; les plus petites sont masquées
        "tmdb_sort": "rating",  # après la langue : rating (note) | votes | size (taille) | similar (ressemblance)
        "movie_naming": "auto",  # auto | poster | name
        # Connecteur ThePosterDB : désactivé par défaut (voir tpdb.py et le README)
        "tpdb_enabled": False,
        "tpdb_user": "",  # artiste préféré, au choix (aucun par défaut)
        "tpdb_cookie": "",  # en-tête Cookie de votre session (facultatif)
        "tpdb_delay": 3.0,  # secondes entre deux requêtes
        # Dossiers à laisser de côté, en plus de ceux de la variable EXCLUDE_DIRS (voir excluded())
        "exclude_dirs": [],
        # Médiathèques d'Emby coupées dans Réglages > Emby (par leur nom) : Postero les ignore partout
        "skip_libraries": [],
        "scan_every": 0,  # scan automatique d'Emby toutes les N heures (0 : jamais)
        "scan_cron": "",  # ou planning cron (« 0 4 * * * ») : il passe avant scan_every (voir cron.py)
        "analysis_enabled": False,  # analyse des fichiers par ffprobe après chaque scan (statistiques)
        # Taille attendue d'un fichier analysé, en Go, par résolution et codec vidéo : un film, un épisode de série.
        # Au-delà, le titre est « Trop gros » (filtre de la Médiathèque) ; une case vide : pas de limite.
        "size_targets": {k: dict(v) for k, v in SIZE_TARGETS.items()},
        # Score de qualité et recommandations (Réglages › Score, règles de MyMediaLibrary) : barème, règles et seuils
        "score_enabled": True,
        "score_points": {},  # vide : le barème par défaut (score.DEFAULT) ; sinon les tables complètes
        "score_rules": {},  # vide : toutes les règles actives avec leurs seuils par défaut (score.RULES)
        # Notifications Apprise : une adresse par ligne (secrète : elle contient souvent un jeton)
        "notify_url": os.environ.get("NOTIFY_URL", ""),
        "notify_new": True,  # nouveaux titres après un scan automatique
        "notify_badges": True,  # badges de qualité à refaire après un scan automatique
        "notify_repose": True,  # affiches remplacées par le serveur (« À reposer ») après un scan automatique
        "notify_errors": True,  # scan automatique raté, ThePosterDB en pause
        # Radarr (films) et Sonarr (séries) : tags des titres (Réglages > Radarr et Sonarr)
        "radarr_url": os.environ.get("RADARR_URL", ""),
        "radarr_key": os.environ.get("RADARR_API_KEY", ""),
        "sonarr_url": os.environ.get("SONARR_URL", ""),
        "sonarr_key": os.environ.get("SONARR_API_KEY", ""),
        # Nom de la première instance (« Radarr » si vide) ; les suivantes sont dans la base (conns.py)
        "radarr_name": "",
        "sonarr_name": "",
        # Streaming (Réglages > Streaming) : pays des offres, et tag Radarr / Sonarr posé à chaque scan sur les titres
        # dispo sur chaque plateforme abonnée ({"netflix": "netflix"} ; plateforme absente : pas d'abonnement).
        "streaming_country": "FR",
        "streaming_tags": {},
        # Seerr : seconde source de la dispo en streaming, après TMDB (Réglages › Connexions)
        "seerr_url": os.environ.get("SEERR_URL", ""),
        "seerr_key": os.environ.get("SEERR_API_KEY", ""),
        # Activité (reprise d'arr-mcp, 22 décembre 2026) : Prowlarr (indexeurs, santé) et Transmission (file, partage)
        "prowlarr_url": os.environ.get("PROWLARR_URL", ""),
        "prowlarr_key": os.environ.get("PROWLARR_API_KEY", ""),
        "transmission_url": os.environ.get("TRANSMISSION_URL", ""),
        "transmission_user": os.environ.get("TRANSMISSION_USER", ""),
        "transmission_password": os.environ.get("TRANSMISSION_PASSWORD", ""),
        # qBittorrent et ruTorrent (demande du 23 décembre 2026) : branchés comme Transmission
        "qbittorrent_url": os.environ.get("QBITTORRENT_URL", ""),
        "qbittorrent_user": os.environ.get("QBITTORRENT_USER", ""),
        "qbittorrent_password": os.environ.get("QBITTORRENT_PASSWORD", ""),
        "rutorrent_url": os.environ.get("RUTORRENT_URL", ""),
        "rutorrent_user": os.environ.get("RUTORRENT_USER", ""),
        "rutorrent_password": os.environ.get("RUTORRENT_PASSWORD", ""),
        # Clients newsgroup (demande du 25 décembre 2026) : SABnzbd (clé d'API), NZBGet (identifiant et mot de passe)
        "sabnzbd_url": os.environ.get("SABNZBD_URL", ""),
        "sabnzbd_key": os.environ.get("SABNZBD_API_KEY", ""),
        "nzbget_url": os.environ.get("NZBGET_URL", ""),
        "nzbget_user": os.environ.get("NZBGET_USER", ""),
        "nzbget_password": os.environ.get("NZBGET_PASSWORD", ""),
        # Suppression de médias (Réglages › Suppression, choix de Guillaume du 22 décembre 2026) : un titre qui porte
        # un tag protégé n'est jamais supprimé, ni compté dans la place récupérable (mes plateformes, sans tag protégé) ; seules les instances cochées suppriment (« radarr », « sonarr-2 »,
        # « seerr ») : aucune par défaut.
        "protected_tags": ["keep"],
        "delete_allowed": [],
    }


SCAN_EVERY = (0, 1, 6, 12, 24, 168)
TMDB_MIN_WIDTH = (0, 500, 1000, 1500, 2000)
TMDB_SORT = ("rating", "votes", "size", "similar")  # similar : ressemblance avec les affiches posées (similar.py)


def _rules(values) -> list[str]:
    out = []
    for v in values:
        v = str(v).strip().replace("\\", "/")
        if v and v not in out:
            out.append(v)
    return out


def env_excludes() -> list[str]:
    """Dossiers exclus par la variable d'environnement EXCLUDE_DIRS (séparés par « ; » ou un saut de ligne).
    Toujours appliqués, en plus de ceux des réglages."""
    return _rules(re.split(r"[;\n]", os.environ.get("EXCLUDE_DIRS", "")))


def excluded(path: str, rules: list[str]) -> bool:
    """Le chemin Emby tombe-t-il dans un dossier exclu ? Une règle qui contient « / » est un chemin
    (le dossier et tout ce qu'il contient) ; sinon c'est un nom de dossier, cherché à n'importe quel niveau.
    Majuscules ignorées."""
    p = (path or "").replace("\\", "/").rstrip("/").lower()
    if not p:
        return False
    parts = set(p.split("/"))
    for r in rules:
        r = r.lower().rstrip("/")
        if not r:
            continue
        if "/" in r:
            if p == r or p.startswith(r + "/"):
                return True
        elif r in parts:
            return True
    return False


def exclude_rules(cfg: dict | None = None) -> list[str]:
    cfg = cfg or load()
    return _rules(env_excludes() + list(cfg.get("exclude_dirs") or []))


def load() -> dict:
    d = defaults()
    s = stored() or {}
    d.update(s)
    # Ancienne place récupérable (page Streaming, avant la PR 96) : ses tags exclus deviennent les tags protégés ;
    # « Inclure » disparaît (les filtres se cumulent : mes plateformes et sans tag protégé).
    if "protected_tags" not in s and s.get("recoverable_exclude"):
        d["protected_tags"] = s["recoverable_exclude"]
    for k in ("recoverable_include", "recoverable_exclude"):
        d.pop(k, None)
    # Enregistrée avant que l'ordre compte, l'ancienne valeur par défaut suit la nouvelle (sans texte d'abord).
    if d.get("tmdb_languages") == OLD_TMDB_LANGUAGES:
        d["tmdb_languages"] = TMDB_LANGUAGES
    return d


def tmdb_languages(value) -> str:
    """Codes de langue TMDB (« fr », « en »…, « null » pour sans texte), dans l'ordre voulu, sans doublon."""
    out = []
    for v in re.split(r"[,\s]+", str(value or "").lower()):
        if (v == "null" or re.fullmatch(r"[a-z]{2}", v)) and v not in out:
            out.append(v)
    return ",".join(out) or TMDB_LANGUAGES


def arr_url(value) -> str:
    """Adresse de Radarr ou de Sonarr : http:// ajouté s'il manque (« radarr:7878 »), sans / final. Reprise en lien
    dans la fiche d'un titre : tout ce qui n'est pas une adresse http ou https est refusé (chaîne vide)."""
    v = str(value or "").strip().rstrip("/")
    if v and not re.match(r"[a-z][a-z0-9+.-]*://", v, re.I):
        v = "http://" + v
    return v if re.fullmatch(r"https?://[^\s\"'<>]+", v, re.I) else ""


def tag_label(value) -> str:
    """Nom de tag accepté par Radarr et Sonarr : minuscules, chiffres et tirets, 40 caractères au plus."""
    v = str(value or "").strip().lower().replace(" ", "-")
    return v if re.fullmatch(r"[a-z0-9][a-z0-9-]{0,39}", v) else ""


def size_targets(value) -> dict:
    """Tailles attendues (Go) : seulement les types, résolutions et codecs connus, de 0,1 à 1000 Go."""
    out: dict[str, dict[str, float]] = {k: {} for k in SIZE_KINDS}
    for kind, cells in (value if isinstance(value, dict) else {}).items():
        if kind not in out or not isinstance(cells, dict):
            continue
        for cell, gb in cells.items():
            res, _, codec = str(cell).partition("|")
            if res not in SIZE_RES or codec not in SIZE_CODECS:
                continue
            try:
                v = round(float(str(gb).replace(",", ".")), 2)
            except (TypeError, ValueError):
                continue
            if 0.1 <= v <= 1000:
                out[kind][cell] = v
    return out


def _clean(key, value):
    if key == "size_targets":
        return size_targets(value)
    if key == "score_points":
        from . import score  # import tardif : score importe ce module

        return score.clean_points(value)
    if key == "score_rules":
        from . import score

        return score.clean_rules(value)
    if key == "server_kind":
        return server_kind(value)
    if key == "write_mode":
        return value if value in ("file", "api", "both") else "file"
    if key == "movie_naming":
        return value if value in ("auto", "poster", "name") else "auto"
    if key in ("refresh_after", "plex_lock", "dry_run", "tpdb_enabled", "tmdb_enabled", "fanart_enabled", "notify_new", "notify_badges", "notify_repose", "notify_errors",
               "analysis_enabled", "score_enabled"):
        return bool(value)
    if key == "tpdb_delay":
        try:
            return max(1.0, min(30.0, float(value)))
        except (TypeError, ValueError):
            return 3.0
    if key == "tpdb_user":
        v = str(value).strip()
        return v if re.fullmatch(r"[A-Za-z0-9_.-]{1,40}", v) else ""
    if key == "notify_url":
        return "\n".join(u.strip() for u in str(value).splitlines() if u.strip())
    if key == "tpdb_cookie":
        return str(value).replace("\n", " ").replace("\r", " ").strip()
    if key in ("radarr_url", "sonarr_url", "seerr_url", "prowlarr_url", "transmission_url", "qbittorrent_url", "rutorrent_url",
               "sabnzbd_url", "nzbget_url"):
        return arr_url(value)
    if key in ("transmission_user", "qbittorrent_user", "rutorrent_user", "nzbget_user"):
        return str(value or "").strip()[:100]
    if key == "scan_cron":
        from .cron import clean  # import tardif, comme streaming
        return clean(value)
    if key == "delete_allowed":
        vals = value if isinstance(value, list) else str(value or "").split(",")
        return list(dict.fromkeys(v for v in (str(x).strip() for x in vals) if re.fullmatch(r"(radarr|sonarr)(-\d+)?|seerr", v)))
    if key == "protected_tags":
        vals = value if isinstance(value, list) else str(value or "").split(",")
        return list(dict.fromkeys(t for t in (tag_label(v) for v in vals) if t))[:20]
    if key == "streaming_country":
        v = str(value).strip().upper()
        return v if re.fullmatch(r"[A-Z]{2}", v) else "FR"
    if key == "streaming_tags":
        from .streaming import PLATFORMS  # import tardif : streaming importe config
        out = {}
        for k, v in (value if isinstance(value, dict) else {}).items():
            v = tag_label(v)
            if k in PLATFORMS and v:
                out[k] = v
        return out
    if key == "scan_every":
        try:
            v = int(value)
        except (TypeError, ValueError):
            return 0
        return v if v in SCAN_EVERY else 0
    if key == "tmdb_languages":
        return tmdb_languages(value)
    if key == "tmdb_min_width":
        try:
            v = int(value)
        except (TypeError, ValueError):
            return 1000
        return v if v in TMDB_MIN_WIDTH else 1000
    if key == "tmdb_sort":
        return value if value in TMDB_SORT else "rating"
    if key == "exclude_dirs":
        if isinstance(value, str):
            value = value.splitlines()
        return _rules(value or [])
    if key == "skip_libraries":
        out = []
        for v in value if isinstance(value, list) else []:
            v = str(v).strip()
            if v and v not in out:
                out.append(v)
        return out
    if key == "path_map":
        out = []
        for row in value or []:
            e = str(row.get("emby", "")).strip()
            loc = str(row.get("local", "")).strip()
            if e and loc:
                out.append({"emby": e, "local": loc})
        return out
    return str(value).strip()


def same_place(a: str, b: str) -> bool:
    """Deux adresses du même service : même hôte et même port (le chemin peut changer)."""
    from urllib.parse import urlparse
    pa, pb = urlparse(str(a or "").strip().lower()), urlparse(str(b or "").strip().lower())
    try:
        return (pa.hostname, pa.port or {"https": 443}.get(pa.scheme, 80)) == (
            pb.hostname, pb.port or {"https": 443}.get(pb.scheme, 80))
    except ValueError:
        return False


def key_moved(old_url: str, new_url, key) -> bool:
    """Une clé enregistrée resterait sans être retapée alors que l'adresse change d'hôte ou de port."""
    return bool(old_url) and new_url not in (None, "") and not (key and str(key).strip()) and not same_place(old_url, new_url)


def save(patch: dict) -> dict:
    with _lock:
        cur = load()
        known = defaults()
        for uk, sks in URL_SECRETS.items():
            if uk in patch and any(cur.get(k) for k in sks) and key_moved(cur.get(uk), patch[uk], "".join(
                    str(patch.get(k) or "") for k in sks)):
                from .errors import UserError
                from .i18n import tr
                name = server_name(cur) if uk == "emby_url" else SERVICE_NAMES.get(uk[:-4], uk[:-4])
                raise UserError(tr("L'adresse de {name} a changé d'hôte ou de port : retapez sa clé ou son mot de passe",
                                   name=name))
        for k, v in patch.items():
            if k not in known:
                continue
            if k in SECRET_KEYS and (v is None or v == ""):
                continue  # une clé vide ne remplace pas la clé enregistrée
            cur[k] = _clean(k, v)
        _write(cur)
        return cur


def forget(keys) -> dict:
    """Efface des réglages, clés comprises (« Déconnecter » dans Réglages › Connexions) : ils reviennent à vide,
    pas à la valeur d'environnement, qui reviendrait au prochain chargement sinon."""
    with _lock:
        cur = load()
        for k in keys:
            if k in cur:
                cur[k] = ""
        _write(cur)
        return cur


def _write(cur: dict) -> None:
    with _lock:
        c = _db()
        try:
            with c:
                c.execute("INSERT OR REPLACE INTO settings VALUES(1, ?)", (json.dumps(cur, ensure_ascii=False),))
        finally:
            c.close()
    _protect()


def restore(data: dict | None) -> None:
    """Remet des réglages tels quels (None : comme jamais enregistrés). Pour les tests."""
    with _lock:
        if data is None:
            c = _db()
            try:
                with c:
                    c.execute("DELETE FROM settings")
            finally:
                c.close()
        else:
            _write(data)


def public(cfg: dict | None = None) -> dict:
    """Réglages sans les clés (le navigateur ne les revoit jamais)."""
    cfg = dict(cfg or load())
    for k in SECRET_KEYS:
        cfg[k + "_set"] = bool(cfg.pop(k, ""))
    cfg["exclude_dirs_env"] = env_excludes()
    return cfg
