"""Authentification : page de connexion, session par cookie signé, compte local et/ou OIDC.

Il n'y a jamais d'interface sans connexion. Le compte administrateur local (un seul) se crée sur la page de
connexion au premier démarrage ; son mot de passe est gardé haché (scrypt) dans la base. Le reste se règle par
variables d'environnement (compose) :
- LOCAL_AUTH=off : pas de compte local, seulement OIDC (refusé sans OIDC : le conteneur ne démarre pas).
- OIDC_ISSUER, OIDC_CLIENT_ID, OIDC_CLIENT_SECRET : connexion OIDC (code d'autorisation avec PKCE).
  OIDC_NAME (libellé du bouton), OIDC_SCOPES, OIDC_ALLOWED_USERS, OIDC_ALLOWED_GROUPS, OIDC_GROUPS_CLAIM.
  Le compte local peut être lié à un compte OIDC : ce compte-là ouvre alors une session du compte local.
- PUBLIC_URL : adresse publique de Postero (adresse de retour OIDC, cookie « Secure » en HTTPS).
- SESSION_SECRET (ou SESSION_SECRET_FILE, un secret Docker), SESSION_DAYS : clé de signature (sinon générée et gardée
  dans la base) et durée d'une session.
- FORWARDED_ALLOW_IPS (lu par uvicorn) : adresse du reverse proxy, pour que le freinage des essais voie l'adresse
  de chaque visiteur et non celle du proxy.
Mot de passe oublié : « docker exec -it postero postero-reset » (app/reset_password.py).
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

from . import config, db, tls
from .i18n import tr

COOKIE = "postero_session"
# En HTTPS, le cookie de session porte le préfixe __Host- : le navigateur le garde à ce seul hôte, Secure, chemin /
# (audit du 27 décembre 2026). L'ancien nom reste lu, pour les sessions déjà ouvertes et en HTTP.
HOST_COOKIE = "__Host-postero_session"
FLOW_COOKIE = "postero_oidc"  # état de la connexion OIDC en cours (10 minutes)
FLOW_TTL = 600


def _env(name: str, default: str = "") -> str:
    return (os.environ.get(name) or default).strip()


def _list(name: str) -> list[str]:
    return [x.strip() for x in re.split(r"[;,\n]", _env(name)) if x.strip()]


def oidc_enabled() -> bool:
    return bool(_env("OIDC_ISSUER") and _env("OIDC_CLIENT_ID"))


def local_enabled() -> bool:
    """Compte local : toujours, sauf LOCAL_AUTH=off avec OIDC configuré (sans OIDC, check_config refuse)."""
    return _env("LOCAL_AUTH", "on").lower() not in ("off", "false", "0", "no", "non")


def check_config() -> list[str]:
    """Au démarrage : il faut au moins un mode de connexion. Retourne les avertissements à journaliser."""
    if not local_enabled() and not oidc_enabled():
        raise RuntimeError("LOCAL_AUTH=off sans OIDC : Postero a besoin d'au moins un mode de connexion. "
                           "Retirez LOCAL_AUTH=off, ou configurez OIDC_ISSUER et OIDC_CLIENT_ID.")
    warn = []
    if oidc_enabled() and not _list("OIDC_ALLOWED_USERS") and not _list("OIDC_ALLOWED_GROUPS"):
        warn.append("OIDC sans OIDC_ALLOWED_USERS ni OIDC_ALLOWED_GROUPS : tout compte du fournisseur OIDC peut se "
                    "connecter à Postero. Donnez la liste des comptes ou des groupes autorisés si le fournisseur "
                    "accepte les inscriptions.")
    if os.environ.get("APP_PASSWORD"):
        warn.append("APP_PASSWORD n'est plus utilisé : le compte administrateur se crée sur la page de connexion. "
                    "Retirez la variable du compose.")
    return warn


def needs_setup() -> bool:
    """Premier démarrage : la page de connexion propose de créer le compte administrateur."""
    return local_enabled() and account() is None


def methods() -> dict:
    """Ce que la page de connexion propose (rien de secret)."""
    setup = needs_setup()
    return {"setup": setup, "password": local_enabled() and not setup,
            "oidc": oidc_enabled() and not setup, "oidc_name": _env("OIDC_NAME", "SSO")}


def session_days() -> int:
    try:
        return max(1, min(int(_env("SESSION_DAYS", "30")), 365))
    except ValueError:
        return 30


# --- clé de signature ---------------------------------------------------------------
_key_lock = threading.Lock()


def _secret() -> bytes:
    s = _env("SESSION_SECRET")
    if not s and _env("SESSION_SECRET_FILE"):  # secret Docker (/run/secrets/…) : la clé hors de la base (audit SEC-33)
        try:
            s = open(_env("SESSION_SECRET_FILE"), encoding="utf-8").read().strip()
        except OSError as e:
            raise RuntimeError(f"SESSION_SECRET_FILE illisible : {e.strerror}") from None
    if s:
        return s.encode()
    # Gardé en base (choix du 22 décembre 2026 : pas d'autre fichier que les affiches et la base) ; l'ancien
    # fichier session_secret est repris la première fois, puis supprimé : les sessions ouvertes restent valides.
    with _key_lock:
        cur = db.meta_get("session_secret")
        if cur:
            return str(cur).encode()
        old = config.DATA_DIR / "session_secret"
        try:
            cur = old.read_text().strip() if old.exists() else ""
        except OSError:
            cur = ""
        cur = cur or secrets.token_urlsafe(48)
        db.meta_set("session_secret", cur)
        config._protect()
        try:
            old.unlink()
        except OSError:
            pass
        return cur.encode()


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
# Chaque session a un identifiant (sid) et la « génération » des sessions au moment de la connexion.
# Se déconnecter retire ce sid (gardé jusqu'à son expiration) ; « Déconnecter toutes les sessions »
# passe à la génération suivante : les cookies plus anciens ne valent plus rien, même volés.
def _pw_tag() -> str:
    """Empreinte du mot de passe haché, liée à la clé de signature : le changer ferme les sessions ouvertes avec
    l'ancien, et le cookie ne permet pas de retrouver le mot de passe hors ligne."""
    acc = account()
    return hmac.new(_secret(), b"pw:" + (acc or {}).get("hash", "").encode(), hashlib.sha256).hexdigest()[:32]


