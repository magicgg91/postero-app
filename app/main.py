"""API et interface web de Postero (affiches pour Emby, Jellyfin et Plex)."""
import hashlib
import io
import os
import posixpath
import re
import logging
import threading
import time
from collections import OrderedDict
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal
from urllib.parse import urlencode, urlparse

import httpx
from fastapi import FastAPI, File, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.gzip import DEFAULT_EXCLUDED_CONTENT_TYPES, GZipMiddleware
from PIL import Image, UnidentifiedImageError
from pydantic import BaseModel

from . import auth, changelog, config, db, fanart, fonts, manual, notify, paths, render, tpdb
from .emby import Emby
from .plex import Plex
from .images import open_image
from .importer import EXT as IMPORT_EXT
from .importer import INDEX
from .tmdb import IMG, PATH_RE, Tmdb, logos_from, posters_from
from .errors import UserError

STATIC = Path(__file__).parent / "static"
@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Démarrage : dossier de données, base, index des imports, scan automatique. Arrêt : le scan automatique
    s'arrête et les tâches de fond finissent le titre en cours."""
    check_data_dir()
    db.init()
    changelog.init_news(existing_install=_has_data())
    INDEX.build(config.load()["import_dir"])
    BgJob.STOP.clear()
    AUTO.start()
    yield
    AUTO.stop.set()
    BgJob.stop_all()


app = FastAPI(title="Postero", lifespan=lifespan)


def make_emby(cfg: dict | None = None) -> Emby | Plex:
    """Client du serveur choisi dans les Réglages. Plex a son propre client, avec la même interface."""
    cfg = cfg or config.load()
    kind = config.server_kind(cfg.get("server_kind"))
    if kind == "plex":
        return Plex(cfg["emby_url"], cfg["emby_key"])
    return Emby(cfg["emby_url"], cfg["emby_key"], kind=kind)


def _detect_other(cfg: dict, emby) -> str | None:
    """Type du serveur qui répond quand ce n'est pas celui choisi : Plex derrière un choix Emby ou Jellyfin,
    ou l'inverse. None si rien ne répond comme un autre serveur connu."""
    try:
        if emby.kind == "plex":
            return Emby(cfg["emby_url"], "-", transport=getattr(emby.c, "_transport", None)).detect()
        return Plex(cfg["emby_url"], "-", transport=getattr(emby.c, "_transport", None)).detect()
    except (ValueError, httpx.HTTPError):
        return None


def make_tmdb(cfg: dict | None = None) -> Tmdb:
    cfg = cfg or config.load()
    return Tmdb(cfg["tmdb_key"])


# --- sécurité / erreurs -------------------------------------------------------
# Chemins ouverts sans session : page de connexion et ce qu'elle charge, santé du conteneur.
# Accessible sans connexion (page de connexion et ce qu'elle charge). Comparé au chemin normalisé : un chemin
# avec « .. » ou « // » n'est jamais public.
PUBLIC_PATHS = {"/api/health", "/static/style.css", "/static/login.js", "/static/boot.js", "/manifest.webmanifest",
                "/sw.js", "/static/offline.html"}
PUBLIC_PREFIXES = ("/auth/", "/static/icons/", "/static/fonts/")
UNSAFE = {"POST", "PUT", "PATCH", "DELETE"}


def _is_public_path(path: str) -> bool:
    if posixpath.normpath(path) != path.rstrip("/") and path != "/":
        return False
    return path in PUBLIC_PATHS or path.startswith(PUBLIC_PREFIXES)


def _same_origin(request: Request) -> bool:
    """Requête qui modifie quelque chose : refusée si elle vient d'un autre site. Le navigateur le dit par
    l'en-tête Origin, ou à défaut Sec-Fetch-Site ; sans l'un ni l'autre, ce n'est pas un navigateur (script)."""
    if request.method not in UNSAFE:
        return True
    origin = request.headers.get("origin")
    if origin is None:
        return request.headers.get("sec-fetch-site", "same-origin") in ("same-origin", "none")
    host = urlparse(origin).netloc
    public = urlparse(os.environ.get("PUBLIC_URL") or "").netloc
    return host in {request.headers.get("host", ""), public} - {""}


def client_ip(request: Request) -> str:
    """Adresse du visiteur (celle que donne le reverse proxy s'il est déclaré dans FORWARDED_ALLOW_IPS)."""
    return request.client.host if request.client else "?"


@app.middleware("http")
async def require_login(request: Request, call_next):
    path = request.url.path
    if not _same_origin(request):
        return JSONResponse({"detail": "Requête venue d'un autre site refusée"}, status_code=403)
    if not auth.enabled() or _is_public_path(path):
        return await call_next(request)
    sess = auth.read_session(request.cookies.get(auth.COOKIE))
    if sess:
        request.state.user = sess
        return await call_next(request)
    given = auth.basic_password(request.headers.get("authorization", ""))
    if given is not None:  # scripts : en-tête Basic avec APP_PASSWORD, freiné comme le formulaire
        ip = client_ip(request)
        wait = auth.password_wait(ip)
        if wait:
            return JSONResponse({"detail": f"Trop d'essais : réessayez dans {wait} s"}, status_code=429,
                                headers={"Retry-After": str(wait)})
        if auth.password_ok(ip, given):
            request.state.user = {"u": "script", "via": "basic"}
            return await call_next(request)
    if path.startswith("/api/"):
        return JSONResponse({"detail": "Connexion nécessaire"}, status_code=401)
    target = path + (f"?{request.url.query}" if request.url.query else "")
    return RedirectResponse("/auth/login?" + urlencode({"next": target}), status_code=303)


@app.middleware("http")
async def revalidate_ui(request: Request, call_next):
    """Interface (pages, CSS, JS) : le navigateur revérifie à chaque chargement (304 si rien n'a changé).
    Sans cela, il peut garder une ancienne feuille de style des heures après une mise à jour."""
    resp = await call_next(request)
    p = request.url.path
    if p.startswith("/static/") and resp.status_code == 200 and (
            request.query_params.get("v") or p.startswith(("/static/fonts/", "/static/icons/"))):
        # Adresse versionnée (?v=empreinte) ou fichier qui ne change pas : gardé un an sans revérifier.
        resp.headers.setdefault("Cache-Control", "public, max-age=31536000, immutable")
    elif p in ("/", "/manifest.webmanifest", "/sw.js") or (
            p.startswith("/static/") and p.endswith((".css", ".js", ".html"))):
        resp.headers.setdefault("Cache-Control", "no-cache")
    if not p.startswith("/static/"):
        resp.headers.setdefault("X-Robots-Tag", "noindex, nofollow")  # outil privé : jamais dans les moteurs
    return resp


# Compression des réponses texte (JSON, pages, scripts) ; les images et polices sont déjà compressées.
app.add_middleware(GZipMiddleware, minimum_size=1024, compresslevel=6,
                   exclude_content_types=DEFAULT_EXCLUDED_CONTENT_TYPES + (
                       "image/jpeg", "image/png", "image/webp", "font/woff2"))


# En-têtes de sécurité sur toutes les réponses. Scripts : seulement ceux de Postero ; images : Postero, et les
# vignettes TMDB et Fanart.tv que le navigateur charge directement ; jamais dans un cadre d'un autre site.
CSP = "; ".join([
    "default-src 'self'", "script-src 'self'", "style-src 'self' 'unsafe-inline'",
    "img-src 'self' data: blob: https://image.tmdb.org https://assets.fanart.tv", "font-src 'self'",
    "connect-src 'self'", "manifest-src 'self'", "worker-src 'self'", "object-src 'none'",
    "frame-ancestors 'none'", "base-uri 'none'", "form-action 'self'",
])
SECURITY_HEADERS = {
    "Content-Security-Policy": CSP,
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "same-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=(), usb=()",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
}


def _https(request: Request) -> bool:
    return request.url.scheme == "https" or request.headers.get("x-forwarded-proto", "").split(",")[0].strip() == "https"


@app.middleware("http")
async def security_headers(request: Request, call_next):
    resp = await call_next(request)
    for k, v in SECURITY_HEADERS.items():
        resp.headers.setdefault(k, v)
    if _https(request):  # HSTS n'a de sens (et n'est lu) qu'en HTTPS
        resp.headers.setdefault("Strict-Transport-Security", "max-age=15552000")
    return resp


@app.exception_handler(ValueError)
async def value_error(request: Request, exc: ValueError):
    """Message montré tel quel s'il a été écrit pour la personne (UserError) ; sinon un message neutre, et le détail
    au journal du conteneur."""
    if isinstance(exc, UserError):
        return JSONResponse({"detail": str(exc)}, status_code=400)
    log.warning("requête refusée (%s %s) : %r", request.method, request.url.path, exc)
    return JSONResponse({"detail": "Requête invalide"}, status_code=400)


@app.exception_handler(UnidentifiedImageError)
async def unreadable_image(_, exc: UnidentifiedImageError):
    return JSONResponse({"detail": "Image illisible : JPEG, PNG ou WebP seulement"}, status_code=400)


@app.exception_handler(httpx.HTTPStatusError)
async def http_status_error(_, exc: httpx.HTTPStatusError):
    host = exc.request.url.host
    return JSONResponse({"detail": f"{host} a répondu {exc.response.status_code}"}, status_code=502)


@app.exception_handler(httpx.HTTPError)
async def http_error(_, exc: httpx.HTTPError):
    return JSONResponse({"detail": f"Connexion impossible ({type(exc).__name__})"}, status_code=502)


def check_data_dir() -> None:
    """Arrête le démarrage avec un message clair si le dossier de données n'est pas accessible en écriture."""
    d = config.DATA_DIR
    try:
        d.mkdir(parents=True, exist_ok=True)
        probe = d / ".ecriture-test"
        probe.write_bytes(b"")
        probe.unlink()
    except OSError as e:
        uid, gid = os.getuid(), os.getgid()
        raise RuntimeError(
            f"Impossible d'écrire dans {d} ({e.strerror or e}). Le conteneur tourne avec l'utilisateur {uid}:{gid} : "
            f"donnez-lui le dossier monté sur {d}, par exemple avec « sudo chown -R {uid}:{gid} data import » "
            "dans le dossier du docker-compose.yml, puis relancez le conteneur."
        ) from None


log = logging.getLogger("postero")


@app.api_route("/api/health", methods=["GET", "HEAD"])
def health():
    return {"ok": True}


def _has_data() -> bool:
    """Installation déjà utilisée (titres scannés, affiches posées ou réglages enregistrés) ?"""
    with db.conn() as c:
        used = c.execute("SELECT EXISTS(SELECT 1 FROM items) OR EXISTS(SELECT 1 FROM history)").fetchone()[0]
    return bool(used) or db.meta_get("libraries") is not None or (config.DATA_DIR / "settings.json").exists()


# --- à propos, quoi de neuf ---------------------------------------------------
@app.get("/api/news")
def news():
    return {**changelog.news_state(), "entries": changelog.ENTRIES}


@app.post("/api/news")
def news_mark(body: dict):
    return changelog.mark(seen=body.get("seen"), dismissed=body.get("dismissed"))


@app.get("/api/about")
def about():
    """Version installée, liens du projet et sources d'affiches actives (réservé aux personnes connectées)."""
    cfg = config.load()
    sources = [k for k, on in (("tmdb", cfg["tmdb_enabled"] and cfg["tmdb_key"]),
                               ("fanart", cfg["fanart_enabled"] and cfg["fanart_key"]),
                               ("tpdb", cfg["tpdb_enabled"])) if on]
    return {"commit": changelog.installed_commit(), "version": changelog.VERSION, "repo": changelog.REPO,
            "developer": changelog.DEVELOPER, "check": not changelog.check_disabled(), "sources": sources}


