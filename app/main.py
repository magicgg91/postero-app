"""Application web de Postero (affiches pour Emby, Jellyfin et Plex) : démarrage, sécurité (session, origine,
en-têtes), erreurs et pages. Les routes de l'API sont dans app/routes, une par domaine ; la logique partagée dans
deps (clients, tâches de fond), catalog (titres, scan) et posters (rendu, écriture, journal)."""
import logging
import mimetypes
import os
import ipaddress
import posixpath
import threading
import time
from contextlib import asynccontextmanager
from urllib.parse import urlencode, urlparse

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from PIL import UnidentifiedImageError
from starlette.concurrency import run_in_threadpool
from starlette.middleware.gzip import DEFAULT_EXCLUDED_CONTENT_TYPES, GZipMiddleware

from . import activity, auth, changelog, config, db, deps, failures, i18n, journal, mcp, stats
from .catalog import AUTO
from .deps import STATIC, BgJob, _has_data, client_ip, log, page_html
from .errors import UserError, redact
from .i18n import tr
from .importer import INDEX
from .routes import activity as r_activity
from .routes import auth as r_auth
from .routes import boot as r_boot
from .routes import relay as r_relay
from .routes import badges as r_badges
from .routes import delete as r_delete
from .routes import discover as r_discover
from .routes import collections as r_collections
from .routes import genres as r_genres
from .routes import repose as r_repose
from .routes import history as r_history
from .routes import home as r_home
from .routes import imports as r_imports
from .routes import items as r_items
from .routes import lot as r_lot
from .routes import mcp as r_mcp
from .routes import posters as r_posters
from .routes import settings as r_settings
from .routes import stats as r_stats
from .routes import tags as r_tags


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Démarrage : dossier de données, base, index des imports, scan automatique. Arrêt : le scan automatique
    s'arrête et les tâches de fond finissent le titre en cours."""
    deps.check_data_dir()
    db.init()
    try:
        for w in auth.check_config():
            log.warning(w)
    except RuntimeError as e:
        log.error("%s", e)
        raise
    changelog.init_news(existing_install=_has_data())
    INDEX.build(config.load()["import_dir"])
    threading.Thread(target=stats.warm, daemon=True, name="stats-warm").start()
    BgJob.STOP.clear()
    AUTO.start()
    threading.Thread(target=activity.journal_loop, args=(AUTO.stop,), daemon=True, name="arr-journal").start()
    yield
    AUTO.stop.set()
    BgJob.stop_all()


app = FastAPI(title="Postero", lifespan=lifespan)


class _HideMcpToken(logging.Filter):
    """Journal d'accès d'uvicorn : l'adresse /mcp/<jeton> (connecteurs de claude.ai) n'y paraît jamais en clair."""
    def filter(self, record: logging.LogRecord) -> bool:
        a = record.args
        if isinstance(a, tuple) and len(a) >= 3 and isinstance(a[2], str) and a[2].startswith("/mcp/"):
            record.args = (*a[:2], "/mcp/…", *a[3:])
        return True


logging.getLogger("uvicorn.access").addFilter(_HideMcpToken())

_make_record = logging.getLogRecordFactory()


def _redacted_record(*a, **kw):
    """Toute ligne de journal (Postero, httpx, uvicorn) : les clés passées dans une adresse sont masquées (audit
    SEC-20). Le journal d'accès garde ses arguments, que _HideMcpToken lit."""
    rec = _make_record(*a, **kw)
    if rec.name != "uvicorn.access":
        try:
            msg = rec.getMessage()
        except Exception:  # noqa: BLE001 - message mal formé : laissé à logging
            return rec
        clean = redact(msg)
        if clean != msg:
            rec.msg, rec.args = clean, ()
    return rec


logging.setLogRecordFactory(_redacted_record)

# L'image Python « slim » n'a pas /etc/mime.types : sans cela, les polices partent en application/octet-stream
# (et compressées pour rien, le woff2 l'étant déjà).
mimetypes.add_type("font/woff2", ".woff2")


# Chemins ouverts sans session : page de connexion et ce qu'elle charge, santé du conteneur.
# Accessible sans connexion (page de connexion et ce qu'elle charge). Comparé au chemin normalisé : un chemin
# avec « .. » ou « // » n'est jamais public.
PUBLIC_PATHS = {"/api/health", "/static/style.css", "/static/login.js", "/static/boot.js", "/manifest.webmanifest",
                "/sw.js", "/static/offline.html", "/robots.txt", "/favicon.ico"}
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


