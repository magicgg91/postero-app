"""Relais des images de TMDB et de Fanart.tv (audit RGPD-04 du 27 décembre 2026) : le navigateur ne les demande plus
lui-même à ces sites, qui ne voient donc ni l'adresse IP de chaque personne ni ce qu'elle consulte. Rien n'est écrit sur
le disque : le navigateur garde l'image dans son propre cache."""
import re

import httpx
from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response

from .. import fanart, tls
from ..images import sniff

router = APIRouter()
TMDB_RE = re.compile(r"^https://image\.tmdb\.org/t/p/(w\d{2,4}|original)/[A-Za-z0-9_-]+\.(jpg|jpeg|png|webp)$")
PREVIEW_RE = re.compile(r"^https://assets\.fanart\.tv/preview/(movies|tv)/\d+/[a-z]+/[A-Za-z0-9_.-]+\.(jpg|jpeg|png)$")
MAX_BYTES = 20 * 1024 * 1024


def allowed(url: str) -> bool:
    return bool(TMDB_RE.match(url) or fanart.URL_RE.match(url) or PREVIEW_RE.match(url))


@router.get("/api/ext-image")
def ext_image(u: str = Query(max_length=300)):
    if not allowed(u):
        raise HTTPException(400, "adresse refusée")
    try:
        with httpx.stream("GET", u, verify=tls.CONTEXT, timeout=30, follow_redirects=False) as r:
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
    return Response(data, media_type=mime, headers={"Cache-Control": "private, max-age=604800",
                                                    "X-Content-Type-Options": "nosniff"})
