"""Connexion : compte local (création au premier démarrage), session par cookie, OIDC contre un faux fournisseur
(httpx.MockTransport), liaison du compte local à un compte OIDC, LOCAL_AUTH=off."""
import base64
import hashlib
import time
from urllib.parse import parse_qs, urlparse

import pytest

pytest.importorskip("fastapi")
jwt = pytest.importorskip("jwt")

import httpx  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import rsa  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import auth, db, main  # noqa: E402

pytestmark = pytest.mark.real_auth

ISSUER = "https://idp.example"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _jwk(key, kid):
    d = jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key(), as_dict=True)
    return {**d, "kid": kid, "use": "sig", "alg": "RS256"}


PW = "correct horse battery"


@pytest.fixture()
def client(monkeypatch):
    for k in ("APP_PASSWORD", "LOCAL_AUTH", "OIDC_ISSUER", "OIDC_CLIENT_ID", "OIDC_CLIENT_SECRET", "OIDC_ALLOWED_USERS",
              "OIDC_ALLOWED_GROUPS", "PUBLIC_URL", "SESSION_SECRET"):
        monkeypatch.delenv(k, raising=False)
    auth._fails.clear()
    auth._all_fails.clear()
    auth._discovery.clear()
    with TestClient(main.app, follow_redirects=False) as c:
        db.meta_set("account", None)  # chaque test part d'un premier démarrage
        auth.revoke_all()
        yield c


@pytest.fixture()
def admin(client):
    """Compte administrateur « guillaume » déjà créé."""
    auth.create_account("guillaume", PW, PW)
    return client


def _cookie(client, value, name=None, **kw):
    """Remplace le cookie (sans doublon : le client de test garde sinon celui posé par le serveur, à son domaine)."""
    name = name or auth.COOKIE
    client.cookies.delete(name)
    client.cookies.set(name, value, **kw)


def _login_pw(c, pw, next_url="/", user="guillaume", **kw):
    return c.post("/auth/password", data={"user": user, "password": pw, "next": next_url}, **kw)


def test_first_start_creates_the_admin_account(client):
    """Jamais d'interface ouverte : sans compte, la page de connexion propose de le créer, une seule fois."""
    r = client.get("/")
    assert r.status_code == 303 and r.headers["location"].startswith("/auth/login")
    assert client.get("/api/items").status_code == 401
    assert client.get("/auth/methods").json() == {"setup": True, "password": False, "oidc": False,
                                                  "oidc_name": "SSO", "error": "", "user": ""}
    page = client.get("/auth/login").text  # PERF-06 : le formulaire de création arrive déjà visible
    assert '<form id="login-setup" method="post" action="/auth/setup">' in page and 'id="login-pw" method="post" action="/auth/password" hidden' in page
    _login_pw(client, PW)
    assert "Créez d'abord" in client.get("/auth/methods").json()["error"]

    def setup(user, pw, confirm):
        return client.post("/auth/setup", data={"user": user, "password": pw, "confirm": confirm, "next": "/?q=x"})

    for args, msg in ((("guillaume", "court", "court"), "trop court"), (("guillaume", PW, PW + "x"), "différents"),
                      (("", PW, PW), "nom d'utilisateur"), (("a:b", PW, PW), "sans « : »")):
        r = setup(*args)
        assert auth.COOKIE not in r.cookies and msg in client.get("/auth/methods").json()["error"]
    r = setup("  guillaume ", PW, PW)
    assert r.status_code == 303 and r.headers["location"] == "/?q=x" and auth.COOKIE in r.cookies
    assert client.get("/api/me").json() == {"auth": True, "user": "guillaume", "via": "local", "admin": True}
    assert client.get("/api/items").status_code == 200
    acc = db.meta_get("account")
    assert acc["hash"].startswith("scrypt$") and PW not in str(acc)  # jamais le mot de passe en clair

    client.cookies.clear()
    r = setup("intrus", "autre mot de passe", "autre mot de passe")  # déjà créé : refusé
    assert auth.COOKIE not in r.cookies and "existe déjà" in client.get("/auth/methods").json()["error"]
    assert auth.account()["user"] == "guillaume"
    assert client.get("/auth/methods").json()["setup"] is False


