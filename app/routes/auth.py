"""Routes : création du compte, connexion (compte local, OIDC), déconnexion, réglages du compte."""
import hmac
import html as htmlmod
import os
import re
import time
from urllib.parse import urlencode, urlparse

from fastapi import APIRouter, Body, Depends, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from starlette.concurrency import run_in_threadpool

from .. import auth, i18n, journal
from ..deps import _https, client_ip, log, page_html, require_admin
from ..errors import UserError
from ..i18n import tr

router = APIRouter()
# Formulaires de la page de connexion : quelques champs texte, jamais de fichier (audit SEC-18 du 27 décembre 2026)
FORM_LIMITS = {"max_files": 0, "max_fields": 10}


def _base(request: Request) -> str:
    return str(request.base_url).rstrip("/")


def _secure(request: Request) -> bool:
    """Cookie « Secure » dès que la page est servie en HTTPS : PUBLIC_URL, adresse vue par uvicorn, ou en-tête
    X-Forwarded-Proto du reverse proxy (même non déclaré : demander Secure en trop ne présente aucun risque)."""
    return os.environ.get("PUBLIC_URL", "").startswith("https://") or _https(request)


def _shown(page: str, ids: list[str]) -> str:
    """Retire « hidden » des éléments nommés : la page arrive avec le bon formulaire déjà visible (audit PERF-06)."""
    for i in ids:
        page = re.sub(r'(id="' + i + r'"[^>]*?) hidden>', r"\1>", page, count=1)
    return page


def _login_page(request: Request) -> HTMLResponse:
    """Page de connexion, avec la méthode proposée déjà affichée : sans attendre login.js, rien ne bouge à l'écran."""
    page, m = page_html("login.html", i18n.current()), auth.methods()
    if m["setup"]:
        page = _shown(page, ["login-welcome", "login-setup"])
        sub = htmlmod.escape(tr("Créez le compte administrateur. Il protège Postero, qui peut écrire dans la médiathèque."))
        page = re.sub(r'(id="login-sub">)[^<]*', lambda g: g.group(1) + sub, page, count=1)
    else:
        page = _shown(page, (["login-pw"] if m["password"] else []) + (["login-oidc"] if m["oidc"] else [])
                      + (["login-or"] if m["password"] and m["oidc"] else []))
    return HTMLResponse(page, headers={"Cache-Control": "no-store", "Vary": "Accept-Language"})


def _set_session(r: Response, request: Request, token: str) -> None:
    """Cookie de session (__Host- en HTTPS) et cookie « appareil connu » (freinage général, audit SEC-17)."""
    secure = _secure(request)
    r.set_cookie(auth.cookie_name(secure), token, max_age=auth.session_days() * 86400,
                 httponly=True, samesite="lax", secure=secure, path="/")
    if secure:
        r.delete_cookie(auth.COOKIE, path="/")
    r.set_cookie(auth.DEVICE_COOKIE, auth.device_token(), max_age=auth.DEVICE_DAYS * 86400, httponly=True,
                 samesite="lax", secure=secure, path="/auth/")


def _clear_session(r: Response) -> None:
    r.delete_cookie(auth.COOKIE, path="/")
    r.delete_cookie(auth.HOST_COOKIE, path="/", secure=True)


def _known(request: Request) -> bool:
    return auth.known_device(request.cookies.get(auth.DEVICE_COOKIE))


@router.api_route("/auth/login", methods=["GET", "HEAD"])  # HEAD aussi (audit COMP-02)
def login_page(request: Request, next: str = "/"):
    if auth.read_session(auth.session_token(request.cookies)):
        return RedirectResponse(auth.safe_next(next), status_code=303)
    return _login_page(request)