def _generation() -> int:
    return int(db.meta_get("session_gen", 0) or 0)


def _revoked() -> dict:
    now = time.time()
    return {k: v for k, v in (db.meta_get("revoked_sessions", {}) or {}).items() if v > now}


def session_token(cookies) -> str | None:
    return cookies.get(HOST_COOKIE) or cookies.get(COOKIE)


def cookie_name(secure: bool) -> str:
    return HOST_COOKIE if secure else COOKIE


def _acl_tag() -> str:
    """Empreinte des listes de comptes et de groupes OIDC autorisés : les changer ferme les sessions OIDC ouvertes
    (audit SEC-19 du 27 décembre 2026), sauf celles du compte lié, qui ne dépendent pas des listes."""
    acl = "|".join(sorted(x.lower() for x in _list("OIDC_ALLOWED_USERS"))) + "#" + "|".join(
        sorted(x.lower() for x in _list("OIDC_ALLOWED_GROUPS")))
    return hmac.new(_secret(), b"acl:" + acl.encode(), hashlib.sha256).hexdigest()[:16]


def new_session(user: str, via: str) -> str:
    data = {"u": user, "via": via, "exp": int(time.time()) + session_days() * 86400,
            "sid": secrets.token_urlsafe(12), "g": _generation()}
    if via == "local":
        data["pw"] = _pw_tag()
    if via == "oidc":
        data["acl"] = _acl_tag()
    return sign(data, "session")


def new_linked_session() -> str:
    """Session ouverte par le compte OIDC lié au compte local : elle vaut tant que la liaison existe."""
    return sign({"u": "", "via": "oidc", "linked": _link_tag(), "exp": int(time.time()) + session_days() * 86400,
                 "sid": secrets.token_urlsafe(12), "g": _generation()}, "session")