def test_login_error_keeps_the_user_name(admin):
    """A11Y-17 : après une erreur, le nom tapé revient (le mot de passe jamais), lu une seule fois."""
    client = admin
    client.cookies.clear()
    _login_pw(client, "faux mot de passe", user="guillaume")
    m = client.get("/auth/methods").json()
    assert m["error"] and m["user"] == "guillaume" and "faux" not in str(m)
    assert client.get("/auth/methods").json()["user"] == ""


def test_password_login_session_and_logout(admin):
    client = admin
    r = client.get("/?status=done")
    assert r.status_code == 303 and r.headers["location"] == "/auth/login?next=%2F%3Fstatus%3Ddone"
    assert client.get("/api/items").status_code == 401
    assert client.get("/api/health").status_code == 200
    assert client.get("/static/icons/icon-192.png").status_code == 200  # la page de connexion a son icône
    assert client.get("/static/app.js").status_code == 303  # mais pas l'application
    assert client.get("/auth/login").status_code == 200
    assert client.get("/auth/methods").json() == {"setup": False, "password": True, "oidc": False, "oidc_name": "SSO",
                                                  "error": "", "user": ""}

    r = _login_pw(client, "faux")
    assert r.status_code == 303 and "error=" in r.headers["location"] and auth.COOKIE not in r.cookies
    assert auth.COOKIE not in _login_pw(client, PW, user="autre").cookies  # bon mot de passe, mauvais nom
    r = _login_pw(client, PW, "//evil.example/x", user="Guillaume")  # nom sans distinction de casse
    assert r.headers["location"] == "/"  # pas de retour vers un autre site
    cookie = r.cookies[auth.COOKIE]
    assert "httponly" in r.headers["set-cookie"].lower() and "samesite=lax" in r.headers["set-cookie"].lower()
    assert client.get("/api/me").json() == {"auth": True, "user": "guillaume", "via": "local", "admin": True}
    assert client.get("/api/items").status_code == 200

    # Cookie retouché : refusé ; mot de passe changé : les sessions ouvertes avec l'ancien sont fermées.
    _cookie(client, cookie[:-2] + ("AA" if not cookie.endswith("AA") else "BB"))
    assert client.get("/api/items").status_code == 401
    _cookie(client, cookie)
    assert client.get("/api/items").status_code == 200
    auth.set_password("un autre mot de passe", "un autre mot de passe")
    assert client.get("/api/items").status_code == 401

    r = client.post("/auth/logout")
    assert r.status_code == 303 and r.headers["location"] == "/auth/login"
    client.cookies.clear()
    assert client.get("/api/items").status_code == 401


def _basic(user, pw):
    return {"Authorization": "Basic " + base64.b64encode(f"{user}:{pw}".encode()).decode()}


def test_password_basic_header_and_throttling(admin):
    client = admin
    assert client.get("/api/items", headers=_basic("guillaume", PW)).status_code == 200  # scripts
    assert client.get("/api/me", headers=_basic("guillaume", PW)).json()["via"] == "basic"
    # Journal : ce qu'un script change est noté « api », jamais la valeur d'une clé
    client.put("/api/settings", json={"seerr_url": "http://seerr.lan:5055", "seerr_key": "secret-xyz", "refresh_after": False},
               headers=_basic("guillaume", PW))
    j = client.get("/api/journal", headers=_basic("guillaume", PW)).json()
    conn = next(e for e in j if e["action"] == "connection")
    assert conn["actor"] == "api" and conn["detail"] == {"service": "seerr", "state": "added", "url": "seerr.lan:5055"}
    assert "secret-xyz" not in str(j)
    client.put("/api/settings", json={"seerr_url": "", "seerr_key": ""}, headers=_basic("guillaume", PW))
    assert client.get("/api/items", headers=_basic("x", PW)).status_code == 401  # le nom compte
    for _ in range(auth.MAX_FAILS - 1):
        _login_pw(client, "faux")
    r = _login_pw(client, PW)  # même le bon mot de passe attend après 5 échecs
    assert "Trop d'essais" in client.get("/auth/methods").json()["error"] and auth.COOKIE not in r.cookies


