"""Page Rechercher : titres (TMDB ou Seerr), fiche de découverte, « Demander » par Seerr ; trackers par Prowlarr.
Sur la fausse pile de services (fake_stack.py)."""
from app import config, deps, discover, journal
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
