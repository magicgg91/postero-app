"""Route d'amorçage (audit PERF-07 du 27 décembre 2026) : les réponses que la page demande à chaque chargement,
en un seul appel. Chaque partie est celle de sa route habituelle ; une partie en erreur est simplement absente, et la
page la redemande alors par sa route."""
from fastapi import APIRouter, Request

from ..deps import log
from . import activity, auth, home, items, posters, settings

router = APIRouter()


@router.get("/api/boot")
def boot(request: Request):
    parts = {
        "/api/me": lambda: auth.me(request),
        "/api/account": lambda: auth.account_info(request),
        "/api/settings": settings.get_settings,
        "/api/news": settings.news,
        "/api/fonts": posters.list_fonts,
        "/api/presets": posters.list_presets,
        "/api/filters": items.saved_filters,
        "/api/activity/services": activity.services,
        "/api/home": home.home,
    }
    out = {}
    for path, fn in parts.items():
        try:
            out[path] = fn()
        except Exception as e:  # noqa: BLE001  (la page redemandera cette partie par sa route)
            log.warning("amorçage : %s indisponible (%s)", path, type(e).__name__)
    return out