class FakeIdp:
    """Fournisseur OIDC : découverte, clés, échange du code (avec vérification PKCE), userinfo."""

    def __init__(self):
        self.claims = {"preferred_username": "guillaume", "email": "g@example.org"}
        self.key, self.kid, self.aud = KEY, "k1", "postero"
        self.nonce = self.challenge = None
        self.userinfo = None

    def authorize(self, url):
        q = {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}
        assert url.startswith(ISSUER + "/authorize?") and q["code_challenge_method"] == "S256"
        assert q["redirect_uri"] == "http://testserver/auth/callback" and q["client_id"] == "postero"
        self.nonce, self.challenge = q["nonce"], q["code_challenge"]
        return q["state"]

    def handler(self, req: httpx.Request) -> httpx.Response:
        p = req.url.path
        if p == "/.well-known/openid-configuration":
            return httpx.Response(200, json={"issuer": ISSUER, "authorization_endpoint": ISSUER + "/authorize",
                                             "token_endpoint": ISSUER + "/token", "jwks_uri": ISSUER + "/jwks",
                                             "userinfo_endpoint": ISSUER + "/userinfo"})
        if p == "/jwks":
            return httpx.Response(200, json={"keys": [_jwk(KEY, "k1")]})
        if p == "/token":
            form = parse_qs(req.content.decode())
            verifier = form["code_verifier"][0]
            ok = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
            if ok != self.challenge or form["code"][0] != "good-code":
                return httpx.Response(400, json={"error": "invalid_grant"})
            assert req.headers["authorization"] == "Basic " + base64.b64encode(b"postero:cs").decode()
            now = int(time.time())
            tok = jwt.encode({"iss": ISSUER, "aud": self.aud, "sub": "u-1", "iat": now, "exp": now + 300,
                              "nonce": self.nonce, **self.claims}, self.key, algorithm="RS256", headers={"kid": self.kid})
            return httpx.Response(200, json={"id_token": tok, "access_token": "at", "token_type": "Bearer"})
        if p == "/userinfo" and self.userinfo is not None:
            return httpx.Response(200, json={"sub": "u-1", **self.userinfo})
        return httpx.Response(404)


@pytest.fixture()
def idp(client, monkeypatch):
    monkeypatch.setenv("OIDC_ISSUER", ISSUER)
    monkeypatch.setenv("OIDC_CLIENT_ID", "postero")
    monkeypatch.setenv("OIDC_CLIENT_SECRET", "cs")
    monkeypatch.setenv("OIDC_NAME", "Authelia")
    fake = FakeIdp()
    monkeypatch.setattr(auth, "_http", httpx.Client(transport=httpx.MockTransport(fake.handler)))
    return fake


def _oidc_login(client, fake, code="good-code", next_url="/?q=x"):
    r = client.get("/auth/oidc", params={"next": next_url})
    assert r.status_code == 303
    state = fake.authorize(r.headers["location"])
    return client.get("/auth/callback", params={"code": code, "state": state})


def test_oidc_login(client, idp):
    assert client.get("/auth/methods").json()["oidc_name"] == "Authelia"
    r = _oidc_login(client, idp)
    assert r.status_code == 303 and r.headers["location"] == "/?q=x"
    assert client.get("/api/me").json() == {"auth": True, "user": "guillaume", "via": "oidc", "admin": True}
    assert client.get("/api/items").status_code == 200


@pytest.mark.parametrize("breakage, message", [
    ("state", "expirée"), ("code", "refusé le code"), ("signature", "Jeton OIDC refusé"),
    ("audience", "Jeton OIDC refusé"), ("nonce", "nonce"),
])
def test_oidc_rejects_bad_responses(client, idp, breakage, message):
    r = client.get("/auth/oidc")
    state = idp.authorize(r.headers["location"])
    if breakage == "signature":
        idp.key = OTHER
    if breakage == "audience":
        idp.aud = "autre-appli"
    if breakage == "nonce":
        idp.nonce = "autre"
    r = client.get("/auth/callback", params={"code": "bad" if breakage == "code" else "good-code",
                                             "state": "x" if breakage == "state" else state})
    assert r.status_code == 303 and r.headers["location"].startswith("/auth/login?error=")
    assert message in client.get("/auth/methods").json()["error"]
    assert auth.COOKIE not in r.cookies
    assert client.get("/api/items").status_code == 401


