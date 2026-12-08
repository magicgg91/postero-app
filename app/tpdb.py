"""Connecteur ThePosterDB à la demande (optionnel, désactivé par défaut).

Aucune synchronisation en continu : l'outil ne contacte ThePosterDB que lorsque vous ouvrez un titre.
- une recherche (une page du profil filtrée sur le titre), mise en cache 30 jours ;
- le téléchargement d'une image seulement quand elle est affichée ou choisie, puis cache disque.
Une seule requête à la fois, avec un délai. Sur 403/429 le connecteur se met en pause une heure.

ATTENTION : les conditions de ThePosterDB interdisent le scraping et l'accès automatisé hors de leurs interfaces
publiées. L'utilisateur a choisi d'activer ce connecteur pour un usage personnel ; il réduit la charge au minimum
mais ne rend pas l'usage conforme."""
import json
import random
import threading
import time
from urllib.parse import quote

import httpx

from . import config, db
from .importer import Index
from .tpdb_parse import parse_page

BASE = "https://theposterdb.com"
UA = "Postero/1.0 (usage personnel, a la demande)"  # en-tête HTTP : ASCII uniquement
MAX_BYTES = 25 * 1024 * 1024
CACHE_DAYS = 30
PAUSE_SECONDS = 3600
MAX_RESULTS = 8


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


def _client(cfg: dict, transport=None) -> httpx.Client:
    headers = {"User-Agent": UA, "Accept-Language": "fr,en;q=0.8"}
    if cfg.get("tpdb_cookie"):
        headers["Cookie"] = cfg["tpdb_cookie"]
    return httpx.Client(headers=headers, timeout=30, follow_redirects=True, transport=transport)


def _get(c: httpx.Client, url: str, delay: float) -> httpx.Response:
    if time.time() < PAUSE["until"]:
        mins = int((PAUSE["until"] - time.time()) / 60) + 1
        raise Blocked(f"ThePosterDB a refusé une requête : connecteur en pause encore {mins} min.")
    LIMITER.wait(delay)
    r = c.get(url)
    if r.status_code in (403, 429):
        PAUSE["until"] = time.time() + PAUSE_SECONDS
        raise Blocked(f"ThePosterDB a refusé la requête ({r.status_code}) : connecteur en pause une heure.")
    r.raise_for_status()
    return r


def _ensure_enabled(cfg: dict) -> None:
    if not cfg.get("tpdb_enabled"):
        raise ValueError("Le connecteur ThePosterDB est désactivé (Réglages).")


def search(term: str, cfg: dict, refresh: bool = False, transport=None) -> tuple[list[dict], bool]:
    """Affiches du profil dont le titre correspond au terme. Retourne (lignes, venait_du_cache)."""
    _ensure_enabled(cfg)
    user = cfg["tpdb_user"]
    key = f"{user.lower()}|{term.lower()}"
    if not refresh:
        hit = db.tpdb_cache_get(key, CACHE_DAYS * 86400)
        if hit is not None:
            return hit, True
    with _client(cfg, transport) as c:
        html = _get(c, f"{BASE}/user/{quote(user)}?term={quote(term)}", float(cfg["tpdb_delay"])).text
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    (config.DATA_DIR / "tpdb-last-page.html").write_text(html, "utf-8")  # diagnostic si la structure change
    rows = parse_page(html, user)
    db.tpdb_cache_put(key, rows)
    return rows, False


def find_for_item(item: dict, series: dict | None, cfg: dict, refresh: bool = False, transport=None) -> dict:
    """Cherche les affiches du profil pour un titre Emby (titre original d'abord, puis titre affiché)."""
    base = series or item
    terms = []
    for t in (base.get("original"), base.get("name")):
        if t and t.strip() and t.strip().lower() not in [x.lower() for x in terms]:
            terms.append(t.strip())
    cached, searched, matches = True, [], []
    for term in terms[:2]:
        rows, was_cached = search(term, cfg, refresh, transport)
        cached = cached and was_cached
        searched.append(term)
        idx = Index()
        idx.set_remote(rows)
        matches = idx.match(item, series)
        if matches:
            break
    return {"results": matches[:MAX_RESULTS], "searched": searched, "cached": cached}


def fetch_image(pid: int, cfg: dict, transport=None) -> bytes:
    """Télécharge (une seule fois) l'image d'une affiche, puis la sert depuis le cache disque."""
    _ensure_enabled(cfg)
    cache = config.DATA_DIR / "tpdb-cache" / f"{int(pid)}.img"
    if cache.exists():
        return cache.read_bytes()
    with _client(cfg, transport) as c:
        r = _get(c, f"{BASE}/api/assets/{int(pid)}", float(cfg["tpdb_delay"]))
    if not r.headers.get("content-type", "").startswith("image/"):
        raise ValueError(
            "ThePosterDB n'a pas renvoyé d'image (connexion requise ?). Renseigner le cookie de session dans les réglages."
        )
    if len(r.content) > MAX_BYTES:
        raise ValueError("Image trop volumineuse")
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_bytes(r.content)
    return r.content