@app.get("/api/update-check")
def update_check(force: bool = False):
    return changelog.update_check(force)


# --- réglages -----------------------------------------------------------------
def _public(cfg: dict | None = None) -> dict:
    """Réglages pour le navigateur, avec l'état du scan (dernier passage, prochain passage automatique)."""
    out = config.public(cfg)
    out["scan"] = {"last": db.meta_get("last_scan"), "auto_error": db.meta_get("auto_scan_error"), "next": _next_scan(out)}
    return out


def _next_scan(cfg: dict | None = None) -> float | None:
    """Prochain scan automatique (jamais avant maintenant), ou None si le scan automatique est coupé."""
    every = (cfg or config.load())["scan_every"]
    if not every:
        return None
    last = db.meta_get("last_scan")
    return max((last or time.time()) + every * 3600, time.time())


@app.get("/api/settings")
def get_settings():
    return _public()


@app.put("/api/settings")
def put_settings(patch: dict):
    cfg = config.save(patch)
    if "import_dir" in patch:
        INDEX.build(cfg["import_dir"])
    return _public(cfg)


def _why(e: Exception) -> str:
    """Cause d'un échec de connexion, en quelques mots."""
    if isinstance(e, httpx.HTTPStatusError):
        code = e.response.status_code
        if code in (401, 403):
            return f"clé refusée ({code})"
        if code == 404:
            return "adresse introuvable (404)"
        return f"erreur {code} du serveur"
    if isinstance(e, httpx.TimeoutException):
        return "pas de réponse"
    if isinstance(e, httpx.ConnectError):
        return "serveur injoignable"
    if isinstance(e, httpx.InvalidURL | httpx.UnsupportedProtocol):
        return "adresse invalide"
    msg = str(e) or type(e).__name__
    if "non renseignée" in msg:  # le service est déjà nommé à côté
        return "URL non renseignée" if msg.startswith("URL") else "clé non renseignée"
    if "refusée" in msg:
        return "clé refusée"
    return msg


@app.post("/api/settings/test")
def test_settings(part: str = "", kind: str = ""):
    """Teste les connexions de la partie ouverte des Réglages : « emby », « sources » (TMDB, et Fanart.tv si
    sa clé est renseignée) ; sans partie, tout, avec le dossier d'import. kind : type de serveur affiché dans
    Réglages › Serveur, choisi mais peut-être pas encore enregistré (c'est lui qui est vérifié)."""
    cfg = config.load()
    if kind:
        cfg = {**cfg, "server_kind": config.server_kind(kind)}
    out = {}
    if part in ("", "emby"):
        try:
            emby = make_emby(cfg)
            # Le type choisi dans Réglages > Serveur est vérifié : un Jellyfin pris pour un Emby (ou l'inverse)
            # répondrait mal ou pas du tout, avec un message trompeur.
            found = emby.detect() or _detect_other(cfg, emby)
            if found and found != emby.kind:
                raise UserError(f"Ce serveur est un {config.SERVERS[found][0]}, pas un {config.server_name(cfg)}")
            info = emby.ping()
            # Page publique muette : Jellyfin se nomme aussi dans /System/Info (Emby y répond sans nom de produit).
            if not found and emby.kind == "emby" and "jellyfin" in str(info.get("ProductName") or "").lower():
                raise UserError(f"Ce serveur est un Jellyfin, pas un {config.server_name(cfg)}")
            out["emby"] = {"ok": True, "detail": f"{info.get('ServerName', config.server_name(cfg))} {info.get('Version', '')}".strip()}
            try:  # médiathèques et types lus dès le test, pour Réglages > Emby (un échec ici ne change pas le test)
                _read_libraries(emby)
            except (ValueError, httpx.HTTPError):
                pass
        except (ValueError, httpx.HTTPError) as e:
            out["emby"] = {"ok": False, "detail": _why(e)}
    if part in ("", "sources"):
        if cfg["tmdb_enabled"]:  # source coupée : pas testée, pas interrogée
            try:
                make_tmdb(cfg).ping()
                out["tmdb"] = {"ok": True, "detail": "clé valide"}
            except (ValueError, httpx.HTTPError) as e:
                out["tmdb"] = {"ok": False, "detail": _why(e)}
        if cfg["fanart_enabled"] and cfg["fanart_key"]:
            try:
                make_fanart(cfg).ping()
                out["fanart"] = {"ok": True, "detail": "clé valide"}
            except (ValueError, httpx.HTTPError) as e:
                out["fanart"] = {"ok": False, "detail": _why(e)}
    if part == "":
        root = Path(cfg["import_dir"])
        out["import"] = {"ok": root.is_dir(), "detail": f"{len(INDEX.local)} affiche(s) indexée(s)" if root.is_dir() else "dossier introuvable"}
    return out


# --- scan Emby ----------------------------------------------------------------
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
        "added": it.get("DateCreated") or "",
        "quality": ",".join(_quality(it)),
        "qkey": it.get("_qkey") or "",  # Plex : signature des fichiers du film, pour sa qualité complète
    }


def _full_quality(it: dict, cfg: dict | None = None) -> dict:
    """Plex : le scan ne lit que la liste (4K seulement). HDR, Dolby Vision et Atmos sont lus dans la fiche du film
    quand il le faut (titre ouvert, lot avec badges), une fois, puis gardés tant que ses fichiers ne changent pas."""
    cfg = cfg or config.load()
    if cfg["server_kind"] != "plex" or it.get("type") != "Movie" or not it.get("qkey") or it.get("qdone") == it["qkey"]:
        return it
    try:
        q = ",".join(_quality({"Type": "Movie", "MediaStreams": make_emby(cfg).streams_of(it["id"])}))
    except (httpx.HTTPError, ValueError, AttributeError):
        return it  # serveur injoignable : la qualité de la liste reste, relue à la prochaine ouverture
    db.set_quality(it["id"], q, it["qkey"])
    return {**it, "quality": q, "qdone": it["qkey"]}


SCAN_LOCK = threading.Lock()
# Types de titres dont Postero sait poser l'affiche, dans l'ordre des filtres. Tout le reste (médiathèques, leurs noms,
# leur contenu, les types présents) vient d'Emby à chaque scan.
TYPES = ("Movie", "Series", "Season", "BoxSet")


@app.post("/api/scan")
def scan():
    with SCAN_LOCK:  # un seul scan à la fois (bouton et scan automatique)
        r = _scan()
        r.pop("new", None)
        return r


def _read_libraries(emby) -> list[dict]:
    """Médiathèques d'Emby et leur type (movies, tvshows, boxsets, playlists…), gardés pour Réglages > Emby :
    lus à chaque scan et dès le test de la connexion, avant tout scan."""
    libs = emby.libraries()
    if not isinstance(libs, list):
        raise UserError(f"Réponse inattendue {config.server_de()} pour les médiathèques")
    db.meta_set("libraries", [lib.get("Name", "") for lib in libs])
    db.meta_set("library_kinds", {lib.get("Name", ""): (lib.get("CollectionType") or "").lower() for lib in libs})
    return libs


def _scan(auto: bool = False):
    """Relit les bibliothèques d'Emby. Chaque scan, réussi ou non, est noté (durée, titres ajoutés et retirés)."""
    t0 = time.time()
    try:
        emby = make_emby()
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
    return {"total": len(rows), "counts": counts, "new": new}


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
        every = config.load()["scan_every"]
        if not every:
            return False
        last = max(db.meta_get("last_scan") or 0, db.meta_get("auto_scan_try") or 0)
        return (now or time.time()) - last >= every * 3600

    def run_once(self) -> bool:
        """Lance le scan s'il est dû ; True si un scan a eu lieu."""
        if not self.due() or not SCAN_LOCK.acquire(blocking=False):
            return False
        try:
            r = _scan(auto=True)
            db.meta_set("auto_scan_error", None)
            cfg = config.load()  # pas de notification pour une médiathèque coupée
            notify.new_titles(cfg, [n for n in r["new"] if n["library"] not in set(cfg.get("skip_libraries") or [])])
            return True
        except Exception as e:  # Emby injoignable, clé refusée… : on réessaiera au prochain passage
            msg = str(e) or type(e).__name__
            if not db.meta_get("auto_scan_error"):  # une seule notification jusqu'au prochain scan réussi
                notify.error(config.load(), f"scan automatique {config.server_de()} raté", msg)
            db.meta_set("auto_scan_error", {"at": time.time(), "message": msg})
            db.meta_set("auto_scan_try", time.time())  # pas de nouvel essai avant la prochaine échéance
            log.warning("Scan automatique d'Emby impossible : %s", e)
            return False
        finally:
            SCAN_LOCK.release()

    def _loop(self) -> None:
        while not self.stop.wait(60):
            try:
                self.run_once()
            except Exception:  # la boucle ne doit jamais s'arrêter
                log.exception("Scan automatique")


AUTO = AutoScan()


# --- liste des titres ---------------------------------------------------------
def _by_id(skipped: bool = False):
    """Titres connus, sans ceux des dossiers exclus (variable EXCLUDE_DIRS et réglages) ni des médiathèques
    coupées dans Réglages > Emby (skipped=True les garde) : appliqué à la lecture, un changement de règle
    prend effet tout de suite, sans nouveau scan."""
    cfg = config.load()
    rules = config.exclude_rules(cfg)
    skip = set() if skipped else set(cfg.get("skip_libraries") or [])
    return {i["id"]: i for i in db.all_items()
            if i["library"] not in skip and not (rules and config.excluded(i["path"], rules))}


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
SORTS = ("alpha", "added", "year", "year_asc")


def _is_new(it: dict) -> bool:
    return (it.get("first_seen") or 0) > time.time() - NEW_DAYS * 86400


def _year(it: dict, by_id: dict):
    y = it.get("year")
    if not y and it["type"] == "Season":  # une saison sans année prend celle de sa série
        y = (by_id.get(it.get("parent_id") or "") or {}).get("year")
    return y


def _sorted(items: list[dict], sort: str, by_id: dict) -> list[dict]:
    """Ordre de la grille. La base rend l'ordre alphabétique ; les autres tris sont stables (à égalité, alphabétique)."""
    if sort == "added":  # ajout récent d'abord (date d'ajout dans Emby)
        return sorted(items, key=lambda it: it.get("added") or "", reverse=True)
    if sort == "year":  # année récente d'abord, titres sans année à la fin
        return sorted(items, key=lambda it: (_year(it, by_id) is not None, _year(it, by_id) or 0), reverse=True)
    if sort == "year_asc":
        return sorted(items, key=lambda it: (_year(it, by_id) is None, _year(it, by_id) or 0))
    return items


class Filters(BaseModel):
    type: str = ""
    library: str = ""
    q: str = ""
    status: str = "all"
    missing: bool = False  # sans affiche dans Emby
    new: bool = False  # apparus depuis NEW_DAYS jours
    sort: str = "alpha"


def _walk(by_id: dict, f: Filters, keep_id: str | None = None):
    """Parcourt les titres dans l'ordre de la grille et donne, pour chacun qui passe le type et la recherche :
    (titre, statut, affiches importées, passe la bibliothèque, passe les cases, passe le statut).
    keep_id : ce titre passe toujours (fiche ouverte dont le statut a changé)."""
    applied, decided = db.applied_item_ids(), db.decisions()
    qn = f.q.lower().strip()
    for it in _sorted(list(by_id.values()), f.sort if f.sort in SORTS else "alpha", by_id):
        keep = it["id"] == keep_id
        if not keep and f.type and it["type"] != f.type:
            continue
        if not keep and qn and qn not in _display(it).lower() and qn not in (it["original"] or "").lower():
            continue
        s, matches = _status(it, by_id, applied, decided)
        lib_ok = keep or not f.library or it["library"] == f.library
        flags_ok = keep or ((not f.missing or not it["has_primary"]) and (not f.new or _is_new(it)))
        yield it, s, matches, lib_ok, flags_ok, keep or _keep(s, f.status)