def test_oidc_allowed_users_and_groups(client, idp, monkeypatch):
    monkeypatch.setenv("OIDC_ALLOWED_USERS", "quelquun")
    err = lambda r: client.get("/auth/methods").json()["error"] if "error=" in r.headers["location"] else ""  # noqa: E731
    assert "pas autorisé" in err(_oidc_login(client, idp))
    monkeypatch.setenv("OIDC_ALLOWED_USERS", "G@example.org")  # e-mail non vérifié : refusé (audit SEC-19)
    assert "pas autorisé" in err(_oidc_login(client, idp))
    idp.claims = {**idp.claims, "email_verified": True}  # majuscules ignorées, e-mail vérifié accepté
    assert _oidc_login(client, idp).headers["location"] == "/?q=x"
    assert client.get("/api/me").json()["user"] == "guillaume"
    monkeypatch.setenv("OIDC_ALLOWED_USERS", "g@example.org,autre")  # liste changée : la session se ferme
    assert client.get("/api/items").status_code == 401

    client.cookies.clear()
    monkeypatch.delenv("OIDC_ALLOWED_USERS")
    monkeypatch.setenv("OIDC_ALLOWED_GROUPS", "postero")
    assert "aucun des groupes" in err(_oidc_login(client, idp))
    idp.userinfo = {"groups": ["admins", "Postero"]}  # groupes seulement dans userinfo
    assert _oidc_login(client, idp).headers["location"] == "/?q=x"


def test_cross_site_writes_refused(admin, monkeypatch):
    client = admin
    _login_pw(client, PW)
    evil = {"Origin": "https://evil.example"}
    assert client.post("/api/scan", headers=evil).status_code == 403
    assert _login_pw(client, PW, headers=evil).status_code == 403
    assert client.get("/api/items", headers=evil).status_code == 200  # lecture : sans effet
    assert client.put("/api/settings", json={}, headers={"Origin": "http://testserver"}).status_code == 200
    monkeypatch.setenv("PUBLIC_URL", "https://postero.example.com")
    assert client.put("/api/settings", json={}, headers={"Origin": "https://postero.example.com"}).status_code == 200


# --- correctifs de l'audit de décembre 2026 ------------------------------------------------
def test_basic_header_is_throttled_too(admin):
    """SEC-03 : l'en-tête Basic compte les échecs comme le formulaire, et attend comme lui."""
    client = admin
    for _ in range(auth.MAX_FAILS):
        assert client.get("/api/items", headers=_basic("guillaume", "faux")).status_code == 401
    r = client.get("/api/items", headers=_basic("guillaume", PW))
    assert r.status_code == 429 and int(r.headers["retry-after"]) > 0
    _login_pw(client, PW)
    assert "Trop d'essais" in client.get("/auth/methods").json()["error"]  # formulaire bloqué aussi


def test_failures_from_many_addresses_slow_everyone(admin, monkeypatch):
    """SEC-04 : 50 échecs venus de 50 adresses bloquent aussi une nouvelle adresse ; la mémoire reste bornée."""
    auth._fails.clear()
    auth._all_fails.clear()
    for i in range(auth.MAX_ALL_FAILS):
        assert auth.password_wait(f"10.0.0.{i}") == 0
        auth.password_ok(f"10.0.0.{i}", "guillaume", "faux")
    assert auth.password_wait("10.9.9.9") > 0
    auth._all_fails.clear()
    assert auth.password_wait("10.9.9.9") == 0
    monkeypatch.setattr(auth, "MAX_IPS", 20)
    for i in range(30):
        auth.password_wait(f"10.1.0.{i}")
    assert len(auth._fails) <= 20


