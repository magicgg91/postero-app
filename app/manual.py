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
import urllib.request
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import httpx
from PIL import Image

from . import config, tls
from .images import open_image
from .errors import UserError
from .i18n import tr

MAX_BYTES = 25 * 1024 * 1024
MAX_REDIRECTS = 5
MIN_SIDE = 100
FORMATS = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp"}
ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
REF_RE = re.compile(r"^([A-Za-z0-9_-]{1,64})/([0-9a-f]{16})$")
UA = "Postero/1.0 (ajout manuel d'une affiche)"


def root() -> Path:
    return config.DATA_DIR / "manual"


_NAT64 = ipaddress.ip_network("64:ff9b::/96")
_NAT64_LOCAL = ipaddress.ip_network("64:ff9b:1::/48")


def _hidden_v4(ip) -> bool:
    """Adresse IPv6 qui cache une adresse IPv4 (::127.0.0.1, ::ffff:…, NAT64 64:ff9b::…, 6to4, Teredo) : refusée,
    l'adresse IPv4 qu'elle porte pourrait être locale (audit SEC-33 du 27 décembre 2026)."""
    if ip.version != 6:
        return False
    return (int(ip) < 2 ** 32 or ip.ipv4_mapped is not None or ip in _NAT64 or ip in _NAT64_LOCAL
            or ip.sixtofour is not None or ip.teredo is not None)


def _check_host(host: str, resolve=socket.getaddrinfo) -> str:
    """Adresse IP vérifiée du site (toutes ses adresses doivent être publiques) : c'est elle qu'on contacte."""
    if not host:
        raise UserError(tr("Adresse invalide"))
    try:
        infos = resolve(host, None)
    except (socket.gaierror, UnicodeError):
        raise UserError(tr("Adresse introuvable : {host}", host=host)) from None
    ips = []
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split("%")[0])
        if not ip.is_global or ip.is_multicast or _hidden_v4(ip):
            raise UserError(tr("Adresse refusée : seules les adresses publiques sont acceptées"))
        ips.append(ip)
    if not ips:
        raise UserError(tr("Adresse introuvable : {host}", host=host))
    return str(ips[0])


def _pinned(c: httpx.Client, url: str, ip: str) -> httpx.Request:
    """Requête envoyée à l'adresse IP vérifiée, et non au nom (qu'un DNS malveillant pourrait faire pointer
    ailleurs entre la vérification et la connexion). Le nom reste dans l'en-tête Host et pour le certificat TLS.
    Derrière un proxy HTTP (HTTPS_PROXY…), c'est lui qui résout le nom : la requête garde alors le nom."""
    parts = urlsplit(url)
    host = parts.hostname or ""
    if urllib.request.getproxies().get(parts.scheme) and not urllib.request.proxy_bypass(host):
        return c.build_request("GET", url)
    at = f"[{ip}]" if ":" in ip else ip
    netloc = at + (f":{parts.port}" if parts.port else "")
    return c.build_request("GET", parts._replace(netloc=netloc).geturl(),
                           headers={"Host": parts.netloc.rpartition("@")[2]}, extensions={"sni_hostname": host})


def download(url: str, transport=None, resolve=socket.getaddrinfo) -> bytes:
    """Télécharge une image publique. Chaque saut de redirection est revérifié."""
    url = (url or "").strip()
    with httpx.Client(verify=tls.CONTEXT, timeout=30, follow_redirects=False, transport=transport, headers={"User-Agent": UA}) as c:
        for _ in range(MAX_REDIRECTS + 1):
            parts = urlsplit(url)
            if parts.scheme not in ("http", "https"):
                raise UserError(tr("Seules les adresses http et https sont acceptées"))
            ip = _check_host(parts.hostname or "", resolve)
            r = c.send(_pinned(c, url, ip), stream=True)
            try:
                if r.is_redirect:
                    url = urljoin(url, r.headers.get("location", ""))
                    continue
                if r.status_code != 200:
                    raise UserError(tr("Le site a répondu {code}", code=r.status_code))
                size = int(r.headers.get("content-length") or 0)
                if size > MAX_BYTES:
                    raise UserError(tr("Image trop lourde (25 Mo au plus)"))
                buf = bytearray()
                for chunk in r.iter_bytes():
                    buf += chunk
                    if len(buf) > MAX_BYTES:
                        raise UserError(tr("Image trop lourde (25 Mo au plus)"))
                return bytes(buf)
            finally:
                r.close()
    raise UserError(tr("Trop de redirections"))


def check_image(data: bytes) -> tuple[str, int, int]:
    """(extension, largeur, hauteur) d'une image JPEG, PNG ou WebP valide, sinon ValueError."""
    if len(data) > MAX_BYTES:
        raise UserError(tr("Image trop lourde (25 Mo au plus)"))
    try:
        im = open_image(io.BytesIO(data))
        fmt, (w, h) = im.format, im.size
        im.verify()
    except (OSError, ValueError, Image.DecompressionBombError):
        raise UserError(tr("Ce n'est pas une image lisible (JPEG, PNG ou WebP)")) from None
    if fmt not in FORMATS:
        raise UserError(tr("Format non pris en charge : JPEG, PNG ou WebP seulement"))
    if min(w, h) < MIN_SIDE:
        raise UserError(tr("Image trop petite ({w}×{h})", w=w, h=h))
    return FORMATS[fmt], w, h


def save(item_id: str, data: bytes) -> dict:
    if not ID_RE.match(item_id):
        raise UserError(tr("Titre invalide"))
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
        raise UserError(tr("Référence d'image ajoutée invalide"))
    found = sorted((root() / m.group(1)).glob(m.group(2) + ".*"))
    if not found:
        raise UserError(tr("Image ajoutée introuvable"))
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
