"""Activité (reprise d'arr-mcp) : file, historique, partage, calendrier, manquants, demandes, santé, liste noire,
indexeurs, ajout, sorties, suivi, diagnostic, import manuel ; sur la fausse pile de services (fake_stack.py)."""
import datetime as dt
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from app import activity, arr, config, conns, db, deps, journal, main, transmission
from tests.fake_stack import KEY, Stack


@pytest.fixture()
def stack(monkeypatch):
    s = Stack()
    t = s.transport()

    def make_arr(kind, cfg=None):
        cfg = cfg or config.load()
        i = conns.get(kind, cfg)
        return arr.Arr(i["kind"], i["url"], i["key"], transport=t, name=i["name"])

    monkeypatch.setattr(deps, "make_arr", make_arr)
    activity._MISS.clear()
    monkeypatch.setattr(deps, "make_seerr", lambda cfg=None: arr.Seerr((cfg or config.load())["seerr_url"], KEY, transport=t))
    monkeypatch.setattr(deps, "make_prowlarr", lambda cfg=None: arr.Prowlarr((cfg or config.load())["prowlarr_url"], KEY, transport=t))
    monkeypatch.setattr(deps, "make_transmission", lambda cfg=None: transmission.Transmission(
        (cfg or config.load())["transmission_url"], "u", "p", transport=t))
    with TestClient(main.app) as client:
        config.save({"radarr_url": "http://radarr:7878", "radarr_key": KEY, "sonarr_url": "http://sonarr:8989", "sonarr_key": KEY,
                     "seerr_url": "http://seerr:5055", "seerr_key": KEY, "prowlarr_url": "http://prowlarr:9696",
                     "prowlarr_key": KEY, "transmission_url": "http://transmission:9091", "transmission_user": "u",
                     "transmission_password": "p"})
        yield client, s
        config.forget(["radarr_url", "radarr_key", "sonarr_url", "sonarr_key", "seerr_url", "seerr_key", "prowlarr_url",
                       "prowlarr_key", "transmission_url", "transmission_user", "transmission_password"])


def test_file_reunit_arr_et_transmission(stack):
    client, s = stack
    d = client.get("/api/activity/queue").json()
    assert d["degraded"] == [] and d["clients"] == [{"id": "transmission", "name": "Transmission", "dir": "/downloads", "free": 243 << 30}]
    by = {i["title"]: i for i in d["items"]}
    assert list(by)[0] == "Andor S02E03"  # import bloqué en tête
    andor = by["Andor S02E03"]
    assert andor["state"] == "blocked" and andor["messages"] == ["épisode non reconnu"] and andor["by"] == "Sonarr"
    dune = by["Dune : Deuxième partie"]
    assert (dune["state"], dune["progress"], dune["rate"], dune["eta"], dune["quality"]) == ("downloading", 0.72, 42 << 20, 480, "WEBDL-2160p")
    assert by["Severance S02E05"]["state"] == "downloading"
    assert (dune["media"], dune["poster"], by["Severance S02E05"]["media"], by["Heat (1995)"]["media"]) == (
        "movie", "/api/activity/poster/radarr/1", "series", "movie")
    assert activity._secs("1.02:03:04") == 93784 and activity._secs("00:21:00") == 1260 and activity._secs("") is None
    alien = by["Alien Romulus (2024)"]  # importé, encore en partage : seul Transmission le suit
    assert (alien["state"], alien["ratio"], alien["tracked"], alien["by"]) == ("seeding", 0.4, False, "Transmission")
    assert by["Heat (1995)"]["state"] == "done"
    # Pause d'un téléchargement, puis de tout ; reprise
    assert client.post("/api/activity/queue/pause", json={"id": dune["id"]}).json()["ok"]
    assert s.state["rpc"][-1] == ("torrent-stop", {"ids": ["aaaa1111"]})
    client.post("/api/activity/queue/pause", json={})
    assert s.state["rpc"][-1] == ("torrent-stop", {})
    client.post("/api/activity/queue/pause", json={"resume": True})
    assert s.state["rpc"][-1] == ("torrent-start", {})
    # Retrait : par Sonarr (liste noire : une autre sortie est cherchée) ; torrent seul : par Transmission, fichiers compris
    client.post("/api/activity/queue/remove", json={"id": andor["id"], "blocklist": True})
    assert s.state["queue_removed"][-1] == ("sonarr", 602, {"removeFromClient": "true", "blocklist": "true", "skipRedownload": "false"})
    client.post("/api/activity/queue/remove", json={"id": alien["id"]})
    assert s.state["rpc"][-1] == ("torrent-remove", {"ids": ["dddd4444"], "delete-local-data": True})
    assert client.post("/api/activity/queue/remove", json={"id": "radarr:999"}).status_code == 400
    acts = [e["action"] for e in journal.feed(1) if e["kind"] == "activity"]
    assert acts[:2] == ["remove", "remove"] and "pause" in acts


