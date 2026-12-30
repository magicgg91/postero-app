"""qBittorrent et ruTorrent (demande du 23 décembre 2026) : branchés comme Transmission, sur la fausse pile
(fake_stack.py). Sans Transmission ici : les deux clients ensemble."""
import pytest
from fastapi.testclient import TestClient

from app import arr, config, conns, deps, journal, main, qbittorrent, rutorrent
from tests.fake_stack import KEY, Stack

KEYS = ["radarr_url", "radarr_key", "sonarr_url", "sonarr_key", "qbittorrent_url", "qbittorrent_user", "qbittorrent_password",
        "rutorrent_url", "rutorrent_user", "rutorrent_password"]


@pytest.fixture()
def stack(monkeypatch):
    s = Stack()
    t = s.transport()

    def make_arr(kind, cfg=None):
        i = conns.get(kind, cfg or config.load())
        return arr.Arr(i["kind"], i["url"], i["key"], transport=t, name=i["name"])

    def qb(cfg=None):
        cfg = cfg or config.load()
        return qbittorrent.QBittorrent(cfg["qbittorrent_url"], cfg["qbittorrent_user"], cfg["qbittorrent_password"], transport=t)

    def rt(cfg=None):
        cfg = cfg or config.load()
        return rutorrent.RuTorrent(cfg["rutorrent_url"], cfg["rutorrent_user"], cfg["rutorrent_password"], transport=t)

    monkeypatch.setattr(deps, "make_arr", make_arr)
    monkeypatch.setattr(deps, "make_qbittorrent", qb)
    monkeypatch.setattr(deps, "make_rutorrent", rt)
    with TestClient(main.app) as client:
        config.save({"radarr_url": "http://radarr:7878", "radarr_key": KEY, "sonarr_url": "http://sonarr:8989", "sonarr_key": KEY,
                     "qbittorrent_url": "http://qbittorrent:8080", "qbittorrent_user": "u", "qbittorrent_password": "p",
                     "rutorrent_url": "http://rutorrent:80", "rutorrent_user": "u", "rutorrent_password": "p"})
        yield client, s
        config.forget(KEYS)


def test_file_reunit_les_deux_clients(stack):
    client, s = stack
    d = client.get("/api/activity/queue").json()
    assert d["degraded"] == []
    assert d["clients"] == [{"id": "qbittorrent", "name": "qBittorrent", "dir": "/data/qbit", "free": 500 << 30},
                            {"id": "rutorrent", "name": "ruTorrent", "dir": "/data/rt", "free": 100 << 30}]
    assert d["services"]["clients"] == [{"id": "qbittorrent", "name": "qBittorrent"}, {"id": "rutorrent", "name": "ruTorrent"}]
    by = {i["title"]: i for i in d["items"]}
    dune = by["Dune : Deuxième partie"]  # suivi par Radarr, téléchargé par qBittorrent
    assert (dune["state"], dune["client"], dune["rate"], dune["eta"]) == ("downloading", "qbittorrent", 42 << 20, 480)
    assert by["Severance S02E05"]["state"] == "failed" and "Fichiers manquants" in by["Severance S02E05"]["messages"]
    andor = by["Andor S02E03"]  # import bloqué : l'état de Sonarr l'emporte ; le torrent est dans ruTorrent
    assert (andor["state"], andor["client"]) == ("blocked", "rutorrent")
    alien = by["Alien Romulus (2024)"]  # message de tracker : pas une erreur
    assert (alien["state"], alien["by"], alien["ratio"], alien["tracked"]) == ("seeding", "ruTorrent", 0.4, False)
    assert by["Heat (1995)"]["state"] == "done"
    assert s.state["qbittorrent"]["logins"] == 1  # une connexion, puis le cookie

    # Pause et reprise, chacune par son client ; tout : les deux
    client.post("/api/activity/queue/pause", json={"id": dune["id"]})
    assert s.state["qbittorrent"]["posts"][-1] == ("torrents/stop", {"hashes": "aaaa1111"})
    client.post("/api/activity/queue/pause", json={"id": alien["id"]})
    assert s.state["rutorrent"]["calls"][-1] == ("d.stop", ["DDDD4444"])
    client.post("/api/activity/queue/pause", json={"resume": True})
    assert s.state["qbittorrent"]["posts"][-1] == ("torrents/start", {"hashes": "all"})
    assert ("d.start", ["DDDD4444"]) in s.state["rutorrent"]["calls"] and ("d.resume", ["EEEE5555"]) in s.state["rutorrent"]["calls"]

    # Retrait d'un torrent seul, fichiers compris : erasedata pour ruTorrent, deleteFiles pour qBittorrent
    client.post("/api/activity/queue/remove", json={"id": alien["id"]})
    assert s.state["rutorrent"]["calls"][-3:] == [("d.custom5.set", ["DDDD4444", "1"]), ("d.delete_tied", ["DDDD4444"]),
                                                  ("d.erase", ["DDDD4444"])]
    s.state["qbittorrent"]["torrents"].append({**s.state["qbittorrent"]["torrents"][0], "hash": "ffff6666", "name": "Old.Movie.2001.1080p"})
    old = next(i for i in client.get("/api/activity/queue").json()["items"] if i["title"] == "Old Movie (2001)")
    client.post("/api/activity/queue/remove", json={"id": old["id"]})
    assert s.state["qbittorrent"]["posts"][-1] == ("torrents/delete", {"hashes": "ffff6666", "deleteFiles": "true"})

    # Changer le chemin (carte du 28 décembre 2026) : qBittorrent oui (setLocation), ruTorrent non
    assert dune["movable"] and not alien["movable"]
    assert client.post("/api/activity/queue/move", json={"id": dune["id"], "path": "/data/films"}).json()["ok"]
    assert s.state["qbittorrent"]["posts"][-1] == ("torrents/setLocation", {"hashes": "aaaa1111", "location": "/data/films"})