@router.get("/auth/methods")
def login_methods(request: Request):
    """Ce que propose la page de connexion, et le message d'erreur de la dernière tentative (lu une fois)."""
    msg = auth.unsign(request.cookies.get(MSG_COOKIE), "login-msg")
    r = JSONResponse({**auth.methods(), "error": (msg or {}).get("m", ""), "user": (msg or {}).get("u", "")})
    if MSG_COOKIE in request.cookies:
        r.delete_cookie(MSG_COOKIE, path="/auth/")
    return r


def _logged_in(request: Request, user: str, via: str, next_url: str) -> Response:
    journal.safe("account", "login", {"via": via, "user": user, "ip": client_ip(request)})
    r = RedirectResponse(auth.safe_next(next_url), status_code=303)
    _set_session(r, request, auth.new_session(user, via))
    r.delete_cookie(auth.FLOW_COOKIE, path="/auth/")
    return r


MSG_COOKIE = "postero_msg"
# Codes d'erreur OIDC (RFC 6749, OpenID Connect) affichés tels quels ; tout autre devient « error »
OIDC_ERRORS = {"access_denied", "login_required", "consent_required", "interaction_required",
               "account_selection_required", "temporarily_unavailable", "server_error", "invalid_request",
               "unauthorized_client", "invalid_scope"}


def _login_error(message: str, next_url: str = "/", user: str = "") -> RedirectResponse:
    """Retour à la page de connexion avec un message. Le texte passe par un cookie signé (2 minutes), jamais par
    l'adresse : personne ne peut faire afficher un faux message par un lien. Le nom d'utilisateur tapé revient avec lui
    et est remis dans le champ (audit A11Y-17)."""
    r = RedirectResponse("/auth/login?" + urlencode({"error": "1", "next": auth.safe_next(next_url)}),
                         status_code=303)
    r.set_cookie(MSG_COOKIE, auth.sign({"m": message, "u": user[:64], "exp": int(time.time()) + 120}, "login-msg"), max_age=120,
                 httponly=True, samesite="lax", path="/auth/")
    return r


@router.post("/auth/setup")
async def setup(request: Request):
    """Premier démarrage : création du compte administrateur, puis session ouverte."""
    form = await request.form(**FORM_LIMITS)
    next_url = str(form.get("next") or "/")
    if not auth.needs_setup():
        return _login_error(tr("Le compte administrateur existe déjà : connectez-vous"), next_url)
    try:
        user = await run_in_threadpool(auth.create_account, str(form.get("user") or ""),
                                       str(form.get("password") or ""), str(form.get("confirm") or ""))
    except auth.AccountError as e:
        return _login_error(str(e), next_url, str(form.get("user") or ""))
    log.info("compte administrateur créé : %s (depuis %s)", user, client_ip(request))
    return _logged_in(request, user, "local", next_url)


@router.post("/auth/password")
async def login_password(request: Request):
    form = await request.form(**FORM_LIMITS)
    next_url = str(form.get("next") or "/")
    if not auth.local_enabled():
        return _login_error(tr("La connexion par compte local est désactivée (LOCAL_AUTH=off)"), next_url)
    if auth.needs_setup():
        return _login_error(tr("Créez d'abord le compte administrateur"), next_url)
    ip = client_ip(request)
    wait = auth.password_wait(ip, _known(request))
    if wait:
        return _login_error(tr("Trop d'essais : réessayez dans {wait} s", wait=wait), next_url, str(form.get("user") or ""))
    if not await run_in_threadpool(auth.password_ok, ip, str(form.get("user") or ""), str(form.get("password") or "")):
        log.warning("connexion refusée (compte local) depuis %s", ip)
        journal.safe("account", "login_failed", {"via": "local", "user": str(form.get("user") or "")[:60], "ip": ip}, actor="anon")
        return _login_error(tr("Nom d'utilisateur ou mot de passe incorrect"), next_url, str(form.get("user") or ""))
    return _logged_in(request, auth.account()["user"], "local", next_url)


