"""Authentification : page de connexion, session par cookie signé, mot de passe et/ou OIDC.

Tout se règle par variables d'environnement (compose) :
- APP_PASSWORD : mot de passe local.
- OIDC_ISSUER, OIDC_CLIENT_ID, OIDC_CLIENT_SECRET : connexion OIDC (code d'autorisation avec PKCE).
  OIDC_NAME (libellé du bouton), OIDC_SCOPES, OIDC_ALLOWED_USERS, OIDC_ALLOWED_GROUPS, OIDC_GROUPS_CLAIM.
- PUBLIC_URL : adresse publique de Postero (adresse de retour OIDC, cookie « Secure » en HTTPS).
- SESSION_SECRET, SESSION_DAYS : clé de signature (sinon générée dans data/) et durée d'une session.
Sans APP_PASSWORD ni OIDC, l'interface reste ouverte, comme avant.
"""
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
from urllib.parse import urlencode

import httpx
import jwt

from . import config

COOKIE = "postero_session"
FLOW_COOKIE = "postero_oidc"  # état de la connexion OIDC en cours (10 minutes)
FLOW_TTL = 600


def _env(name: str, default: str = "") -> str:
    return (os.environ.get(name) or default).strip()


def _list(name: str) -> list[str]:
    return [x.strip() for x in re.split(r"[;,\n]", _env(name)) if x.strip()]


def password() -> str:
    return os.environ.get("APP_PASSWORD") or ""


def oidc_enabled() -> bool:
    return bool(_env("OIDC_ISSUER") and _env("OIDC_CLIENT_ID"))


def enabled() -> bool:
    return bool(password()) or oidc_enabled()


def methods() -> dict:
    """Ce que la page de connexion propose (rien de secret)."""
    return {"enabled": enabled(), "password": bool(password()),
            "oidc": oidc_enabled(), "oidc_name": _env("OIDC_NAME", "SSO")}


def session_days() -> int:
    try:
        return max(1, min(int(_env("SESSION_DAYS", "30")), 365))
    except ValueError:
        return 30


# --- clé de signature ---------------------------------------------------------------
_key_lock = threading.Lock()


def _secret() -> bytes:
    s = _env("SESSION_SECRET")
    if s:
        return s.encode()
    p = config.DATA_DIR / "session_secret"
    with _key_lock:
        if not p.exists():
            config.DATA_DIR.mkdir(parents=True, exist_ok=True)
            p.write_text(secrets.token_urlsafe(48))
            os.chmod(p, 0o600)
        return p.read_text().strip().encode()


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def sign(data: dict, purpose: str) -> str:
    body = _b64(json.dumps(data, separators=(",", ":")).encode())
    mac = hmac.new(_secret(), f"{purpose}.{body}".encode(), hashlib.sha256).digest()
    return f"{body}.{_b64(mac)}"


def unsign(token: str | None, purpose: str) -> dict | None:
    if not token or "." not in token:
        return None
    body, _, mac = token.rpartition(".")
    good = hmac.new(_secret(), f"{purpose}.{body}".encode(), hashlib.sha256).digest()
    try:
        if not hmac.compare_digest(_unb64(mac), good):
            return None
        data = json.loads(_unb64(body))
    except (ValueError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict) or data.get("exp", 0) < time.time():
        return None
    return data


# --- sessions -----------------------------------------------------------------------
def _pw_tag() -> str:
    """Empreinte courte du mot de passe : le changer ferme les sessions ouvertes avec l'ancien."""
    return hashlib.sha256(("postero:" + password()).encode()).hexdigest()[:16]


def new_session(user: str, via: str) -> str:
    data = {"u": user, "via": via, "exp": int(time.time()) + session_days() * 86400}
    if via == "password":
        data["pw"] = _pw_tag()
    return sign(data, "session")


def read_session(token: str | None) -> dict | None:
    s = unsign(token, "session")
    if not s:
        return None
    if s.get("via") == "password" and (not password() or s.get("pw") != _pw_tag()):
        return None
    if s.get("via") == "oidc" and not oidc_enabled():
        return None
    return s


