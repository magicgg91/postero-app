"""Import → Médiathèque (carte du 27 décembre 2026) : un titre importé par Radarr ou Sonarr et absent du serveur est
signalé au serveur, cherché à 2, 5, 15 et 60 minutes et ajouté sans scan complet ; fiche minimale et Santé."""
import datetime as dt
import time

from app import activity, arrivals, config, db, deps, servers
from tests.test_activity import stack  # noqa: F401 (fixture)


class Srv:
    """Faux serveur principal : derniers ajouts, saisons, dossiers signalés."""

    def __init__(self):
        self.recent_items, self.notified, self.calls = [], [], 0

    def recent(self, kind, n=100):
        self.calls += 1
        return [(it, "Films" if it["Type"] == "Movie" else "Séries") for it in self.recent_items if it["Type"] == kind]

    def seasons(self, sid):
        return [{"Id": "s" + sid, "Type": "Season", "Name": "Saison 1", "SeriesId": sid, "IndexNumber": 1, "Path": "/series/x/S1"}]

    def notify_path(self, path):
        self.notified.append(path)

    def ping(self):
        return {"Version": "4.10"}


HEAT = {"Id": "heat1", "Type": "Movie", "Name": "Heat", "ProductionYear": 1995, "Path": "/films/Heat/Heat.mkv",
        "ProviderIds": {"Tmdb": "949"}}


def _setup(monkeypatch, srv):
    real = config.load
    monkeypatch.setattr(config, "load", lambda: {**real(), "tmdb_key": ""})  # une clé TMDB laissée par un autre test : jamais TMDB
    monkeypatch.setattr(deps, "make_emby", lambda cfg=None: srv)
    monkeypatch.setattr(deps, "make_server", lambda sid, cfg=None: srv)
    monkeypatch.setattr(servers, "extras", lambda: [])
    db.meta_set("arrivals", {})
    with db.conn() as c:
        c.execute("DELETE FROM items WHERE id IN ('heat1', 'bear1', 'sbear1')")