@router.get("/auth/oidc")
def login_oidc(request: Request, next: str = "/", link: bool = False):
    """Connexion OIDC ; avec link=1, liaison du compte OIDC au compte local (depuis une session locale)."""
    if not auth.oidc_enabled():
        return _login_error(tr("La connexion OIDC n'est pas configurée"), next)
    if link and (auth.read_session(auth.session_token(request.cookies)) or {}).get("via") != "local":
        return RedirectResponse(_account_page("denied"), status_code=303)
    try:
        url, flow = auth.start(_base(request), next, link=link)
    except auth.OidcError as e:
        if link:
            log.warning("liaison OIDC impossible : %s", e)
            return RedirectResponse(_account_page("error"), status_code=303)
        return _login_error(str(e), next)
    r = RedirectResponse(url, status_code=303)
    r.set_cookie(auth.FLOW_COOKIE, flow, max_age=auth.FLOW_TTL, httponly=True, samesite="lax",
                 secure=_secure(request), path="/auth/")
    return r


@router.get("/auth/callback")
def login_callback(request: Request, code: str = "", state: str = "", error: str = "", error_description: str = ""):
    flow = auth.unsign(request.cookies.get(auth.FLOW_COOKIE), "oidc-flow")
    linking = (flow or {}).get("link")
    if error:
        # Seulement au retour d'une connexion lancée depuis ce navigateur (cookie d'état et state valables), et un
        # message fixe : jamais le texte venu de l'adresse (audit SEC-23 du 27 décembre 2026).
        if not flow or not state or not hmac.compare_digest(str(flow.get("state", "")), state):
            return _login_error(tr("Connexion expirée ou ouverte dans un autre navigateur : recommencez"))
        log.warning("connexion OIDC refusée par le fournisseur : %s", error[:60])
        if linking:
            return _flow_done(RedirectResponse(_account_page("error"), status_code=303))
        code_ = error if error in OIDC_ERRORS else "error"
        return _flow_done(_login_error(tr("Connexion refusée par le fournisseur ({code})", code=code_)))
    try:
        res = auth.finish(_base(request), code, state, request.cookies.get(auth.FLOW_COOKIE))
    except auth.OidcError as e:
        log.warning("%s OIDC refusée : %s", "liaison" if linking else "connexion", e)
        if linking:
            return _flow_done(RedirectResponse(_account_page("error"), status_code=303))
        return _login_error(str(e))
    if res.get("link"):
        # La liaison demande une session du compte local, encore valable au retour du fournisseur.
        if (auth.read_session(auth.session_token(request.cookies)) or {}).get("via") != "local":
            return _flow_done(RedirectResponse(_account_page("denied"), status_code=303))
        auth.link_oidc(res["ident"])
        log.info("compte local lié au compte OIDC %s", res["ident"]["name"])
        return _flow_done(RedirectResponse(_account_page("linked"), status_code=303))
    log.info("connexion OIDC : %s%s", res["user"], " (compte lié)" if res["linked"] else "")
    if res["linked"]:
        r = RedirectResponse(auth.safe_next(res["next"]), status_code=303)
        _set_session(r, request, auth.new_linked_session())
        return _flow_done(r)
    return _logged_in(request, res["user"], "oidc", res["next"])


def _account_page(result: str) -> str:
    """Retour aux Réglages › Compte après une liaison : un code fixe, jamais un texte venu de l'adresse."""
    return "/?" + urlencode({"account": result})


def _flow_done(r: Response) -> Response:
    r.delete_cookie(auth.FLOW_COOKIE, path="/auth/")
    return r


@router.post("/auth/logout")
def logout(request: Request):
    journal.safe("account", "logout", {"user": (getattr(request.state, "user", None) or {}).get("u") or ""})
    auth.revoke(auth.session_token(request.cookies))
    r = RedirectResponse("/auth/login", status_code=303)
    _clear_session(r)
    return r


@router.post("/api/sessions/logout-all", dependencies=[Depends(require_admin)])
def logout_all():
    """Ferme toutes les sessions, sur tous les appareils (celle-ci comprise)."""
    auth.revoke_all()
    journal.safe("account", "logout_all", {})
    r = JSONResponse({"ok": True})
    _clear_session(r)
    return r