def read_session(token: str | None) -> dict | None:
    """Session valable, avec le nom à afficher (celui du compte local s'il a été renommé depuis)."""
    s = unsign(token, "session")
    if not s or not s.get("sid") or s.get("g") != _generation() or s["sid"] in _revoked():
        return None
    via = s.get("via")
    if via == "local":
        acc = account()
        if not local_enabled() or not acc or not hmac.compare_digest(str(s.get("pw", "")), _pw_tag()):
            return None
        return {**s, "u": acc["user"]}
    if via == "oidc" and oidc_enabled():
        if s.get("linked"):
            acc = account()
            if not acc or not acc.get("oidc") or not hmac.compare_digest(str(s["linked"]), _link_tag()):
                return None
            return {**s, "u": acc["user"]}
        if not hmac.compare_digest(str(s.get("acl", "")), _acl_tag()):
            return None
        return s
    return None  # ancienne session « password » (APP_PASSWORD), ou OIDC retiré


def is_admin(sess: dict | None) -> bool:
    """Administrateur : le compte local (session locale, en-tête Basic, ou compte OIDC lié). Sans compte local
    (LOCAL_AUTH=off, rien de créé), chaque compte OIDC autorisé l'est, n'ayant personne au-dessus de lui."""
    if not sess:
        return False
    if sess.get("via") in ("local", "basic") or sess.get("linked"):
        return True
    return sess.get("via") == "oidc" and account() is None


def revoke(token: str | None) -> None:
    """Déconnexion : ce cookie ne vaut plus rien, même s'il a été copié."""
    s = unsign(token, "session")
    if s and s.get("sid"):
        with _key_lock:
            db.meta_set("revoked_sessions", {**_revoked(), s["sid"]: s.get("exp", time.time() + 86400 * 365)})


def revoke_all() -> None:
    """Ferme toutes les sessions ouvertes, sur tous les appareils."""
    with _key_lock:
        db.meta_set("session_gen", _generation() + 1)
        db.meta_set("revoked_sessions", {})


def basic_credentials(header: str) -> tuple[str, str] | None:
    """Nom et mot de passe donnés par un en-tête « Authorization: Basic » (scripts), sinon None."""
    if not local_enabled() or not header.lower().startswith("basic "):
        return None
    try:
        user, _, pw = base64.b64decode(header[6:]).decode().partition(":")
    except (ValueError, UnicodeDecodeError):
        return "", ""
    return user, pw


def safe_next(target: str | None) -> str:
    """Retour après connexion : seulement une adresse de ce site."""
    if not target or not target.startswith("/") or target.startswith("//") or "\\" in target:
        return "/"
    return target


# --- mot de passe : freinage des essais ----------------------------------------------
# Formulaire et en-tête Basic comptent ensemble. Par adresse : 5 échecs en 5 minutes bloquent cette adresse.
# Pour tous (essais venus de nombreuses adresses) : au-delà de 50 échecs en 5 minutes, une attente d'une minute au
# plus, et seulement pour les appareils inconnus (audit SEC-17 du 27 décembre 2026) : un navigateur qui s'est déjà
# connecté (cookie « appareil connu ») ou une adresse qui a réussi depuis moins de 30 jours n'attend pas. Le passage
# en freinage général est noté au Journal (une fois par fenêtre de 5 minutes).
# Chaque essai autorisé est compté comme un échec dès password_wait, et retiré s'il réussit : des essais
# simultanés ne passent pas tous en même temps (audit SEC-21).
_fails: dict[str, list[float]] = {}
_all_fails: list[tuple[float, str]] = []
_good: dict[str, float] = {}  # adresse -> dernière connexion réussie
MAX_FAILS, WINDOW, MAX_ALL_FAILS, MAX_IPS = 5, 300, 50, 10000
GLOBAL_WAIT_MAX, GOOD_TTL, MAX_GOOD = 60, 30 * 86400, 1000
_fails_lock = threading.Lock()
_global_logged = 0.0
DEVICE_COOKIE = "postero_device"
DEVICE_DAYS = 400


def device_token() -> str:
    """Cookie « appareil connu », posé à chaque connexion réussie : il dispense du freinage général."""
    return sign({"d": 1, "exp": int(time.time()) + DEVICE_DAYS * 86400}, "device")


