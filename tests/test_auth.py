"""Connexion : mot de passe, session par cookie, OIDC contre un faux fournisseur (httpx.MockTransport)."""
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

from app import auth, main  # noqa: E402

ISSUER = "https://idp.example"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _jwk(key, kid):
    d = jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key(), as_dict=True)
    return {**d, "kid": kid, "use": "sig", "alg": "RS256"}


@pytest.fixture()
def client(monkeypatch):
    for k in ("APP_PASSWORD", "OIDC_ISSUER", "OIDC_CLIENT_ID", "OIDC_CLIENT_SECRET", "OIDC_ALLOWED_USERS",
              "OIDC_ALLOWED_GROUPS", "PUBLIC_URL", "SESSION_SECRET"):
        monkeypatch.delenv(k, raising=False)
    auth._fails.clear()
    auth._all_fails.clear()
    auth._discovery.clear()
    with TestClient(main.app, follow_redirects=False) as c:
        yield c


def _login_pw(c, pw, next_url="/"):
    return c.post("/auth/password", data={"password": pw, "next": next_url})


def test_open_without_any_auth(client):
    assert client.get("/").status_code == 200
    assert client.get("/api/me").json() == {"auth": False, "user": None, "via": None}


def test_password_login_session_and_logout(client, monkeypatch):
    monkeypatch.setenv("APP_PASSWORD", "s3cret")
    r = client.get("/?status=done")
    assert r.status_code == 303 and r.headers["location"] == "/auth/login?next=%2F%3Fstatus%3Ddone"
    assert client.get("/api/items").status_code == 401
    assert client.get("/api/health").status_code == 200
    assert client.get("/static/icons/icon-192.png").status_code == 200  # la page de connexion a son icône
    assert client.get("/static/app.js").status_code == 303  # mais pas l'application
    assert client.get("/auth/login").status_code == 200
    assert client.get("/auth/methods").json() == {"enabled": True, "password": True, "oidc": False, "oidc_name": "SSO",
                                                  "error": ""}

    r = _login_pw(client, "faux")
    assert r.status_code == 303 and "error=" in r.headers["location"] and auth.COOKIE not in r.cookies
    r = _login_pw(client, "s3cret", "//evil.example/x")
    assert r.headers["location"] == "/"  # pas de retour vers un autre site
    cookie = r.cookies[auth.COOKIE]
    assert "httponly" in r.headers["set-cookie"].lower() and "samesite=lax" in r.headers["set-cookie"].lower()
    assert client.get("/api/me").json() == {"auth": True, "user": "admin", "via": "password"}
    assert client.get("/api/items").status_code == 200

    # Cookie retouché : refusé ; mot de passe changé : les sessions ouvertes avec l'ancien sont fermées.
    client.cookies.set(auth.COOKIE, cookie[:-2] + ("AA" if not cookie.endswith("AA") else "BB"))
    assert client.get("/api/items").status_code == 401
    client.cookies.set(auth.COOKIE, cookie)
    monkeypatch.setenv("APP_PASSWORD", "autre")
    assert client.get("/api/items").status_code == 401
    monkeypatch.setenv("APP_PASSWORD", "s3cret")
    assert client.get("/api/items").status_code == 200

    r = client.post("/auth/logout")
    assert r.status_code == 303 and r.headers["location"] == "/auth/login"
    client.cookies.clear()
    assert client.get("/api/items").status_code == 401


def test_password_basic_header_and_throttling(client, monkeypatch):
    monkeypatch.setenv("APP_PASSWORD", "s3cret")
    basic = "Basic " + base64.b64encode(b"x:s3cret").decode()
    assert client.get("/api/items", headers={"Authorization": basic}).status_code == 200  # scripts
    for _ in range(auth.MAX_FAILS):
        _login_pw(client, "faux")
    r = _login_pw(client, "s3cret")  # même le bon mot de passe attend après 5 échecs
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
    assert client.get("/api/me").json() == {"auth": True, "user": "guillaume", "via": "oidc"}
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
    monkeypatch.setenv("OIDC_ALLOWED_USERS", "G@example.org")  # majuscules ignorées, email accepté
    assert _oidc_login(client, idp).headers["location"] == "/?q=x"

    client.cookies.clear()
    monkeypatch.delenv("OIDC_ALLOWED_USERS")
    monkeypatch.setenv("OIDC_ALLOWED_GROUPS", "postero")
    assert "aucun des groupes" in err(_oidc_login(client, idp))
    idp.userinfo = {"groups": ["admins", "Postero"]}  # groupes seulement dans userinfo
    assert _oidc_login(client, idp).headers["location"] == "/?q=x"


def test_cross_site_writes_refused(client, monkeypatch):
    monkeypatch.setenv("APP_PASSWORD", "s3cret")
    _login_pw(client, "s3cret")
    evil = {"Origin": "https://evil.example"}
    assert client.post("/api/scan", headers=evil).status_code == 403
    assert client.post("/auth/password", data={"password": "s3cret"}, headers=evil).status_code == 403
    assert client.get("/api/items", headers=evil).status_code == 200  # lecture : sans effet
    assert client.put("/api/settings", json={}, headers={"Origin": "http://testserver"}).status_code == 200
    monkeypatch.setenv("PUBLIC_URL", "https://postero.example.com")
    assert client.put("/api/settings", json={}, headers={"Origin": "https://postero.example.com"}).status_code == 200