def _cookie_data(cookie: str) -> dict:
    import json
    body = cookie.rpartition(".")[0]
    return json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))


def test_cookie_does_not_reveal_the_password(admin):
    """SEC-05 : l'empreinte du mot de passe dans le cookie dépend de la clé secrète, pas du haché seul."""
    data = _cookie_data(_login_pw(admin, PW).cookies[auth.COOKIE])
    h = auth.account()["hash"]
    assert data["pw"] not in h and data["pw"] not in hashlib.sha256(h.encode()).hexdigest()
    assert data["pw"] not in hashlib.sha256(PW.encode()).hexdigest()


def test_logout_revokes_the_cookie_and_all_devices(admin):
    """SEC-06 : un cookie copié ne sert plus après la déconnexion ; « tous les appareils » ferme les autres."""
    client = admin
    stolen = _login_pw(client, PW).cookies[auth.COOKIE]
    client.post("/auth/logout")
    _cookie(client, stolen)
    assert client.get("/api/items").status_code == 401
    phone = _login_pw(client, PW).cookies[auth.COOKIE]
    client.cookies.clear()
    pc = _login_pw(client, PW).cookies[auth.COOKIE]
    assert client.get("/api/items").status_code == 200
    assert client.post("/api/sessions/logout-all").json() == {"ok": True}
    for c in (phone, pc):
        _cookie(client, c)
        assert client.get("/api/items").status_code == 401
    client.cookies.clear()
    _login_pw(client, PW)  # une nouvelle connexion marche
    assert client.get("/api/items").status_code == 200


def test_cookie_is_secure_behind_an_https_proxy(admin):
    """SEC-08 : derrière un reverse proxy HTTPS, le cookie est « Secure » même sans PUBLIC_URL."""
    plain = _login_pw(admin, PW)
    assert "secure" not in plain.headers["set-cookie"].lower()
    tls = _login_pw(admin, PW, headers={"X-Forwarded-Proto": "https"})
    assert "secure" in tls.headers["set-cookie"].lower()


