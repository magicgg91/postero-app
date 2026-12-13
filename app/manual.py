"""Affiches ajoutées à la main depuis la fiche d'un titre : par adresse (URL), par collage ou par fichier.

Elles sont gardées dans data/manual/<identifiant du titre>/<empreinte>.<ext> et servent ensuite de source comme
les autres (référence « <identifiant>/<empreinte> »).

Téléchargement par adresse : http ou https seulement, vers une adresse publique (jamais le réseau local ni la
machine elle-même), redirections vérifiées une à une, taille limitée, et le contenu doit être une vraie image.
"""
import hashlib
import io
import ipaddress
import re
import socket
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import httpx
from PIL import Image

from . import config
from .images import open_image

MAX_BYTES = 25 * 1024 * 1024
MAX_REDIRECTS = 5
MIN_SIDE = 100
FORMATS = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp"}
ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
REF_RE = re.compile(r"^([A-Za-z0-9_-]{1,64})/([0-9a-f]{16})$")
UA = "Postero/1.0 (ajout manuel d'une affiche)"


def root() -> Path:
    return config.DATA_DIR / "manual"


def _check_host(host: str, resolve=socket.getaddrinfo) -> None:
    if not host:
        raise ValueError("Adresse invalide")
    try:
        infos = resolve(host, None)
    except (socket.gaierror, UnicodeError):
        raise ValueError(f"Adresse introuvable : {host}")
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split("%")[0])
        if not ip.is_global or ip.is_multicast:
            raise ValueError("Adresse refusée : seules les adresses publiques sont acceptées")


def download(url: str, transport=None, resolve=socket.getaddrinfo) -> bytes:
    """Télécharge une image publique. Chaque saut de redirection est revérifié."""
    url = (url or "").strip()
    with httpx.Client(timeout=30, follow_redirects=False, transport=transport, headers={"User-Agent": UA}) as c:
        for _ in range(MAX_REDIRECTS + 1):
            parts = urlsplit(url)
            if parts.scheme not in ("http", "https"):
                raise ValueError("Seules les adresses http et https sont acceptées")
            _check_host(parts.hostname or "", resolve)
            with c.stream("GET", url) as r:
                if r.is_redirect:
                    url = urljoin(url, r.headers.get("location", ""))
                    continue
                if r.status_code != 200:
                    raise ValueError(f"Le site a répondu {r.status_code}")
                size = int(r.headers.get("content-length") or 0)
                if size > MAX_BYTES:
                    raise ValueError("Image trop lourde (25 Mo au plus)")
                buf = bytearray()
                for chunk in r.iter_bytes():
                    buf += chunk
                    if len(buf) > MAX_BYTES:
                        raise ValueError("Image trop lourde (25 Mo au plus)")
                return bytes(buf)
    raise ValueError("Trop de redirections")


def check_image(data: bytes) -> tuple[str, int, int]:
    """(extension, largeur, hauteur) d'une image JPEG, PNG ou WebP valide, sinon ValueError."""
    if len(data) > MAX_BYTES:
        raise ValueError("Image trop lourde (25 Mo au plus)")
    try:
        im = open_image(io.BytesIO(data))
        fmt, (w, h) = im.format, im.size
        im.verify()
    except (OSError, ValueError, Image.DecompressionBombError):
        raise ValueError("Ce n'est pas une image lisible (JPEG, PNG ou WebP)")
    if fmt not in FORMATS:
        raise ValueError("Format non pris en charge : JPEG, PNG ou WebP seulement")
    if min(w, h) < MIN_SIDE:
        raise ValueError(f"Image trop petite ({w}×{h})")
    return FORMATS[fmt], w, h


def save(item_id: str, data: bytes) -> dict:
    if not ID_RE.match(item_id):
        raise ValueError("Titre invalide")
    ext, w, h = check_image(data)
    digest = hashlib.sha256(data).hexdigest()[:16]
    d = root() / item_id
    d.mkdir(parents=True, exist_ok=True)
    for old in d.glob(digest + ".*"):
        old.unlink()  # même image déjà ajoutée : une seule copie
    (d / (digest + ext)).write_bytes(data)
    return {"ref": f"{item_id}/{digest}", "width": w, "height": h}


def path(ref: str) -> Path:
    m = REF_RE.match(ref or "")
    if not m:
        raise ValueError("Référence d'image ajoutée invalide")
    found = sorted((root() / m.group(1)).glob(m.group(2) + ".*"))
    if not found:
        raise ValueError("Image ajoutée introuvable")
    return found[0]


def list_for(item_id: str) -> list[dict]:
    if not ID_RE.match(item_id):
        return []
    d = root() / item_id
    out = []
    for p in sorted(d.glob("*"), key=lambda p: p.stat().st_mtime, reverse=True) if d.is_dir() else []:
        if p.suffix in FORMATS.values() and re.fullmatch(r"[0-9a-f]{16}", p.stem):
            try:
                with open_image(p) as im:
                    w, h = im.size
            except OSError:
                continue
            out.append({"ref": f"{item_id}/{p.stem}", "width": w, "height": h})
    return out


def remove(ref: str) -> None:
    p = path(ref)
    p.unlink()
    if not any(p.parent.iterdir()):
        p.parent.rmdir()