def test_forcer_un_telechargement_temporise(stack):
    """Temporisé par Radarr (profil de délai) : « Forcer » l'envoie au client sans attendre ; le Journal ouvre la fiche
    de ce que la File a touché (retour du 27 décembre 2026 : « repris » ne s'ouvrait pas)."""
    client, s = stack
    s.state["radarr"]["queue"].append({"id": 7001, "movieId": 4, "title": "Ebenezer.2026.MULTi.1080p.WEB.H265-SUPPLY", "size": 3 << 30,
                                       "sizeleft": 3 << 30, "timeleft": "", "status": "delay", "statusMessages": [],
                                       "downloadClient": "", "downloadId": "", "protocol": "torrent",
                                       "added": "2026-12-28T10:00:00Z"})
    by = {i["title"]: i for i in client.get("/api/activity/queue").json()["items"]}
    eb = next(i for i in by.values() if i["id"] == "radarr:7001")
    assert eb["delayed"] and eb["state"] == "queued" and not by["Dune : Deuxième partie"]["delayed"]
    # Date d'ajout (retour du 29 décembre 2026) : celle du client s'il a le téléchargement, sinon celle de Radarr
    assert eb["added"] == 1798452000 and by["Heat (1995)"]["added"] in (None, *[t.get("addedDate") for t in s.state["transmission"]["torrents"]])
    assert client.post("/api/activity/queue/force", json={"id": by["Dune : Deuxième partie"]["id"]}).status_code == 400
    assert client.post("/api/activity/queue/force", json={"id": eb["id"]}).json()["ok"]
    assert s.state["queue_grabbed"] == [("radarr", 7001)]
    client.post("/api/activity/queue/pause", json={"id": by["Dune : Deuxième partie"]["id"], "resume": True})
    feed = {}
    for e in journal.feed(1):  # la plus récente d'abord
        if e["kind"] == "activity":
            feed.setdefault(e["action"], e["detail"])
    assert feed["force"]["instance"] == "radarr" and feed["force"]["arr_id"] == 4
    assert feed["resume"]["instance"] == "radarr" and feed["resume"]["arr_id"] == 1


def test_nettoyer_aperçu_puis_retrait(stack):
    client, s = stack
    s.state["transmission"]["torrents"][1]["error"], s.state["transmission"]["torrents"][1]["errorString"] = 3, "disque plein"
    plan = client.get("/api/activity/queue/clean").json()["items"]
    assert {(p["title"], p["state"]) for p in plan} == {("Severance S02E05", "failed"), ("Heat (1995)", "done")}
    r = client.post("/api/activity/queue/clean").json()
    assert sorted(r["removed"]) == ["Heat (1995)", "Severance S02E05"] and r["errors"] == []
    assert ("sonarr", 601, {"removeFromClient": "true", "blocklist": "true", "skipRedownload": "false"}) in s.state["queue_removed"]


def test_service_en_panne_nomme(stack, monkeypatch):
    client, s = stack
    real = s.handle

    def down(req):
        if req.url.host == "sonarr":
            raise httpx.ConnectError("down")
        return real(req)

    monkeypatch.setattr(s, "handle", down)
    d = client.get("/api/activity/queue").json()
    assert d["degraded"] == [{"service": "Sonarr", "detail": "serveur injoignable"}]
    assert any(i["title"] == "Dune : Deuxième partie" for i in d["items"])  # les autres répondent


def test_historique_partage(stack):
    client, s = stack
    h = client.get("/api/activity/history").json()["items"]
    assert [(x["title"], x["event"]) for x in h] == [("Heat", "imported"), ("The Bear S03E10", "imported"), ("Drive", "failed")]
    assert h[2]["reason"] == "fichier corrompu"
    sd = client.get("/api/activity/seed").json()
    lim = sd["limits"][0]
    assert sd["private"] == 3 and lim["client"] == "transmission" and lim["ratio_on"] is False and lim["dir"] == "/downloads"
    r = client.put("/api/activity/seed", json={"ratio": 2, "idle": None}).json()["limits"][0]
    assert r["ratio_on"] and r["ratio"] == 2 and not r["idle_on"]
    assert client.put("/api/activity/seed", json={"ratio": 0}).status_code == 400