LOCAL_SUFFIXES = (".local", ".lan", ".home", ".home.arpa", ".internal", ".localdomain", ".localhost")


def _trusted_host(request: Request) -> bool:
    """Création du compte au premier démarrage : seulement par une adresse IP, un nom du réseau local, PUBLIC_URL ou
    ALLOWED_HOSTS (audit SEC-22 du 27 décembre 2026). Une page d'un autre site qui ferait pointer son nom vers
    Postero (rattachement DNS) ne peut pas créer le compte à la place de la personne."""
    host = (request.headers.get("host") or "").strip().lower()
    name = host[1:host.index("]")] if host.startswith("[") and "]" in host else host.rsplit(":", 1)[0]
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        pass
    allowed = {urlparse(os.environ.get("PUBLIC_URL") or "").hostname or ""}
    allowed |= {h.strip().lower() for h in (os.environ.get("ALLOWED_HOSTS") or "").split(",")}
    return bool(name) and (name in allowed - {""} or "." not in name or name.endswith(LOCAL_SUFFIXES))


# Échecs par en-tête Basic ou jeton Claude : notés au Journal, une ligne par adresse et par minute au plus (audit SEC-28)
_noted: dict[tuple[str, str], float] = {}


def _note_failure(via: str, ip: str) -> None:
    now = time.time()
    if now - _noted.get((via, ip), 0) < 60:
        return
    if len(_noted) > 1000:
        _noted.clear()
    _noted[(via, ip)] = now
    journal.safe("account", "login_failed", {"via": via, "ip": ip}, actor="anon")


@app.middleware("http")
async def require_login(request: Request, call_next):
    path = request.url.path
    if not _same_origin(request):
        return JSONResponse({"detail": tr("Requête venue d'un autre site refusée")}, status_code=403)
    if path == "/auth/setup" and not _trusted_host(request):
        return PlainTextResponse(tr("Adresse non reconnue pour créer le compte : ouvrez Postero par son adresse IP, "
                                    "ou indiquez son nom dans PUBLIC_URL ou ALLOWED_HOSTS"), status_code=400)
    if _is_public_path(path):
        return await call_next(request)
    if path == "/mcp" or path.startswith("/mcp/"):  # Accès Claude : jeton seulement (en-tête Bearer ou adresse)
        given = request.headers.get("authorization", "")
        raw = given[7:].strip() if given.lower().startswith("bearer ") else path[5:]
        entry = await run_in_threadpool(mcp.check, raw)
        if not entry:
            await run_in_threadpool(_note_failure, "mcp", client_ip(request))
            return JSONResponse({"error": tr("Jeton d'accès Claude invalide ou révoqué")}, status_code=401,
                                headers={"WWW-Authenticate": 'Bearer realm="postero"'})
        request.state.mcp = entry
        db.ACTOR.set("mcp")  # journal : « Claude (MCP) »
        return await call_next(request)
    sess = auth.read_session(auth.session_token(request.cookies))
    if sess:
        request.state.user = sess
        db.ACTOR.set("user")
        return await call_next(request)
    given = auth.basic_credentials(request.headers.get("authorization", ""))
    if given is not None:  # scripts : en-tête Basic nom:mot de passe du compte local, freiné comme le formulaire
        ip = client_ip(request)
        wait = auth.password_wait(ip)
        if wait:
            return JSONResponse({"detail": tr("Trop d'essais : réessayez dans {wait} s", wait=wait)}, status_code=429,
                                headers={"Retry-After": str(wait)})
        if await run_in_threadpool(auth.password_ok, ip, *given):  # scrypt : hors de la boucle
            request.state.user = {"u": auth.account()["user"], "via": "basic"}
            db.ACTOR.set("api")  # journal : « API »
            return await call_next(request)
        await run_in_threadpool(_note_failure, "basic", ip)
    if path.startswith("/api/"):
        return JSONResponse({"detail": tr("Connexion nécessaire")}, status_code=401)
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
    elif p.startswith("/api/") or p.startswith("/auth/"):
        # Données privées : jamais gardées par le navigateur ni un proxy, sauf ce que la route permet elle-même
        # (images : « private, max-age ») (audit SEC-31 du 27 décembre 2026)
        resp.headers.setdefault("Cache-Control", "no-store")
    if not p.startswith("/static/"):
        resp.headers.setdefault("X-Robots-Tag", "noindex, nofollow")  # outil privé : jamais dans les moteurs
    return resp


