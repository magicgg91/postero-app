"""Modules sensibles peu couverts (audit CI-05 du 27 décembre 2026) : réinitialisation du mot de passe en terminal,
serveurs multimédia ajoutés, erreurs des clients SABnzbd et NZBGet."""
import httpx
import pytest

from app import auth, config, db, nzbget, reset_password, sabnzbd, servers
from app.errors import UserError

PW = "un mot de passe assez long"


@pytest.fixture()
def fresh():
    db.init()
    with db.conn() as c:
        c.execute("DELETE FROM connections")
    db.meta_set("account", None)
    db.meta_set("server_scans", None)
    config.save({"emby_url": "", "emby_key": "", "server_kind": "emby"})
    yield


def test_reset_password_in_a_terminal(fresh, monkeypatch, capsys):
    """Avec un terminal : mot de passe demandé deux fois, redemandé s'il est trop court ou s'il ne correspond pas."""
    auth.create_account("guillaume", PW, PW)
    answers = iter(["court", "court", "nouveau mot de passe 1", "autre chose encore", "nouveau mot de passe 1",
                    "nouveau mot de passe 1"])
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("getpass.getpass", lambda prompt="": next(answers))
    assert reset_password.main() == 0
    out = capsys.readouterr().out
    assert "guillaume" in out and "Toutes les sessions sont fermées" in out
    assert "nouveau mot de passe 1" not in out  # jamais affiché quand on l'a tapé
    assert out.count("\n") >= 4  # deux refus expliqués avant le bon
    stored = auth.account()["hash"]
    assert auth.check_password("nouveau mot de passe 1", stored) and not auth.check_password(PW, stored)


def test_servers_add_update_remove(fresh):
    """Le premier serveur devient le principal ; les suivants sont numérotés, nommés sans doublon, modifiables."""
    with pytest.raises(UserError):
        servers.add("inconnu", "", "http://x", "k")
    with pytest.raises(UserError):
        servers.add("emby", "", "", "k")
    assert servers.add("emby", "", "http://emby:8096", "k1") == servers.PRIMARY
    assert servers.add("jellyfin", "", "http://jf:8096", "k2") == "server-2"
    assert servers.add("jellyfin", "", "http://jf2:8096", "k3") == "server-3"
    names = [s["name"] for s in [servers.primary(), *servers.extras()]]
    assert names[0] == "Emby" and names[1:] == ["Jellyfin", "Jellyfin 2"]
    with pytest.raises(UserError):
        servers.add("emby", "jellyfin", "http://e2:8096", "k")  # nom pris, sans distinction de casse
    assert servers.name_of("server-2") == "Jellyfin" and servers.kind_of("server-2") == "jellyfin"
    assert servers.name_of("server-9") == "server-9" and servers.kind_of("server-9") == "emby"

    cur = servers.update("server-2", name="Salon", key="")
    assert cur["name"] == "Salon" and cur["key"] == "k2"  # clé vide : l'enregistrée est gardée
    with pytest.raises(UserError):
        servers.update("server-2", url="ftp://x")
    with pytest.raises(UserError):
        servers.update("emby", name="x")  # le principal se règle ailleurs
    with pytest.raises(UserError):
        servers.update("server-9", name="x")

    db.meta_set("server_scans", {"server-3": 1, "server-2": 2})
    assert servers.remove("server-3")["id"] == "server-3"
    assert db.meta_get("server_scans") == {"server-2": 2}
    with pytest.raises(UserError):
        servers.remove("server-3")
    assert servers.split("server-2_abc") == ("server-2", "abc") and servers.split("123") == ("emby", "123")
    assert servers.item_id("server-2", "abc") == "server-2_abc" and servers.item_id("emby", "1") == "1"


def _sab(handler):
    return sabnzbd.SABnzbd("http://sab:8080", "cle", transport=httpx.MockTransport(handler))


@pytest.mark.parametrize("resp, msg", [
    (httpx.Response(302, headers={"location": "http://ailleurs/"}), "autre page"),
    (httpx.Response(401), "refusée"),
    (httpx.Response(404), "ne répond pas comme une API"),
    (httpx.Response(200, text="<html>"), "ne répond pas comme une API"),
    (httpx.Response(200, json={"status": False, "error": "API Key Incorrect"}), "refusée"),
    (httpx.Response(200, json={"status": False, "error": "disque plein"}), "disque plein"),
    (httpx.Response(200, json={"status": False}), "a refusé"),
])
def test_sabnzbd_errors(resp, msg):
    with pytest.raises(UserError, match=msg):
        _sab(lambda req: resp).ping()


