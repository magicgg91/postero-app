"""Erreur à montrer telle quelle : un message écrit pour la personne (en français, sans détail interne).

Les autres erreurs (ValueError d'une bibliothèque, d'un int() raté…) ne sont jamais recopiées vers le navigateur :
il reçoit « Requête invalide » et le détail va au journal du conteneur."""


class UserError(ValueError):
    pass


import re  # noqa: E402

# Clés passées dans l'adresse (TMDB v3, Fanart.tv, SABnzbd…) : jamais dans un message montré ni dans un journal
# (audit SEC-20 du 27 décembre 2026).
_SECRET_PARAM = re.compile(r"((?:api_?key|apikey|token|access_token|password|pass)=)[^&\s'\"]+", re.I)


def redact(text: str) -> str:
    return _SECRET_PARAM.sub(r"\1…", str(text))


def public(e: Exception) -> str:
    """Message d'une erreur pour la personne : le texte d'une UserError, sinon la cause en quelques mots (HTTP),
    sans l'adresse appelée (elle peut porter une clé)."""
    if isinstance(e, UserError):
        return redact(str(e))
    try:
        import httpx
        if isinstance(e, httpx.HTTPError):
            from .catalog import _why
            return _why(e)
    except ImportError:  # pragma: no cover
        pass
    return redact(str(e) or type(e).__name__)
