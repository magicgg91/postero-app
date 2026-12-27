"""Services partagés par les routes : clients des serveurs et des sources, tâches de fond, dossier de données."""
import contextvars
import hashlib
import logging
import os
import re
import threading
import time
from collections import OrderedDict
from pathlib import Path

import httpx
from fastapi import HTTPException, Request

from . import config, db, fanart, i18n
from .arr import Arr, Prowlarr, Seerr
from .errors import UserError
from .emby import Emby
from .plex import Plex
from .tmdb import Tmdb

STATIC = Path(__file__).parent / "static"


def make_emby(cfg: dict | None = None) -> Emby | Plex:
    """Client du serveur choisi dans les Réglages. Plex a son propre client, avec la même interface."""
    cfg = cfg or config.load()
    kind = config.server_kind(cfg.get("server_kind"))
    if kind == "plex":
        return Plex(cfg["emby_url"], cfg["emby_key"])
    return Emby(cfg["emby_url"], cfg["emby_key"], kind=kind)


def new_server(kind: str, url: str, key: str) -> Emby | Plex:
    """Client d'un serveur ajouté, ou d'un serveur à tester avant de l'ajouter (remplacé dans les tests)."""
    if kind == "plex":
        return Plex(url, key)
    return Emby(url, key, kind=kind)


def make_server(sid: str, cfg: dict | None = None) -> Emby | Plex:
    """Client d'un serveur : « emby » (le principal) ou un serveur ajouté (« server-2 »)."""
    from . import servers  # import tardif : servers importe db
    if sid == servers.PRIMARY:
        return make_emby(cfg)
    i = servers.get(sid)
    if not i:
        raise UserError(i18n.tr("Connexion introuvable"))
    return new_server(i["kind"], i["url"], i["key"])


def server_for(item_id: str, cfg: dict | None = None, primary=None) -> tuple:
    """Client du serveur qui donne ce titre et son identifiant là-bas. primary : client du principal déjà ouvert."""
    from . import servers
    sid, rid = servers.split(item_id)
    if sid == servers.PRIMARY:
        return primary or make_emby(cfg), rid
    return make_server(sid, cfg), rid


def item_server_kind(item_id: str, cfg: dict | None = None) -> str:
    """Type (emby, jellyfin, plex) du serveur qui donne ce titre."""
    from . import servers
    cfg = cfg or config.load()
    sid, _rid = servers.split(item_id)
    return config.server_kind(cfg.get("server_kind")) if sid == servers.PRIMARY else servers.kind_of(sid, cfg)


def _detect_other(cfg: dict, emby) -> str | None:
    """Type du serveur qui répond quand ce n'est pas celui choisi : Plex derrière un choix Emby ou Jellyfin,
    ou l'inverse. None si rien ne répond comme un autre serveur connu."""
    try:
        if emby.kind == "plex":
            return Emby(cfg["emby_url"], "-", transport=getattr(emby.c, "_transport", None)).detect()
        return Plex(cfg["emby_url"], "-", transport=getattr(emby.c, "_transport", None)).detect()
    except (ValueError, httpx.HTTPError):
        return None


def make_arr(kind: str, cfg: dict | None = None) -> Arr:
    """Client d'une instance de Radarr ou de Sonarr (Réglages › Connexions) : « radarr », « sonarr » (la première,
    dans les réglages) ou une instance ajoutée (« sonarr-2 », dans la base)."""
    cfg = cfg or config.load()
    if kind in ("radarr", "sonarr"):
        return Arr(kind, cfg[kind + "_url"], cfg[kind + "_key"], name=cfg.get(kind + "_name") or "")
    from . import conns  # import tardif : conns importe db
    i = conns.get(kind, cfg)
    if not i:
        raise UserError(i18n.tr("Connexion introuvable"))
    return new_arr(i["kind"], i["url"], i["key"], i["name"])