def test_sabnzbd_setup_and_parsing():
    with pytest.raises(UserError):
        sabnzbd.SABnzbd("", "k")
    with pytest.raises(UserError):
        sabnzbd.SABnzbd("sab:8080", "k")
    with pytest.raises(UserError):
        sabnzbd.SABnzbd("http://sab:8080", "")
    assert sabnzbd.SABnzbd("http://sab:8080/api/", "k").url == "http://sab:8080/api"
    assert sabnzbd._secs("0:12:34") == 754 and sabnzbd._secs("1:00:00:01") == 86401
    assert sabnzbd._secs("x:1") == -1 and sabnzbd._secs("1:2:3:4:5") == -1
    assert sabnzbd._mb("1.5") == 1572864 and sabnzbd._mb("?") == 0 and sabnzbd._mb(None) == 0


def test_nzbget_setup_and_errors():
    with pytest.raises(UserError):
        nzbget.NZBGet("", "u", "p")
    with pytest.raises(UserError):
        nzbget.NZBGet("nzb:6789", "u", "p")
    assert nzbget.NZBGet("http://nzb:6789/jsonrpc/").url == "http://nzb:6789/jsonrpc"
    for resp, msg in [(httpx.Response(401), "refusé"), (httpx.Response(302, headers={"location": "/x"}), "autre page"),
                      (httpx.Response(404), "ne répond pas"), (httpx.Response(200, text="<html>"), "ne répond pas"),
                      (httpx.Response(200, json={"error": {"message": "accès refusé"}}), "accès refusé"),
                      (httpx.Response(200, json={"error": "boum"}), "boum")]:
        c = nzbget.NZBGet("http://nzb:6789", "u", "p", transport=httpx.MockTransport(lambda req, r=resp: r))
        with pytest.raises(UserError, match=msg):
            c.ping()


def test_plateformes_du_pays_et_plateformes_ajoutees(fresh):
    """Carte du 28 décembre 2026 : toutes les plateformes que TMDB connaît pour un pays, les 7 de départ sous leur clé ;
    une plateforme ajoutée est gardée avec son nom et reconnue dans les offres ; une source en panne passe à la suivante."""
    from app import streaming

    class Down:
        def provider_list(self, country):
            raise httpx.ConnectError("panne")

    class Fake:
        asked: list = []

        def provider_list(self, country):
            self.asked.append(country)
            return [{"id": 8, "name": "Netflix", "prio": 1}, {"id": 1796, "name": "Netflix basic with Ads", "prio": 2},
                    {"id": 283, "name": "Crunchyroll", "prio": 5, "logo": "/c.png"}, {"id": 0, "name": "Sans numéro"}]

    with db.conn() as c:
        c.execute("DELETE FROM streaming_cache")
    d = streaming.catalog([("TMDB", Down()), ("Seerr", Fake())], "BE")
    keys = [x["key"] for x in d["items"]]
    assert d["read"] and d["source"] == "Seerr" and keys[:2] == ["netflix", "p283"] and keys.count("netflix") == 1
    assert set(streaming.PLATFORMS) <= set(keys) and Fake.asked == ["BE"]
    assert streaming.catalog([("Seerr", Fake())], "BE")["source"] == "" and Fake.asked == ["BE"]  # gardée 7 jours
    cfg = config.save({"streaming_extra": {"p283": "  Crunchyroll ", "x9": "Pirate", "p1": ""},
                       "streaming_tags": {"p283": "Crunchy Roll", "netflix": "netflix", "inconnu": "x"}})
    assert cfg["streaming_extra"] == {"p283": "Crunchyroll"}
    assert cfg["streaming_tags"] == {"p283": "crunchy-roll", "netflix": "netflix"}
    plats = streaming.platforms(cfg)
    assert list(plats)[:7] == list(streaming.PLATFORMS) and plats["p283"][0] == "Crunchyroll"
    assert streaming.platforms_of(["Crunchyroll Amazon Channel", "Crunchyrolls", "Netflix"], plats) == {"p283", "netflix"}
    config.save({"streaming_extra": {}, "streaming_tags": {}})