def test_journal_releve_radarr_sonarr(stack):
    """Historique de Radarr et Sonarr noté au Journal (tuile « Historique récent » retirée de la File) : chaque
    événement une fois, à sa date, « Par » Radarr ou Sonarr ; une sortie déjà notée par Postero n'est pas redoublée."""
    client, s = stack
    db.meta_set("arr_journal", None)
    old = len([e for e in db.events(0) if e["action"] == "arr"])
    assert activity.journal_sync() == 3
    rows = [e for e in db.events(0) if e["action"] == "arr"][: 3]
    got = {(e["actor"], e["detail"]["event"], e["detail"]["title"]) for e in rows}
    assert got == {("radarr", "imported", "Heat"), ("radarr", "failed", "Drive"), ("sonarr", "imported", "The Bear S03E10")}
    drive = next(e for e in rows if e["detail"]["title"] == "Drive")
    assert drive["detail"]["reason"] == "fichier corrompu" and drive["ts"] < time.time() - 2 * 86400
    assert activity.journal_sync() == 0  # rien de nouveau : rien de redoublé
    journal.log("activity", "grab", {"instance": "radarr", "release": "Conclave.2024.1080p"})
    hist = s.state["radarr"]["history"]
    hist.append({**hist[0], "id": 4, "sourceTitle": "Conclave.2024.1080p", "eventType": "grabbed", "date": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")})
    hist.append({**hist[0], "id": 5, "sourceTitle": "Heat.1995.1080p", "eventType": "grabbed", "date": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")})
    assert activity.journal_sync() == 1
    assert len([e for e in db.events(0) if e["action"] == "arr"]) == old + 4
    feed = client.get("/api/journal?days=7").json()
    assert any(e["kind"] == "activity" and e["action"] == "arr" and e["actor"] == "radarr" and e["detail"]["release"] == "Heat.1995.1080p"
               for e in (feed["items"] if isinstance(feed, dict) else feed))


def test_calendrier_manquants_recherche(stack):
    client, s = stack
    today = dt.date.today()
    c = client.get(f"/api/activity/calendar?start={today - dt.timedelta(days=3)}&end={today + dt.timedelta(days=4)}").json()
    got = {(i["title"], i["kind"]) for i in c["items"]}
    assert {("Severance S02E05", "episode"), ("Andor S02E04", "episode"), ("Nosferatu", "physical")} <= got
    assert client.get(f"/api/activity/calendar?start={today}&end={today + dt.timedelta(days=90)}").status_code == 400
    assert client.get("/api/activity/calendar?start=x&end=y").status_code == 400
    m = client.get("/api/activity/missing").json()
    # Sortis seulement ; les épisodes d'une série réunis sur sa ligne ; Nosferatu (pas encore sorti) à part
    assert m["counts"] == {"movie": 2, "episodes": 3, "series": 2, "upcoming": 1} and m["total"] == 5 and m["groups"] == 4
    by = {i["title"]: i for i in m["items"]}
    assert set(by) == {"The Brutalist", "Dune : Deuxième partie", "Severance", "Andor"}
    sev = by["Severance"]
    assert (sev["media"], sev["count"], sev["seasons"], sev["episode_ids"]) == ("series", 2, [1, 2], [101, 103])
    assert [(e["season"], e["episode"], e["name"]) for e in sev["episodes"]] == [(2, 5, "Trojan's Horse"), (1, 4, "The You You Are")]
    assert by["The Brutalist"]["poster"] == "/api/activity/poster/radarr/3"  # pas dans la médiathèque : affiche de Radarr
    # Épisodes sortis de la série d'après Sonarr (« 2 / 10 ép. », 27 décembre 2026) ; inconnus : les manquants seuls
    assert sev["aired"] == 2 and "aired" not in by["The Brutalist"]
    db.meta_set("arr_health", {"sonarr": {"items": {str(sev["arr_id"]): {"aired": 10, "have": 8, "gone": 0}}}})
    assert {i["title"]: i for i in client.get("/api/activity/missing").json()["items"]}["Severance"]["aired"] == 10
    up = client.get("/api/activity/missing?when=upcoming").json()
    assert [(i["title"], i["available"]) for i in up["items"]] == [("Nosferatu", False)]
    films = client.get("/api/activity/missing?kind=movie&sort=title").json()
    assert [i["title"] for i in films["items"]] == ["Dune : Deuxième partie", "The Brutalist"] and films["groups"] == 2
    # Ce qui est montré après le type, pour le nombre du titre (28 décembre 2026) ; counts reste entier pour les filtres
    assert films["shown"] == {"movie": 2, "episodes": 0, "series": 0} and films["counts"]["episodes"] == 3
    assert m["shown"] == {"movie": 2, "episodes": 3, "series": 2}
    assert client.get("/api/activity/missing?kind=series&per=1&page=2").json()["items"][0]["media"] == "series"
    q = client.get("/api/activity/missing?q=deuxieme").json()  # champ de recherche (26 décembre 2026) : sans accents
    assert [i["title"] for i in q["items"]] == ["Dune : Deuxième partie"] and q["groups"] == 1
    # Tri sur les titres de colonne : titre inversé, type, nombre manquant (le plus d'abord), Par
    t = lambda q: [i["title"] for i in client.get(f"/api/activity/missing?sort={q}").json()["items"]]  # noqa: E731
    assert t("title_desc") == sorted(t("title"), key=str.lower, reverse=True)
    assert [x in ("Severance", "Andor") for x in t("kind")] == [False, False, True, True]
    assert t("count_desc")[0] == "Severance" and t("count")[-1] == "Severance"
    assert set(t("by")[:2]) == {"The Brutalist", "Dune : Deuxième partie"}  # Radarr avant Sonarr
    assert client.get("/api/activity/missing?sort=x").status_code == 422
    assert client.get("/api/activity/missing?kind=x").status_code == 422
    img = client.get("/api/activity/poster/radarr/3")
    assert img.status_code == 200 and img.content == b"\xff\xd8\xffposter3" and img.headers["content-type"] == "image/jpeg"
    assert client.get("/api/activity/poster/radarr/99").status_code == 404
    assert client.get("/api/activity/poster/radarr-9/3").status_code == 404
    client.post("/api/activity/search", json={"instance": sev["instance"], "episode_ids": [103]})
    assert s.state["commands"][-1] == ("sonarr", {"name": "EpisodeSearch", "episodeIds": [103]})
    client.post("/api/activity/search", json={"instance": sev["instance"], "arr_id": sev["arr_id"], "season": 2})  # une saison
    assert s.state["commands"][-1] == ("sonarr", {"name": "SeasonSearch", "seriesId": sev["arr_id"], "seasonNumber": 2})
    client.post("/api/activity/search", json={"instance": "radarr", "arr_id": 3})
    assert s.state["commands"][-1] == ("radarr", {"name": "MoviesSearch", "movieIds": [3]})
    client.post("/api/activity/search", json={})  # tous les manquants, partout
    assert s.state["commands"][-2:] == [("radarr", {"name": "MissingMoviesSearch"}), ("sonarr", {"name": "MissingEpisodeSearch"})]
    assert client.post("/api/activity/search", json={"instance": "sonarr-9"}).status_code == 400


def test_demandes_seerr(stack):
    client, s = stack
    s.state["seerr"]["titles"]["movie/974576"]["posterPath"] = "/conclave.jpg"  # ici seulement : les essais du navigateur n'ont pas TMDB
    activity._TITLES.clear()
    d = client.get("/api/activity/requests").json()
    assert [(r["title"], r["status"], r["by"]) for r in d["items"]] == [
        ("Conclave", "pending", "Camille"), ("Silo", "pending", "Léo"), ("Heat", "completed", "Camille")]
    assert d["items"][1]["seasons"] == [2] and d["items"][0]["year"] == 2024
    assert d["items"][0]["poster"] == "https://image.tmdb.org/t/p/w342/conclave.jpg" and d["items"][1]["poster"] == ""  # affiche de Seerr
    client.post("/api/activity/requests/7", json={"action": "approve"})
    client.post("/api/activity/requests/8", json={"action": "decline"})
    client.post("/api/activity/requests/6", json={"action": "delete"})
    assert [(r["id"], r["status"]) for r in s.state["seerr"]["requests"]] == [(7, 2), (8, 3)]
    assert client.post("/api/activity/requests/7", json={"action": "x"}).status_code == 422


def test_sante_liste_noire_indexeurs(stack):
    client, s = stack
    h = client.get("/api/activity/health").json()
    assert {x["name"]: x["ok"] for x in h["services"]} == {"Radarr": True, "Sonarr": True, "Prowlarr": True, "Seerr": True, "Transmission": True}
    assert len(h["services"]) == 5  # une ligne par service (Prowlarr apparaissait deux fois, le 23/12)
    assert next(x for x in h["services"] if x["name"] == "Transmission")["version"] == "4.0.6"
    assert [a["message"] for a in h["alerts"]] == ["Indexeurs indisponibles : Tracker C", "Indexeur Tracker C en pause après des échecs"]
    assert [d["path"] for d in h["disks"]] == ["/downloads", "/media"]
    b = client.get("/api/activity/blocklist").json()["items"]
    assert [(x["id"], x["title"], x["reason"]) for x in b] == [("radarr:71", "Drive", "fichier corrompu")]
    client.delete("/api/activity/blocklist/radarr:71")
    assert s.state["radarr"]["blocklist"] == []
    ix = client.get("/api/activity/indexers").json()
    assert [i["name"] for i in ix["items"] if i["disabled_till"]] == ["Tracker C"]
    assert client.post("/api/activity/indexers/1/test").json() == {"ok": True}
    assert client.post("/api/activity/indexers/3/test").json() == {"ok": False, "detail": "Délai dépassé"}


def test_fiche_minimale(stack):
    """Fiche d'un titre pas encore dans la Médiathèque : par instance et numéro, ou par numéro TMDB ou TVDB."""
    client, s = stack
    f = client.get("/api/activity/title?instance=radarr&arr_id=1").json()
    assert (f["source"], f["media"], f["title"], f["missing"], f["has_file"]) == ("arr", "movie", "Dune : Deuxième partie", 1, False)
    assert f["poster"] == "/api/activity/poster/radarr/1" and f["page"].endswith("/movie/dune-part-two")
    assert f["tmdb_url"] == "https://www.themoviedb.org/movie/693134"
    assert [q["id"] for q in f["queue"]] == [501] and f["queue"][0]["progress"] == 0.72
    assert client.get("/api/activity/title?kind=movie&tmdb=693134").json()["arr_id"] == 1
    sev = client.get("/api/activity/title?kind=series&tvdb=371980").json()
    assert (sev["instance"], sev["arr_id"], sev["media"], sev["missing"]) == ("sonarr", 10, "series", 2)
    assert client.get("/api/activity/title?kind=series&tmdb=95396").json()["arr_id"] == 10
    con = client.get("/api/activity/title?kind=movie&tmdb=974576").json()  # pas dans Radarr : la fiche vient de Seerr
    assert (con["source"], con["title"], con["arr_id"], con["media"]) == ("seerr", "Conclave", None, "movie")
    sq = client.get("/api/activity/title?kind=series&tmdb=93405").json()
    assert (sq["source"], sq["media"], [x["n"] for x in sq["seasons"]]) == ("seerr", "series", [1, 2, 3])
    assert client.get("/api/activity/title?kind=x&tmdb=1").status_code == 422


def test_ajout_sorties_suivi_diagnostic(stack):
    client, s = stack
    lk = client.get("/api/activity/lookup?instance=radarr&term=conclave").json()
    assert lk["items"][0]["title"] == "Conclave" and "raw" not in lk["items"][0]
    assert lk["options"]["profiles"][0] == {"id": 1, "name": "HD-1080p"}
    bad = {"instance": "radarr", "ref": 974576, "root": "/ailleurs", "profile": 1}
    assert client.post("/api/activity/add", json=bad).status_code == 400  # dossier hors de la liste du service
    r = client.post("/api/activity/add", json={**bad, "root": "/films"}).json()
    added = s.state["added"][-1]
    assert r["title"] == "Conclave" and added["rootFolderPath"] == "/films" and added["addOptions"]["searchForMovie"]
    assert client.post("/api/activity/add", json={**bad, "root": "/films"}).status_code == 400  # déjà dans Radarr
    rel = client.get("/api/activity/releases?instance=radarr&arr_id=1").json()
    assert [x["rejected"] for x in rel["items"]] == [False, True] and rel["items"][1]["reasons"] == ["Qualité non voulue"]
    # Série : saison entière, ou un épisode par son numéro ; l'ordre du profil de Sonarr (poids), langues et score
    rel = client.get("/api/activity/releases?instance=sonarr&arr_id=10&season=2").json()
    assert [x["guid"] for x in rel["items"]] == ["s-2", "s-1"] and rel["accepted"] == 2 and rel["by"] == "Sonarr"
    assert rel["items"][1]["languages"] == ["French", "English"] and rel["items"][0]["score"] == 120 and "rank" not in rel["items"][0]
    assert s.state["release_q"][-1] == ("sonarr", {"seriesId": "10", "seasonNumber": "2"})
    assert rel["seasons"] == [1, 2] and rel["season"] == 2 and rel["items"][0]["full_season"] is True
    rel = client.get("/api/activity/releases?instance=sonarr&arr_id=10").json()  # sans saison : la plus récente
    assert rel["season"] == 2 and s.state["release_q"][-1] == ("sonarr", {"seriesId": "10", "seasonNumber": "2"})
    client.get("/api/activity/releases?instance=sonarr&arr_id=10&season=2&episode=5")
    assert s.state["release_q"][-1] == ("sonarr", {"episodeId": "101"})
    assert client.get("/api/activity/releases?instance=sonarr&arr_id=10&season=2&episode=9").status_code == 400
    client.post("/api/activity/grab", json={"instance": "radarr", "guid": "g-1", "indexer_id": 1, "title": rel["items"][0]["title"]})
    assert s.state["grabbed"] == [("radarr", {"guid": "g-1", "indexerId": 1})]
    client.post("/api/activity/monitor", json={"instance": "radarr", "arr_id": 3, "on": False})
    assert s.state["radarr"]["items"][2]["monitored"] is False
    d = client.get("/api/activity/diagnose?instance=radarr&arr_id=3").json()
    assert d["title"] == "The Brutalist" and d["findings"][0]["text"].startswith("Non suivi")
    d = client.get("/api/activity/diagnose?instance=radarr&arr_id=1").json()
    assert any(f["text"].startswith("Dans la file : Dune") for f in d["findings"])
    d = client.get("/api/activity/diagnose?instance=sonarr&arr_id=10").json()
    assert any("2 épisodes suivis sans fichier" in f["text"] for f in d["findings"])
    assert any("Tracker C" in f["text"] for f in d["findings"])  # alerte de Sonarr


def test_import_manuel_guide(stack):
    client, s = stack
    qid = next(i["id"] for i in client.get("/api/activity/queue").json()["items"] if i["state"] == "blocked")
    c = client.get(f"/api/activity/import?id={qid}").json()
    f = c["files"][0]
    assert (c["kind"], f["arr_id"], f["title"], f["rejections"]) == ("sonarr", 11, "Andor", ["Épisode non reconnu"])
    assert "quality" not in f and [e["episode"] for e in c["episodes"] if e["season"] == 2] == [3, 4]
    assert client.post("/api/activity/import", json={"id": qid, "files": [{"path": f["path"]}]}).status_code == 400  # épisode à choisir
    assert client.post("/api/activity/import", json={"id": qid, "files": [{"path": "/etc/passwd", "episode_ids": [111]}]}).status_code == 400
    r = client.post("/api/activity/import", json={"id": qid, "files": [{"path": f["path"], "arr_id": 11, "episode_ids": [111]}]}).json()
    assert r == {"ok": True, "files": 1}
    kind, cmd = s.state["commands"][-1]
    assert kind == "sonarr" and cmd["name"] == "ManualImport" and cmd["files"][0]["episodeIds"] == [111]
    assert cmd["files"][0]["quality"] == {"quality": {"id": 3, "name": "WEBDL-1080p"}}  # repris de Sonarr, pas de la page


def test_connexions_prowlarr_transmission(stack):
    client, s = stack
    c = client.get("/api/connections").json()
    assert c["prowlarr"] == {"set": True, "url": "http://prowlarr:9696"} | {k: v for k, v in c["prowlarr"].items() if k not in ("set", "url")}
    assert c["transmission"]["user"] == "u" and "transmission_password" not in str(c)
    st = client.get("/api/settings").json()
    assert st["transmission_password_set"] and "transmission_password" not in st and st["prowlarr_key_set"]
    t = client.post("/api/settings/test?part=transmission", json={}).json()
    assert t["transmission"]["ok"] and t["transmission"]["detail"] == "Transmission 4.0.6"
    t = client.post("/api/settings/test?part=prowlarr", json={}).json()
    assert t["prowlarr"]["ok"] and "1.30.2" in t["prowlarr"]["detail"]
    s.sid = "autre"  # nouvel identifiant de session : la réponse 409 le donne, la requête repart
    assert client.post("/api/settings/test?part=transmission", json={}).json()["transmission"]["ok"]
    client.post("/api/connections/transmission/forget")
    assert config.load()["transmission_password"] == "" and not client.get("/api/connections").json()["transmission"]["set"]


def test_sante_details_en_echec_deviennent_une_alerte(stack, monkeypatch):
    """Service qui répond, mais dont les alertes ne se lisent pas : une alerte, pas une seconde ligne en échec."""
    client, s = stack
    real = s.handle

    def broken(req):
        if req.url.host == "sonarr" and req.url.path.endswith("/health"):
            return httpx.Response(404)
        return real(req)

    monkeypatch.setattr(s, "handle", broken)
    h = client.get("/api/activity/health").json()
    assert [x["name"] for x in h["services"]].count("Sonarr") == 1 and all(x["ok"] for x in h["services"])
    assert any(a["service"] == "Sonarr" and a["message"].startswith("Détails illisibles") for a in h["alerts"])


def test_diagnostic_alertes_du_titre_seulement():
    """Diagnostic d'un titre : pas d'alerte de Radarr sur d'autres titres (retour du 23 décembre 2026)."""
    from app.activity import _health_for
    other = {"level": "error", "source": "RemovedMovieCheck",
             "message": "Movies Most Dangerous Game (tmdbid 1179931), Le nounou (tmdbid 988757) were removed from TMDb"}
    mine = {"level": "warning", "source": "RemovedMovieCheck", "message": "Murder Party (tmdbid 777) was removed from TMDb"}
    idx = {"level": "warning", "source": "IndexerStatusCheck", "message": "Indexers unavailable due to failures: Tracker C"}
    info = {"level": "notice", "source": "UpdateCheck", "message": "New update"}
    m = {"title": "Murder Party", "tmdbId": 777}
    assert _health_for([other, mine, idx, info], m, has_file=True) == [mine]
    assert _health_for([other, idx], m, has_file=False) == [idx]


def test_partage_rapproche_par_titre_original_et_par_radarr(monkeypatch):
    """Téléchargement que seul le client connaît : retrouvé par le titre original du serveur (« Piège de cristal »
    affiché, « Die Hard » original), sinon par le titre de Radarr ou Sonarr (retour du 26 décembre 2026)."""
    monkeypatch.setattr(activity, "_by_id", lambda: {
        "e1": {"id": "e1", "type": "Movie", "name": "Piège de cristal", "original": "Die Hard", "year": 1988, "tmdb": None},
        "e2": {"id": "e2", "type": "Series", "name": "Le Bureau des légendes", "original": "", "year": 2015, "tvdb": None}})
    idx = activity._index()
    assert activity._by_name("Die.Hard.1988.MULTi.1080p.WEB.H264-CHiLL", idx) == "e1"
    assert activity._by_name("Piege.De.Cristal.1988.1080p", idx) == "e1"
    assert activity._by_name("Deadfall.2012.MULTi.1080p.WEB.H265-CHiLL", idx) is None
    monkeypatch.setattr(activity, "_instances", lambda cfg, kind=None: [{"id": "radarr", "kind": "radarr"}, {"id": "sonarr", "kind": "sonarr"}])
    monkeypatch.setattr(activity.db, "arr_media", lambda: [
        {"service": "radarr", "arr_id": 7, "title": "Deadfall", "year": 2012, "tmdb": 77, "tvdb": None},
        {"service": "sonarr", "arr_id": 3, "title": "Dexter: Resurrection", "year": 2025, "tmdb": None, "tvdb": 449},
        {"service": "radarr-9", "arr_id": 1, "title": "Gone", "year": 2000, "tmdb": 1, "tvdb": None}])  # instance retirée
    names = activity._arr_names({})
    assert activity._by_name("Deadfall.2012.MULTi.1080p.WEB.H265-CHiLL", names) == {"instance": "radarr", "arr_id": 7, "tmdb": 77, "tvdb": None}
    assert activity._by_name("Dexter.Resurrection.S02E07.FRENCH.1080p", names)["arr_id"] == 3
    assert activity._by_name("Gone.2000.1080p", names) is None



def test_partage_rapproche_par_autre_titre_de_radarr_et_pourcent(monkeypatch):
    """Retour du 26 décembre 2026 (« 100 Percent Wolf », « Emergency Declaration » non rattachés) : « % » s'écrit
    « Percent » dans le nom du téléchargement ; Radarr réglé en français donne le titre anglais dans ses autres
    titres, qui ne remplacent jamais le titre principal d'un autre film."""
    monkeypatch.setattr(activity, "_by_id", lambda: {
        "e1": {"id": "e1", "type": "Movie", "name": "100% loup", "original": "100% Wolf", "year": 2020, "tmdb": None}})
    assert activity._by_name("100.Percent.Wolf.2020.FRENCH.1080p.WEB.H264-LOST", activity._index()) == "e1"
    monkeypatch.setattr(activity, "_instances", lambda cfg, kind=None: [{"id": "radarr", "kind": "radarr"}])
    monkeypatch.setattr(activity.db, "arr_media", lambda: [
        {"service": "radarr", "arr_id": 5, "title": "Défense d'atterrir", "year": 2022, "tmdb": 626872, "tvdb": None,
         "names": ["비상선언", "Emergency Declaration"]},
        {"service": "radarr", "arr_id": 6, "title": "Heat", "year": 1995, "tmdb": 949, "tvdb": None, "names": []},
        {"service": "radarr", "arr_id": 8, "title": "Chaleur", "year": 1995, "tmdb": 1, "tvdb": None, "names": ["Heat"]}])
    names = activity._arr_names({})
    assert activity._by_name("Emergency.Declaration.2022.MULTi.1080p.WEB.x264-FW", names)["arr_id"] == 5
    assert activity._by_name("Heat.1995.1080p", names)["arr_id"] == 6

def test_demandes_rattachees_a_la_mediatheque(stack, monkeypatch):
    """Demande d'un titre déjà là : l'affiche de la médiathèque, par le numéro, sinon par le nom et l'année
    (retour du 26 décembre 2026 : affiche absente des Demandes, pourtant affichée dans la médiathèque)."""
    client, _ = stack
    monkeypatch.setattr(activity, "_by_id", lambda: {
        "m1": {"id": "m1", "type": "Movie", "name": "Heat", "original": "", "year": 1995, "tmdb": 1009},
        "s1": {"id": "s1", "type": "Series", "name": "Silo", "original": "", "year": 2023, "tvdb": None}})
    d = {r["title"]: r for r in client.get("/api/activity/requests").json()["items"]}
    assert (d["Heat"]["item"], d["Heat"]["poster"]) == ("m1", "")  # numéro TMDB différent : par le nom et l'année
    assert d["Silo"]["item"] == "s1" and d["Conclave"]["item"] is None


def test_changer_le_chemin_d_un_torrent(stack):
    """Carte du 28 décembre 2026 : Transmission déplace les fichiers (move) ; chemin relatif ou « .. » refusé ;
    un téléchargement d'un client qui ne sait pas déplacer est refusé ; noté au Journal."""
    client, s = stack
    by = {i["title"]: i for i in client.get("/api/activity/queue").json()["items"]}
    dune = by["Dune : Deuxième partie"]
    assert dune["movable"] and dune["dir"]
    r = client.post("/api/activity/queue/move", json={"id": dune["id"], "path": "/disque2/films"})
    assert r.json() == {"ok": True, "title": dune["title"], "dir": "/disque2/films", "done": True}
    assert s.state["rpc"][-1] == ("torrent-set-location", {"ids": ["aaaa1111"], "location": "/disque2/films", "move": True})
    assert {i["id"]: i["dir"] for i in client.get("/api/activity/queue").json()["items"]}[dune["id"]] == "/disque2/films"
    for bad in ("films", "/disque2/../etc", "C:"):
        assert client.post("/api/activity/queue/move", json={"id": dune["id"], "path": bad}).status_code == 400
    n = len(s.state["rpc"])
    assert client.post("/api/activity/queue/move", json={"id": dune["id"], "path": "/disque2/films/"}).json()["ok"]  # déjà là
    assert not any(m == "torrent-set-location" for m, _ in s.state["rpc"][n:])
    e = next(e for e in journal.feed(1) if e["kind"] == "activity" and e["action"] == "move")
    assert (e["detail"]["from"], e["detail"]["to"], e["detail"]["by"]) == (dune["dir"], "/disque2/films", "Transmission")
    activity.MOVABLE, saved = (), activity.MOVABLE
    try:
        assert client.post("/api/activity/queue/move", json={"id": dune["id"], "path": "/x"}).status_code == 400
    finally:
        activity.MOVABLE = saved


def test_libelles_transmission(stack):
    """Retour du 30 décembre 2026 : les libellés de Transmission, en tags (plusieurs), lus et remplacés ensemble."""
    client, s = stack
    s.state["transmission"]["torrents"][0]["labels"] = ["radarr"]
    s.state["transmission"]["torrents"][1]["labels"] = ["sonarr", "vf"]
    dune = next(i for i in client.get("/api/activity/queue").json()["items"] if i["title"] == "Dune : Deuxième partie")
    assert dune["tags"] == ["radarr"]
    d = client.get("/api/activity/queue/tags", params={"id": dune["id"]}).json()
    assert (d["client"], d["multi"], [o["name"] for o in d["options"]]) == ("Transmission", True, ["radarr", "sonarr", "vf"])
    client.post("/api/activity/queue/tags", json={"id": dune["id"], "tags": ["radarr", " vf ", "vf"]})
    assert s.state["rpc"][-1] == ("torrent-set", {"ids": ["aaaa1111"], "labels": ["radarr", "vf"]})
    e = next(e for e in journal.feed(1) if e["kind"] == "activity" and e["action"] == "tags")
    assert (e["detail"]["from"], e["detail"]["to"]) == (["radarr"], ["radarr", "vf"])


@pytest.mark.move_watch
def test_fin_du_deplacement_au_journal(stack, monkeypatch):
    """Retour du 1er janvier 2027 : « en cours » ne disait pas quand c'était fini ; le client est relu et chaque torrent
    arrivé dans le nouveau dossier est noté « déplacé »."""
    client, s = stack
    monkeypatch.setattr(activity, "MOVE_POLL", 0.01)
    s.state["transmission"]["slow_move"] = True
    by = {i["title"]: i for i in client.get("/api/activity/queue").json()["items"]}
    ids = [by["Dune : Deuxième partie"]["id"], by["Severance S02E05"]["id"]]
    assert client.post("/api/activity/queue/bulk", json={"action": "move", "ids": ids, "path": "/disque3"}).json()["done"] == 2
    for _ in range(200):
        done = [e["detail"]["title"] for e in journal.feed(1) if e["action"] == "move" and e["detail"].get("to") == "/disque3" and e["detail"].get("done")]
        if len(done) == 2:
            break
        time.sleep(0.02)
    assert sorted(done) == ["Dune : Deuxième partie", "Severance S02E05"]


def test_deplacement_long_chez_transmission(stack):
    """Retour du 30 décembre 2026 : Transmission ne répond qu'une fois les fichiers déplacés ; sans réponse à temps,
    la demande est partie et le déplacement continue (la fenêtre se ferme, plus d'erreur au bout de 30 s)."""
    client, s = stack
    s.state["transmission"]["slow_move"] = True
    dune = next(i for i in client.get("/api/activity/queue").json()["items"] if i["title"] == "Dune : Deuxième partie")
    r = client.post("/api/activity/queue/move", json={"id": dune["id"], "path": "/disque2/lent"})
    assert r.status_code == 200 and r.json()["done"] is False
    e = next(e for e in journal.feed(1) if e["action"] == "move")
    assert (e["detail"]["to"], e["detail"]["done"]) == ("/disque2/lent", False)
    # Refus du client : la fenêtre est déjà fermée, l'échec va au Journal
    s.state["transmission"]["move_refused"] = True
    r = client.post("/api/activity/queue/move", json={"id": dune["id"], "path": "/interdit"})
    assert r.status_code == 400 and r.json()["detail"] == "Permission denied"
    e = next(e for e in journal.feed(1) if e["action"] == "move")
    assert (e["detail"]["to"], e["detail"]["error"]) == ("/interdit", "Permission denied")


def test_selection_plusieurs_telechargements(stack):
    """Maquette du 1er janvier 2027 : une action sur plusieurs téléchargements, une entrée au Journal par téléchargement ;
    ceux que l'action ne concerne pas sont passés (déjà en pause, terminé)."""
    client, s = stack
    s.state["transmission"]["torrents"][0]["labels"] = ["radarr", "vf"]
    s.state["transmission"]["torrents"][1]["labels"] = ["sonarr", "vf"]
    by = {i["title"]: i for i in client.get("/api/activity/queue").json()["items"]}
    dune, sev, heat, alien = by["Dune : Deuxième partie"], by["Severance S02E05"], by["Heat (1995)"], by["Alien Romulus (2024)"]
    assert {dune["proto"], sev["proto"], alien["proto"]} == {"torrent"}
    ids = [dune["id"], sev["id"], heat["id"], "radarr:999"]
    n = len(s.state["rpc"])
    r = client.post("/api/activity/queue/bulk", json={"action": "pause", "ids": ids}).json()
    assert (r["done"], r["skipped"], r["errors"]) == (2, 2, [])  # Heat terminé, radarr:999 inconnu
    assert [a for m, a in s.state["rpc"][n:] if m == "torrent-stop"] == [{"ids": ["aaaa1111"]}, {"ids": ["bbbb2222"]}]
    acts = [(e["action"], e["detail"].get("title")) for e in journal.feed(1) if e["kind"] == "activity"][:2]
    assert sorted(acts) == [("pause", "Dune : Deuxième partie"), ("pause", "Severance S02E05")]
    # Tags : « vf » retiré de tous, « 4k » ajouté à tous, les autres tags de chacun gardés
    r = client.post("/api/activity/queue/bulk", json={"action": "tags", "ids": [dune["id"], sev["id"]], "add": ["4k"], "drop": ["vf"]}).json()
    assert r["done"] == 2
    sets = [a for m, a in s.state["rpc"] if m == "torrent-set" and "labels" in a][-2:]
    assert sorted((a["ids"][0], a["labels"]) for a in sets) == [("aaaa1111", ["radarr", "4k"]), ("bbbb2222", ["sonarr", "4k"])]
    # Chemin : un dossier pour tous
    # Chemin : une seule demande au client pour tous (retour du 1er janvier 2027 : Transmission, occupé par la première
    # demande jusqu'à la fin du déplacement, perdait les suivantes)
    moves, n = len([e for e in journal.feed(1) if e["action"] == "move"]), len(s.state["rpc"])
    r = client.post("/api/activity/queue/bulk", json={"action": "move", "ids": [dune["id"], sev["id"]], "path": "/disque2"}).json()
    assert r["done"] == 2 and len([e for e in journal.feed(1) if e["action"] == "move"]) == moves + 2
    assert [a for m, a in s.state["rpc"][n:] if m == "torrent-set-location"] == [
        {"ids": ["aaaa1111", "bbbb2222"], "location": "/disque2", "move": True}]
    # Retrait : Radarr ou Sonarr pour ceux qu'ils suivent, le client pour les autres
    r = client.post("/api/activity/queue/bulk", json={"action": "remove", "ids": [dune["id"], alien["id"]], "blocklist": True}).json()
    assert r["done"] == 2 and s.state["rpc"][-1] == ("torrent-remove", {"ids": ["dddd4444"], "delete-local-data": True})
    assert client.post("/api/activity/queue/bulk", json={"action": "x", "ids": [dune["id"]]}).status_code == 422
    assert client.post("/api/activity/queue/bulk", json={"action": "pause", "ids": ["Bad Id"]}).status_code == 422