def new_arr(kind: str, url: str, key: str, name: str = "") -> Arr:
    """Client d'une instance ajoutée, ou d'une instance à tester avant de l'ajouter (remplacé dans les tests)."""
    return Arr(kind, url, key, name=name)


def make_seerr(cfg: dict | None = None) -> Seerr:
    """Client Seerr (Réglages › Connexions) : seconde source de la dispo en streaming."""
    cfg = cfg or config.load()
    return Seerr(cfg["seerr_url"], cfg["seerr_key"])


def make_prowlarr(cfg: dict | None = None) -> Prowlarr:
    """Client Prowlarr (Réglages › Connexions) : indexeurs et santé."""
    cfg = cfg or config.load()
    return Prowlarr(cfg["prowlarr_url"], cfg["prowlarr_key"])


def make_transmission(cfg: dict | None = None):
    """Client Transmission (Réglages › Connexions) : file de téléchargement, limites de partage."""
    from .transmission import Transmission
    cfg = cfg or config.load()
    return Transmission(cfg["transmission_url"], cfg["transmission_user"], cfg["transmission_password"])


def stream_sources(cfg: dict) -> list[tuple[str, object]]:
    """Sources de la dispo en streaming, dans l'ordre : TMDB (clé renseignée), puis Seerr (adresse et clé)."""
    out: list[tuple[str, object]] = []
    for name, ok, make in (("TMDB", cfg.get("tmdb_key"), make_tmdb),
                           ("Seerr", cfg.get("seerr_url") and cfg.get("seerr_key"), make_seerr)):
        if ok:
            try:
                out.append((name, make(cfg)))
            except (ValueError, httpx.HTTPError):
                pass
    return out


def make_tmdb(cfg: dict | None = None) -> Tmdb:
    cfg = cfg or config.load()
    return Tmdb(cfg["tmdb_key"])


def require_admin(request: Request) -> None:
    """Réservé à l'administrateur : le compte local (session, en-tête Basic) ou le compte OIDC qui lui est lié
    (audit SEC-19 du 27 décembre 2026). Un autre compte OIDC se sert de Postero, sans toucher au compte ni à l'accès
    Claude."""
    from fastapi import HTTPException

    from . import auth
    from .i18n import tr
    if not auth.is_admin(getattr(request.state, "user", None)):
        raise HTTPException(403, tr("Réservé à l'administrateur"))


def client_ip(request: Request) -> str:
    """Adresse du visiteur (celle que donne le reverse proxy s'il est déclaré dans FORWARDED_ALLOW_IPS)."""
    return request.client.host if request.client else "?"


def _https(request: Request) -> bool:
    return request.url.scheme == "https" or request.headers.get("x-forwarded-proto", "").split(",")[0].strip() == "https"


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


def _has_data() -> bool:
    """Installation déjà utilisée (titres scannés, affiches posées ou réglages enregistrés) ?"""
    with db.conn() as c:
        used = c.execute("SELECT EXISTS(SELECT 1 FROM items) OR EXISTS(SELECT 1 FROM history)").fetchone()[0]
    return bool(used) or db.meta_get("libraries") is not None or config.stored() is not None


def make_fanart(cfg: dict | None = None) -> fanart.Fanart:
    return fanart.Fanart((cfg or config.load())["fanart_key"])


_cache: OrderedDict[str, bytes] = OrderedDict()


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
                raise HTTPException(409, i18n.tr("Une tâche de ce genre est déjà en cours"))
            self.state.update(running=True, library=library, total=len(todo), done=0, entries=0, errors=[],
                              started=time.time(), finished=None)
        ctx = contextvars.copy_context()  # le journal garde qui a lancé la tâche
        self.thread = threading.Thread(target=ctx.run, args=(self._run, todo, work), name=f"postero-{self.name}",
                                       daemon=True)
        self.thread.start()

    def _run(self, todo: list[dict], work) -> None:
        for t in todo:
            if BgJob.STOP.is_set():
                log.warning("%s interrompue par l'arrêt de Postero (%s titres restants)", self.name,
                            self.state["total"] - self.state["done"])
                with self.lock:
                    self.state["errors"].append({"name": i18n.tr("Arrêt de Postero"),
                                                 "message": i18n.tr("tâche interrompue : relancez-la pour finir")})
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


