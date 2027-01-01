import os
import tempfile

import pytest

_tmp = tempfile.mkdtemp(prefix="postero-")
os.environ["DATA_DIR"] = os.path.join(_tmp, "data")
os.environ["IMPORT_DIR"] = os.path.join(_tmp, "import")
for _k in ("APP_PASSWORD", "LOCAL_AUTH", "OIDC_ISSUER", "OIDC_CLIENT_ID"):
    os.environ.pop(_k, None)

try:
    from app import auth as _auth
    _REAL_READ = _auth.read_session
except ImportError:  # dépendances de l'application absentes : seuls les tests sans elle tournent
    _auth = None

TEST_SESSION = {"u": "test", "via": "local", "sid": "test"}


@pytest.fixture(autouse=True)
def _signed_in(request, monkeypatch):
    """Il n'y a plus d'interface sans connexion : les tests de l'API ont une session d'office. Les tests de la
    connexion elle-même (marque real_auth) gardent le vrai contrôle ; la fixture anonymous le rend en cours de test."""
    if _auth is None or request.node.get_closest_marker("real_auth"):
        return
    monkeypatch.setattr(_auth, "read_session", lambda token: _REAL_READ(token) or dict(TEST_SESSION))


@pytest.fixture(autouse=True)
def _no_move_watch(request, monkeypatch):
    """Le guet de la fin d'un déplacement tourne en arrière-plan (20 s entre deux relectures, 6 h au plus) : lancé par un
    test, il survivait et écrivait au Journal pendant un autre (« database is locked »). Il ne part que dans les tests
    qui le demandent (marque move_watch) et s'y termine."""
    if request.node.get_closest_marker("move_watch"):
        return
    try:
        from app import activity
    except ImportError:
        return
    monkeypatch.setattr(activity, "_watch_move", lambda *a, **k: None)


@pytest.fixture()
def anonymous(monkeypatch):
    monkeypatch.setattr(_auth, "read_session", _REAL_READ)
