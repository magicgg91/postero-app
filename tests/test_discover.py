"""Page Rechercher : titres (TMDB ou Seerr), fiche de découverte, « Demander » par Seerr ; trackers par Prowlarr.
Sur la fausse pile de services (fake_stack.py)."""
import httpx

from app import config, db, deps, discover, journal
from tests.test_activity import stack  # noqa: F401 (fixture)


def test_titres_par_seerr_sans_cle_tmdb(stack, monkeypatch):  # noqa: F811
    client, s = stack
    monkeypatch.setattr(discover, "_library", lambda: {("tv", 93405): "77"})
    real = config.load
    monkeypatch.setattr(config, "load", lambda: {**real(), "tmdb_key": ""})  # une clé TMDB laissée par un autre test
    s.state["seerr"]["search"][0]["posterPath"] = "/sq.jpg"
    d = client.get("/api/discover/titles", params={"q": "squid game"}).json()
    assert d["source"] == "Seerr" and s.state["seerr"]["query"].startswith("query=squid%20game")
    assert [(r["kind"], r["tmdb"], r["state"], r["item"]) for r in d["items"]] == [
        ("tv", 93405, "in", "77"), ("movie", 974576, "requested", None)]  # la personne est écartée
    assert d["items"][0]["poster"] == "https://image.tmdb.org/t/p/w342/sq.jpg" and d["items"][0]["year"] == 2021
    assert client.get("/api/discover/titles", params={"q": "x"}).json()["items"] == []
    assert [r["kind"] for r in client.get("/api/discover/titles", params={"q": "squid", "kind": "movie"}).json()["items"]] == ["movie"]


def test_titres_par_tmdb(stack, monkeypatch):  # noqa: F811
    client, s = stack

    class Fake:
        def search(self, kind, q):
            return [{"id": 974576, "title": "Conclave", "release_date": "2024-10-25", "popularity": 50}] if kind == "movie" else [
                {"id": 1, "name": "Conclave (série)", "first_air_date": "2020-01-01", "popularity": 90}]

        def _get(self, path, **kw):
            return {"title": "Conclave", "overview": "Un conclave.", "genres": [{"name": "Drame"}], "vote_average": 7.24, "runtime": 120}

    monkeypatch.setattr(deps, "make_tmdb", lambda cfg=None: Fake())
    config.save({"tmdb_key": "k"})
    try:
        d = client.get("/api/discover/titles", params={"q": "conclave"}).json()
        assert d["source"] == "TMDB"
        assert [(r["tmdb"], r["state"]) for r in d["items"]] == [(1, ""), (974576, "requested")]  # plus connu d'abord ; demande Seerr en attente
        f = client.get("/api/discover/title/movie/974576").json()
        assert (f["title"], f["genres"], f["rating"], f["runtime"], f["server"]) == ("Conclave", ["Drame"], 7.2, 120, {})
    finally:
        config.forget(["tmdb_key"])


def test_deja_dans_radarr_ou_sonarr_n_est_plus_a_demander(stack, monkeypatch):  # noqa: F811
    """Retour du 28 décembre 2026 : « Demander » restait sur un titre déjà demandé. Un titre déjà dans Radarr ou Sonarr
    (demandé puis transmis, sans fichier encore) est « Demandé » ; un film d'une instance Sonarr reste une série."""
    client, s = stack

    class Fake:
        def search(self, kind, q):
            return [{"id": 55, "title": "Dune", "popularity": 9}] if kind == "movie" else [{"id": 1, "name": "Dune (série)", "popularity": 1}]

    monkeypatch.setattr(deps, "make_tmdb", lambda cfg=None: Fake())
    monkeypatch.setattr(discover, "_library", lambda: {})  # titres laissés par d'autres tests
    config.save({"tmdb_key": "k"})
    row = {"tvdb": None, "title": "x", "year": None, "tags": [], "size": 0, "path": "", "slug": ""}
    try:
        db.arr_replace("radarr", [{**row, "id": 7, "tmdb": 55}])
        db.arr_replace("sonarr-2", [{**row, "id": 8, "tmdb": 1}])
        d = client.get("/api/discover/titles", params={"q": "dune"}).json()
        assert [(r["kind"], r["tmdb"], r["state"]) for r in d["items"]] == [("movie", 55, "requested"), ("tv", 1, "requested")]
        db.arr_replace("sonarr-2", [])
        d = client.get("/api/discover/titles", params={"q": "dune"}).json()
        assert [(r["kind"], r["tmdb"], r["state"]) for r in d["items"]] == [("movie", 55, "requested"), ("tv", 1, "")]
    finally:
        db.arr_replace("radarr", [])
        config.forget(["tmdb_key"])