# --- correctifs de l'audit de décembre 2026 ------------------------------------------------
def test_basic_header_is_throttled_too(client, monkeypatch):
    """SEC-03 : l'en-tête Basic compte les échecs comme le formulaire, et attend comme lui."""
    monkeypatch.setenv("APP_PASSWORD", "s3cret")
    bad = "Basic " + base64.b64encode(b"x:faux").decode()
    good = "Basic " + base64.b64encode(b"x:s3cret").decode()
    for _ in range(auth.MAX_FAILS):
        assert client.get("/api/items", headers={"Authorization": bad}).status_code == 401
    r = client.get("/api/items", headers={"Authorization": good})
    assert r.status_code == 429 and int(r.headers["retry-after"]) > 0
    _login_pw(client, "s3cret")
    assert "Trop d'essais" in client.get("/auth/methods").json()["error"]  # formulaire bloqué aussi


def test_failures_from_many_addresses_slow_everyone(monkeypatch):
    """SEC-04 : 50 échecs venus de 50 adresses bloquent aussi une nouvelle adresse ; la mémoire reste bornée."""
    monkeypatch.setenv("APP_PASSWORD", "s3cret")
    auth._fails.clear()
    auth._all_fails.clear()
    for i in range(auth.MAX_ALL_FAILS):
        assert auth.password_wait(f"10.0.0.{i}") == 0
        auth.password_ok(f"10.0.0.{i}", "faux")
    assert auth.password_wait("10.9.9.9") > 0
    auth._all_fails.clear()
    assert auth.password_wait("10.9.9.9") == 0
    monkeypatch.setattr(auth, "MAX_IPS", 20)
    for i in range(30):
        auth.password_ok(f"10.1.0.{i}", "faux")
    auth.password_wait("x")
    assert len(auth._fails) <= 20


def _cookie_data(cookie: str) -> dict:
    import json
    body = cookie.rpartition(".")[0]
    return json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))


def test_cookie_does_not_reveal_the_password(client, monkeypatch):
    """SEC-05 : l'empreinte du mot de passe dans le cookie dépend de la clé secrète."""
    monkeypatch.setenv("APP_PASSWORD", "s3cret")
    data = _cookie_data(_login_pw(client, "s3cret").cookies[auth.COOKIE])
    assert data["pw"] != hashlib.sha256(b"postero:s3cret").hexdigest()[:16]
    assert data["pw"] not in hashlib.sha256(b"s3cret").hexdigest()


def test_logout_revokes_the_cookie_and_all_devices(client, monkeypatch):
    """SEC-06 : un cookie copié ne sert plus après la déconnexion ; « tous les appareils » ferme les autres."""
    monkeypatch.setenv("APP_PASSWORD", "s3cret")
    stolen = _login_pw(client, "s3cret").cookies[auth.COOKIE]
    client.post("/auth/logout")
    client.cookies.set(auth.COOKIE, stolen)
    assert client.get("/api/items").status_code == 401
    phone = _login_pw(client, "s3cret").cookies[auth.COOKIE]
    client.cookies.clear()
    pc = _login_pw(client, "s3cret").cookies[auth.COOKIE]
    assert client.get("/api/items").status_code == 200
    assert client.post("/api/sessions/logout-all").json() == {"ok": True}
    for c in (phone, pc):
        client.cookies.set(auth.COOKIE, c)
        assert client.get("/api/items").status_code == 401
    client.cookies.clear()
    _login_pw(client, "s3cret")  # une nouvelle connexion marche
    assert client.get("/api/items").status_code == 200


def test_cookie_is_secure_behind_an_https_proxy(client, monkeypatch):
    """SEC-08 : derrière un reverse proxy HTTPS, le cookie est « Secure » même sans PUBLIC_URL."""
    monkeypatch.setenv("APP_PASSWORD", "s3cret")
    plain = client.post("/auth/password", data={"password": "s3cret"})
    assert "secure" not in plain.headers["set-cookie"].lower()
    tls = client.post("/auth/password", data={"password": "s3cret"}, headers={"X-Forwarded-Proto": "https"})
    assert "secure" in tls.headers["set-cookie"].lower()


def test_cross_site_without_origin_is_refused(client, monkeypatch):
    """SEC-11 : sans Origin, l'en-tête Sec-Fetch-Site du navigateur suffit à refuser ; un script passe."""
    monkeypatch.setenv("APP_PASSWORD", "s3cret")
    _login_pw(client, "s3cret")
    assert client.post("/api/scan", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert client.post("/api/scan", headers={"Sec-Fetch-Site": "same-site"}).status_code == 403
    assert client.post("/auth/logout", headers={"Sec-Fetch-Site": "same-origin"}).status_code == 303


def test_public_paths_cannot_be_reached_with_dot_dot(client, monkeypatch):
    """SEC-15 : « /static/icons/../app.js » n'ouvre pas l'application sans connexion."""
    monkeypatch.setenv("APP_PASSWORD", "s3cret")
    assert client.get("/static/icons/icon-192.png").status_code == 200
    for path in ("/static/icons/../app.js", "/static/icons/%2e%2e/app.js", "/auth/../static/app.js"):
        assert client.get(path).status_code in (303, 404), path


def test_login_message_cannot_be_forged_by_a_link(client, monkeypatch):
    """SEC-16 : le message affiché vient d'un cookie signé par Postero, lu une seule fois ; pas de l'adresse."""
    monkeypatch.setenv("APP_PASSWORD", "s3cret")
    client.get("/auth/login", params={"error": "Votre compte est bloqué, appelez le 01 23 45 67 89"})
    assert client.get("/auth/methods").json()["error"] == ""
    _login_pw(client, "faux")
    assert client.get("/auth/methods").json()["error"] == "Mot de passe incorrect"
    assert client.get("/auth/methods").json()["error"] == ""  # lu une fois
    client.cookies.set("postero_msg", "eyJtIjoiZmF1eCJ9.AAAA", path="/auth/")
    assert client.get("/auth/methods").json()["error"] == ""