@router.get("/api/me")
def me(request: Request):
    u = getattr(request.state, "user", None)
    return {"auth": True, "user": u.get("u") if u else None, "via": u.get("via") if u else None,
            "admin": auth.is_admin(u)}


@router.get("/api/account")
def account_info(request: Request):
    """Réglages › Compte : le compte local, la connexion OIDC et sa liaison (rien de secret)."""
    acc = auth.account()
    u = getattr(request.state, "user", None) or {}
    issuer = urlparse(os.environ.get("OIDC_ISSUER", "")).netloc
    return {"local": auth.local_enabled(), "user": acc["user"] if acc else None,
            "created": acc.get("created") if acc else None,
            "oidc": auth.oidc_enabled(), "oidc_name": os.environ.get("OIDC_NAME") or "SSO",
            "oidc_issuer": issuer if auth.oidc_enabled() else "",
            "linked": (acc.get("oidc") or {}).get("name") if acc else None,
            "via": u.get("via"), "linked_session": bool(u.get("linked")),
            "lang": i18n.setting(), "lang_now": i18n.current()}


@router.post("/api/account/lang")
def set_language(body: dict = Body(...)):
    """Langue de l'interface : auto (celle du navigateur), fr ou en. La page se recharge ensuite."""
    return {"lang": i18n.set_setting(body.get("lang"))}


def _need_local(request: Request) -> None:
    if not auth.local_enabled() or not auth.account():
        raise UserError(tr("La connexion par compte local est désactivée (LOCAL_AUTH=off)"))


@router.post("/api/account/password", dependencies=[Depends(require_admin)])
def change_password(request: Request, body: dict = Body(...)):
    """Nouveau mot de passe, avec l'actuel (freiné comme la connexion). Les autres appareils connectés par le
    compte local sont déconnectés ; celui-ci reçoit une nouvelle session."""
    _need_local(request)
    ip = client_ip(request)
    wait = auth.password_wait(ip, True)
    if wait:
        raise HTTPException(429, tr("Trop d'essais : réessayez dans {wait} s", wait=wait))
    if not auth.password_ok(ip, auth.account()["user"], str(body.get("current") or "")):
        journal.safe("account", "password_failed", {"ip": ip})
        raise HTTPException(403, tr("Mot de passe actuel incorrect"))
    try:
        auth.set_password(str(body.get("password") or ""), str(body.get("confirm") or ""))
    except auth.AccountError as e:
        raise UserError(str(e)) from e
    log.info("mot de passe du compte local changé depuis %s", ip)
    journal.safe("account", "password", {"ip": ip})
    r = JSONResponse({"ok": True})
    if (getattr(request.state, "user", None) or {}).get("via") == "local":
        _set_session(r, request, auth.new_session(auth.account()["user"], "local"))
    return r


@router.post("/api/account/name", dependencies=[Depends(require_admin)])
def rename_account(request: Request, body: dict = Body(...)):
    _need_local(request)
    try:
        old = (auth.account() or {}).get("user") or ""
        new = auth.rename(str(body.get("user") or ""))
        if new != old:
            journal.safe("account", "rename", {"old": old, "new": new})
        return {"user": new}
    except auth.AccountError as e:
        raise UserError(str(e)) from e


@router.post("/api/account/unlink", dependencies=[Depends(require_admin)])
def unlink_account(request: Request):
    """Retire la liaison OIDC : les sessions qu'elle a ouvertes se ferment."""
    if not auth.account():
        raise UserError(tr("Aucun compte local"))
    auth.link_oidc(None)
    log.info("liaison OIDC du compte local retirée")
    journal.safe("account", "unlink", {})
    r = JSONResponse({"ok": True})
    if (getattr(request.state, "user", None) or {}).get("linked"):
        _clear_session(r)
    return r