def test_fiche_et_demande_d_une_serie(stack):  # noqa: F811
    client, s = stack
    f = client.get("/api/discover/title/tv/93405").json()
    assert f["seasons"] == [{"n": 1, "episodes": 9, "state": "in"}, {"n": 2, "episodes": 7, "state": "requested"},
                            {"n": 3, "episodes": 6, "state": ""}]
    assert (f["state"], f["network"], f["genres"]) == ("partial", "Netflix", ["Drame"])
    assert f["server"] == {"name": "Sonarr", "profile": "HD-1080p", "folder": "/media/series"}
    r = client.post("/api/discover/request", json={"kind": "tv", "tmdb": 93405, "seasons": [3], "title": "Squid Game"})
    assert r.json()["ok"] and s.state["seerr"]["asked"][-1] == {"mediaType": "tv", "mediaId": 93405, "seasons": [3]}
    client.post("/api/discover/request", json={"kind": "tv", "tmdb": 93405})
    assert s.state["seerr"]["asked"][-1]["seasons"] == "all"
    client.post("/api/discover/request", json={"kind": "movie", "tmdb": 974576, "seasons": [1]})
    assert s.state["seerr"]["asked"][-1] == {"mediaType": "movie", "mediaId": 974576}
    asks = [e for e in journal.feed(1) if e["kind"] == "activity" and e["action"] == "ask"]
    assert asks and asks[-1]["detail"]["title"] in ("Squid Game", "")
    assert client.post("/api/discover/request", json={"kind": "book", "tmdb": 1}).status_code == 422


def test_sans_seerr_ni_prowlarr(stack):  # noqa: F811
    client, s = stack
    config.forget(["seerr_url", "prowlarr_url"])
    r = client.get("/api/discover/titles", params={"q": "dune"})
    assert r.status_code == 400 and "Seerr" in r.json()["detail"]
    r = client.get("/api/discover/trackers", params={"q": "dune"})
    assert r.status_code == 400 and "Prowlarr" in r.json()["detail"]


def test_trackers_par_prowlarr(stack):  # noqa: F811
    client, s = stack
    d = client.get("/api/discover/trackers", params={"q": "squid game s02", "kind": "tv", "indexer": 2}).json()
    p = s.state["prowlarr"]
    assert ("categories", "5000") in p["searched_multi"] and ("indexerIds", "2") in p["searched_multi"]
    assert p["searched"][-1]["query"] == "squid game s02" and p["searched"][-1]["type"] == "search"
    assert [r["guid"] for r in d["items"]] == ["p-2", "p-1"]  # le plus de sources d'abord ; sans guid écartée
    assert (d["total"], d["indexers"], d["client"]) == (2, 2, "Transmission")
    one = d["items"][1]
    assert (one["category"], one["age"], one["seeders"], one["leechers"], one["indexer"]) == ("Séries HD", 12, 50, 3, "Tracker A")
    assert d["items"][0]["category"] == "Séries UHD" and d["items"][0]["age"] > 300
    client.get("/api/discover/trackers", params={"q": "dune"})
    assert [v for k, v in p["searched_multi"] if k == "categories"] == ["2000", "5000"]
    r = client.post("/api/discover/trackers/grab", json={"guid": "p-1", "indexer_id": 1, "title": "Squid.Game.S02"})
    assert r.json()["ok"] and p["grabbed"] == [{"guid": "p-1", "indexerId": 1}]


def test_demande_refusee_par_seerr_au_journal(stack):  # noqa: F811
    """Retour du 26 décembre 2026 : l'erreur s'affichait, rien au Journal. Le service, le code, son message et le titre."""
    client, _ = stack
    r = client.post("/api/discover/request", json={"kind": "movie", "tmdb": 409, "title": "28 ans plus tard III"})
    assert r.status_code == 502
    assert r.json()["detail"] == "Seerr a répondu 409 : Request for this media already exists."
    e = next(e for e in journal.feed(1) if e["kind"] == "activity" and e["action"] == "failed")
    assert {k: e["detail"][k] for k in ("service", "code", "message", "what", "route")} == {
        "service": "Seerr", "code": 409, "message": "Request for this media already exists.", "what": "28 ans plus tard III",
        "route": "/api/discover/request"}
    assert not any(a["action"] == "ask" and a["detail"].get("tmdb") == 409 for a in journal.feed(1))


