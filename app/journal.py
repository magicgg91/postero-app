"""Journal global : tout ce que Postero a fait ou changé, gardé un an.

Trois sources réunies : la table events (tags, actions, réglages), le journal des affiches posées (history)
et les scans. Chaque entrée dit qui a agi : « user » (vous), « api » (un script), « scan » (le scan automatique).
« Annuler » : une affiche passe par sa restauration (history) ; un tag posé, retiré, renommé ou supprimé
revient comme il était."""
import time

from . import db, tags
from .errors import UserError
from .i18n import tr

CONN_KEYS = {"emby": ("emby_url", "emby_key"), "radarr": ("radarr_url", "radarr_key", "radarr_name"),
             "sonarr": ("sonarr_url", "sonarr_key", "sonarr_name"), "seerr": ("seerr_url", "seerr_key"),
             "prowlarr": ("prowlarr_url", "prowlarr_key"),
             "transmission": ("transmission_url", "transmission_user", "transmission_password"),
             "qbittorrent": ("qbittorrent_url", "qbittorrent_user", "qbittorrent_password"),
             "rutorrent": ("rutorrent_url", "rutorrent_user", "rutorrent_password"),
             "sabnzbd": ("sabnzbd_url", "sabnzbd_key"), "nzbget": ("nzbget_url", "nzbget_user", "nzbget_password"),
             "tmdb": ("tmdb_key",), "fanart": ("fanart_key",)}
QUIET = {"ui_lang", "theme"}  # réglages d'affichage : pas une modification à journaliser


def log(kind: str, action: str, detail: dict, undo: dict | None = None, actor: str | None = None) -> int:
    return db.add_event(kind, action, detail, undo, actor)


def safe(kind: str, action: str, detail: dict, actor: str | None = None) -> None:
    """Entrée qui ne doit jamais faire échouer l'action qu'elle note (connexion, déconnexion…)."""
    try:
        log(kind, action, detail, actor=actor)
    except Exception:  # noqa: BLE001 - base indisponible : l'action passe quand même
        pass


def settings_changed(before: dict, after: dict) -> None:
    """Une entrée par connexion ajoutée, modifiée ou retirée (l'adresse, jamais la clé), une pour les autres réglages."""
    seen: set[str] = set()
    for svc, keys in CONN_KEYS.items():
        seen.update(keys)
        if all(before.get(k) == after.get(k) for k in keys):
            continue
        had, has = bool(before.get(keys[0])), bool(after.get(keys[0]))
        state = "added" if has and not had else "removed" if had and not has else "changed"
        url = after.get(f"{svc}_url") if has else before.get(f"{svc}_url")
        log("settings", "connection", {"service": svc, "state": state, "url": _host(url)})
    # Noms des réglages changés seulement, jamais leur valeur (clés et cookie compris)
    keys = sorted(k for k in after if k not in seen and k not in QUIET and before.get(k) != after.get(k))
    if keys:
        log("settings", "save", {"keys": keys})


def title_of(item_id: str) -> str:
    """Nom d'un titre pour une entrée (le numéro si le titre n'est plus connu)."""
    it = db.get_item(item_id)
    if not it:
        return str(item_id)
    return f"{it['series_name']} — {it['name']}" if it["type"] == "Season" else it["name"]


def _host(url: str | None) -> str:
    if not url:
        return ""
    return url.split("://", 1)[-1].split("/", 1)[0].rsplit("@", 1)[-1]


def feed(days: int) -> list[dict]:
    """Les entrées des N derniers jours, la plus récente d'abord."""
    since = time.time() - days * 86400
    out = []
    for e in db.events(since):
        out.append({"id": f"e{e['id']}", "ts": e["ts"], "kind": e["kind"], "action": e["action"], "actor": e["actor"],
                    "detail": e["detail"], "undone": e["undone"], "can_undo": bool(e["undo"]) and not e["undone"]})
    for s in db.scans(db.SCANS_KEPT):
        if s["ts"] < since:
            continue
        out.append({"id": f"s{s['id']}", "ts": s["ts"] + (s["duration"] or 0), "kind": "scan",
                    "action": "error" if s["error"] else "done", "actor": s.get("actor") or ("scan" if s["auto"] else "user"),
                    "detail": {k: s[k] for k in ("total", "added", "removed", "duration", "error")},
                    "undone": None, "can_undo": False})
    out.sort(key=lambda r: r["ts"], reverse=True)
    return out


def undo(eid: int) -> dict:
    e = db.get_event(eid)
    if not e:
        raise UserError(tr("Entrée inconnue"))
    if e["undone"]:
        raise UserError(tr("Déjà annulée"))
    u = e["undo"]
    if not u:
        raise UserError(tr("Cette entrée ne s'annule pas"))
    if u["op"] == "tags":  # titres remis comme avant : le tag retiré là où il a été posé, ou l'inverse
        tags.set_on(u["label"], u["ids"], u["add"])
    elif u["op"] == "rename":
        tags.rename(u["from"], u["to"], record=False)
    elif u["op"] == "recreate":  # tag supprimé : recréé dans chaque service, puis reposé sur ses titres
        tags.set_on(u["label"], u["ids"], True)
    elif u["op"] == "collection":  # collection remise comme avant : titres ajoutés retirés, titres retirés remis
        from . import collections  # import tardif : collections importe journal
        collections.change(u["id"], u["add"], u["remove"], record=False)
    elif u["op"] == "genres":  # fusion de genres : chaque titre reprend ses genres et ses verrous d'avant
        from . import genres
        genres.restore(u["items"])
    db.event_undone(eid)
    return {"ok": True}