@app.get("/api/items")
def list_items(type: str = "", library: str = "", q: str = "", status: str = "all", missing: bool = False,
               new: bool = False, sort: str = "alpha", limit: int = 60, offset: int = 0):
    by_id = _by_id()
    # Les saisons ne sont pas une catégorie (choix du 9 décembre 2026) : la grille d'une médiathèque de séries
    # ne montre que les séries, les saisons sont comptées à côté (« 310 · 1 599 saisons ») et s'ouvrent depuis
    # la fiche de leur série. type=Season les liste encore (ancien lien, API).
    f = Filters(type="" if type != "Season" else type, library=library, q=q, status=status, missing=missing, new=new, sort=sort)
    out = []
    # Compteurs de la barre latérale, chacun avec les autres filtres : par statut, par médiathèque (sans le type :
    # toutes les catégories restent dans le panneau), saisons par médiathèque, et pour les cases « sans affiche »
    # et « nouveaux » (sans compter ces deux cases elles-mêmes).
    counts = {"todo": 0, "redhead": 0, "done": 0, "ignored": 0, "all": 0, "missing": 0, "new": 0}
    lib_counts: dict[str, int] = {}
    lib_seasons: dict[str, int] = {}
    for it, s, matches, lib_ok, flags_ok, status_ok in _walk(by_id, f):
        season = it["type"] == "Season" and type != "Season"
        if flags_ok and status_ok:
            c = lib_seasons if season else lib_counts
            c[it["library"]] = c.get(it["library"], 0) + 1
        if season or not lib_ok or (type and it["type"] != type):
            continue
        if status_ok:
            counts["missing"] += not it["has_primary"]
            counts["new"] += _is_new(it)
        if not flags_ok:
            continue
        for k in ("todo", "redhead", "done", "ignored", "all"):
            counts[k] += _keep(s, k)
        if status_ok:
            out.append({**it, "display": _display(it), "status": s, "redhead": len(matches), "new": _is_new(it)})
    page = out[offset: offset + limit]
    _season_badges(page, by_id)
    return {"total": len(out), "items": page, **_libraries(by_id), "counts": counts, "lib_counts": lib_counts,
            "lib_seasons": lib_seasons, "new_days": NEW_DAYS, "last_scan": db.meta_get("last_scan")}


def _season_badges(page: list[dict], by_id: dict):
    """Pour chaque série de la page : ses saisons et celles qui restent à traiter (badge de la vignette)."""
    series = {it["id"]: it for it in page if it["type"] == "Series"}
    if not series:
        return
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


@app.get("/api/emby/libraries")
def emby_libraries():
    """Médiathèques d'Emby vues au dernier scan (ordre d'Emby) : type dans Emby, titres par type, gérée
    (au moins un film, une série, une saison ou une collection) et coupée ou non dans Réglages > Emby."""
    skip = set(config.load().get("skip_libraries") or [])
    counts: dict[str, dict] = {}
    for it in _by_id(skipped=True).values():
        c = counts.setdefault(it["library"], {})
        c[it["type"]] = c.get(it["type"], 0) + 1
    if db.meta_get("library_kinds") is None:  # types jamais lus (version précédente) : on les lit une fois
        try:
            _read_libraries(make_emby())
        except (ValueError, httpx.HTTPError):
            pass
    kinds = db.meta_get("library_kinds") or {}
    order = db.meta_get("libraries") or []
    names = order + sorted((n for n in counts if n not in order), key=str.casefold)
    # Gérée : d'après son contenu au dernier scan ; avant tout scan, d'après son type dans Emby.
    scanned = db.meta_get("last_scan") is not None
    return [{"name": n, "kind": kinds.get(n), "counts": {t: counts[n][t] for t in TYPES if t in counts.get(n, {})},
             "managed": n in counts or (not scanned and kinds.get(n) in VIDEO_KINDS), "scanned": scanned,
             "enabled": n not in skip} for n in names]


@app.get("/api/items/{item_id}")
def item_detail(item_id: str):
    by_id = _by_id()
    it = by_id.get(item_id)
    if not it:
        raise HTTPException(404, "Titre inconnu : lancer un scan")
    cfg = config.load()
    it = by_id[item_id] = _full_quality(it, cfg)
    applied, decided = db.applied_item_ids(), db.decisions()
    s, matches = _status(it, by_id, applied, decided)
    target = None
    try:
        if it["type"] == "BoxSet":
            raise LookupError(f"Collection {config.server_name(cfg)} : l'affiche est envoyée par l'API "
                              f"{config.server_de(cfg)} seulement (pas de fichier), "
                              "avec une sauvegarde de l'affiche actuelle.")
        t = paths.target_for(it, by_id, cfg["path_map"], cfg["movie_naming"], cfg["server_kind"])
        target = {"dir": str(t["dir"]), "file": t["base"] + ".jpg", "reason": t["reason"], "dir_exists": t["dir"].is_dir()}
    except ValueError as e:
        target = {"error": str(e)}
    except LookupError as e:
        target = {"api_only": str(e)}
    return {**it, "display": _display(it), "status": s, "redhead": matches, "target": target,
            "applied_count": len(db.active_history(item_id))}


@app.get("/api/items/{item_id}/neighbors")
def item_neighbors(item_id: str, type: str = "", library: str = "", q: str = "", status: str = "all",
                   missing: bool = False, new: bool = False, sort: str = "alpha"):
    """Titres précédent et suivant dans la liste filtrée (même ordre que la grille, toutes pages confondues).
    Le titre ouvert reste dans la liste même s'il ne passe plus le filtre (statut changé après un enregistrement)."""
    by_id = _by_id()
    if item_id not in by_id:
        raise HTTPException(404, "Titre inconnu")
    f = Filters(type=type, library=library, q=q, status=status, missing=missing, new=new, sort=sort)
    # Comme la grille : sans les saisons (sauf type=Season), mais la saison ouverte depuis sa série y reste.
    seq = [it for it, _s, _m, lib_ok, flags_ok, status_ok in _walk(by_id, f, keep_id=item_id)
           if lib_ok and flags_ok and status_ok and (it["type"] != "Season" or type == "Season" or it["id"] == item_id)]
    i = next(n for n, it in enumerate(seq) if it["id"] == item_id)

    def pack(j: int):
        return {"id": seq[j]["id"], "display": _display(seq[j]), "year": seq[j]["year"]} if 0 <= j < len(seq) else None

    return {"prev": pack(i - 1), "next": pack(i + 1), "position": i + 1, "total": len(seq)}


@app.get("/api/items/{item_id}/seasons")
def item_seasons(item_id: str):
    """Saisons d'une série, par numéro (pour poser la même affiche sur la série et toutes ses saisons)."""
    by_id = _by_id()
    it = by_id.get(item_id)
    if not it or it["type"] != "Series":
        raise HTTPException(404, "Série inconnue")
    applied, decided = db.applied_item_ids(), db.decisions()
    rows = [s for s in by_id.values() if s["type"] == "Season" and s["parent_id"] == item_id]
    rows.sort(key=lambda s: (s["idx"] is None, s["idx"] if s["idx"] is not None else 0, s["name"]))
    return [{"id": s["id"], "name": s["name"], "idx": s["idx"], "display": _display(s),
             "status": _status(s, by_id, applied, decided)[0]} for s in rows]


# --- couverture par bibliothèque ------------------------------------------------
@app.get("/api/coverage")
def coverage():
    """Par bibliothèque : titres remplacés par Postero, à traiter (dont ceux qui ont une affiche importée),
    ignorés, et sans affiche dans Emby. Avec les derniers scans d'Emby."""
    by_id = _by_id()
    applied, decided = db.applied_item_ids(), db.decisions()
    keys = ("total", "done", "todo", "redhead", "ignored", "missing")
    libs: dict[str, dict] = {}
    total = dict.fromkeys(keys, 0)
    for it in by_id.values():
        s, _ = _status(it, by_id, applied, decided)
        row = libs.setdefault(it["library"], {"library": it["library"], **dict.fromkeys(keys, 0)})
        for r in (row, total):
            r["total"] += 1
            r[s] += 1
            r["todo"] += s == "redhead"  # « À traiter » comprend les titres qui ont une affiche importée
            r["missing"] += not it["has_primary"]
    return {"libraries": sorted(libs.values(), key=lambda r: r["library"].casefold()), "total": total,
            "last_scan": db.meta_get("last_scan"), "next_scan": _next_scan(), "scans": db.scans()}


class DecisionIn(BaseModel):
    status: Literal["ignored", "todo"]


@app.post("/api/items/{item_id}/decision")
def decision(item_id: str, body: DecisionIn):
    db.set_decision(item_id, "ignored" if body.status == "ignored" else None)
    return {"ok": True}


@app.get("/api/items/{item_id}/candidates")
def candidates(item_id: str, languages: str = ""):
    by_id = _by_id()
    it = by_id.get(item_id)
    if not it:
        raise HTTPException(404, "Titre inconnu")
    cfg = config.load()
    series = by_id.get(it.get("parent_id") or "") if it["type"] == "Season" else None
    res = {"redhead": INDEX.match(it, series), "tmdb": [], "logos": [], "tmdb_error": None, "tmdb_id": None,
           "tmdb_enabled": bool(cfg["tmdb_enabled"])}
    if not cfg["tmdb_enabled"]:  # TMDB coupé dans les Réglages : aucune requête (ni affiches ni logos)
        return res
    base = series or it
    kind = {"Movie": "movie", "BoxSet": "collection"}.get(it["type"], "tv")
    try:
        tm = make_tmdb(cfg)
        tid = base.get("tmdb")
        if not tid:
            found = tm.search(kind, _collection_query(base["name"]) if kind == "collection" else base["name"],
                              None if kind == "collection" else base.get("year"))
            tid = found[0]["id"] if found else None
            res["tmdb_guess"] = bool(tid)
        res["tmdb_id"] = tid
        if tid:
            langs = config.tmdb_languages(languages or cfg["tmdb_languages"])
            data = tm.images(kind, tid, it.get("idx") if it["type"] == "Season" else None, langs)
            res["tmdb"] = posters_from(data, langs, cfg["tmdb_min_width"], cfg["tmdb_sort"])
            res["tmdb_min_width"] = cfg["tmdb_min_width"]
            # Logos du titre (ceux de la série pour une saison : TMDB n'en a pas par saison, une requête de plus).
            try:
                res["logos"] = logos_from(tm.images(kind, tid, None, langs) if it["type"] == "Season" else data, langs)
            except httpx.HTTPError:
                res["logos"] = []
        else:
            res["tmdb_error"] = "Aucune correspondance TMDB"
    except (ValueError, httpx.HTTPError) as e:
        res["tmdb_error"] = str(e) or type(e).__name__
    return res


def _collection_query(name: str) -> str:
    """« Dune - Saga », « Alien Collection » : TMDB cherche mieux sans le mot « collection » ou « saga »."""
    q = re.sub(r"(?i)[\s:–—-]*\b(collection|saga|la saga|trilogie|trilogy|anthologie)\b[\s:–—-]*", " ", name).strip()
    return q or name


@app.get("/api/emby-image/{item_id}")
def emby_image(item_id: str, w: int = 200):
    try:
        data, ctype = make_emby().get_image(item_id, "Primary", max(50, min(w, 1000)))
    except (ValueError, httpx.HTTPError):
        raise HTTPException(404, "Pas d'image") from None
    return Response(data, media_type=ctype, headers={"Cache-Control": "max-age=60"})