_ASSET_RE = re.compile(r'((?:src|href)="/static/[^"?]+\.(?:js|css))"')
_pages: dict[str, str] = {}


_version: list[str] = []


def _asset_version() -> str:
    """Empreinte de l'interface (scripts, feuilles de style, pages) : change à chaque mise à jour. Calculée une fois :
    les fichiers ne changent pas tant que Postero tourne. Sert aux adresses versionnées (?v=), au service worker et à
    la page déjà ouverte, qui la compare à celle de /api/health pour se recharger après une mise à jour."""
    if not _version:
        h = hashlib.sha256()
        for f in sorted(STATIC.iterdir()):
            if f.suffix in (".js", ".css", ".html"):
                h.update(f.name.encode() + f.read_bytes())
        h.update(i18n.FILE.read_bytes())  # textes traduits : servis avec les pages
        _version.append(h.hexdigest()[:10])
    return _version[0]


def service_worker_js() -> str:
    """sw.js avec l'empreinte de l'interface : une mise à jour change sw.js, que le navigateur installe alors."""
    return (STATIC / "sw.js").read_text().replace('const VERSION = "dev";', f'const VERSION = "{_asset_version()}";', 1)


def page_html(name: str, lang: str = "fr") -> str:
    """Page de l'interface dans la langue voulue (voir i18n), avec ses scripts et sa feuille de style en adresse
    versionnée (?v=…) : le navigateur les garde en cache sans revérifier, et une mise à jour change l'adresse.
    En anglais, les textes de son script arrivent avec elle, juste avant lui."""
    key = f"{name}:{lang}"
    if key not in _pages:
        v = _asset_version()
        html = i18n.translate_page((STATIC / name).read_text(), lang)
        block = i18n.js_block(lang)
        if block:
            html = re.sub(r'(?=<script src="/static/(?:app|login)\.js")', lambda _: block, html, count=1)
        _pages[key] = _ASSET_RE.sub(lambda m: f'{m.group(1)}?v={v}"', html)
    return _pages[key]


def make_qbittorrent(cfg: dict | None = None):
    """Client qBittorrent (Réglages › Connexions) : file de téléchargement, limites de partage."""
    from .qbittorrent import QBittorrent
    cfg = cfg or config.load()
    return QBittorrent(cfg["qbittorrent_url"], cfg["qbittorrent_user"], cfg["qbittorrent_password"])


def make_rutorrent(cfg: dict | None = None):
    """Client ruTorrent (Réglages › Connexions) : file de téléchargement."""
    from .rutorrent import RuTorrent
    cfg = cfg or config.load()
    return RuTorrent(cfg["rutorrent_url"], cfg["rutorrent_user"], cfg["rutorrent_password"])


def make_sabnzbd(cfg: dict | None = None):
    """Client SABnzbd (Réglages › Connexions) : file de téléchargement newsgroup."""
    from .sabnzbd import SABnzbd
    cfg = cfg or config.load()
    return SABnzbd(cfg["sabnzbd_url"], cfg["sabnzbd_key"])


def make_nzbget(cfg: dict | None = None):
    """Client NZBGet (Réglages › Connexions) : file de téléchargement newsgroup."""
    from .nzbget import NZBGet
    cfg = cfg or config.load()
    return NZBGet(cfg["nzbget_url"], cfg["nzbget_user"], cfg["nzbget_password"])


def make_client(kind: str, cfg: dict | None = None):
    """Client de téléchargement par son identifiant : transmission, qbittorrent, rutorrent, sabnzbd ou nzbget."""
    return {"transmission": make_transmission, "qbittorrent": make_qbittorrent, "rutorrent": make_rutorrent,
            "sabnzbd": make_sabnzbd, "nzbget": make_nzbget}[kind](cfg)
