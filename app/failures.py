"""Refus d'un service (Seerr, Radarr, Sonarr, client de téléchargement…) pendant une action : son nom, le code et le
message qu'il donne, pour le message à l'écran et pour le Journal (retour du 26 décembre 2026 : « une erreur, mais je
ne vois rien dans le Journal »). Jamais l'adresse complète ni une clé."""
from __future__ import annotations

import re
from urllib.parse import urlparse

import httpx

from . import config, conns

NAMES = {"emby": "Emby", "radarr": "Radarr", "sonarr": "Sonarr", "seerr": "Seerr", "prowlarr": "Prowlarr",
         "transmission": "Transmission", "qbittorrent": "qBittorrent", "rutorrent": "ruTorrent", "sabnzbd": "SABnzbd",
         "nzbget": "NZBGet"}
MSG_MAX = 300


def _where(url: str) -> tuple:
    u = urlparse(url if "://" in url else "http://" + url)
    try:
        port = u.port
    except ValueError:
        port = None
    return (u.hostname or "", port or (443 if u.scheme == "https" else 80))


def service_name(url: str, cfg: dict | None = None) -> str:
    """Nom du service à cette adresse et ce port (plusieurs services tournent souvent sur la même machine ; l'instance
    nommée pour Radarr et Sonarr), sinon la machine."""
    cfg = cfg or config.load()
    where = _where(str(url))
    try:
        for i in conns.listed(cfg):
            if i.get("url") and _where(i["url"]) == where:
                return i["name"]
    except Exception:  # noqa: BLE001 - base indisponible : les réglages suffisent
        pass
    for k, name in NAMES.items():
        u = cfg.get(f"{k}_url")
        if isinstance(u, str) and u and _where(u) == where:
            return name
    return where[0]


def message(resp: httpx.Response, cfg: dict | None = None) -> str:
    """Le message du service (JSON : message, error… ; sinon le texte), court, sans balises ni secret."""
    cfg = cfg or config.load()
    text = ""
    try:
        j = resp.json()
        if isinstance(j, list) and j:
            j = j[0]
        if isinstance(j, dict):
            for k in ("message", "errorMessage", "error", "detail", "title"):
                if isinstance(j.get(k), str) and j[k].strip():
                    text = j[k]
                    break
        elif isinstance(j, str):
            text = j
    except ValueError:
        text = resp.text if "html" not in resp.headers.get("content-type", "") else ""
    text = re.sub(r"<[^>]*>", " ", text)
    secrets = [cfg.get(k) for k in config.SECRET_KEYS]
    try:
        secrets += [i.get("key") for i in conns.listed(cfg)]
    except Exception:  # noqa: BLE001 - base indisponible : les clés des réglages suffisent
        pass
    for v in secrets:
        if isinstance(v, str) and len(v) >= 4:
            text = text.replace(v, "…")
    text = re.sub(r"\s+", " ", text).strip()
    return text[:MSG_MAX] + ("…" if len(text) > MSG_MAX else "")
