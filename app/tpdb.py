"""Connecteur ThePosterDB à la demande (optionnel, désactivé par défaut).

Aucune synchronisation en continu : l'outil ne contacte ThePosterDB que lorsque vous ouvrez un titre.
- une recherche du titre (`/search?term=…`), puis la page de ce titre (`/posters/{ID}`, 24 affiches les plus
  téléchargées, tous artistes, celles du profil réglé en tête) : deux requêtes à la première ouverture, chacune
  gardée 30 jours, donc aucune aux ouvertures suivantes. Une recherche avec le second titre (titre affiché après
  le titre original) n'a lieu que si la première ne trouve pas le film ;
- « Voir plus » (clic de la personne seulement) : la page suivante du titre (`?page=N`), une requête par clic,
  gardée 30 jours elle aussi (accord de Guillaume du 8 décembre 2026) ;
- les vignettes viennent du serveur d'images du site (fichiers réduits) et sont chargées par le navigateur ;
- l'image en pleine résolution n'est téléchargée que lorsqu'une affiche est choisie, puis cache disque.
- « Tester » (Réglages › Connexions, clic de la personne seulement) : la page d'accueil du site, une requête par clic,
  jamais par « Tout tester » (accord de Guillaume du 23 décembre 2026).
Une seule requête à la fois, avec un délai. Sur 403/429 le connecteur se met en pause une heure.

ATTENTION : les conditions de ThePosterDB interdisent le scraping et l'accès automatisé hors de leurs interfaces
publiées. L'utilisateur a choisi d'activer ce connecteur pour un usage personnel ; il réduit la charge au minimum
mais ne rend pas l'usage conforme."""
import random
import threading
import time
from urllib.parse import quote

import httpx

from . import config, db, tls
from .importer import norm
from .tpdb_parse import has_next, parse_posters, parse_search
from .errors import UserError
from .i18n import tr

BASE = "https://theposterdb.com"
UA = "Postero/1.0 (usage personnel, a la demande)"  # en-tête HTTP : ASCII uniquement
MAX_BYTES = 25 * 1024 * 1024
CACHE_DAYS = 30
PAUSE_SECONDS = 3600


class Blocked(ValueError):
    """Le site a refusé la requête : pause, sans insister."""


class _Limiter:
    def __init__(self):
        self.lock, self.last = threading.Lock(), 0.0

    def wait(self, delay: float) -> None:
        with self.lock:
            gap = delay + random.uniform(0, delay * 0.3) - (time.monotonic() - self.last)
            if gap > 0:
                time.sleep(gap)
            self.last = time.monotonic()


LIMITER = _Limiter()
PAUSE = {"until": 0.0}


ON_PAUSE: list = []  # fonctions appelées quand le connecteur se met en pause (notification)


def _client(cfg: dict, transport=None) -> httpx.Client:
    headers = {"User-Agent": UA, "Accept-Language": "fr,en;q=0.8"}
    if cfg.get("tpdb_cookie"):
        headers["Cookie"] = cfg["tpdb_cookie"]
    return httpx.Client(verify=tls.CONTEXT, headers=headers, timeout=30, follow_redirects=True, transport=transport)


def _get(c: httpx.Client, url: str, delay: float) -> httpx.Response:
    if time.time() < PAUSE["until"]:
        mins = int((PAUSE["until"] - time.time()) / 60) + 1
        raise Blocked(tr("ThePosterDB a refusé une requête : connecteur en pause encore {mins} min.", mins=mins))
    LIMITER.wait(delay)
    r = c.get(url)
    if r.status_code in (403, 429):
        PAUSE["until"] = time.time() + PAUSE_SECONDS
        for fn in ON_PAUSE:  # prévenir (notification), sans rien changer à la pause
            try:
                fn(r.status_code)
            except Exception:
                pass
        raise Blocked(tr("ThePosterDB a refusé la requête ({code}) : connecteur en pause une heure.",
                         code=r.status_code))
    r.raise_for_status()
    return r


def _ensure_enabled(cfg: dict) -> None:
    if not cfg.get("tpdb_enabled"):
        raise UserError(tr("Le connecteur ThePosterDB est désactivé (Réglages)."))


def ping(cfg: dict, transport=None) -> int:
    """Test sur clic : une requête légère (la page d'accueil), avec le même délai et la même pause sur 403/429.
    Retourne le code HTTP."""
    _ensure_enabled(cfg)
    with _client(cfg, transport) as c:
        return _get(c, BASE + "/", float(cfg["tpdb_delay"])).status_code


def _cached_get(key: str, url: str, parse, cfg: dict, refresh: bool, transport) -> tuple[list[dict], bool]:
    """Une page du site, analysée et gardée 30 jours. Retourne (lignes, venait_du_cache)."""
    if not refresh:
        hit = db.tpdb_cache_get(key, CACHE_DAYS * 86400)
        if hit is not None:
            return hit, True
    with _client(cfg, transport) as c:
        html = _get(c, url, float(cfg["tpdb_delay"])).text
    rows = parse(html)
    db.tpdb_cache_put(key, rows)
    return rows, False


