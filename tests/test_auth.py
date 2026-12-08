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
    assert client.get("/auth/methods").json() == {"enabled": True, "password": True, "oidc": False, "oidc_name": "SSO"}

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
    assert "Trop+d%27essais" in r.headers["location"] and auth.COOKIE not in r.cookies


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
    assert message in parse_qs(urlparse(r.headers["location"]).query)["error"][0]
    assert auth.COOKIE not in r.cookies
    assert client.get("/api/items").status_code == 401


def test_oidc_allowed_users_and_groups(client, idp, monkeypatch):
    monkeypatch.setenv("OIDC_ALLOWED_USERS", "quelquun")
    err = lambda r: parse_qs(urlparse(r.headers["location"]).query).get("error", [""])[0]  # noqa: E731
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