def test_import_suivi_jusqu_a_la_mediatheque(stack, monkeypatch):  # noqa: F811
    client, s = stack
    srv = Srv()
    _setup(monkeypatch, srv)
    now = time.time()
    s.state["radarr"]["history"][0]["date"] = dt.datetime.fromtimestamp(now - 30, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    db.arr_replace("radarr", [{"id": 9, "tmdb": 949, "tvdb": None, "title": "Heat", "year": 1995, "tags": [], "size": 0,
                               "path": "/films/Heat", "slug": ""}])
    db.meta_set("arr_journal", {})
    try:
        activity.journal_sync(now=now)
        a = db.meta_get("arrivals")["radarr:9"]
        assert (a["title"], a["tmdb"], a["path"], a["tries"]) == ("Heat", 949, "/films/Heat", 0)
        assert srv.notified == ["/films/Heat"]  # le serveur est prévenu du dossier importé, une fois
        activity.journal_sync(now=now)
        assert srv.notified == ["/films/Heat"]
        assert arrivals.check(now + 60) == [] and srv.calls == 0  # rien avant 2 minutes
        assert arrivals.check(now + 130) == [] and srv.calls == 1  # pas encore sur le serveur
        assert db.meta_get("arrivals")["radarr:9"]["tries"] == 1
        assert arrivals.check(now + 200) == [] and srv.calls == 1  # prochain essai à 5 minutes
        srv.recent_items = [HEAT]
        assert arrivals.check(now + 310) == ["Heat"]
        it = db.get_item("heat1")
        assert (it["name"], it["tmdb"], it["library"], it["type"]) == ("Heat", 949, "Films", "Movie")
        assert db.meta_get("arrivals") == {}
    finally:
        db.arr_replace("radarr", [])
        with db.conn() as c:
            c.execute("DELETE FROM items WHERE id='heat1'")


def test_serie_retrouvee_par_son_dossier_avec_ses_saisons(stack, monkeypatch):  # noqa: F811
    srv = Srv()
    _setup(monkeypatch, srv)
    srv.recent_items = [{"Id": "bear1", "Type": "Series", "Name": "The Bear", "Path": "/series/The Bear", "ProviderIds": {}}]
    t0 = time.time() - 200
    arrivals.note("sonarr", "series", 12, "The Bear - 3x10", tvdb=400000, at=t0)
    # sans dossier connu (ni synchronisation ni fiche chez Sonarr), seul le numéro TVDB rapproche : absent du serveur
    assert db.meta_get("arrivals")["sonarr:12"]["path"] == "" and arrivals.check(t0 + 130) == [] and db.get_item("bear1") is None
    a = db.meta_get("arrivals")["sonarr:12"]
    a["path"] = "/series/The Bear"
    db.meta_set("arrivals", {"sonarr:12": a})
    assert arrivals.check(t0 + 310) == ["The Bear - 3x10"]
    assert db.get_item("bear1")["type"] == "Series" and db.get_item("sbear1")["parent_id"] == "bear1"
    with db.conn() as c:
        c.execute("DELETE FROM items WHERE id IN ('bear1', 'sbear1')")


def test_sante_apres_une_heure_et_oubli_apres_une_semaine(stack, monkeypatch):  # noqa: F811
    client, s = stack
    srv = Srv()
    _setup(monkeypatch, srv)
    t0 = time.time() - 3700
    db.meta_set("arrivals", {"radarr:9": {"instance": "radarr", "kind": "movie", "arr_id": 9, "title": "Heat", "tmdb": 949, "tvdb": None,
                                          "path": "/films/Heat", "at": t0, "tries": 4}})
    alerts = client.get("/api/activity/health").json()["alerts"]
    late = [x for x in alerts if x["source"] == "Heat"]
    assert len(late) == 1 and "plus d'une heure" in late[0]["message"] and late[0]["arr_id"] == 9
    assert arrivals.late(t0 + 600) == []
    arrivals.check(t0 + 8 * 86400)
    assert db.meta_get("arrivals") == {}


def test_fiche_minimale_cherche_le_titre_et_dit_telecharge(stack, monkeypatch):  # noqa: F811
    client, s = stack
    srv = Srv()
    _setup(monkeypatch, srv)
    f = client.get("/api/activity/title", params={"instance": "radarr", "arr_id": 2}).json()  # Alien : fichier là
    assert f["item"] is None and f["files"] == 1 and srv.calls == 1
    srv.recent_items = [{"Id": "alien1", "Type": "Movie", "Name": "Alien: Romulus", "Path": "/films/Alien/a.mkv", "ProviderIds": {"Tmdb": "945961"}}]
    try:
        f = client.get("/api/activity/title", params={"instance": "radarr", "arr_id": 2}).json()
        assert f["item"] == "alien1"  # arrivé : la fiche complète s'ouvre
        f = client.get("/api/activity/title", params={"instance": "radarr", "arr_id": 1}).json()  # Dune : pas de fichier
        assert f["files"] == 0 and srv.calls == 2
    finally:
        with db.conn() as c:
            c.execute("DELETE FROM items WHERE id='alien1'")


def test_clients_emby_et_plex():
    """Derniers ajouts avec leur médiathèque (d'après le dossier) ; dossier importé signalé au serveur."""
    import json

    import httpx

    from app.emby import Emby
    from app.plex import Plex
    seen = []

    def emby(req):
        seen.append((req.method, req.url.path, dict(req.url.params), req.content))
        if req.url.path == "/emby/Library/VirtualFolders":
            return httpx.Response(200, json=[{"Name": "Films", "ItemId": "1", "Locations": ["/media/films"]},
                                             {"Name": "Films 4K", "ItemId": "2", "Locations": ["/media/films/4k"]}])
        if req.url.path == "/emby/Items":
            return httpx.Response(200, json={"Items": [{"Id": "a", "Type": "Movie", "Path": "/media/films/4k/Heat/Heat.mkv"},
                                                       {"Id": "b", "Type": "Movie", "Path": "/media/films/Drive/Drive.mkv"},
                                                       {"Id": "c", "Type": "Movie", "Path": "/ailleurs/x.mkv"}]})
        return httpx.Response(204)

    e = Emby("http://emby:8096", "k", transport=httpx.MockTransport(emby))
    assert [(it["Id"], lib) for it, lib in e.recent("Movie", 5)] == [("a", "Films 4K"), ("b", "Films"), ("c", "")]
    q = next(p for m, path, p, _ in seen if path == "/emby/Items")
    assert (q["SortBy"], q["SortOrder"], q["Limit"], q["IncludeItemTypes"]) == ("DateCreated", "Descending", "5", "Movie")
    e.notify_path("/media/films/Heat")
    m, path, _, body = seen[-1]
    assert (m, path, json.loads(body)) == ("POST", "/emby/Library/Media/Updated", {"Updates": [{"Path": "/media/films/Heat", "UpdateType": "Created"}]})

    pseen = []

    def plex(req):
        pseen.append((req.url.path, dict(req.url.params)))
        if req.url.path == "/library/sections":
            return httpx.Response(200, json={"MediaContainer": {"Directory": [
                {"key": "1", "title": "Films", "type": "movie", "Location": [{"path": "/data/films"}]},
                {"key": "2", "title": "Séries", "type": "show", "Location": [{"path": "/data/series"}]}]}})
        if req.url.path == "/library/sections/1/all":
            return httpx.Response(200, json={"MediaContainer": {"Metadata": [{"ratingKey": 7, "title": "Heat", "Guid": [{"id": "tmdb://949"}]}]}})
        return httpx.Response(200, json={"MediaContainer": {}})

    p = Plex("http://plex:32400", "t", transport=httpx.MockTransport(plex))
    got = p.recent("Movie", 10)
    assert [(it["Id"], it["ProviderIds"], lib) for it, lib in got] == [("7", {"Tmdb": "949"}, "Films")]
    assert dict(pseen[-1][1])["sort"] == "addedAt:desc"
    p.notify_path("/data/series/The Bear")
    assert pseen[-1] == ("/library/sections/2/refresh", {"path": "/data/series/The Bear"})