def known_device(token: str | None) -> bool:
    return bool(unsign(token, "device"))


def _prune(now: float) -> None:
    _all_fails[:] = [x for x in _all_fails if now - x[0] < WINDOW]
    if len(_fails) > 1000:
        for ip in [ip for ip, ts in _fails.items() if not ts or now - ts[-1] >= WINDOW]:
            del _fails[ip]
    while len(_fails) > MAX_IPS:  # garde-fou mémoire : les plus anciennes adresses partent
        del _fails[next(iter(_fails))]


def password_wait(ip: str, known: bool = False) -> int:
    """Secondes à attendre avant un nouvel essai ; 0 : essai autorisé, et réservé (compté comme un échec jusqu'à
    ce que password_ok le dise réussi)."""
    global _global_logged
    now = time.time()
    hit = False
    with _fails_lock:
        _prune(now)
        recent = [t for t in _fails.get(ip, []) if now - t < WINDOW]
        if recent:
            _fails[ip] = recent
        else:
            _fails.pop(ip, None)
        waits = [0]
        if len(recent) >= MAX_FAILS:
            waits.append(int(WINDOW - (now - recent[-MAX_FAILS])) + 1)
        trusted = known or now - _good.get(ip, 0) < GOOD_TTL
        if not trusted and len(_all_fails) >= MAX_ALL_FAILS:
            hit = True
            waits.append(min(GLOBAL_WAIT_MAX, int(WINDOW - (now - _all_fails[-MAX_ALL_FAILS][0])) + 1))
        wait = max(waits)
        if not wait:
            _fails.setdefault(ip, []).append(now)
            _all_fails.append((now, ip))
            _prune(now)
        log_it = hit and now - _global_logged > WINDOW
        if log_it:
            _global_logged = now
    if log_it:
        from . import journal  # import tardif : journal dépend de modules qui importent auth
        journal.safe("account", "login_locked", {"fails": MAX_ALL_FAILS, "minutes": WINDOW // 60}, actor="anon")
    return wait


def password_ok(ip: str, user: str, given: str) -> bool:
    """Nom et mot de passe du compte local. L'essai, réservé par password_wait, reste compté s'il échoue."""
    acc = account() if local_enabled() else None
    ok = bool(acc) and check_password(given, acc["hash"])  # haché même pour un mauvais nom : même durée
    ok = ok and acc is not None and secrets.compare_digest(user.strip().casefold().encode(), acc["user"].casefold().encode())
    if ok:
        with _fails_lock:
            _fails.pop(ip, None)
            for i in range(len(_all_fails) - 1, -1, -1):
                if _all_fails[i][1] == ip:
                    del _all_fails[i]
                    break
            _good[ip] = time.time()
            while len(_good) > MAX_GOOD:
                del _good[next(iter(_good))]
    return ok


# --- compte local --------------------------------------------------------------------
# Un seul compte, gardé dans la table meta : {"user", "hash", "created", "oidc": {"iss", "sub", "name"} ou absent}.
PW_MIN, PW_MAX, USER_MAX = 12, 1024, 64
_SCRYPT = {"n": 2 ** 14, "r": 8, "p": 1}


def account() -> dict | None:
    a = db.meta_get("account")
    return a if isinstance(a, dict) and a.get("user") and a.get("hash") else None


def hash_password(pw: str) -> str:
    salt = os.urandom(16)
    h = hashlib.scrypt(pw.encode(), salt=salt, dklen=32, **_SCRYPT)
    return f"scrypt${_SCRYPT['n']}${_SCRYPT['r']}${_SCRYPT['p']}${_b64(salt)}${_b64(h)}"


def check_password(pw: str, stored: str) -> bool:
    try:
        _, n, r, p, salt, h = stored.split("$")
        got = hashlib.scrypt(pw.encode(), salt=_unb64(salt), n=int(n), r=int(r), p=int(p), dklen=32)
        return hmac.compare_digest(got, _unb64(h))
    except ValueError:
        return False


class AccountError(ValueError):
    pass


def clean_user(user: str) -> str:
    user = " ".join(str(user or "").split())
    if not user:
        raise AccountError(tr("Choisissez un nom d'utilisateur"))
    if len(user) > USER_MAX or ":" in user or any(ord(ch) < 32 for ch in user):
        raise AccountError(tr("Nom d'utilisateur : {n} caractères au plus, sans « : »", n=USER_MAX))
    return user


def check_new_password(pw: str, confirm: str) -> str:
    if len(pw) < PW_MIN:
        raise AccountError(tr("Mot de passe trop court : {n} caractères au moins", n=PW_MIN))
    if len(pw) > PW_MAX:
        raise AccountError(tr("Mot de passe trop long : {n} caractères au plus", n=PW_MAX))
    if pw != confirm:
        raise AccountError(tr("Les deux mots de passe sont différents"))
    return pw


def create_account(user: str, pw: str, confirm: str) -> str:
    """Premier démarrage : crée le compte administrateur. Refusé s'il existe déjà."""
    user, pw = clean_user(user), check_new_password(pw, confirm)
    h = hash_password(pw)
    with _key_lock:
        if account():
            raise AccountError(tr("Le compte administrateur existe déjà : connectez-vous"))
        db.meta_set("account", {"user": user, "hash": h, "created": int(time.time())})
    return user


def set_password(pw: str, confirm: str) -> None:
    """Nouveau mot de passe : les sessions locales ouvertes avec l'ancien ne valent plus rien."""
    h = hash_password(check_new_password(pw, confirm))
    with _key_lock:
        acc = account()
        if not acc:
            raise AccountError(tr("Aucun compte local"))
        db.meta_set("account", {**acc, "hash": h})


def rename(user: str) -> str:
    user = clean_user(user)
    with _key_lock:
        acc = account()
        if not acc:
            raise AccountError(tr("Aucun compte local"))
        db.meta_set("account", {**acc, "user": user})
    return user


def link_oidc(ident: dict | None) -> None:
    """Lie le compte local à un compte OIDC (ou retire la liaison avec None)."""
    with _key_lock:
        acc = account()
        if not acc:
            raise AccountError(tr("Aucun compte local"))
        acc = {k: v for k, v in acc.items() if k != "oidc"}
        if ident:
            acc["oidc"] = {"iss": ident["iss"], "sub": ident["sub"], "name": ident["name"]}
        db.meta_set("account", acc)


def _link_tag() -> str:
    """Empreinte de la liaison OIDC : la retirer ou la changer ferme les sessions qu'elle a ouvertes."""
    o = (account() or {}).get("oidc") or {}
    return hmac.new(_secret(), f"link:{o.get('iss', '')}|{o.get('sub', '')}".encode(), hashlib.sha256).hexdigest()[:32]


# --- OIDC ---------------------------------------------------------------------------
class OidcError(Exception):
    pass


_http: httpx.Client | None = None  # remplaçable dans les tests
_discovery: dict = {}


def http() -> httpx.Client:
    global _http
    if _http is None:
        _http = httpx.Client(verify=tls.CONTEXT, timeout=15, follow_redirects=True)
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
        raise OidcError(tr("Fournisseur OIDC injoignable ({issuer}) : {error}", issuer=issuer, error=e)) from e
    for k in ("authorization_endpoint", "token_endpoint", "jwks_uri"):
        if not doc.get(k):
            raise OidcError(tr("Configuration OIDC incomplète : {field} manquant", field=k))
    _discovery[issuer] = {"at": time.time(), "doc": doc}
    return doc


def redirect_uri(request_base: str) -> str:
    base = _env("PUBLIC_URL").rstrip("/") or request_base.rstrip("/")
    return f"{base}/auth/callback"


def start(request_base: str, next_url: str, link: bool = False) -> tuple[str, str]:
    """Adresse du fournisseur et cookie d'état (state, nonce, vérificateur PKCE)."""
    doc = discovery()
    state, nonce, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(24), secrets.token_urlsafe(48)
    challenge = _b64(hashlib.sha256(verifier.encode()).digest())
    scopes = _env("OIDC_SCOPES", "openid profile email" + (" groups" if _list("OIDC_ALLOWED_GROUPS") else ""))
    params = {"response_type": "code", "client_id": _env("OIDC_CLIENT_ID"), "redirect_uri": redirect_uri(request_base),
              "scope": scopes, "state": state, "nonce": nonce,
              "code_challenge": challenge, "code_challenge_method": "S256"}
    flow = sign({"state": state, "nonce": nonce, "v": verifier, "next": safe_next(next_url), "link": link,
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
            raise OidcError(tr("Clé de signature du jeton introuvable chez le fournisseur"))
        claims = jwt.decode(token, cands[0].key, algorithms=["RS256", "RS384", "RS512", "ES256", "ES384", "PS256", "EdDSA"],
                            audience=_env("OIDC_CLIENT_ID"), issuer=doc.get("issuer") or _env("OIDC_ISSUER").rstrip("/"),
                            leeway=60, options={"require": ["exp", "iat", "sub"]})
    except jwt.PyJWTError as e:
        raise OidcError(tr("Jeton OIDC refusé : {error}", error=e)) from e
    except (httpx.HTTPError, ValueError) as e:
        raise OidcError(tr("Clés du fournisseur OIDC illisibles : {error}", error=e)) from e
    if not hmac.compare_digest(str(claims.get("nonce", "")), nonce):
        raise OidcError(tr("Jeton OIDC refusé : nonce différent"))
    return claims


def _groups(claims: dict) -> set[str]:
    g = claims.get(_env("OIDC_GROUPS_CLAIM", "groups"), [])
    if isinstance(g, str):
        g = [g]
    return {str(x).lower() for x in g if x is not None}


def finish(request_base: str, code: str, state: str, flow_cookie: str | None) -> dict:
    """Échange le code, vérifie le jeton et les droits. Retourne {"user", "next", "linked"} ; pour une liaison
    demandée depuis les Réglages, {"link": True, "ident": {"iss", "sub", "name"}, "next"}."""
    flow = unsign(flow_cookie, "oidc-flow")
    if not flow or not state or not hmac.compare_digest(flow["state"], state):
        raise OidcError(tr("Connexion expirée ou ouverte dans un autre navigateur : recommencez"))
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
        raise OidcError(tr("Le fournisseur OIDC a refusé le code ({code})", code=e.response.status_code)) from e
    except (httpx.HTTPError, ValueError) as e:
        raise OidcError(tr("Fournisseur OIDC injoignable : {error}", error=e)) from e
    if not tokens.get("id_token"):
        raise OidcError(tr("Réponse OIDC sans id_token (le scope « openid » est-il demandé ?)"))
    claims = _verify_id_token(tokens["id_token"], doc, flow["nonce"])
    ident = {"iss": str(claims.get("iss") or ""), "sub": str(claims["sub"]),
             "name": str(claims.get("preferred_username") or claims.get("email") or claims["sub"])}
    if flow.get("link"):
        return {"link": True, "ident": ident, "next": flow["next"]}
    acc = account()
    lk = (acc or {}).get("oidc")
    if lk and lk.get("iss") == ident["iss"] and lk.get("sub") == ident["sub"]:
        return {"user": acc["user"], "linked": True, "next": flow["next"]}  # compte lié : toujours autorisé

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

    # L'e-mail ne compte que si le fournisseur l'a vérifié (audit SEC-19) : sinon n'importe qui pourrait s'inscrire
    # avec l'adresse d'une personne autorisée.
    keys = ("preferred_username", "email", "sub") if claims.get("email_verified") is True else ("preferred_username", "sub")
    names = {str(claims.get(k, "")).lower() for k in keys} - {""}
    allowed_users = {u.lower() for u in _list("OIDC_ALLOWED_USERS")}
    if allowed_users and not names & allowed_users and not (want_groups and _groups(claims) & want_groups):
        raise OidcError(tr("Ce compte n'est pas autorisé à utiliser Postero"))
    if want_groups and not allowed_users and not _groups(claims) & want_groups:
        raise OidcError(tr("Ce compte n'est dans aucun des groupes autorisés"))
    return {"user": ident["name"], "linked": False, "next": flow["next"]}