def test_partage_et_sante(stack):
    client, s = stack
    sd = client.get("/api/activity/seed").json()
    assert [(x["client"], x["editable"], x["dir"]) for x in sd["limits"]] == [("qbittorrent", True, "/data/qbit"), ("rutorrent", False, "/data/rt")]
    # Un seul client réglable : pas besoin de le nommer
    r = client.put("/api/activity/seed", json={"ratio": 1.5, "idle": 60}).json()["limits"][0]
    assert (r["ratio_on"], r["ratio"], r["idle_on"], r["idle"]) == (True, 1.5, True, 60)
    assert client.put("/api/activity/seed", json={"ratio": 1, "client": "rutorrent"}).status_code == 400
    assert journal.feed(1)[0]["detail"]["client"] == "qBittorrent"
    h = client.get("/api/activity/health").json()
    assert {x["id"]: (x["ok"], x["version"]) for x in h["services"] if x["id"] in ("qbittorrent", "rutorrent")} == {
        "qbittorrent": (True, "5.0.3"), "rutorrent": (True, "0.9.8")}
    assert {d["path"] for d in h["disks"]} >= {"/data/qbit", "/data/rt"}
    # ruTorrent sans plugin diskspace : pas de place libre, pas d'erreur
    s.state["rutorrent"]["diskspace"] = False
    assert client.get("/api/activity/queue").json()["clients"][1]["free"] is None


def test_qbittorrent_4_et_refus(stack):
    client, s = stack
    s.state["qbittorrent"]["v4"] = True  # pause / resume avant qBittorrent 5
    d = client.get("/api/activity/queue").json()
    dune = next(i for i in d["items"] if i["client"] == "qbittorrent" and i["tracked"] and i["state"] == "downloading")
    client.post("/api/activity/queue/pause", json={"id": dune["id"]})
    assert s.state["qbittorrent"]["posts"][-1] == ("torrents/pause", {"hashes": "aaaa1111"})
    assert s.state["qbittorrent"]["torrents"][0]["state"] == "stoppedDL"
    config.save({"qbittorrent_password": "faux"})
    d = client.get("/api/activity/queue").json()
    assert d["degraded"] == [{"service": "qBittorrent", "detail": "Identifiant ou mot de passe de qBittorrent refusé"}]