def check_basic(header: str) -> bool:
    """En-tête « Authorization: Basic » avec APP_PASSWORD : gardé pour les scripts."""
    pw = password()
    if not pw or not header.lower().startswith("basic "):
        return False
    try:
        _, _, given = base64.b64decode(header[6:]).decode().partition(":")
    except (ValueError, UnicodeDecodeError):
        return False
    return secrets.compare_digest(given.encode(), pw.encode())


def safe_next(target: str | None) -> str:
    """Retour après connexion : seulement une adresse de ce site."""
    if not target or not target.startswith("/") or target.startswith("//") or "\\" in target:
        return "/"
    return target


# --- mot de passe : freinage des essais ----------------------------------------------
_fails: dict[str, list[float]] = {}
MAX_FAILS, WINDOW = 5, 300


def password_wait(ip: str) -> int:
    """Secondes à attendre avant un nouvel essai (0 : autorisé)."""
    now = time.time()
    recent = [t for t in _fails.get(ip, []) if now - t < WINDOW]
    _fails[ip] = recent
    if len(recent) < MAX_FAILS:
        return 0
    return int(WINDOW - (now - recent[-MAX_FAILS])) + 1


def password_ok(ip: str, given: str) -> bool:
    pw = password()
    ok = bool(pw) and secrets.compare_digest(given.encode(), pw.encode())
    if ok:
        _fails.pop(ip, None)
    else:
        _fails.setdefault(ip, []).append(time.time())
    return ok


# --- OIDC ---------------------------------------------------------------------------
class OidcError(Exception):
    pass


_http: httpx.Client | None = None  # remplaçable dans les tests
_discovery: dict = {}


def http() -> httpx.Client:
    global _http
    if _http is None:
        _http = httpx.Client(timeout=15, follow_redirects=True)
    return _http


def discovery() -> dict:
    issuer = _env("OIDC_ISSUER").rstrip("/")
    cached = _discovery.get(issuer)
    if cached and time.time() - cached["at"] < 3600:
        return cached["doc"]
    try:
        r = http().get(f"{issuer}/.well-known/openid-configuration")
        r.raise_for_status()
        doc = r.json()
    except (httpx.HTTPError, ValueError) as e:
        raise OidcError(f"Fournisseur OIDC injoignable ({issuer}) : {e}") from e
    for k in ("authorization_endpoint", "token_endpoint", "jwks_uri"):
        if not doc.get(k):
            raise OidcError(f"Configuration OIDC incomplète : {k} manquant")
    _discovery[issuer] = {"at": time.time(), "doc": doc}
    return doc


def redirect_uri(request_base: str) -> str:
    base = _env("PUBLIC_URL").rstrip("/") or request_base.rstrip("/")
    return f"{base}/auth/callback"


def start(request_base: str, next_url: str) -> tuple[str, str]:
    """Adresse du fournisseur et cookie d'état (state, nonce, vérificateur PKCE)."""
    doc = discovery()
    state, nonce, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(24), secrets.token_urlsafe(48)
    challenge = _b64(hashlib.sha256(verifier.encode()).digest())
    scopes = _env("OIDC_SCOPES", "openid profile email" + (" groups" if _list("OIDC_ALLOWED_GROUPS") else ""))
    params = {"response_type": "code", "client_id": _env("OIDC_CLIENT_ID"), "redirect_uri": redirect_uri(request_base),
              "scope": scopes, "state": state, "nonce": nonce,
              "code_challenge": challenge, "code_challenge_method": "S256"}
    flow = sign({"state": state, "nonce": nonce, "v": verifier, "next": safe_next(next_url),
                 "exp": int(time.time()) + FLOW_TTL}, "oidc-flow")
    return f"{doc['authorization_endpoint']}?{urlencode(params)}", flow