# --- import (affiches téléchargées à la main) --------------------------------------
def _import_path(rel: str) -> Path:
    root = Path(config.load()["import_dir"]).resolve()
    p = (root / rel).resolve()
    try:
        p.relative_to(root)
    except ValueError:
        raise UserError("Chemin d'import invalide") from None
    if not p.is_file():
        raise UserError("Fichier d'import introuvable")
    return p


@app.get("/api/import/image")
def import_image(rel: str, w: int = 300):
    p = _import_path(rel)
    im = open_image(p).convert("RGB")
    im.thumbnail((max(50, min(w, 1000)), 3000))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=82)
    return Response(buf.getvalue(), media_type="image/jpeg", headers={"Cache-Control": "max-age=300"})


@app.post("/api/import/rescan")
def import_rescan():
    _forget_imports()
    return {"count": INDEX.build(config.load()["import_dir"])}


def _forget_imports() -> None:
    """Un fichier d'import remplacé sous le même nom ne doit pas resservir l'ancienne image gardée en mémoire."""
    for k in [k for k in _cache if k.startswith("import:")]:
        del _cache[k]


@app.post("/api/import/upload")
async def import_upload(files: list[UploadFile] = File(...)):
    """Affiches déposées dans le dossier d'import : 25 Mo au plus chacune, et de vraies images JPEG, PNG ou WebP."""
    root = Path(config.load()["import_dir"])
    root.mkdir(parents=True, exist_ok=True)
    saved, refused = 0, []
    for f in files:
        name = Path(f.filename or "").name
        if not name or Path(name).suffix.lower() not in IMPORT_EXT or name.startswith("."):
            refused.append({"name": name or "?", "reason": "extension non prise en charge"})
            continue
        data = await f.read(manual.MAX_BYTES + 1)
        try:
            manual.check_image(data)
        except ValueError as e:
            refused.append({"name": name, "reason": str(e)})
            continue
        tmp = root / f".{name}.part"
        tmp.write_bytes(data)
        tmp.replace(root / name)
        saved += 1
    _forget_imports()
    return {"saved": saved, "refused": refused, "count": INDEX.build(str(root))}


@app.get("/api/import/stats")
def import_stats():
    return {"count": len(INDEX.local), "dir": str(INDEX.root or "")}


# --- affiches ajoutées à la main depuis la fiche (adresse, collage, fichier) ---------------
def _known_item(item_id: str) -> dict:
    it = _by_id().get(item_id)
    if not it:
        raise HTTPException(404, "Titre inconnu")
    return it


@app.get("/api/items/{item_id}/manual")
def manual_list(item_id: str):
    return {"images": manual.list_for(item_id)}


class ManualUrlIn(BaseModel):
    url: str


@app.post("/api/items/{item_id}/manual/url")
def manual_from_url(item_id: str, body: ManualUrlIn):
    _known_item(item_id)
    try:
        data = manual.download(body.url)
    except httpx.HTTPError as e:
        raise UserError(f"Téléchargement impossible : {type(e).__name__}") from None
    return manual.save(item_id, data)


@app.post("/api/items/{item_id}/manual/upload")
async def manual_upload(item_id: str, file: UploadFile = File(...)):
    _known_item(item_id)
    data = await file.read(manual.MAX_BYTES + 1)
    return manual.save(item_id, data)


@app.delete("/api/manual")
def manual_delete(ref: str):
    manual.remove(ref)
    for k in [k for k in _cache if k == f"manual:{ref}"]:
        del _cache[k]
    return {"ok": True}


@app.get("/api/manual/image")
def manual_image(ref: str, w: int = 300):
    im = open_image(manual.path(ref)).convert("RGB")
    im.thumbnail((max(50, min(w, 1000)), 3000))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=82)
    return Response(buf.getvalue(), media_type="image/jpeg", headers={"Cache-Control": "max-age=300"})


# --- connecteur ThePosterDB (optionnel) -------------------------------------------
@app.get("/api/items/{item_id}/tpdb")
def item_tpdb(item_id: str, refresh: bool = False, page: int = 1):
    """Recherche ThePosterDB pour un titre, à l'ouverture de sa fiche (jamais en continu).
    page > 1 : « Voir plus », sur clic seulement."""
    cfg = config.load()
    if not cfg["tpdb_enabled"]:
        return {"enabled": False, "results": []}
    by_id = _by_id()
    it = by_id.get(item_id)
    if not it:
        raise HTTPException(404, "Titre inconnu")
    if it["type"] == "BoxSet":  # aucune requête pour une collection : le comportement ThePosterDB reste celui des titres
        return {"enabled": True, "user": cfg["tpdb_user"], "results": [], "unsupported": True,
                "error": "ThePosterDB n'est pas interrogé pour les collections."}
    series = by_id.get(it.get("parent_id") or "") if it["type"] == "Season" else None
    try:
        return {"enabled": True, "user": cfg["tpdb_user"],
                **tpdb.find_for_item(it, series, cfg, refresh, page=max(1, min(page, 50)))}
    except (ValueError, httpx.HTTPError) as e:
        return {"enabled": True, "user": cfg["tpdb_user"], "results": [], "error": str(e) or type(e).__name__}


# --- notifications (Apprise) ------------------------------------------------------
tpdb.ON_PAUSE.append(lambda code: notify.error(
    config.load(), "ThePosterDB en pause", f"ThePosterDB a refusé une requête ({code}) : connecteur en pause une heure."))


class NotifyTestIn(BaseModel):
    urls: str = ""  # adresses tapées et pas encore enregistrées ; vide : celles des Réglages


@app.post("/api/notify/test")
def notify_test(body: NotifyTestIn):
    targets = notify.urls({"notify_url": body.urls}) or notify.urls(config.load())
    if not targets:
        raise UserError("Aucune adresse de notification")
    ok, detail = notify._send(targets, "Postero : notification de test", "Les notifications de Postero arrivent bien ici.")
    return {"ok": ok, "detail": detail}


# --- Fanart.tv (clé facultative) ---------------------------------------------------
def make_fanart(cfg: dict | None = None) -> fanart.Fanart:
    return fanart.Fanart((cfg or config.load())["fanart_key"])


@app.get("/api/items/{item_id}/fanart")
def item_fanart(item_id: str, languages: str = "", refresh: bool = False):
    """Affiches Fanart.tv d'un titre, à l'ouverture de sa fiche : une requête (gardée 7 jours).
    Films par numéro TMDB, séries et saisons par numéro TVDB de la série ; ordre des langues des Réglages."""
    cfg = config.load()
    if not (cfg["fanart_enabled"] and cfg["fanart_key"]):  # coupé dans les Réglages ou sans clé : aucune requête
        return {"enabled": False, "results": []}
    by_id = _by_id()
    it = by_id.get(item_id)
    if not it:
        raise HTTPException(404, "Titre inconnu")
    out = {"enabled": True, "results": [], "error": None, "cached": False}
    if it["type"] == "BoxSet":
        return {**out, "error": "Fanart.tv n'est pas interrogé pour les collections."}
    series = by_id.get(it.get("parent_id") or "") if it["type"] == "Season" else None
    base = series or it
    kind, ident = ("movies", base.get("tmdb")) if it["type"] == "Movie" else ("tv", base.get("tvdb"))
    if not ident:
        return {**out, "error": "Numéro " + ("TMDB" if kind == "movies" else "TVDB") + f" inconnu dans {config.server_name(cfg)} : "
                "Fanart.tv ne peut pas trouver ce titre."}
    langs = config.tmdb_languages(languages or cfg["tmdb_languages"])
    try:
        data, cached = make_fanart(cfg).get(kind, int(ident), refresh)
    except (ValueError, httpx.HTTPError) as e:
        return {**out, "error": str(e) or type(e).__name__}
    if it["type"] == "Season":
        rows = fanart.posters(data, "seasonposter", langs, it.get("idx"))
    else:
        rows = fanart.posters(data, "movieposter" if kind == "movies" else "tvposter", langs)
    return {**out, "results": rows, "cached": cached}


@app.get("/api/tpdb/image/{pid}")
def tpdb_image(pid: int, w: int = 300):
    data = tpdb.fetch_image(pid, config.load())
    im = open_image(io.BytesIO(data)).convert("RGB")
    im.thumbnail((max(50, min(w, 1000)), 3000))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=82)
    return Response(buf.getvalue(), media_type="image/jpeg", headers={"Cache-Control": "max-age=3600"})


# --- polices / modèles --------------------------------------------------------
@app.get("/api/fonts")
def list_fonts():
    return sorted(fonts.available())


def _preset_style(style: dict) -> dict:
    """Un modèle garde les réglages des textes (police, taille, couleur…), jamais leur contenu, ni le logo
    d'un titre (chaque titre prend le sien)."""
    if isinstance(style, dict) and isinstance(style.get("texts"), list):
        style = {**style, "texts": [{k: v for k, v in t.items() if k != "text"} if isinstance(t, dict) else t
                                    for t in style["texts"]]}
    if isinstance(style, dict) and isinstance(style.get("logo"), dict) and style["logo"].get("ref"):
        style = {**style, "logo": {**style["logo"], "ref": ""}}
    return style


@app.get("/api/presets")
def list_presets():
    # Les modèles enregistrés avant cette règle peuvent encore contenir un texte : il n'est pas renvoyé.
    return {n: _preset_style(s) for n, s in db.presets().items()}


@app.put("/api/presets/{name}")
def put_preset(name: str, style: dict):
    db.save_preset(name.strip()[:60], _preset_style(style))
    return {"ok": True}


@app.delete("/api/presets/{name}")
def del_preset(name: str):
    db.delete_preset(name)
    return {"ok": True}


class PresetRename(BaseModel):
    name: str


@app.post("/api/presets/{name}/rename")
def rename_preset(name: str, body: PresetRename):
    new = body.name.strip()[:60]
    if not new:
        raise UserError("Nom du modèle attendu")
    if not db.rename_preset(name, new):
        raise UserError(f"Aucun modèle « {name} »" if name not in db.presets() else f"Un modèle porte déjà le nom « {new} »")
    return {"ok": True}


# --- sources, aperçu, application ------------------------------------------------
class Source(BaseModel):
    kind: Literal["tmdb", "import", "emby", "tpdb", "manual", "fanart", "sample"]
    ref: str = ""


# Affiche et logo d'exemple livrés avec Postero (Réglages › Modèles de style) : aperçus seulement,
# jamais posés sur un titre.
SAMPLE_POSTER = STATIC / "sample-poster.jpg"
SAMPLE_LOGO = STATIC / "sample-logo.png"


_cache: OrderedDict[str, bytes] = OrderedDict()


def fetch_source(src: Source, cfg: dict) -> bytes:
    key = f"{src.kind}:{src.ref}"
    if src.kind != "emby" and key in _cache:
        _cache.move_to_end(key)
        return _cache[key]
    if src.kind == "tmdb":
        if not PATH_RE.match(src.ref):
            raise UserError("Référence TMDB invalide")
        r = httpx.get(f"{IMG}original{src.ref}", timeout=60)
        r.raise_for_status()
        data = r.content
    elif src.kind == "import":
        data = _import_path(src.ref).read_bytes()
    elif src.kind == "manual":
        data = manual.path(src.ref).read_bytes()
    elif src.kind == "fanart":
        data = fanart.fetch_image(src.ref)  # adresse vérifiée : assets.fanart.tv seulement
    elif src.kind == "sample":
        data = SAMPLE_POSTER.read_bytes()
    elif src.kind == "tpdb":
        if not src.ref.isdigit():
            raise UserError("Référence ThePosterDB invalide")
        data = tpdb.fetch_image(int(src.ref), cfg)
    else:
        if not manual.ID_RE.match(src.ref):  # identifiant Emby : le titre lui-même ou sa série
            raise UserError("Référence Emby invalide")
        data, _ = make_emby(cfg).get_image(src.ref, "Primary")
    if src.kind != "emby":
        _cache[key] = data
        while len(_cache) > 16:
            _cache.popitem(last=False)
    return data