def test_connexions(stack):
    client, s = stack
    c = client.get("/api/connections").json()
    assert c["qbittorrent"] == {"set": True, "url": "http://qbittorrent:8080", "user": "u", "last": None}
    assert "qbittorrent_password" not in str(c) and "rutorrent_password" not in str(c)
    st = client.get("/api/settings").json()
    assert st["qbittorrent_password_set"] and st["rutorrent_password_set"] and "rutorrent_password" not in st
    assert client.post("/api/settings/test?part=qbittorrent", json={}).json()["qbittorrent"] == {"ok": True, "detail": "qBittorrent 5.0.3"}
    assert client.post("/api/settings/test?part=rutorrent", json={}).json()["rutorrent"] == {"ok": True, "detail": "rTorrent 0.9.8"}
    t = client.post("/api/settings/test?part=rutorrent", json={"rutorrent_password": "x"}).json()["rutorrent"]
    assert t == {"ok": False, "detail": "Identifiant ou mot de passe de ruTorrent refusé"}
    every = client.post("/api/settings/test", json={}).json()
    assert every["qbittorrent"]["ok"] and every["rutorrent"]["ok"]
    client.post("/api/connections/rutorrent/forget")
    assert config.load()["rutorrent_password"] == "" and not client.get("/api/connections").json()["rutorrent"]["set"]


def test_mcp_partage_par_client(stack):
    from app import mcp
    sd = mcp.call("get_seeding", {}, True)
    assert [x["client"] for x in sd["limits"]] == ["qbittorrent", "rutorrent"]
    p = mcp.call("set_seed_limits", {"ratio": 2, "idle_minutes": None}, True)
    assert p["applied"] is False and "qBittorrent" in p["summary"]
    r = mcp.call("set_seed_limits", {"ratio": 2, "idle_minutes": None, "confirm": p["confirm"]}, True)
    assert r["applied"] is True
    assert stack[1].state["qbittorrent"]["prefs"]["max_ratio"] == 2


def test_tags_qbittorrent_et_rutorrent(stack):
    """Retour du 30 décembre 2026 : tags de qBittorrent (plusieurs, ajout et retrait), libellé de ruTorrent (un seul)."""
    client, s = stack
    s.state["qbittorrent"]["torrents"][0]["tags"] = "radarr, vf"
    s.state["qbittorrent"]["tags"] = ["4k"]
    by = {i["title"]: i for i in client.get("/api/activity/queue").json()["items"]}
    dune, andor = by["Dune : Deuxième partie"], by["Andor S02E03"]
    assert (dune["tags"], andor["tags"]) == (["radarr", "vf"], [])
    d = client.get("/api/activity/queue/tags", params={"id": dune["id"]}).json()
    assert (d["client"], d["multi"], d["current"]) == ("qBittorrent", True, ["radarr", "vf"])
    assert [o["name"] for o in d["options"]] == ["4k", "radarr", "vf"]
    client.post("/api/activity/queue/tags", json={"id": dune["id"], "tags": ["radarr", "4k", "Nouveau"]})
    assert s.state["qbittorrent"]["posts"][-2:] == [("torrents/addTags", {"hashes": "aaaa1111", "tags": "4k,Nouveau"}),
                                                    ("torrents/removeTags", {"hashes": "aaaa1111", "tags": "vf"})]
    assert s.state["qbittorrent"]["torrents"][0]["tags"] == "radarr, 4k, Nouveau"
    r = client.post("/api/activity/queue/tags", json={"id": dune["id"], "tags": ["a,b"]})
    assert r.status_code == 400

    assert client.get("/api/activity/queue/tags", params={"id": andor["id"]}).json()["multi"] is False
    client.post("/api/activity/queue/tags", json={"id": andor["id"], "tags": ["séries tv"]})
    assert s.state["rutorrent"]["calls"][-1] == ("d.custom1.set", ["CCCC3333", "s%C3%A9ries%20tv"])
    andor = next(i for i in client.get("/api/activity/queue").json()["items"] if i["id"] == andor["id"])
    assert andor["tags"] == ["séries tv"]
    r = client.post("/api/activity/queue/tags", json={"id": andor["id"], "tags": ["a", "b"]})
    assert r.status_code == 400 and "un tag" in r.json()["detail"]
