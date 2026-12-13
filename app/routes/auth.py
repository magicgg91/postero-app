"""Routes : connexion (mot de passe, OIDC), déconnexion, compte."""
import os
import time
from urllib.parse import urlencode

from fastapi import APIRouter, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

from .. import auth
from ..deps import _https, client_ip, log, page_html

router = APIRouter()



def _base(request: Request) -> str:
    return str(request.base_url).rstrip("/")


def _secure(request: Request) -> bool:
    """Cookie « Secure » dès que la page est servie en HTTPS : PUBLIC_URL, adresse vue par uvicorn, ou en-tête
    X-Forwarded-Proto du reverse proxy (même non déclaré : demander Secure en trop ne présente aucun risque)."""
    return os.environ.get("PUBLIC_URL", "").startswith("https://") or _https(request)


def _login_page(request: Request) -> HTMLResponse:
    return HTMLResponse(page_html("login.html"), headers={"Cache-Control": "no-store"})


@router.get("/auth/login")
def login_page(request: Request, next: str = "/"):
    if not auth.enabled() or auth.read_session(request.cookies.get(auth.COOKIE)):
        return RedirectResponse(auth.safe_next(next), status_code=303)
    return _login_page(request)


@router.get("/auth/methods")
def login_methods(request: Request):
    """Ce que propose la page de connexion, et le message d'erreur de la dernière tentative (lu une fois)."""
    msg = auth.unsign(request.cookies.get(MSG_COOKIE), "login-msg")
    r = JSONResponse({**auth.methods(), "error": (msg or {}).get("m", "")})
    if MSG_COOKIE in request.cookies:
        r.delete_cookie(MSG_COOKIE, path="/auth/")
    return r


def _logged_in(request: Request, user: str, via: str, next_url: str) -> Response:
    r = RedirectResponse(auth.safe_next(next_url), status_code=303)
    r.set_cookie(auth.COOKIE, auth.new_session(user, via), max_age=auth.session_days() * 86400,
                 httponly=True, samesite="lax", secure=_secure(request), path="/")
    r.delete_cookie(auth.FLOW_COOKIE, path="/auth/")
    return r


MSG_COOKIE = "postero_msg"


def _login_error(message: str, next_url: str = "/") -> RedirectResponse:
    """Retour à la page de connexion avec un message. Le texte passe par un cookie signé (2 minutes), jamais par
    l'adresse : personne ne peut faire afficher un faux message par un lien."""
    r = RedirectResponse("/auth/login?" + urlencode({"error": "1", "next": auth.safe_next(next_url)}),
                         status_code=303)
    r.set_cookie(MSG_COOKIE, auth.sign({"m": message, "exp": int(time.time()) + 120}, "login-msg"), max_age=120,
                 httponly=True, samesite="lax", path="/auth/")
    return r


@router.post("/auth/password")
async def login_password(request: Request):
    form = await request.form()
    next_url = str(form.get("next") or "/")
    if not auth.password():
        return _login_error("La connexion par mot de passe n'est pas activée", next_url)
    ip = client_ip(request)
    wait = auth.password_wait(ip)
    if wait:
        return _login_error(f"Trop d'essais : réessayez dans {wait} s", next_url)
    if not auth.password_ok(ip, str(form.get("password") or "")):
        log.warning("connexion refusée (mot de passe) depuis %s", ip)
        return _login_error("Mot de passe incorrect", next_url)
    return _logged_in(request, "admin", "password", next_url)


@router.get("/auth/oidc")
def login_oidc(request: Request, next: str = "/"):
    if not auth.oidc_enabled():
        return _login_error("La connexion OIDC n'est pas configurée", next)
    try:
        url, flow = auth.start(_base(request), next)
    except auth.OidcError as e:
        return _login_error(str(e), next)
    r = RedirectResponse(url, status_code=303)
    r.set_cookie(auth.FLOW_COOKIE, flow, max_age=auth.FLOW_TTL, httponly=True, samesite="lax",
                 secure=_secure(request), path="/auth/")
    return r


@router.get("/auth/callback")
def login_callback(request: Request, code: str = "", state: str = "", error: str = "", error_description: str = ""):
    if error:
        return _login_error(f"Connexion refusée par le fournisseur : {error_description or error}")
    try:
        user, next_url = auth.finish(_base(request), code, state, request.cookies.get(auth.FLOW_COOKIE))
    except auth.OidcError as e:
        log.warning("connexion OIDC refusée : %s", e)
        return _login_error(str(e))
    log.info("connexion OIDC : %s", user)
    return _logged_in(request, user, "oidc", next_url)


@router.post("/auth/logout")
def logout(request: Request):
    auth.revoke(request.cookies.get(auth.COOKIE))
    r = RedirectResponse("/auth/login", status_code=303)
    r.delete_cookie(auth.COOKIE, path="/")
    return r


@router.post("/api/sessions/logout-all")
def logout_all():
    """Ferme toutes les sessions, sur tous les appareils (celle-ci comprise)."""
    auth.revoke_all()
    r = JSONResponse({"ok": True})
    r.delete_cookie(auth.COOKIE, path="/")
    return r


@router.get("/api/me")
def me(request: Request):
    u = getattr(request.state, "user", None)
    return {"auth": auth.enabled(), "user": u.get("u") if u else None, "via": u.get("via") if u else None}