def test_cross_site_without_origin_is_refused(admin):
    """SEC-11 : sans Origin, l'en-tête Sec-Fetch-Site du navigateur suffit à refuser ; un script passe."""
    client = admin
    _login_pw(client, PW)
    assert client.post("/api/scan", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert client.post("/api/scan", headers={"Sec-Fetch-Site": "same-site"}).status_code == 403
    assert client.post("/auth/logout", headers={"Sec-Fetch-Site": "same-origin"}).status_code == 303


def test_public_paths_cannot_be_reached_with_dot_dot(client):
    """SEC-15 : « /static/icons/../app.js » n'ouvre pas l'application sans connexion."""
    assert client.get("/static/icons/icon-192.png").status_code == 200
    for path in ("/static/icons/../app.js", "/static/icons/%2e%2e/app.js", "/auth/../static/app.js"):
        assert client.get(path).status_code in (303, 404), path


def test_login_message_cannot_be_forged_by_a_link(admin):
    """SEC-16 : le message affiché vient d'un cookie signé par Postero, lu une seule fois ; pas de l'adresse."""
    client = admin
    client.get("/auth/login", params={"error": "Votre compte est bloqué, appelez le 01 23 45 67 89"})
    assert client.get("/auth/methods").json()["error"] == ""
    _login_pw(client, "faux")
    assert client.get("/auth/methods").json()["error"] == "Nom d'utilisateur ou mot de passe incorrect"
    assert client.get("/auth/methods").json()["error"] == ""  # lu une fois
    _cookie(client, "eyJtIjoiZmF1eCJ9.AAAA", "postero_msg", path="/auth/")
    assert client.get("/auth/methods").json()["error"] == ""


# --- compte local : réglages, liaison OIDC, LOCAL_AUTH, mot de passe oublié (SEC-02) ------------------------
def test_change_password_and_rename(admin):
    client = admin
    phone = _login_pw(client, PW).cookies[auth.COOKIE]
    client.cookies.clear()
    _login_pw(client, PW)
    new = "un nouveau mot de passe"
    r = client.post("/api/account/password", json={"current": "faux", "password": new, "confirm": new})
    assert r.status_code == 403
    r = client.post("/api/account/password", json={"current": PW, "password": "court", "confirm": "court"})
    assert r.status_code == 400 and "trop court" in r.json()["detail"]
    r = client.post("/api/account/password", json={"current": PW, "password": new, "confirm": new})
    assert r.status_code == 200 and auth.COOKIE in r.cookies  # cet appareil reste connecté
    assert client.get("/api/items").status_code == 200
    client.cookies.clear()
    _cookie(client, phone)
    assert client.get("/api/items").status_code == 401  # les autres non
    client.cookies.clear()
    assert auth.COOKIE not in _login_pw(client, PW).cookies
    _login_pw(client, new)

    assert client.post("/api/account/name", json={"user": "a:b"}).status_code == 400
    assert client.post("/api/account/name", json={"user": "Guillaume M"}).json() == {"user": "Guillaume M"}
    assert client.get("/api/me").json()["user"] == "Guillaume M"  # la session ouverte suit le nouveau nom
    a = client.get("/api/account").json()
    assert a["user"] == "Guillaume M" and a["local"] is True and a["oidc"] is False and a["linked"] is None
    assert "hash" not in str(a)


def test_local_auth_off_needs_oidc(client, monkeypatch):
    """LOCAL_AUTH=off sans OIDC : le conteneur ne démarre pas, avec un message clair."""
    monkeypatch.setenv("LOCAL_AUTH", "off")
    with pytest.raises(RuntimeError, match="au moins un mode de connexion"):
        with TestClient(main.app):
            pass
    monkeypatch.setenv("APP_PASSWORD", "ancien")
    monkeypatch.delenv("LOCAL_AUTH")
    assert any("APP_PASSWORD n'est plus utilisé" in w for w in auth.check_config())


def test_local_auth_off_with_oidc(admin, idp, monkeypatch):
    client = admin
    _login_pw(client, PW)
    monkeypatch.setenv("LOCAL_AUTH", "off")
    assert client.get("/auth/methods").json() == {"setup": False, "password": False, "oidc": True,
                                                  "oidc_name": "Authelia", "error": "", "user": ""}
    assert client.get("/api/items").status_code == 401  # la session locale ne vaut plus
    assert client.get("/api/items", headers=_basic("guillaume", PW)).status_code == 401
    client.cookies.clear()
    assert auth.COOKIE not in _login_pw(client, PW).cookies
    db.meta_set("account", None)
    assert client.get("/auth/methods").json()["setup"] is False  # pas d'écran de création sans compte local
    assert _oidc_login(client, idp).headers["location"] == "/?q=x"
    assert client.get("/api/me").json() == {"auth": True, "user": "guillaume", "via": "oidc", "admin": True}


def test_link_local_account_to_oidc(admin, idp, monkeypatch):
    client = admin
    auth.rename("admin")
    monkeypatch.setenv("OIDC_ALLOWED_USERS", "quelquun")  # le compte OIDC lié n'a pas besoin d'y être

    # Liaison : seulement depuis une session du compte local.
    r = client.get("/auth/oidc", params={"link": "1"})
    assert r.headers["location"] == "/?account=denied"
    _login_pw(client, PW, user="admin")
    r = client.get("/auth/oidc", params={"link": "1"})
    state = idp.authorize(r.headers["location"])
    r = client.get("/auth/callback", params={"code": "good-code", "state": state})
    assert r.headers["location"] == "/?account=linked"
    assert auth.account()["oidc"] == {"iss": ISSUER, "sub": "u-1", "name": "guillaume"}
    assert client.get("/api/account").json()["linked"] == "guillaume"

    # Connexion avec le compte lié : session du compte local, malgré OIDC_ALLOWED_USERS.
    client.cookies.clear()
    assert _oidc_login(client, idp).headers["location"] == "/?q=x"
    assert client.get("/api/me").json() == {"auth": True, "user": "admin", "via": "oidc", "admin": True}
    assert client.get("/api/account").json()["linked_session"] is True
    linked = client.cookies[auth.COOKIE]
    auth.rename("admin2")
    assert client.get("/api/me").json()["user"] == "admin2"
    # Un autre compte du fournisseur, lui, reste soumis à OIDC_ALLOWED_USERS.
    idp.claims = {"preferred_username": "autre", "sub": "u-2"}
    client.cookies.clear()
    r = _oidc_login(client, idp)
    assert "error=" in r.headers["location"] and "pas autorisé" in client.get("/auth/methods").json()["error"]

    # Délier : les sessions ouvertes par la liaison se ferment ; lier depuis OIDC est refusé.
    _cookie(client, linked)
    r = client.post("/api/account/unlink")
    assert r.status_code == 200 and auth.account().get("oidc") is None
    _cookie(client, linked)
    assert client.get("/api/items").status_code == 401
    monkeypatch.delenv("OIDC_ALLOWED_USERS")
    idp.claims = {"preferred_username": "guillaume"}
    client.cookies.clear()
    _oidc_login(client, idp)
    me = client.get("/api/me").json()
    assert me["user"] == "guillaume" and me["admin"] is False  # session OIDC ordinaire : pas l'administrateur
    assert client.get("/auth/oidc", params={"link": "1"}).headers["location"] == "/?account=denied"


def test_reset_password_command(admin, monkeypatch, capsys):
    """Mot de passe oublié : docker exec … postero-reset ; sans terminal, un mot de passe aléatoire est affiché."""
    from app import reset_password
    client = admin
    _login_pw(client, PW)
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    assert reset_password.main() == 0
    out = capsys.readouterr().out
    new = out.split("Nouveau mot de passe : ")[1].split()[0]
    assert "guillaume" in out and len(new) >= 12
    assert client.get("/api/items").status_code == 401  # toutes les sessions fermées
    assert auth.COOKIE not in _login_pw(client, PW).cookies
    assert auth.COOKIE in _login_pw(client, new).cookies
    db.meta_set("account", None)
    assert reset_password.main() == 0 and "Aucun compte" in capsys.readouterr().out


def test_account_events_go_to_the_journal(admin):
    """Retour du 23/12 : connexions (réussies ou refusées), mot de passe et déconnexion notés au Journal."""
    client = admin
    _login_pw(client, "faux", user="intrus")
    _login_pw(client, PW)
    assert client.post("/api/account/password", json={"current": "faux", "password": "x", "confirm": "x"}).status_code == 403
    client.post("/auth/logout")
    ev = [e for e in db.events(0) if e["kind"] == "account"]
    got = [(e["action"], e["actor"]) for e in ev]
    assert ("login_failed", "anon") in got and ("login", "user") in got and ("password_failed", "user") in got
    assert ("logout", "user") in got
    failed = next(e for e in ev if e["action"] == "login_failed")
    assert failed["detail"]["user"] == "intrus" and "faux" not in str(failed["detail"]) and PW not in str(ev)  # jamais le mot de passe


def test_global_slowdown_spares_known_devices(admin):
    """Audit SEC-17 du 27 décembre 2026 : 50 échecs d'adresses variées font attendre une minute au plus les seuls
    appareils inconnus ; un navigateur déjà connecté, ou une adresse qui a réussi, passe ; noté au Journal."""
    client = admin
    auth._good.clear()
    auth._global_logged = 0.0
    assert auth.COOKIE in _login_pw(client, PW).cookies  # appareil connu (cookie) et adresse connue
    assert auth.DEVICE_COOKIE in client.cookies
    for i in range(auth.MAX_ALL_FAILS):
        assert auth.password_wait(f"10.2.0.{i}") == 0
        auth.password_ok(f"10.2.0.{i}", "guillaume", "faux")
    assert 0 < auth.password_wait("10.9.9.9") <= auth.GLOBAL_WAIT_MAX
    assert auth.password_wait("10.9.9.8", known=True) == 0
    assert auth.password_wait("testclient") == 0  # a réussi tout à l'heure
    assert any(e["action"] == "login_locked" for e in db.events(0))
    client.cookies.clear()
    assert auth.COOKIE in _login_pw(client, PW).cookies


def test_simultaneous_tries_are_counted_before_checking(admin):
    """Audit SEC-21 : chaque essai est réservé avant le calcul du mot de passe ; 5 essais en vol suffisent à bloquer."""
    for _ in range(auth.MAX_FAILS):
        assert auth.password_wait("10.3.0.1") == 0  # réservés, pas encore vérifiés
    assert auth.password_wait("10.3.0.1") > 0
    auth._fails.clear()
    auth._all_fails.clear()
    assert auth.password_wait("10.3.0.2") == 0 and auth.password_ok("10.3.0.2", "guillaume", PW)
    assert "10.3.0.2" not in auth._fails and not auth._all_fails  # réussi : l'essai ne compte plus


def test_login_forms_refuse_files_and_big_bodies(client):
    """Audit SEC-18 : pas de fichier ni de gros envoi sur la page de connexion, même sans compte."""
    r = client.post("/auth/setup", files={"f": ("x.bin", b"0" * 1000)}, data={"user": "a"})
    assert r.status_code == 400
    assert client.post("/auth/password", content=b"x" * (70 << 10),
                       headers={"Content-Type": "application/x-www-form-urlencoded"}).status_code == 413
    assert auth.account() is None


def test_setup_refused_from_an_unknown_host_name(client, monkeypatch):
    """Audit SEC-22 : le compte ne se crée que par une adresse IP, un nom local, PUBLIC_URL ou ALLOWED_HOSTS."""
    data = {"user": "guillaume", "password": PW, "confirm": PW}
    assert client.post("/auth/setup", data=data, headers={"Host": "evil.example"}).status_code == 400
    assert auth.account() is None
    for host in ("192.168.1.10:8099", "[::1]:8099", "nas", "nas.local", "postero.lan:80"):
        assert main._trusted_host(type("R", (), {"headers": {"host": host}})()), host
    monkeypatch.setenv("ALLOWED_HOSTS", "posters.example.org")
    assert client.post("/auth/setup", data=data, headers={"Host": "posters.example.org"}).status_code == 303
    assert auth.account()["user"] == "guillaume"


def test_oidc_error_from_a_link_is_not_shown(client, idp):
    """Audit SEC-23 : un lien vers /auth/callback?error=… ne fait afficher aucun texte choisi par un tiers."""
    r = client.get("/auth/callback", params={"error": "x", "error_description": "Appelez le 01 23 45 67 89"})
    msg = client.get("/auth/methods").json()["error"]
    assert r.status_code == 303 and "01 23" not in msg and "recommencez" in msg
    r = client.get("/auth/oidc", params={"next": "/"})
    state = idp.authorize(r.headers["location"])
    client.get("/auth/callback", params={"error": "access_denied", "error_description": "Appelez-nous", "state": state})
    msg = client.get("/auth/methods").json()["error"]
    assert "access_denied" in msg and "Appelez" not in msg


def test_basic_failures_go_to_the_journal(admin):
    """Audit SEC-28 : un échec par en-tête Basic est noté au Journal, une fois par minute et par adresse."""
    main._noted.clear()
    before = len([e for e in db.events(0) if e["action"] == "login_failed"])
    for _ in range(3):
        admin.get("/api/items", headers=_basic("guillaume", "faux"))
    got = [e for e in db.events(0) if e["action"] == "login_failed"]
    assert len(got) == before + 1 and got[0]["detail"]["via"] == "basic"


def test_https_session_cookie_has_the_host_prefix(admin, monkeypatch):
    """En HTTPS, le cookie de session s'appelle __Host-postero_session (Secure, chemin /, sans domaine)."""
    monkeypatch.setenv("PUBLIC_URL", "https://postero.example.org")
    r = _login_pw(admin, PW)
    sc = r.headers.get_list("set-cookie")
    host = next(c for c in sc if c.startswith(auth.HOST_COOKIE + "="))
    assert "secure" in host.lower() and "path=/" in host.lower() and "domain" not in host.lower()
    token = host.split(";")[0].split("=", 1)[1]
    assert auth.read_session(auth.session_token({auth.HOST_COOKIE: token}))["u"] == "guillaume"
