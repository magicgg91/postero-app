"""Relais des images de TMDB et de Fanart.tv (audit RGPD-04 du 27 décembre 2026) : le navigateur ne les demande plus
lui-même à ces sites, qui ne voient donc ni l'adresse IP de chaque personne ni ce qu'elle consulte. Rien n'est écrit sur
le disque : le navigateur garde l'image dans son propre cache.

Un seul client HTTP, qui garde ses connexions ouvertes (retour du 28 décembre 2026 : « des affiches TMDB ont du mal à
s'afficher ») : sans lui, chacune des 24 vignettes d'une fiche ouvrait sa propre connexion chiffrée vers TMDB.
Les dernières vignettes relayées restent en mémoire (32 Mo au plus) : rouvrir un titre ne les redemande pas."""
import re
import threading
from collections import OrderedDict

import httpx
from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response

from .. import fanart, tls
from ..images import sniff

router = APIRouter()
TMDB_RE = re.compile(r"^https://image\.tmdb\.org/t/p/(w\d{2,4}|original)/[A-Za-z0-9_-]+\.(jpg|jpeg|png|webp)$")
PREVIEW_RE = re.compile(r"^https://assets\.fanart\.tv/preview/(movies|tv)/\d+/[a-z]+/[A-Za-z0-9_.-]+\.(jpg|jpeg|png)$")
MAX_BYTES = 20 * 1024 * 1024
CACHE_BYTES = 32 * 1024 * 1024  # mémoire gardée pour les dernières images relayées
CACHE_ITEM = 2 * 1024 * 1024  # une image plus grosse (affiche en pleine taille) n'est pas gardée

_client: httpx.Client | None = None
_lock = threading.Lock()
_cache: "OrderedDict[str, tuple[bytes, str]]" = OrderedDict()
_cached = 0


def client() -> httpx.Client:
    """Client partagé entre les requêtes (httpx.Client se partage entre threads), créé au premier usage."""
    global _client
    with _lock:
        if _client is None:
            _client = httpx.Client(verify=tls.CONTEXT, timeout=30, follow_redirects=False,
                                   limits=httpx.Limits(max_connections=16, max_keepalive_connections=8,
                                                       keepalive_expiry=60))
        return _client


def _remember(url: str, data: bytes, mime: str) -> None:
    global _cached
    if len(data) > CACHE_ITEM:
        return
    with _lock:
        if url in _cache:
            return
        _cache[url] = (data, mime)
        _cached += len(data)
        while _cached > CACHE_BYTES:
            _cached -= len(_cache.popitem(last=False)[1][0])


def _recall(url: str) -> tuple[bytes, str] | None:
    with _lock:
        hit = _cache.get(url)
        if hit:
            _cache.move_to_end(url)
        return hit


def allowed(url: str) -> bool:
    return bool(TMDB_RE.match(url) or fanart.URL_RE.match(url) or PREVIEW_RE.match(url))


def _fetch(u: str) -> tuple[bytes, str]:
    try:
        with client().stream("GET", u) as r:
            if r.status_code != 200:
                raise HTTPException(404 if r.status_code == 404 else 502)
            data = b""
            for chunk in r.iter_bytes():
                data += chunk
                if len(data) > MAX_BYTES:
                    raise HTTPException(502)
    except httpx.HTTPError:
        raise HTTPException(502) from None
    mime = sniff(data)
    if not mime:
        raise HTTPException(502)
    _remember(u, data, mime)
    return data, mime


@router.get("/api/ext-image")
def ext_image(u: str = Query(max_length=300)):
    if not allowed(u):
        raise HTTPException(400, "adresse refusée")
    data, mime = _recall(u) or _fetch(u)
    return Response(data, media_type=mime, headers={"Cache-Control": "private, max-age=604800",
                                                    "X-Content-Type-Options": "nosniff"})