class PreviewIn(BaseModel):
    source: Source
    style: dict = {}


def _logo_bytes(style: dict | None, cfg: dict, sample: bool = False) -> bytes | None:
    """Le logo TMDB choisi dans le style (couche « Logo »), s'il est activé ; « sample » : le logo d'exemple,
    pour l'aperçu d'un modèle seulement."""
    lo = (style or {}).get("logo") or {}
    ref = lo.get("ref") or ""
    if not lo.get("enabled") or not ref:
        return None
    if ref == "sample":
        if not sample:
            raise UserError("Le logo d'exemple sert seulement à l'aperçu des modèles")
        return SAMPLE_LOGO.read_bytes()
    if not PATH_RE.match(ref) or not ref.lower().endswith(".png"):
        raise UserError("Référence de logo invalide")
    return fetch_source(Source(kind="tmdb", ref=ref), cfg)


@app.post("/api/preview")
def preview(body: PreviewIn):
    cfg = config.load()
    data = fetch_source(body.source, cfg)
    logo = _logo_bytes(body.style, cfg, sample=body.source.kind == "sample")
    return Response(render.thumbnail(render.render(data, body.style, logo)), media_type="image/jpeg")


class ApplyIn(BaseModel):
    item_id: str
    source: Source
    style: dict | None = None  # None = affiche telle quelle
    mode: Literal["file", "api", "both"] | None = None
    dry_run: bool | None = None


def _prepare(data: bytes, style: dict | None, cfg: dict | None = None):
    """Retourne (octets, extension, type MIME) à écrire."""
    if style is not None:
        return render.render(data, style, _logo_bytes(style, cfg or config.load())), ".jpg", "image/jpeg"
    fmt = open_image(io.BytesIO(data)).format
    if fmt == "JPEG":
        return data, ".jpg", "image/jpeg"
    if fmt == "PNG":
        return data, ".png", "image/png"
    return render.render(data, {}), ".jpg", "image/jpeg"


@app.post("/api/apply")
def apply(body: ApplyIn):
    cfg = config.load()
    by_id = _by_id()
    it = by_id.get(body.item_id)
    if not it:
        raise HTTPException(404, "Titre inconnu")
    dry = cfg["dry_run"] if body.dry_run is None else body.dry_run
    return _apply_item(it, by_id, body.source, body.style, body.mode or cfg["write_mode"], dry, cfg)


def _retouches(style: dict | None) -> list[str]:
    """Les retouches d'une affiche posée, pour le journal (liste vide : affiche posée telle quelle)."""
    if not style:
        return []
    on = lambda k: bool({**render.DEFAULT_STYLE.get(k, {}), **(style.get(k) or {})}.get("enabled"))  # noqa: E731
    texts = [t for t in style.get("texts") or [] if isinstance(t, dict) and t.get("enabled") is not False
             and str(t.get("text") or "").strip()]
    out = [label for k, label in (("frame", "cadre"), ("gradient", "dégradé"), ("logo", "logo")) if on(k)]
    if texts[1 if on("logo") and texts else 0:]:
        out.append("texte")
    out += [label for k, label in (("season", "numéro de saison"), ("badges", "badges")) if on(k)]
    return out


def _apply_item(it: dict, by_id: dict, source: Source, style: dict | None, mode: str, dry: bool, cfg: dict) -> dict:
    """Pose une affiche sur un titre (ou, en simulation, dit ce qui serait écrit)."""
    if source.kind == "sample":
        raise UserError("L'affiche d'exemple ne se pose pas sur un titre")
    data = fetch_source(source, cfg)
    out, ext, ctype = _prepare(data, style, cfg)
    if it["type"] == "BoxSet":
        mode = "api"  # une collection n'a pas de dossier dans la médiathèque : seulement l'API, avec sauvegarde
    do_file, do_api = mode in ("file", "both"), mode in ("api", "both")

    target = None
    if do_file:
        target = paths.target_for(it, by_id, cfg["path_map"], cfg["movie_naming"], cfg["server_kind"])
    if dry:
        plan = {"mode": mode, "bytes": len(out)}
        if target:
            plan.update(
                file=str(target["dir"] / (target["base"] + ext)),
                reason=target["reason"],
                dir_exists=target["dir"].is_dir(),
                conflicts=[str(p) for p in paths.existing_conflicts(target)],
            )
        if do_api:
            plan["api"] = (f"POST /library/metadata/{it['id']}/posters ({ctype})" if cfg["server_kind"] == "plex"
                           else f"POST /Items/{it['id']}/Images/Primary ({ctype})")
            if cfg["server_kind"] == "plex" and cfg["plex_lock"]:
                plan["lock"] = True
        return {"dry_run": True, "plan": plan}

    backup_dir = config.DATA_DIR / "backups" / it["id"]
    detail: dict = {"file": None, "emby_backup": None, "api": False, "had_primary": it["has_primary"], "retouches": _retouches(style)}
    emby = make_emby(cfg) if (do_api or cfg["refresh_after"]) else None
    before = None  # l'affiche d'avant, telle qu'Emby la montrait, pour la miniature du journal
    if it["has_primary"] and not do_api:  # en mode API, l'image complète est lue plus bas pour la sauvegarde
        try:
            before = (emby or make_emby(cfg)).get_image(it["id"], "Primary", THUMB[0])[0]
        except (ValueError, httpx.HTTPError):
            pass
    if do_file:
        detail["file"] = paths.write_poster(target, out, ext, backup_dir)
        if before is None and detail["file"]["backups"]:
            before = Path(detail["file"]["backups"][0]["backup"]).read_bytes()
    if do_api:
        try:
            old, old_type = emby.get_image(it["id"], "Primary")
            before = old
            bp = paths.backup_path(backup_dir, f"emby-primary{'.png' if 'png' in old_type else '.jpg'}")
            bp.write_bytes(old)
            detail["emby_backup"] = str(bp)
        except httpx.HTTPError:
            pass  # pas d'image actuelle à sauvegarder
        emby.put_image(it["id"], out, ctype)
        detail["api"] = True
    refreshed = False
    if cfg["refresh_after"] and emby:
        try:
            emby.refresh(it["id"])
            refreshed = True
        except httpx.HTTPError:
            pass
    detail["refreshed"] = refreshed
    # Plex : verrou de l'affiche envoyée (après l'actualisation, qui ne la remplace donc plus). Levé au retour.
    if do_api and cfg["server_kind"] == "plex" and cfg["plex_lock"]:
        try:
            emby.lock_poster(it["id"], True)
            detail["locked"] = True
        except (ValueError, httpx.HTTPError):
            detail["locked"] = False
    hid = db.add_history(it["id"], _display(it), f"{source.kind}:{source.ref}", mode, detail)
    h = db.get_history(hid)
    _save_thumb(h, "after", out)
    if before is not None:
        _save_thumb(h, "before", before)
    db.set_has_primary(it["id"], 1)  # le titre a maintenant une affiche (filtre « sans affiche »)
    return {"dry_run": False, "history_id": hid, "detail": detail}


# --- journal / restauration ---------------------------------------------------
THUMB = (200, 300)  # miniatures avant / après du journal, dans data/thumbs


def _thumb_path(h: dict, which: str) -> Path:
    # L'heure de l'entrée dans le nom : un numéro réutilisé (base remise à zéro) ne montre pas une ancienne image.
    return config.DATA_DIR / "thumbs" / f"{h['id']}-{int(h['ts'] * 1000)}-{which}.jpg"


def _save_thumb(h: dict, which: str, data: bytes) -> bool:
    try:
        im = open_image(io.BytesIO(data))
        im.thumbnail(THUMB)
        if im.mode != "RGB":
            im = im.convert("RGB")
        p = _thumb_path(h, which)
        p.parent.mkdir(parents=True, exist_ok=True)
        im.save(p, "JPEG", quality=82)
        return True
    except (OSError, ValueError, Image.DecompressionBombError):
        return False


def _in_place(h: dict) -> bool:
    """L'affiche de cette entrée est encore celle du titre : entrée non annulée et la plus récente du titre."""
    latest = db.active_history(h["item_id"])
    return not h["restored"] and bool(latest) and latest[0]["id"] == h["id"]


def _thumb_source(h: dict, which: str) -> Path | None:
    """Entrées d'avant les miniatures : l'image d'avant vient des sauvegardes, celle d'après du fichier écrit,
    tant qu'il est encore en place."""
    d = h["detail"]
    if which == "before":
        cands = [d.get("emby_backup")] + [b["backup"] for b in (d.get("file") or {}).get("backups", [])]
    else:
        cands = [(d.get("file") or {}).get("written")] if _in_place(h) else []
    return next((Path(c) for c in cands if c and Path(c).is_file()), None)


def _thumb_from_emby(h: dict) -> bytes | None:
    """Entrée d'avant les miniatures, envoyée à Emby et toujours en place : l'image d'après est celle d'Emby."""
    if not (h["detail"].get("api") and _in_place(h)):
        return None
    try:
        return make_emby().get_image(h["item_id"], "Primary", THUMB[0])[0]
    except (ValueError, httpx.HTTPError):
        return None


@app.get("/api/history")
def get_history():
    rows = db.history(5000)
    by_id = _by_id()
    for r in rows:
        it = by_id.get(r["item_id"])
        r["library"], r["type"] = (it["library"], it["type"]) if it else (None, None)
        r["thumbs"] = {w: _thumb_path(r, w).is_file() or _thumb_source(r, w) is not None
                       for w in ("before", "after")}
        if not r["thumbs"]["after"] and r["detail"].get("api"):
            r["thumbs"]["after"] = _in_place(r)  # lue chez Emby à la première demande
    return rows


@app.get("/api/history/{hid}/thumb/{which}")
def history_thumb(hid: int, which: Literal["before", "after"]):
    h = db.get_history(hid)
    if not h:
        raise HTTPException(404, "Entrée inconnue")
    p = _thumb_path(h, which)
    if not p.is_file():
        src = _thumb_source(h, which)
        data = src.read_bytes() if src else (_thumb_from_emby(h) if which == "after" else None)
        if not data or not _save_thumb(h, which, data):
            raise HTTPException(404, "Pas de miniature")
    return FileResponse(p, media_type="image/jpeg", headers={"Cache-Control": "max-age=86400"})


def _undo(h: dict, cfg: dict, emby: Emby | None) -> None:
    """Annule une opération du journal : fichier écrit retiré, images d'avant remises, image Emby d'avant renvoyée."""
    d = h["detail"]
    if d.get("file"):
        paths.undo_write(d["file"])
    if d.get("emby_backup") and Path(d["emby_backup"]).exists():
        p = Path(d["emby_backup"])
        (emby or make_emby(cfg)).put_image(h["item_id"], p.read_bytes(), "image/png" if p.suffix == ".png" else "image/jpeg")
    if d.get("locked"):  # Plex : l'affiche d'avant n'était pas verrouillée par Postero
        try:
            (emby or make_emby(cfg)).lock_poster(h["item_id"], False)
        except (ValueError, httpx.HTTPError, AttributeError):
            pass
    db.mark_restored(h["id"])
    if "had_primary" in d:  # annulé du plus récent au plus ancien : on finit sur l'état d'avant Postero
        db.set_has_primary(h["item_id"], d["had_primary"])


def _refresh(item_id: str, cfg: dict, emby: Emby | None) -> None:
    if not cfg["refresh_after"]:
        return
    try:
        (emby or make_emby(cfg)).refresh(item_id)
    except httpx.HTTPError:
        pass