def test_message_d_un_service_sans_cle_ni_balise():
    from app import failures
    cfg = {"seerr_key": "secret-1234", "seerr_url": "http://nas.lan:5055", "radarr_url": "http://nas.lan:7878"}
    resp = httpx.Response(400, text="<p>bad key secret-1234</p>", headers={"content-type": "text/plain"})
    assert failures.message(resp, cfg) == "bad key …"
    # même machine, ports différents : le bon service
    assert failures.service_name("http://nas.lan:5055/api/v1/request", cfg) == "Seerr"
    assert failures.service_name("http://nas.lan:7878/api/v3/movie", cfg) == "Radarr"
    assert failures.service_name("http://autre.lan/x", cfg) == "autre.lan"


def test_mediatheque_de_destination(stack):  # noqa: F811
    """Carte du 28 décembre 2026 : les dossiers de Sonarr vus par Seerr, nommés d'après les médiathèques ; la demande
    part dans le dossier choisi ; un dossier inconnu est refusé."""
    client, s = stack
    discover._DEST.clear()
    db.meta_set("library_paths", {"Séries": ["/data/series"], "Dessins animés": ["/data/seriesenfants"]})
    d = client.get("/api/discover/destinations", params={"kind": "tv"}).json()["items"]
    assert [(x["label"], x["folder"], x["default"]) for x in d] == [
        ("Séries", "/media/series", True), ("Dessins animés", "/media/Séries enfants", False)]
    assert client.get("/api/discover/destinations", params={"kind": "movie"}).json()["items"] == []  # pas de Radarr dans Seerr
    r = client.post("/api/discover/request", json={"kind": "tv", "tmdb": 93405, "seasons": [3], "server": 0, "folder": "/media/Séries enfants"})
    assert r.json()["ok"] and s.state["seerr"]["asked"][-1] == {
        "mediaType": "tv", "mediaId": 93405, "seasons": [3], "serverId": 0, "rootFolder": "/media/Séries enfants"}
    r = client.post("/api/discover/request", json={"kind": "tv", "tmdb": 93405, "server": 0, "folder": "/ailleurs"})
    assert r.status_code == 400
    discover._DEST.clear()


def test_profil_de_qualite_au_choix(stack):  # noqa: F811
    """Carte du 28 décembre 2026 : les profils du Sonarr choisi, celui de Seerr par défaut ; la demande part avec le
    profil choisi (profileId) ; un profil d'un autre service est refusé."""
    client, s = stack
    discover._DEST.clear()
    s.state["seerr"]["servers"]["sonarr"][0]["activeProfileId"] = 4
    s.state["seerr"]["profiles"] = {"sonarr/0": [{"id": 4, "name": "HD-1080p"}, {"id": 7, "name": "Ultra-HD"}]}
    try:
        d = client.get("/api/discover/destinations", params={"kind": "tv"}).json()["items"]
        assert [(x["profile"], [p["name"] for p in x["profiles"]]) for x in d] == [(4, ["HD-1080p", "Ultra-HD"])] * 2
        r = client.post("/api/discover/request", json={"kind": "tv", "tmdb": 93405, "server": 0, "folder": "/media/series", "profile": 7})
        assert r.json()["ok"] and s.state["seerr"]["asked"][-1] == {
            "mediaType": "tv", "mediaId": 93405, "seasons": "all", "serverId": 0, "rootFolder": "/media/series", "profileId": 7}
        ask = next(e for e in journal.feed(1) if e["kind"] == "activity" and e["action"] == "ask")
        assert ask["detail"]["profile"] == 7
        r = client.post("/api/discover/request", json={"kind": "tv", "tmdb": 93405, "server": 0, "profile": 99})
        assert r.status_code == 400 and r.json()["detail"] == "Profil inconnu"
        # profils illisibles : celui de Seerr seul, la question ne se pose pas
        s.state["seerr"]["profiles"] = {}
        discover._DEST.clear()
        d = client.get("/api/discover/destinations", params={"kind": "tv"}).json()["items"]
        assert d[0]["profiles"] == [{"id": 4, "name": "HD-1080p"}]
    finally:
        s.state["seerr"]["servers"]["sonarr"][0].pop("activeProfileId", None)
        s.state["seerr"].pop("profiles", None)
        discover._DEST.clear()