class BodyLimit:
    """Taille des envois plafonnée (audit SEC-18 du 27 décembre 2026) : 64 Kio sur la page de connexion, 1 Gio pour
    les affiches déposées dans l'import (25 Mo chacune), 32 Mo ailleurs. Refusé d'emblée si Content-Length dépasse ;
    coupé en cours de route sinon (envoi par morceaux)."""
    AUTH, IMPORT, OTHER = 64 << 10, 1 << 30, 32 << 20

    def __init__(self, app):
        self.app = app

    def limit(self, path: str) -> int:
        if path.startswith("/auth/"):
            return self.AUTH
        return self.IMPORT if path == "/api/import/upload" else self.OTHER

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] in ("GET", "HEAD", "OPTIONS"):
            return await self.app(scope, receive, send)
        cap = self.limit(scope["path"])
        size = dict(scope["headers"]).get(b"content-length")
        too_big = JSONResponse({"detail": tr("Envoi trop volumineux")}, status_code=413)
        try:
            if size is not None and int(size) > cap:
                return await too_big(scope, receive, send)
        except ValueError:
            return await JSONResponse({"detail": "Content-Length"}, status_code=400)(scope, receive, send)
        seen = 0

        async def limited():
            nonlocal seen
            msg = await receive()
            if msg["type"] == "http.request":
                seen += len(msg.get("body", b""))
                if seen > cap:
                    raise _TooBig
            return msg
        try:
            await self.app(scope, limited, send)
        except _TooBig:
            await too_big(scope, receive, send)


class _TooBig(Exception):
    pass


app.add_middleware(BodyLimit)


# Compression des réponses texte (JSON, pages, scripts) ; les images et polices sont déjà compressées.
app.add_middleware(GZipMiddleware, minimum_size=1024, compresslevel=6,
                   exclude_content_types=DEFAULT_EXCLUDED_CONTENT_TYPES + (
                       "image/jpeg", "image/png", "image/webp", "font/woff2"))


