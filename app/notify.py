"""Notifications par Apprise : une adresse par service (Telegram, ntfy, Discord, Gotify, courriel…).

Envoyées après un scan automatique d'Emby s'il y a de nouveaux titres, et sur erreur (scan raté,
ThePosterDB en pause) si la case est cochée. L'envoi se fait à part, sans retarder le scan."""
import logging
import os
import threading

from . import config

log = logging.getLogger("postero.notify")
MAX_NAMES = 10


def urls(cfg: dict) -> list[str]:
    return [u.strip() for u in str(cfg.get("notify_url") or "").splitlines() if u.strip()]


def _send(targets: list[str], title: str, body: str) -> tuple[bool, str]:
    """Envoie par Apprise ; (réussi, détail). Une adresse qu'Apprise ne reconnaît pas est signalée."""
    import apprise  # chargé à la demande : le reste de l'outil n'en dépend pas

    ap = apprise.Apprise()
    bad = [u.split(":", 1)[0] + "://…" for u in targets if not ap.add(u)]
    if bad:
        return False, "Adresse non reconnue par Apprise : " + ", ".join(bad)
    if not len(ap):
        return False, "Aucune adresse de notification"
    ok = ap.notify(title=title, body=body)
    return bool(ok), "envoyée" if ok else "échec de l'envoi (voir le journal du conteneur)"


def _spawn(fn) -> None:
    threading.Thread(target=fn, name="postero-notify", daemon=True).start()


def send(cfg: dict, title: str, body: str) -> None:
    """Envoi en tâche de fond ; une erreur est notée dans le journal, sans plus."""
    targets = urls(cfg)
    if not targets:
        return

    def run():
        try:
            ok, detail = _send(targets, title, body)
            if not ok:
                log.warning("Notification non envoyée : %s", detail)
        except Exception:
            log.exception("Notification")

    _spawn(run)


def _link() -> str:
    base = (os.environ.get("PUBLIC_URL") or "").rstrip("/")
    return f"\n\n{base}/" if base else ""


def new_titles(cfg: dict, rows: list[dict]) -> None:
    """Après un scan automatique : les titres apparus, s'il y en a et si la case est cochée."""
    if not rows or not cfg.get("notify_new"):
        return
    names = [r["display"] for r in rows[:MAX_NAMES]]
    more = len(rows) - len(names)
    missing = sum(1 for r in rows if not r.get("has_primary"))
    n = len(rows)
    title = f"Postero : {n} nouveau{'x' if n > 1 else ''} titre{'s' if n > 1 else ''} dans {config.server_name(cfg)}"
    body = "\n".join("• " + x for x in names) + (f"\n… et {more} autre{'s' if more > 1 else ''}" if more else "")
    if missing:
        body += f"\n\n{missing} sans affiche dans {config.server_name(cfg)}."
    send(cfg, title, body + _link())


def badges_redo(cfg: dict, rows: list[dict]) -> None:
    """Après un scan automatique : les films dont la qualité a changé depuis la pose de leur affiche (badges)."""
    if not rows or not cfg.get("notify_badges"):
        return
    names = [r["display"] for r in rows[:MAX_NAMES]]
    more = len(rows) - len(names)
    n = len(rows)
    title = f"Postero : {n} affiche{'s' if n > 1 else ''} aux badges à refaire"
    body = ("La qualité de ces films a changé depuis la pose de leur affiche :\n" + "\n".join("• " + x for x in names)
            + (f"\n… et {more} autre{'s' if more > 1 else ''}" if more else "")
            + "\n\nFiltre « Badges à refaire » dans Postero.")
    send(cfg, title, body + _link())


def repose(cfg: dict, rows: list[dict]) -> None:
    """Après un scan automatique : les affiches de Postero remplacées depuis par le serveur (« À reposer »)."""
    if not rows or not cfg.get("notify_repose"):
        return
    names = [r["display"] for r in rows[:MAX_NAMES]]
    more = len(rows) - len(names)
    n = len(rows)
    title = f"Postero : {n} affiche{'s' if n > 1 else ''} à reposer"
    body = (f"{config.server_name(cfg)} a remplacé l'affiche posée par Postero :\n" + "\n".join("• " + x for x in names)
            + (f"\n… et {more} autre{'s' if more > 1 else ''}" if more else "")
            + "\n\nFiltre « À reposer » dans Postero.")
    send(cfg, title, body + _link())


def error(cfg: dict, title: str, message: str) -> None:
    if cfg.get("notify_errors"):
        send(cfg, "Postero : " + title, message + _link())
