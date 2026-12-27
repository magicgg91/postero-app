"""Serveurs multimédia ajoutés (Réglages › Connexions, « Ajouter un service », étape 2, choix de Guillaume du
22 décembre 2026) : un deuxième Emby, un Jellyfin, un Plex… à côté du serveur principal.

Le serveur principal garde ses réglages (emby_url, emby_key, server_kind) et son identifiant « emby » ; les titres
qu'il donne gardent leur identifiant. Les serveurs ajoutés sont rangés dans la table connections de la base :
« server-2 », « server-3 »… Leur clé ne quitte jamais le serveur.

Au scan, chaque titre d'un serveur ajouté est rapproché d'un titre déjà connu (TMDB, TVDB, puis nom, année et type ;
une saison par sa série et son numéro ; une collection par son nom) : la Médiathèque n'en montre qu'une ligne, et
l'affiche posée l'est sur chaque serveur, avec la sauvegarde de l'ancienne sur chacun (table server_items).
Un titre que seul un serveur ajouté connaît prend l'identifiant « server-2_<son identifiant> »."""
import re

from . import config, db
from .errors import UserError
from .i18n import tr

PRIMARY = "emby"
NAME_MAX = 40
_EXTRA = re.compile(r"server-\d+")
_ITEM = re.compile(r"^(server-\d+)_(.+)$")


def is_extra(sid: str) -> bool:
    return bool(_EXTRA.fullmatch(str(sid or "")))


def split(item_id: str) -> tuple[str, str]:
    """Serveur d'un titre et son identifiant sur ce serveur : « server-2_abc » → (« server-2 », « abc »)."""
    m = _ITEM.match(str(item_id))
    return (m.group(1), m.group(2)) if m else (PRIMARY, str(item_id))


def item_id(sid: str, rid: str) -> str:
    return str(rid) if sid == PRIMARY else f"{sid}_{rid}"


def primary(cfg: dict | None = None) -> dict:
    cfg = cfg or config.load()
    kind = config.server_kind(cfg.get("server_kind"))
    return {"id": PRIMARY, "kind": kind, "name": config.SERVERS[kind][0], "url": cfg.get("emby_url") or "",
            "key": cfg.get("emby_key") or "", "primary": True}


def extras() -> list[dict]:
    """Serveurs ajoutés, dans l'ordre d'ajout. Clés comprises : jamais renvoyées au navigateur."""
    return [{**r, "primary": False} for r in db.conns() if r["kind"] in config.SERVERS and is_extra(r["id"])]


def get(sid: str, cfg: dict | None = None) -> dict | None:
    if sid == PRIMARY:
        return primary(cfg)
    return next((i for i in extras() if i["id"] == sid), None)


def usable(cfg: dict | None = None) -> list[dict]:
    """Serveurs utilisables (adresse et clé), le principal en premier."""
    p = primary(cfg)
    return [i for i in [p, *extras()] if i["url"] and i["key"]]


def name_of(sid: str, cfg: dict | None = None) -> str:
    i = get(sid, cfg)
    return i["name"] if i else sid


def kind_of(sid: str, cfg: dict | None = None) -> str:
    i = get(sid, cfg)
    return i["kind"] if i else "emby"


def _name(value, kind: str, sid: str, cfg: dict) -> str:
    """Nom unique (majuscules ignorées) ; sans nom, celui du serveur, numéroté s'il est pris (« Emby 2 »)."""
    taken = {i["name"].casefold() for i in [primary(cfg), *extras()] if i["id"] != sid}
    v = re.sub(r"\s+", " ", str(value or "")).strip()[:NAME_MAX]
    if v:
        if v.casefold() in taken:
            raise UserError(tr("Le nom {name} est déjà pris", name=v))
        return v
    base, n = config.SERVERS[kind][0], 1
    v = base
    while v.casefold() in taken:
        n += 1
        v = f"{base} {n}"
    return v


def add(kind: str, name: str, url: str, key: str) -> str:
    """Ajoute un serveur ; sans serveur principal, il le devient. Renvoie son identifiant."""
    if kind not in config.SERVERS:
        raise UserError(tr("Service inconnu"))
    cfg = config.load()
    url, key = config.arr_url(url), str(key or "").strip()
    if not url or not key:
        raise UserError(tr("Adresse et clé à renseigner"))
    if not (cfg.get("emby_url") and cfg.get("emby_key")):
        config.save({"server_kind": kind, "emby_url": url, "emby_key": key})
        return PRIMARY
    used = {i["id"] for i in extras()}
    n = 2
    while f"server-{n}" in used:
        n += 1
    sid = f"server-{n}"
    db.conn_put({"id": sid, "kind": kind, "name": _name(name, kind, sid, cfg), "url": url, "key": key})
    return sid


def update(sid: str, name: str | None = None, url: str | None = None, key: str | None = None) -> dict:
    """Modifie un serveur ajouté : nom, adresse ; une clé vide garde l'enregistrée."""
    cur = get(sid) if is_extra(sid) else None
    if not cur:
        raise UserError(tr("Connexion introuvable"))
    cfg = config.load()
    new = {"name": _name(name, cur["kind"], sid, cfg) if name is not None else cur["name"],
           "url": config.arr_url(url) if url is not None else cur["url"],
           "key": str(key).strip() if key and str(key).strip() else cur["key"]}
    if config.key_moved(cur["url"], new["url"], key):  # audit SEC-25 : la clé ne part pas vers un autre hôte
        raise UserError(tr("L'adresse de {name} a changé d'hôte ou de port : retapez sa clé ou son mot de passe",
                           name=new["name"]))
    if not new["url"]:
        raise UserError(tr("Adresse de {name} invalide (http:// ou https://)", name=new["name"]))
    db.conn_put({**cur, **new})
    return {**cur, **new}


def remove(sid: str) -> dict:
    """Supprime un serveur ajouté : ses titres propres et ses rapprochements sont retirés tout de suite."""
    cur = get(sid) if is_extra(sid) else None
    if not cur:
        raise UserError(tr("Connexion introuvable"))
    db.conn_delete(sid)
    db.server_forget(sid)
    scans = db.meta_get("server_scans") or {}
    scans.pop(sid, None)
    db.meta_set("server_scans", scans)
    return cur