def search(term: str, section: str, cfg: dict, refresh: bool = False, transport=None) -> tuple[list[dict], bool]:
    """Titres ThePosterDB (films ou séries) qui répondent au terme : [{id, title, year}]."""
    _ensure_enabled(cfg)
    url = f"{BASE}/search?term={quote(term)}&section={section}"
    return _cached_get(f"search|{section}|{term.lower()}", url, parse_search, cfg, refresh, transport)


PAGE_SIZE = 24  # affiches par page sur le site


def _title_url(title_id: int, season: int | None, page: int = 1) -> str:
    q = [f"season={int(season)}"] if season is not None else []
    if page > 1:
        q.append(f"page={int(page)}")
    return f"{BASE}/posters/{int(title_id)}" + ("?" + "&".join(q) if q else "")


def _parse_page(html: str) -> dict:
    return {"rows": parse_posters(html), "next": has_next(html)}


def posters(title_id: int, season: int | None, cfg: dict, refresh: bool = False, transport=None,
            page: int = 1) -> tuple[dict, bool]:
    """Une page d'affiches d'un titre (ou d'une saison) : {rows: [{id, kind, raw, user, thumb}], next: bool}.
    La page 1 est lue à l'ouverture ; les suivantes seulement sur « Voir plus »."""
    _ensure_enabled(cfg)
    page = max(1, int(page))
    key = f"posters|{int(title_id)}|{season}" + (f"|p{page}" if page > 1 else "")
    got, cached = _cached_get(key, _title_url(title_id, season, page), _parse_page, cfg, refresh, transport)
    if isinstance(got, list):  # cache d'avant « Voir plus » : une liste seule
        got = {"rows": got, "next": len(got) >= PAGE_SIZE}
    return got, cached


def _pick(rows: list[dict], names: set[str], year: int | None) -> dict | None:
    """Le titre trouvé qui correspond au nom et à l'année du titre Emby."""
    same = [r for r in rows if norm(r["title"]) in names]
    if year:
        exact = [r for r in same if r["year"] == year]
        if exact:
            return exact[0]
        near = [r for r in same if r["year"] and abs(r["year"] - year) == 1]  # sortie à cheval sur deux années
        return near[0] if near else None
    return same[0] if same else None


def find_for_item(item: dict, series: dict | None, cfg: dict, refresh: bool = False, transport=None,
                  page: int = 1) -> dict:
    """Affiches ThePosterDB d'un titre Emby : titre original d'abord, puis titre affiché.
    page > 1 : page suivante (« Voir plus ») ; la recherche vient alors du cache."""
    base = series or item
    section = "movies" if item["type"] == "Movie" else "shows"
    season = item.get("idx") if item["type"] == "Season" else None
    names = {norm(base.get("name")), norm(base.get("original"))} - {""}
    terms = []
    for t in (base.get("original"), base.get("name")):
        if t and t.strip() and t.strip().lower() not in [x.lower() for x in terms]:
            terms.append(t.strip())
    cached, searched, found = True, [], None
    for term in terms[:2]:
        rows, was_cached = search(term, section, cfg, refresh, transport)
        cached = cached and was_cached
        searched.append(term)
        found = _pick(rows, names, base.get("year"))
        if found:
            break
    if not found:
        return {"results": [], "searched": searched, "cached": cached, "title": None, "page": page, "more": False}
    got, was_cached = posters(found["id"], season, cfg, refresh, transport, page)
    rows = got["rows"]
    mine = cfg["tpdb_user"].lower()
    results = [
        {"rel": f"tpdb:{r['id']}", "id": r["id"], "user": r["user"], "mine": bool(mine) and r["user"].lower() == mine,
         "thumb": r["thumb"], "title": r["raw"]}
        for r in rows
    ]
    results.sort(key=lambda r: not r["mine"])  # tri stable : l'ordre du site est gardé dans chaque groupe
    return {"results": results, "searched": searched, "cached": cached and was_cached, "page": page,
            "more": bool(got["next"]) and bool(rows),
            "title": {"name": found["title"], "year": found["year"], "url": _title_url(found["id"], season)}}


def fetch_image(pid: int, cfg: dict, transport=None) -> bytes:
    """Télécharge (une seule fois) l'image d'une affiche, puis la sert depuis le cache disque."""
    _ensure_enabled(cfg)
    cache = config.DATA_DIR / "tpdb-cache" / f"{int(pid)}.img"
    if cache.exists():
        return cache.read_bytes()
    with _client(cfg, transport) as c:
        r = _get(c, f"{BASE}/api/assets/{int(pid)}", float(cfg["tpdb_delay"]))
    if not r.headers.get("content-type", "").startswith("image/"):
        raise UserError(
            tr("ThePosterDB n'a pas renvoyé d'image (connexion requise ?). "
               "Renseigner le cookie de session dans les réglages.")
        )
    if len(r.content) > MAX_BYTES:
        raise UserError(tr("Image trop volumineuse"))
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_bytes(r.content)
    return r.content