# En-têtes de sécurité sur toutes les réponses. Scripts : seulement ceux de Postero ; images : Postero (TMDB et
# Fanart.tv relayées, RGPD-04), et les vignettes ThePosterDB que le navigateur charge lui-même, sans référent, comme
# depuis le début (oubliées par la CSP du 13 décembre 2026, retour du 28 décembre 2026 : « les images theposterdb ne
# se chargent plus ») ; jamais dans un cadre d'un autre site.
TPDB_IMAGES = "https://images.theposterdb.com"
CSP = "; ".join([
    "default-src 'self'", "script-src 'self'", "style-src 'self' 'unsafe-inline'",
    f"img-src 'self' data: blob: {TPDB_IMAGES}", "font-src 'self'",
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


@app.middleware("http")
async def security_headers(request: Request, call_next):
    resp = await call_next(request)
    for k, v in SECURITY_HEADERS.items():
        resp.headers.setdefault(k, v)
    # Pas de HSTS ici : c'est au reverse proxy, qui tient le certificat, de l'envoyer (sinon l'en-tête est en double).
    return resp


@app.middleware("http")
async def language(request: Request, call_next):
    """Langue de la requête (réglage du compte, ou celle du navigateur) pour les messages du serveur ; dernier
    middleware déclaré, donc le premier traversé : les autres (connexion…) parlent déjà la bonne langue."""
    if request.url.path.startswith("/static/") and request.url.path != "/static/offline.html":
        return await call_next(request)
    lang = await run_in_threadpool(i18n.for_header, request.headers.get("accept-language"))
    token = i18n.use(lang)
    try:
        return await call_next(request)
    finally:
        i18n.reset(token)


@app.exception_handler(ValueError)
async def value_error(request: Request, exc: ValueError):
    """Message montré tel quel s'il a été écrit pour la personne (UserError) ; sinon un message neutre, et le détail
    au journal du conteneur."""
    if isinstance(exc, UserError):
        return JSONResponse({"detail": str(exc)}, status_code=400)
    log.warning("requête refusée (%s %s) : %r", request.method, request.url.path, exc)
    return JSONResponse({"detail": tr("Requête invalide")}, status_code=400)


@app.exception_handler(UnidentifiedImageError)
async def unreadable_image(_, exc: UnidentifiedImageError):
    return JSONResponse({"detail": tr("Image illisible : JPEG, PNG ou WebP seulement")}, status_code=400)


@app.exception_handler(httpx.HTTPStatusError)
async def http_status_error(request: Request, exc: httpx.HTTPStatusError):
    """Le service par son nom, son code et son message ; une action refusée (pas une simple lecture) va aussi au
    Journal, avec ce que l'action visait quand elle le dit (exc.what : le titre demandé…)."""
    code = exc.response.status_code
    try:
        cfg = config.load()
        name, msg = failures.service_name(str(exc.request.url), cfg), failures.message(exc.response, cfg)
    except Exception:  # noqa: BLE001 - réglages illisibles : l'adresse seule
        name, msg = exc.request.url.host, ""
    if request.method != "GET":
        journal.safe("activity", "failed", {"service": name, "code": code, "message": msg,
                                            "what": str(getattr(exc, "what", "") or "")[:200], "route": request.url.path})
    detail = tr("{host} a répondu {code} : {message}", host=name, code=code, message=msg) if msg \
        else tr("{host} a répondu {code}", host=name, code=code)
    return JSONResponse({"detail": detail}, status_code=502)


@app.exception_handler(httpx.HTTPError)
async def http_error(_, exc: httpx.HTTPError):
    return JSONResponse({"detail": tr("Connexion impossible ({error})", error=type(exc).__name__)}, status_code=502)


@app.api_route("/api/health", methods=["GET", "HEAD"])
def health():
    # version : empreinte de l'interface ; la page ouverte la compare à la sienne pour se recharger après une mise à jour.
    return {"ok": True, "version": deps._asset_version()}


for _r in (r_settings, r_home, r_items, r_imports, r_posters, r_history, r_lot, r_badges, r_repose, r_stats, r_tags, r_delete, r_activity, r_discover, r_collections, r_genres, r_mcp, r_auth, r_boot, r_relay):
    app.include_router(_r.router)


# --- interface ----------------------------------------------------------------
def _page(name: str, request: Request) -> HTMLResponse:
    lang = i18n.current()
    if i18n.setting() == "auto":
        i18n.remember(lang)
    return HTMLResponse(page_html(name, lang), headers={"Vary": "Accept-Language"})


@app.api_route("/", methods=["GET", "HEAD"])
def index(request: Request):
    return _page("index.html", request)


@app.get("/static/offline.html")
def offline(request: Request):
    # Avant le montage de /static : la page hors ligne dans la langue du navigateur (gardée par le service worker).
    return _page("offline.html", request)


@app.api_route("/sw.js", methods=["GET", "HEAD"])  # HEAD aussi (audit COMP-02)
def service_worker():
    # À la racine pour couvrir tout le site ; ne garde que la page « hors ligne » (voir sw.js), dans un cache
    # nommé d'après l'empreinte de l'interface.
    return Response(deps.service_worker_js(), media_type="text/javascript")


@app.api_route("/robots.txt", methods=["GET", "HEAD"])
def robots():
    # Outil privé : aucun moteur, comme le dit déjà l'en-tête X-Robots-Tag.
    return PlainTextResponse("User-agent: *\nDisallow: /\n")


@app.api_route("/manifest.webmanifest", methods=["GET", "HEAD"])
def manifest():
    # À la racine pour que l'application installée couvre tout le site.
    return FileResponse(STATIC / "manifest.webmanifest", media_type="application/manifest+json")


@app.api_route("/favicon.ico", methods=["GET", "HEAD"])
def favicon():
    # Demandée d'office par les navigateurs : l'icône du site, sans session (audit COMP-02).
    return FileResponse(STATIC / "icons" / "favicon-64.png", media_type="image/png",
                        headers={"Cache-Control": "public, max-age=604800"})


app.mount("/static", StaticFiles(directory=STATIC), name="static")  # après /static/offline.html