@app.post("/api/history/{hid}/restore")
def restore(hid: int):
    h = db.get_history(hid)
    if not h:
        raise HTTPException(404, "Entrée inconnue")
    if h["restored"]:
        raise UserError("Déjà restaurée")
    if h["detail"].get("pruned"):
        raise UserError("Les sauvegardes de cette entrée ont été supprimées par un nettoyage : "
                         "« Revenir à l'origine », sur la page du titre, remet toujours l'affiche d'avant Postero")
    cfg = config.load()
    emby = make_emby(cfg) if (h["detail"].get("emby_backup") or cfg["refresh_after"]) else None
    _undo(h, cfg, emby)
    _refresh(h["item_id"], cfg, emby)
    return {"ok": True}


def _restore_item(item_id: str, cfg: dict, emby: Emby | None = None) -> int:
    """Annule toutes les opérations non annulées d'un titre, de la plus récente à la plus ancienne."""
    entries = db.active_history(item_id)
    if not entries:
        return 0
    if emby is None and (cfg["refresh_after"] or any(h["detail"].get("emby_backup") for h in entries)):
        emby = make_emby(cfg)
    for h in entries:
        _undo(h, cfg, emby)
    _refresh(item_id, cfg, emby)
    return len(entries)


@app.post("/api/items/{item_id}/restore-original")
def restore_original(item_id: str):
    """Revient à l'affiche d'avant Postero : annule toutes les opérations non annulées, de la plus récente à la plus ancienne."""
    if not db.active_history(item_id):
        raise UserError("Aucune affiche posée par Postero à annuler pour ce titre")
    return {"ok": True, "restored": _restore_item(item_id, config.load())}


# --- tâches de fond (tout restaurer, appliquer en lot) ------------------------------
class BgJob:
    """Une tâche de fond à la fois par sorte : progression lue par l'interface, un titre en échec n'arrête pas
    les autres."""

    STOP = threading.Event()  # arrêt du serveur : chaque tâche finit le titre en cours, puis s'arrête
    ALL: list["BgJob"] = []

    def __init__(self, name: str):
        self.name = name
        self.thread: threading.Thread | None = None
        BgJob.ALL.append(self)
        self.lock = threading.Lock()
        self.state = {"running": False, "library": "", "total": 0, "done": 0, "entries": 0, "errors": [],
                      "started": None, "finished": None}

    def snapshot(self) -> dict:
        with self.lock:
            return dict(self.state, errors=list(self.state["errors"]))

    def start(self, library: str, todo: list[dict], work) -> None:
        """work(t) traite un élément et rend un nombre (entrées annulées, affiches posées)."""
        with self.lock:
            if self.state["running"]:
                raise HTTPException(409, "Une tâche de ce genre est déjà en cours")
            self.state.update(running=True, library=library, total=len(todo), done=0, entries=0, errors=[],
                              started=time.time(), finished=None)
        self.thread = threading.Thread(target=self._run, args=(todo, work), name=f"postero-{self.name}", daemon=True)
        self.thread.start()

    def _run(self, todo: list[dict], work) -> None:
        for t in todo:
            if BgJob.STOP.is_set():
                log.warning("%s interrompue par l'arrêt de Postero (%s titres restants)", self.name,
                            self.state["total"] - self.state["done"])
                with self.lock:
                    self.state["errors"].append({"name": "Arrêt de Postero",
                                                 "message": "tâche interrompue : relancez-la pour finir"})
                break
            try:
                n = work(t)
                with self.lock:
                    self.state["entries"] += n or 0
            except Exception as e:
                log.warning("%s : %s impossible : %s", self.name, t["name"], e)
                with self.lock:
                    self.state["errors"].append({"name": t["name"], "message": str(e) or type(e).__name__})
            with self.lock:
                self.state["done"] += 1
        with self.lock:
            self.state.update(running=False, finished=time.time())


    @classmethod
    def stop_all(cls, timeout: float = 8.0) -> None:
        """Demande l'arrêt puis attend (8 s au plus, sous le délai de « docker stop ») le titre en cours."""
        cls.STOP.set()
        end = time.time() + timeout
        for job in cls.ALL:
            if job.thread and job.thread.is_alive():
                job.thread.join(max(0.0, end - time.time()))


# Revient à l'affiche d'avant Postero pour tous les titres d'une bibliothèque (ou de toutes), en tâche de fond.
# En mode simulation, rien n'est écrit : la réponse dit seulement ce qui serait fait.
RESTORE_JOB = BgJob("restauration")


def _restorable(library: str) -> list[dict]:
    """Titres de la bibliothèque (toutes si vide) qui ont au moins une affiche posée par Postero non annulée.
    Les titres des dossiers exclus et ceux qui ont disparu d'Emby n'y sont pas."""
    by_id = _by_id()
    active: dict[str, int] = {}
    for h in db.all_history():
        if not h["restored"]:
            active[h["item_id"]] = active.get(h["item_id"], 0) + 1
    return [{"id": i, "name": _display(by_id[i]), "entries": n} for i, n in active.items()
            if i in by_id and (not library or by_id[i]["library"] == library)]


@app.get("/api/restore-all")
def restore_all_info(library: str = ""):
    todo = _restorable(library)
    return {"library": library, "titles": len(todo), "entries": sum(t["entries"] for t in todo),
            "dry_run": config.load()["dry_run"], "state": RESTORE_JOB.snapshot(), "libraries": db.libraries()}


class LibraryJobIn(BaseModel):
    library: str = ""
    dry_run: bool | None = None


@app.post("/api/restore-all")
def restore_all(body: LibraryJobIn):
    cfg = config.load()
    todo = _restorable(body.library)
    dry = cfg["dry_run"] if body.dry_run is None else body.dry_run
    if dry:
        return {"dry_run": True, "titles": len(todo), "entries": sum(t["entries"] for t in todo),
                "names": sorted(t["name"] for t in todo)[:50]}
    if not todo:
        raise UserError("Aucune affiche posée par Postero à annuler dans cette médiathèque")
    emby = make_emby(cfg) if cfg["refresh_after"] else None
    RESTORE_JOB.start(body.library, todo, lambda t: _restore_item(t["id"], cfg, emby))
    return {"dry_run": False, "started": True, "titles": len(todo)}


# Applique d'un coup, telles quelles, les affiches importées qui correspondent à un seul fichier.
IMPORT_JOB = BgJob("import en lot")


def _batch_plan(library: str) -> tuple[list[dict], list[dict], dict]:
    """(à poser, laissés de côté, titres) : titres « avec affiche importée » de la bibliothèque. Un titre qui a
    plusieurs affiches importées possibles est laissé de côté, à choisir à la main."""
    by_id = _by_id()
    todo, skipped = [], []
    for it, s, matches, lib_ok, _f, _st in _walk(by_id, Filters(library=library, status="redhead")):
        if not lib_ok or s != "redhead":
            continue
        row = {"id": it["id"], "name": _display(it)}
        if len(matches) == 1:
            todo.append({**row, "rel": matches[0]["rel"]})
        else:
            skipped.append({**row, "count": len(matches), "files": [m["rel"] for m in matches][:5]})
    return todo, skipped, by_id


@app.get("/api/import/batch")
def import_batch_info(library: str = ""):
    todo, skipped, _ = _batch_plan(library)
    return {"library": library, "titles": len(todo), "skipped": len(skipped), "dry_run": config.load()["dry_run"],
            "state": IMPORT_JOB.snapshot(), "libraries": db.libraries()}


@app.post("/api/import/batch")
def import_batch(body: LibraryJobIn):
    cfg = config.load()
    todo, skipped, by_id = _batch_plan(body.library)
    dry = cfg["dry_run"] if body.dry_run is None else body.dry_run
    mode = cfg["write_mode"]
    if dry:
        plan = []
        for t in todo:
            row = {"name": t["name"], "file": t["rel"]}
            if mode in ("file", "both"):
                try:
                    tg = paths.target_for(by_id[t["id"]], by_id, cfg["path_map"], cfg["movie_naming"], cfg["server_kind"])
                    row["target"] = str(tg["dir"] / tg["base"]) + ".*"
                except ValueError as e:
                    row["error"] = str(e)
            plan.append(row)
        return {"dry_run": True, "mode": mode, "titles": len(todo), "plan": plan, "skipped": skipped}
    if not todo:
        raise UserError("Aucune affiche importée à poser dans cette médiathèque")

    def work(t):
        _apply_item(by_id[t["id"]], by_id, Source(kind="import", ref=t["rel"]), None, mode, False, cfg)
        return 1

    IMPORT_JOB.start(body.library, todo, work)
    return {"dry_run": False, "started": True, "titles": len(todo), "skipped": len(skipped)}


# --- remplir en lot (TMDB et Fanart.tv ; jamais ThePosterDB) -----------------------------
# Page « Lot » : on choisit des titres (type, médiathèques, statut) et la façon de chercher, l'analyse cherche
# en tâche de fond des affiches pour chacun, puis on coche celles à poser. Rien n'est écrit avant la pose,
# qui passe par _apply_item (sauvegarde de l'ancienne affiche, journal), comme une affiche posée depuis la fiche.
# ThePosterDB n'est jamais interrogé ici : sa règle (une recherche à l'ouverture d'un titre) reste celle de la fiche.
LOT_ENGINES = ("tmdb", "fanart", "both")
LOT_LANGS = ("settings", "null", "fr", "en")
LOT_MAX = 12  # propositions gardées par titre
FANART_SIZE = (1000, 1426)  # Fanart.tv ne donne pas la taille : ses affiches font 1000 × 1426
LOT_ANALYSE = BgJob("analyse en lot")
LOT_JOB = BgJob("pose en lot")
LOT: dict = {"params": None, "rows": {}, "order": []}


class LotParams(BaseModel):
    type: Literal["Movie", "Series", "Season", "BoxSet"] = "Movie"
    libraries: list[str] = []
    status: Literal["todo", "missing", "all"] = "todo"
    engine: Literal["tmdb", "fanart", "both"] = "tmdb"
    language: Literal["settings", "null", "fr", "en"] = "settings"
    min_width: int = 0
    logo: bool = False  # le modèle choisi pose un logo : chercher le logo TMDB de chaque titre
    badges: bool = False  # le modèle choisi pose des badges : avec Plex, lire la qualité complète de chaque film
    preset: str = ""  # nom du modèle choisi, gardé pour la revue (le style est calculé par l'interface)


def _lot_keep(it: dict, s: str, status: str) -> bool:
    """Statut du lot : « À traiter » (avec les titres qui ont une affiche importée), « Sans affiche Emby », « Tous ».
    Les titres ignorés n'y sont jamais."""
    if s == "ignored":
        return False
    if status == "todo":
        return s in ("todo", "redhead")
    if status == "missing":
        return not it["has_primary"]
    return True


def _lot_titles(by_id: dict, p: LotParams) -> list[dict]:
    applied, decided = db.applied_item_ids(), db.decisions()
    libs = set(p.libraries)
    return [it for it in by_id.values() if it["type"] == p.type and (not libs or it["library"] in libs)
            and _lot_keep(it, _status(it, by_id, applied, decided)[0], p.status)]


def _lot_row(it: dict) -> dict:
    """Ce que l'interface garde d'un titre : de quoi le nommer et lui appliquer un modèle (nom, saison, qualité)."""
    return {k: it.get(k) for k in ("id", "type", "name", "series_name", "idx", "year", "quality", "has_primary", "library")} | {
        "display": _display(it)}


def _lot_engines(cfg: dict, engine: str, kind: str) -> tuple[bool, bool]:
    use_tmdb = engine in ("tmdb", "both") and bool(cfg["tmdb_enabled"] and cfg["tmdb_key"])
    use_fanart = engine in ("fanart", "both") and bool(cfg["fanart_enabled"] and cfg["fanart_key"]) and kind != "BoxSet"
    return use_tmdb, use_fanart