def _verify_id_token(token: str, doc: dict, nonce: str) -> dict:
    try:
        r = http().get(doc["jwks_uri"])
        r.raise_for_status()
        keys = jwt.PyJWKSet.from_dict(r.json())
        kid = jwt.get_unverified_header(token).get("kid")
        cands = [k for k in keys.keys if kid is None or k.key_id == kid]
        if not cands:
            raise OidcError("Clé de signature du jeton introuvable chez le fournisseur")
        claims = jwt.decode(token, cands[0].key, algorithms=["RS256", "RS384", "RS512", "ES256", "ES384", "PS256", "EdDSA"],
                            audience=_env("OIDC_CLIENT_ID"), issuer=doc.get("issuer") or _env("OIDC_ISSUER").rstrip("/"),
                            leeway=60, options={"require": ["exp", "iat", "sub"]})
    except jwt.PyJWTError as e:
        raise OidcError(f"Jeton OIDC refusé : {e}") from e
    except (httpx.HTTPError, ValueError) as e:
        raise OidcError(f"Clés du fournisseur OIDC illisibles : {e}") from e
    if not hmac.compare_digest(str(claims.get("nonce", "")), nonce):
        raise OidcError("Jeton OIDC refusé : nonce différent")
    return claims


def _groups(claims: dict) -> set[str]:
    g = claims.get(_env("OIDC_GROUPS_CLAIM", "groups"), [])
    if isinstance(g, str):
        g = [g]
    return {str(x).lower() for x in g if x is not None}


def finish(request_base: str, code: str, state: str, flow_cookie: str | None) -> tuple[str, str]:
    """Échange le code, vérifie le jeton et les droits. Retourne (utilisateur, adresse de retour)."""
    flow = unsign(flow_cookie, "oidc-flow")
    if not flow or not state or not hmac.compare_digest(flow["state"], state):
        raise OidcError("Connexion expirée ou ouverte dans un autre navigateur : recommencez")
    doc = discovery()
    data = {"grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri(request_base),
            "code_verifier": flow["v"], "client_id": _env("OIDC_CLIENT_ID")}
    secret = os.environ.get("OIDC_CLIENT_SECRET") or ""
    auth = (_env("OIDC_CLIENT_ID"), secret) if secret else None
    try:
        r = http().post(doc["token_endpoint"], data=data, auth=auth, headers={"Accept": "application/json"})
        r.raise_for_status()
        tokens = r.json()
    except httpx.HTTPStatusError as e:
        raise OidcError(f"Le fournisseur OIDC a refusé le code ({e.response.status_code})") from e
    except (httpx.HTTPError, ValueError) as e:
        raise OidcError(f"Fournisseur OIDC injoignable : {e}") from e
    if not tokens.get("id_token"):
        raise OidcError("Réponse OIDC sans id_token (le scope « openid » est-il demandé ?)")
    claims = _verify_id_token(tokens["id_token"], doc, flow["nonce"])

    want_groups = {g.lower() for g in _list("OIDC_ALLOWED_GROUPS")}
    if want_groups and not _groups(claims) and doc.get("userinfo_endpoint") and tokens.get("access_token"):
        try:  # certains fournisseurs ne mettent les groupes que dans userinfo
            u = http().get(doc["userinfo_endpoint"], headers={"Authorization": f"Bearer {tokens['access_token']}"})
            u.raise_for_status()
            info = u.json()
            if info.get("sub") == claims["sub"]:
                claims = {**info, **claims, _env("OIDC_GROUPS_CLAIM", "groups"): info.get(_env("OIDC_GROUPS_CLAIM", "groups"))}
        except (httpx.HTTPError, ValueError):
            pass

    names = {str(claims.get(k, "")).lower() for k in ("preferred_username", "email", "sub")} - {""}
    allowed_users = {u.lower() for u in _list("OIDC_ALLOWED_USERS")}
    if allowed_users and not names & allowed_users and not (want_groups and _groups(claims) & want_groups):
        raise OidcError("Ce compte n'est pas autorisé à utiliser Postero")
    if want_groups and not allowed_users and not _groups(claims) & want_groups:
        raise OidcError("Ce compte n'est dans aucun des groupes autorisés")
    user = claims.get("preferred_username") or claims.get("email") or claims["sub"]
    return str(user), flow["next"]
