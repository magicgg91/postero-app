"""Instances de Radarr et de Sonarr (Réglages › Connexions, « Ajouter un service », choix de Guillaume du 22 décembre
2026) : plusieurs Radarr ou Sonarr, chacun avec son nom (« Sonarr 4K », « Sonarr anime »).

La première instance de chaque service garde ses réglages d'avant (radarr_url, radarr_key, et radarr_name pour son
nom) : son identifiant est « radarr » ou « sonarr », celui des titres et des tags déjà relus. Les suivantes sont
rangées dans la table connections de la base : « radarr-2 », « sonarr-3 »… Leur clé ne quitte jamais le serveur.

Un titre présent dans deux instances reçoit le tag dans chacune ; sa taille compte les deux (tags.index)."""
import re

from . import config, db
from .arr import SERVICES
from .errors import UserError
from .i18n import tr

NAME_MAX = 40


def kind_of(iid: str) -> str:
    """Service d'une instance : « sonarr-2 » → « sonarr »."""
    k = str(iid or "").split("-", 1)[0]
    return k if k in SERVICES else ""


def _primary(kind: str, cfg: dict) -> dict:
    return {"id": kind, "kind": kind, "name": cfg.get(kind + "_name") or SERVICES[kind],
            "url": cfg.get(kind + "_url") or "", "key": cfg.get(kind + "_key") or "", "primary": True}


def listed(cfg: dict | None = None) -> list[dict]:
    """Toutes les instances, même incomplètes : la première de chaque service (si une adresse ou une clé est
    renseignée), puis les ajoutées, dans l'ordre d'ajout. Clés comprises : jamais renvoyées au navigateur."""
    cfg = cfg or config.load()
    extra = [{**r, "primary": False} for r in db.conns() if r["kind"] in SERVICES]
    out = []
    for kind in SERVICES:
        p = _primary(kind, cfg)
        if p["url"] or p["key"]:
            out.append(p)
        out += [r for r in extra if r["kind"] == kind]
    return out


def instances(cfg: dict | None = None) -> list[dict]:
    """Instances utilisables : adresse et clé renseignées."""
    return [i for i in listed(cfg) if i["url"] and i["key"]]


def get(iid: str, cfg: dict | None = None) -> dict | None:
    cfg = cfg or config.load()
    if iid in SERVICES:
        return _primary(iid, cfg)
    return next((i for i in listed(cfg) if i["id"] == iid), None)


def name_of(iid: str, cfg: dict | None = None) -> str:
    i = get(iid, cfg)
    return i["name"] if i else SERVICES.get(kind_of(iid), iid)


def _name(value, kind: str, iid: str, cfg: dict) -> str:
    v = re.sub(r"\s+", " ", str(value or "")).strip()[:NAME_MAX] or SERVICES[kind]
    for i in listed(cfg):
        if i["id"] != iid and i["name"].casefold() == v.casefold():
            raise UserError(tr("Le nom {name} est déjà pris", name=v))
    return v


def add(kind: str, name: str, url: str, key: str) -> str:
    """Ajoute une instance ; la première d'un service prend la place des anciens réglages. Renvoie son identifiant."""
    if kind not in SERVICES:
        raise UserError(tr("Service inconnu"))
    cfg = config.load()
    url, key = config.arr_url(url), str(key or "").strip()
    if not url or not key:
        raise UserError(tr("Adresse et clé à renseigner"))
    p = _primary(kind, cfg)
    if not (p["url"] or p["key"]):
        config.save({f"{kind}_url": url, f"{kind}_key": key, f"{kind}_name": _name(name, kind, kind, cfg)})
        return kind
    used = {i["id"] for i in listed(cfg)}
    n = 2
    while f"{kind}-{n}" in used:
        n += 1
    iid = f"{kind}-{n}"
    db.conn_put({"id": iid, "kind": kind, "name": _name(name, kind, iid, cfg), "url": url, "key": key})
    return iid


def update(iid: str, name: str | None = None, url: str | None = None, key: str | None = None) -> dict:
    """Modifie une instance : nom, adresse ; une clé vide garde l'enregistrée."""
    cfg = config.load()
    cur = get(iid, cfg)
    if not cur or not (cur["url"] or cur["key"]):
        raise UserError(tr("Connexion introuvable"))
    kind = cur["kind"]
    new = {"name": _name(name, kind, iid, cfg) if name is not None else cur["name"],
           "url": config.arr_url(url) if url is not None else cur["url"],
           "key": str(key).strip() if key and str(key).strip() else cur["key"]}
    if config.key_moved(cur["url"], new["url"], key):  # audit SEC-25 : la clé ne part pas vers un autre hôte
        raise UserError(tr("L'adresse de {name} a changé d'hôte ou de port : retapez sa clé ou son mot de passe",
                           name=new["name"]))
    if not new["url"]:
        raise UserError(tr("Adresse de {name} invalide (http:// ou https://)", name=new["name"]))
    if cur["primary"]:
        config.save({f"{kind}_url": new["url"], f"{kind}_key": new["key"], f"{kind}_name": new["name"]})
    else:
        db.conn_put({**cur, **new})
    return {**cur, **new}


def remove(iid: str) -> dict:
    """Supprime une instance (son adresse, sa clé, son nom) ; renvoie ce qu'elle était."""
    cur = get(iid)
    if not cur or not (cur["url"] or cur["key"]):
        raise UserError(tr("Connexion introuvable"))
    if cur["primary"]:
        config.forget([f"{iid}_url", f"{iid}_key", f"{iid}_name"])
    else:
        db.conn_delete(iid)
    return cur