@app.get("/api/lot/options")
def lot_options(type: str = "Movie", libraries: str = "", status: str = "todo"):
    """Compteurs de la page Lot : titres par type, médiathèques qui contiennent le type choisi, titres par statut
    pour la sélection, et trois titres de la sélection (avec une affiche dans Emby) pour l'aperçu du modèle."""
    cfg = config.load()
    by_id = _by_id()
    applied, decided = db.applied_item_ids(), db.decisions()
    libs = {x for x in libraries.split("|") if x}
    types, lib_n, counts, sample = {t: 0 for t in TYPES}, {}, {"todo": 0, "missing": 0, "all": 0}, []
    for it in by_id.values():
        s = _status(it, by_id, applied, decided)[0]
        if s == "ignored":
            continue
        types[it["type"]] = types.get(it["type"], 0) + 1
        if it["type"] != type:
            continue
        lib_n[it["library"]] = lib_n.get(it["library"], 0) + 1
        if libs and it["library"] not in libs:
            continue
        for k in counts:
            counts[k] += _lot_keep(it, s, k)
        if _lot_keep(it, s, status) and it["has_primary"] and len(sample) < 3:
            sample.append(_lot_row(it))
    order = _libraries(by_id)["libraries"]
    use_tmdb, use_fanart = _lot_engines(cfg, "both", type)
    return {"types": {t: n for t, n in types.items() if n}, "libraries": [{"name": n, "n": lib_n[n]} for n in order if n in lib_n],
            "counts": counts, "sample": sample, "tmdb": use_tmdb, "fanart": use_fanart,
            "fanart_collections": type != "BoxSet", "languages": config.tmdb_languages(cfg["tmdb_languages"]),
            "min_width": cfg["tmdb_min_width"], "dry_run": cfg["dry_run"], "write_mode": cfg["write_mode"]}


def _lot_candidates(it: dict, by_id: dict, p: LotParams, cfg: dict, tm, fa) -> dict:
    """Affiches proposées pour un titre : TMDB (une recherche si Emby n'a pas son numéro, puis ses images) et
    Fanart.tv (une requête, gardée 7 jours), dans l'ordre des langues ; les plus étroites que la largeur minimale
    sont écartées. Pour un modèle à logo, le premier logo TMDB du titre (celui de la série pour une saison)."""
    series = by_id.get(it.get("parent_id") or "") if it["type"] == "Season" else None
    base = series or it
    langs = config.tmdb_languages(cfg["tmdb_languages"]) if p.language == "settings" else p.language
    rank = {c: i for i, c in enumerate(langs.split(","))}
    cands, logo, errors = [], "", []
    if tm:
        kind = {"Movie": "movie", "BoxSet": "collection"}.get(it["type"], "tv")
        try:
            tid = base.get("tmdb")
            if not tid:
                found = tm.search(kind, _collection_query(base["name"]) if kind == "collection" else base["name"],
                                  None if kind == "collection" else base.get("year"))
                tid = found[0]["id"] if found else None
            if tid:
                data = tm.images(kind, tid, it.get("idx") if it["type"] == "Season" else None, langs)
                for x in posters_from(data, langs, 0, cfg["tmdb_sort"]):
                    lang = "null" if x["lang"] == "sans texte" else x["lang"]
                    if (x["width"] or 0) >= p.min_width and lang in rank:
                        cands.append({"source": "tmdb", "ref": x["file_path"], "thumb": x["thumb"], "lang": lang,
                                      "width": x["width"], "height": x["height"]})
                if p.logo:
                    logos = logos_from(tm.images(kind, tid, None, langs) if it["type"] == "Season" else data, langs)
                    logo = logos[0]["file_path"] if logos else ""
            else:
                errors.append("TMDB : aucune correspondance")
        except (ValueError, httpx.HTTPError) as e:
            errors.append(f"TMDB : {str(e) or type(e).__name__}")
    if fa and FANART_SIZE[0] >= p.min_width:
        fkind, ident = ("movies", base.get("tmdb")) if it["type"] == "Movie" else ("tv", base.get("tvdb"))
        if ident:
            try:
                data, _ = fa.get(fkind, int(ident))
                field = "seasonposter" if it["type"] == "Season" else ("movieposter" if fkind == "movies" else "tvposter")
                for x in fanart.posters(data, field, langs, it.get("idx") if it["type"] == "Season" else None):
                    if x["known"]:
                        cands.append({"source": "fanart", "ref": x["url"], "thumb": x["thumb"], "lang": x["lang"],
                                      "width": FANART_SIZE[0], "height": FANART_SIZE[1]})
            except (ValueError, httpx.HTTPError) as e:
                errors.append(f"Fanart.tv : {str(e) or type(e).__name__}")
    cands.sort(key=lambda c: rank.get(c["lang"], len(rank)))  # tri stable : TMDB avant Fanart.tv à langue égale
    return {**_lot_row(it), "cands": cands[:LOT_MAX], "logo": logo, "errors": errors, "posted": False}


@app.post("/api/lot/analyse")
def lot_analyse(p: LotParams):
    if LOT_JOB.snapshot()["running"]:
        raise HTTPException(409, "Une pose en lot est en cours : attendez qu'elle se termine")
    cfg = config.load()
    use_tmdb, use_fanart = _lot_engines(cfg, p.engine, p.type)
    if not (use_tmdb or use_fanart):
        raise UserError("Aucun moteur disponible : activez TMDB ou Fanart.tv (avec sa clé) dans les Réglages"
                         if p.type != "BoxSet" or p.engine != "fanart" else "Fanart.tv n'a pas d'affiches de collections")
    by_id = _by_id()
    todo = _lot_titles(by_id, p)
    if not todo:
        raise UserError("Aucun titre ne correspond à ces critères")
    tm = make_tmdb(cfg) if use_tmdb else None
    fa = make_fanart(cfg) if use_fanart else None
    with LOT_ANALYSE.lock:
        if LOT_ANALYSE.state["running"]:
            raise HTTPException(409, "Une analyse est déjà en cours")
        LOT.update(params=p.model_dump() | {"tmdb": use_tmdb, "fanart": use_fanart}, rows={}, order=[])

    def work(t):
        it = _full_quality(t["it"], cfg) if p.badges else t["it"]
        row = _lot_candidates(it, by_id, p, cfg, tm, fa)
        with LOT_ANALYSE.lock:
            LOT["rows"][it["id"]] = row
            LOT["order"].append(it["id"])
        time.sleep(0.05)  # TMDB et Fanart.tv : pas de rafale
        return len(row["cands"])

    LOT_ANALYSE.start("", [{"name": _display(it), "it": it} for it in todo], work)
    return {"started": True, "titles": len(todo)}


@app.get("/api/lot")
def lot_state(since: int = 0):
    """Paramètres et avancement de l'analyse, propositions (à partir de la n-ième, pour suivre l'analyse en cours)
    et avancement de la pose."""
    with LOT_ANALYSE.lock:
        rows = [LOT["rows"][i] for i in LOT["order"][max(0, since):]]
        posted = [i for i in LOT["order"] if LOT["rows"][i]["posted"]]
    return {"params": LOT["params"], "analyse": LOT_ANALYSE.snapshot(), "rows": rows, "posted": posted,
            "apply": LOT_JOB.snapshot(), "dry_run": config.load()["dry_run"]}


class LotSource(BaseModel):
    kind: Literal["tmdb", "fanart"]  # seulement les moteurs du lot : jamais ThePosterDB
    ref: str


class LotPreviewIn(BaseModel):
    source: LotSource
    style: dict | None = None


_lot_small: OrderedDict[str, bytes] = OrderedDict()


def _lot_image(kind: str, ref: str) -> bytes:
    """Image réduite d'une proposition (ou d'un logo TMDB) pour les aperçus de la revue : bien plus légère que
    l'originale, qui n'est téléchargée qu'à la pose."""
    key = f"{kind}:{ref}"
    if key in _lot_small:
        _lot_small.move_to_end(key)
        return _lot_small[key]
    if kind == "tmdb":
        if not PATH_RE.match(ref):
            raise UserError("Référence TMDB invalide")
        r = httpx.get(f"{IMG}w500{ref}", timeout=30)
        r.raise_for_status()
        data = r.content
    else:
        if not fanart.URL_RE.match(ref):
            raise UserError("Référence Fanart.tv invalide")
        r = httpx.get(ref.replace("/fanart/", "/preview/", 1), timeout=30)
        r.raise_for_status()
        data = r.content
    _lot_small[key] = data
    while len(_lot_small) > 96:
        _lot_small.popitem(last=False)
    return data


@app.post("/api/lot/preview")
def lot_preview(body: LotPreviewIn):
    """Aperçu d'une proposition avec le modèle (rendu sur l'image réduite)."""
    data = _lot_image(body.source.kind, body.source.ref)
    lo = (body.style or {}).get("logo") or {}
    logo = None
    if lo.get("enabled") and lo.get("ref"):
        if not PATH_RE.match(lo["ref"]) or not lo["ref"].lower().endswith(".png"):
            raise UserError("Référence de logo invalide")
        logo = _lot_image("tmdb", lo["ref"])
    out = render.render(data, body.style or {}, logo)
    return Response(render.thumbnail(out, 360), media_type="image/jpeg", headers={"Cache-Control": "max-age=600"})


class LotItemIn(BaseModel):
    id: str
    source: LotSource
    style: dict | None = None  # None : affiche telle quelle


class LotApplyIn(BaseModel):
    items: list[LotItemIn]
    dry_run: bool | None = None


@app.post("/api/lot/apply")
def lot_apply(body: LotApplyIn):
    cfg = config.load()
    by_id = _by_id()
    if LOT_ANALYSE.snapshot()["running"]:
        raise HTTPException(409, "L'analyse est encore en cours")
    todo = [{"id": x.id, "name": _display(by_id[x.id]), "src": x.source, "style": x.style} for x in body.items if x.id in by_id]
    if not todo:
        raise UserError("Aucune affiche cochée")
    dry = cfg["dry_run"] if body.dry_run is None else body.dry_run
    mode = cfg["write_mode"]
    if dry:
        plan = []
        for t in todo:
            row = {"name": t["name"]}
            if mode in ("file", "both") and by_id[t["id"]]["type"] != "BoxSet":
                try:
                    tg = paths.target_for(by_id[t["id"]], by_id, cfg["path_map"], cfg["movie_naming"], cfg["server_kind"])
                    row["target"] = str(tg["dir"] / tg["base"]) + ".*"
                except ValueError as e:
                    row["error"] = str(e)
            plan.append(row)
        return {"dry_run": True, "mode": mode, "titles": len(todo), "plan": plan}

    def work(t):
        _apply_item(by_id[t["id"]], by_id, Source(kind=t["src"].kind, ref=t["src"].ref), t["style"], mode, False, cfg)
        with LOT_ANALYSE.lock:
            if t["id"] in LOT["rows"]:
                LOT["rows"][t["id"]]["posted"] = True
        return 1

    LOT_JOB.start("", todo, work)
    return {"dry_run": False, "started": True, "titles": len(todo)}


# --- nettoyage des sauvegardes --------------------------------------------------------
# Chaque écriture garde l'affiche d'avant dans data/backups. Le nettoyage retire celles des entrées anciennes,
# sauf, pour chaque titre, celles de sa première entrée et de sa plus ancienne entrée non annulée :
# « Revenir à l'origine » remet toujours l'affiche d'avant Postero.
def _backup_paths(h: dict) -> list[Path]:
    d = h["detail"]
    out = [d.get("emby_backup")] + [b["backup"] for b in (d.get("file") or {}).get("backups", [])]
    return [Path(p) for p in out if p]


def _prunable(days: int) -> list[dict]:
    rows = db.all_history()
    by_item: dict[str, list[dict]] = {}
    for r in rows:  # une seule passe (le journal peut compter des dizaines de milliers d'entrées)
        by_item.setdefault(r["item_id"], []).append(r)
    keep: set[int] = set()
    for mine in by_item.values():
        keep.add(mine[0]["id"])
        active = [r for r in mine if not r["restored"]]
        if active:
            keep.add(active[0]["id"])
    limit = time.time() - days * 86400
    return [r for r in rows if r["id"] not in keep and r["ts"] < limit and not r["detail"].get("pruned")
            and any(p.is_file() for p in _backup_paths(r))]


def _files_size(paths: list[Path]) -> tuple[int, int]:
    files = [p for p in paths if p.is_file()]
    return len(files), sum(p.stat().st_size for p in files)


@app.get("/api/backups")
def backups_stats(older_than_days: int = 0):
    root = config.DATA_DIR / "backups"
    n, size = _files_size(list(root.rglob("*")) if root.is_dir() else [])
    res = {"files": n, "bytes": size}
    if older_than_days > 0:
        entries = _prunable(older_than_days)
        pn, psize = _files_size([p for r in entries for p in _backup_paths(r)])
        res["prunable"] = {"entries": len(entries), "files": pn, "bytes": psize}
    return res


class PruneIn(BaseModel):
    older_than_days: int


@app.post("/api/backups/prune")
def backups_prune(body: PruneIn):
    if body.older_than_days < 30:
        raise UserError("Seules les sauvegardes de plus de 30 jours peuvent être supprimées")
    files = size = 0
    for r in _prunable(body.older_than_days):
        src = _thumb_source(r, "before")
        if src and not _thumb_path(r, "before").is_file():
            _save_thumb(r, "before", src.read_bytes())  # le journal garde la miniature d'avant
        for p in _backup_paths(r):
            if p.is_file():
                size += p.stat().st_size
                p.unlink()
                files += 1
                if p.parent.is_dir() and not any(p.parent.iterdir()):
                    p.parent.rmdir()
        r["detail"]["pruned"] = time.time()  # « Restaurer » de cette entrée n'est plus possible
        db.set_detail(r["id"], r["detail"])
    return {"files": files, "bytes": size}


# --- titres disparus d'Emby (orphelins) -------------------------------------------
def _orphans() -> dict:
    """Ce que Postero garde pour des titres qui ne sont plus dans Emby (au dernier scan) : entrées du journal,
    sauvegardes, miniatures, images ajoutées, décisions. Les titres des dossiers exclus ne sont pas orphelins."""
    items = db.all_items()
    if not items:
        return {"scanned": False, "orphans": []}
    known = {i["id"] for i in items}
    names = {_display(i).casefold() for i in items}
    found: dict[str, dict] = {}

    def entry(item_id: str) -> dict:
        return found.setdefault(item_id, {"item_id": item_id, "name": "", "last": 0.0, "entries": 0, "paths": []})

    for h in db.all_history():
        if h["item_id"] in known:
            continue
        e = entry(h["item_id"])
        e["entries"] += 1
        e["name"], e["last"] = h["name"], max(e["last"], h["ts"])
        e["paths"] += [_thumb_path(h, w) for w in ("before", "after")]
    for sub in ("backups", "manual"):
        d = config.DATA_DIR / sub
        for p in (d.iterdir() if d.is_dir() else []):
            if p.is_dir() and p.name not in known:
                entry(p.name)["paths"] += list(p.rglob("*"))
    for item_id in db.decisions():
        if item_id not in known:
            entry(item_id)
    out = []
    for e in found.values():
        files, size = _files_size(e.pop("paths"))
        e.update(files=files, bytes=size, name=e["name"] or "Titre inconnu",
                 same_name=bool(e["name"]) and e["name"].casefold() in names)
        out.append(e)
    out.sort(key=lambda e: -e["last"])
    return {"scanned": True, "orphans": out}


@app.get("/api/orphans")
def orphans():
    return _orphans()


class OrphansIn(BaseModel):
    item_ids: list[str]


@app.post("/api/orphans/delete")
def orphans_delete(body: OrphansIn):
    current = {e["item_id"] for e in _orphans()["orphans"]}
    removed = files = size = 0
    history: dict[str, list[dict]] = {}
    for h in db.all_history():  # lu une fois, pas une fois par titre
        history.setdefault(h["item_id"], []).append(h)
    for item_id in body.item_ids:
        if item_id not in current or not manual.ID_RE.match(item_id):
            continue  # n'efface jamais un titre encore présent dans Emby
        for h in history.get(item_id, []):
            for w in ("before", "after"):
                p = _thumb_path(h, w)
                if p.is_file():
                    size += p.stat().st_size
                    p.unlink()
                    files += 1
        for sub in ("backups", "manual"):
            d = config.DATA_DIR / sub / item_id
            if d.is_dir():
                for p in sorted(d.rglob("*"), reverse=True):
                    if p.is_file():
                        size += p.stat().st_size
                        p.unlink()
                        files += 1
                    else:
                        p.rmdir()
                d.rmdir()
        db.delete_history_for(item_id)
        db.set_decision(item_id, None)
        removed += 1
    return {"removed": removed, "files": files, "bytes": size}


# --- connexion ----------------------------------------------------------------------
def _base(request: Request) -> str:
    return str(request.base_url).rstrip("/")


def _secure(request: Request) -> bool:
    """Cookie « Secure » dès que la page est servie en HTTPS : PUBLIC_URL, adresse vue par uvicorn, ou en-tête
    X-Forwarded-Proto du reverse proxy (même non déclaré : demander Secure en trop ne présente aucun risque)."""
    return os.environ.get("PUBLIC_URL", "").startswith("https://") or _https(request)


def _login_page(request: Request) -> HTMLResponse:
    return HTMLResponse(page_html("login.html"), headers={"Cache-Control": "no-store"})


@app.get("/auth/login")
def login_page(request: Request, next: str = "/"):
    if not auth.enabled() or auth.read_session(request.cookies.get(auth.COOKIE)):
        return RedirectResponse(auth.safe_next(next), status_code=303)
    return _login_page(request)


@app.get("/auth/methods")
def login_methods(request: Request):
    """Ce que propose la page de connexion, et le message d'erreur de la dernière tentative (lu une fois)."""
    msg = auth.unsign(request.cookies.get(MSG_COOKIE), "login-msg")
    r = JSONResponse({**auth.methods(), "error": (msg or {}).get("m", "")})
    if MSG_COOKIE in request.cookies:
        r.delete_cookie(MSG_COOKIE, path="/auth/")
    return r


def _logged_in(request: Request, user: str, via: str, next_url: str) -> Response:
    r = RedirectResponse(auth.safe_next(next_url), status_code=303)
    r.set_cookie(auth.COOKIE, auth.new_session(user, via), max_age=auth.session_days() * 86400,
                 httponly=True, samesite="lax", secure=_secure(request), path="/")
    r.delete_cookie(auth.FLOW_COOKIE, path="/auth/")
    return r


MSG_COOKIE = "postero_msg"


def _login_error(message: str, next_url: str = "/") -> RedirectResponse:
    """Retour à la page de connexion avec un message. Le texte passe par un cookie signé (2 minutes), jamais par
    l'adresse : personne ne peut faire afficher un faux message par un lien."""
    r = RedirectResponse("/auth/login?" + urlencode({"error": "1", "next": auth.safe_next(next_url)}),
                         status_code=303)
    r.set_cookie(MSG_COOKIE, auth.sign({"m": message, "exp": int(time.time()) + 120}, "login-msg"), max_age=120,
                 httponly=True, samesite="lax", path="/auth/")
    return r


@app.post("/auth/password")
async def login_password(request: Request):
    form = await request.form()
    next_url = str(form.get("next") or "/")
    if not auth.password():
        return _login_error("La connexion par mot de passe n'est pas activée", next_url)
    ip = client_ip(request)
    wait = auth.password_wait(ip)
    if wait:
        return _login_error(f"Trop d'essais : réessayez dans {wait} s", next_url)
    if not auth.password_ok(ip, str(form.get("password") or "")):
        log.warning("connexion refusée (mot de passe) depuis %s", ip)
        return _login_error("Mot de passe incorrect", next_url)
    return _logged_in(request, "admin", "password", next_url)


@app.get("/auth/oidc")
def login_oidc(request: Request, next: str = "/"):
    if not auth.oidc_enabled():
        return _login_error("La connexion OIDC n'est pas configurée", next)
    try:
        url, flow = auth.start(_base(request), next)
    except auth.OidcError as e:
        return _login_error(str(e), next)
    r = RedirectResponse(url, status_code=303)
    r.set_cookie(auth.FLOW_COOKIE, flow, max_age=auth.FLOW_TTL, httponly=True, samesite="lax",
                 secure=_secure(request), path="/auth/")
    return r


@app.get("/auth/callback")
def login_callback(request: Request, code: str = "", state: str = "", error: str = "", error_description: str = ""):
    if error:
        return _login_error(f"Connexion refusée par le fournisseur : {error_description or error}")
    try:
        user, next_url = auth.finish(_base(request), code, state, request.cookies.get(auth.FLOW_COOKIE))
    except auth.OidcError as e:
        log.warning("connexion OIDC refusée : %s", e)
        return _login_error(str(e))
    log.info("connexion OIDC : %s", user)
    return _logged_in(request, user, "oidc", next_url)


@app.post("/auth/logout")
def logout(request: Request):
    auth.revoke(request.cookies.get(auth.COOKIE))
    r = RedirectResponse("/auth/login", status_code=303)
    r.delete_cookie(auth.COOKIE, path="/")
    return r


@app.post("/api/sessions/logout-all")
def logout_all():
    """Ferme toutes les sessions, sur tous les appareils (celle-ci comprise)."""
    auth.revoke_all()
    r = JSONResponse({"ok": True})
    r.delete_cookie(auth.COOKIE, path="/")
    return r


@app.get("/api/me")
def me(request: Request):
    u = getattr(request.state, "user", None)
    return {"auth": auth.enabled(), "user": u.get("u") if u else None, "via": u.get("via") if u else None}


# --- interface ----------------------------------------------------------------
app.mount("/static", StaticFiles(directory=STATIC), name="static")


_ASSET_RE = re.compile(r'((?:src|href)="/static/[^"?]+\.(?:js|css))"')
_pages: dict[str, str] = {}


def _asset_version() -> str:
    """Empreinte des scripts et feuilles de style : change à chaque mise à jour de l'interface."""
    h = hashlib.sha256()
    for f in sorted(STATIC.iterdir()):
        if f.suffix in (".js", ".css"):
            h.update(f.name.encode() + f.read_bytes())
    return h.hexdigest()[:10]


def page_html(name: str) -> str:
    """Page de l'interface avec ses scripts et sa feuille de style en adresse versionnée (?v=…) : le navigateur
    les garde en cache sans revérifier, et une mise à jour change l'adresse."""
    if name not in _pages:
        v = _asset_version()
        _pages[name] = _ASSET_RE.sub(lambda m: f'{m.group(1)}?v={v}"', (STATIC / name).read_text())
    return _pages[name]


@app.api_route("/", methods=["GET", "HEAD"])
def index():
    return HTMLResponse(page_html("index.html"))


@app.get("/sw.js")
def service_worker():
    # À la racine pour couvrir tout le site ; ne garde que la page « hors ligne » (voir sw.js).
    return FileResponse(STATIC / "sw.js", media_type="text/javascript")


@app.get("/manifest.webmanifest")
def manifest():
    # À la racine pour que l'application installée couvre tout le site.
    return FileResponse(STATIC / "manifest.webmanifest", media_type="application/manifest+json")
