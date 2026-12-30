"""SABnzbd et NZBGet (demande du 25 décembre 2026) : clients newsgroup, branchés comme les clients torrent, sur la
fausse pile (fake_stack.py). Radarr et Sonarr leur confient Dune (SABnzbd), Severance et Andor (NZBGet)."""
import pytest
from fastapi.testclient import TestClient

from app import arr, config, conns, deps, journal, main, nzbget, sabnzbd
from tests.fake_stack import KEY, Stack

KEYS = ["radarr_url", "radarr_key", "sonarr_url", "sonarr_key", "sabnzbd_url", "sabnzbd_key", "nzbget_url", "nzbget_user",
        "nzbget_password"]
DRONE = "0123456789abcdef0123456789abcdef"


@pytest.fixture()
def stack(monkeypatch):
    s = Stack()
    t = s.transport()
    # downloadId de Radarr et Sonarr : identifiant de SABnzbd, paramètre « drone » ou numéro de NZBGet
    s.state["radarr"]["queue"][0].update(downloadClient="SABnzbd", downloadId="SABnzbd_nzo_Ab12cd", protocol="usenet")
    s.state["sonarr"]["queue"][0].update(downloadClient="NZBGet", downloadId=DRONE, protocol="usenet")
    s.state["sonarr"]["queue"][1].update(downloadClient="NZBGet", downloadId="8", protocol="usenet")

    def make_arr(kind, cfg=None):
        i = conns.get(kind, cfg or config.load())
        return arr.Arr(i["kind"], i["url"], i["key"], transport=t, name=i["name"])

    def sab(cfg=None):
        cfg = cfg or config.load()
        return sabnzbd.SABnzbd(cfg["sabnzbd_url"], cfg["sabnzbd_key"], transport=t)

    def nzb(cfg=None):
        cfg = cfg or config.load()
        return nzbget.NZBGet(cfg["nzbget_url"], cfg["nzbget_user"], cfg["nzbget_password"], transport=t)

    monkeypatch.setattr(deps, "make_arr", make_arr)
    monkeypatch.setattr(deps, "make_sabnzbd", sab)
    monkeypatch.setattr(deps, "make_nzbget", nzb)
    with TestClient(main.app) as client:
        config.save({"radarr_url": "http://radarr:7878", "radarr_key": KEY, "sonarr_url": "http://sonarr:8989", "sonarr_key": KEY,
                     "sabnzbd_url": "http://sabnzbd:8080", "sabnzbd_key": "sabkey",
                     "nzbget_url": "http://nzbget:6789", "nzbget_user": "u", "nzbget_password": "p"})
        yield client, s
        config.forget(KEYS)


def test_file_avec_sabnzbd_et_nzbget(stack):
    client, s = stack
    d = client.get("/api/activity/queue").json()
    assert d["degraded"] == []
    assert d["clients"] == [{"id": "sabnzbd", "name": "SABnzbd", "dir": "/data/sab/complete", "free": int(750.5 * (1 << 30))},
                            {"id": "nzbget", "name": "NZBGet", "dir": "/data/nzb/dst", "free": 2 << 40}]
    by = {i["title"]: i for i in d["items"]}
    dune = by["Dune : Deuxième partie"]  # suivi par Radarr, téléchargé par SABnzbd (identifiant « SABnzbd_nzo_… »)
    assert (dune["state"], dune["client"], dune["rate"], dune["eta"]) == ("downloading", "sabnzbd", 43008 * 1024, 480)
    assert dune["progress"] == 0.72
    sev = by["Severance S02E05"]  # NZBGet, par le paramètre « drone »
    assert (sev["state"], sev["client"], sev["rate"], sev["eta"], sev["progress"]) == ("downloading", "nzbget", 12 << 20, 128, 0.5)
    andor = by["Andor S02E03"]  # NZBGet, par le numéro NZBID ; import bloqué : l'état de Sonarr l'emporte
    assert (andor["state"], andor["client"]) == ("blocked", "nzbget")
    old = by["Old Movie (2001)"]  # que personne ne suit
    assert (old["state"], old["by"], old["tracked"]) == ("paused", "SABnzbd", False)
    big = by["Big Show S01E01"]  # taille sur deux entiers de 32 bits
    assert (big["state"], big["size"]) == ("queued", 5 << 30)

    # Pause et reprise : l'identifiant tel que SABnzbd l'écrit, le NZBID pour NZBGet ; tout : les deux
    client.post("/api/activity/queue/pause", json={"id": dune["id"]})
    assert s.state["sabnzbd"]["calls"][-1] == {"mode": "queue", "name": "pause", "value": "SABnzbd_nzo_Ab12cd"}
    client.post("/api/activity/queue/pause", json={"id": sev["id"]})
    assert s.state["nzbget"]["calls"][-1] == ("editqueue", ["GroupPause", "", [7]])
    by = {i["title"]: i for i in client.get("/api/activity/queue").json()["items"]}
    assert by["Dune : Deuxième partie"]["state"] == by["Severance S02E05"]["state"] == "paused"
    client.post("/api/activity/queue/pause", json={"id": sev["id"], "resume": True})
    assert s.state["nzbget"]["calls"][-1] == ("editqueue", ["GroupResume", "", [7]])
    client.post("/api/activity/queue/pause", json={})
    assert s.state["sabnzbd"]["paused"] and s.state["nzbget"]["paused"]
    by = {i["title"]: i for i in client.get("/api/activity/queue").json()["items"]}
    assert by["Big Show S01E01"]["state"] == "paused"  # NZBGet en pause : sa file aussi
    client.post("/api/activity/queue/pause", json={"resume": True})
    assert not s.state["sabnzbd"]["paused"] and not s.state["nzbget"]["paused"]

    # Retrait d'un téléchargement seul, fichiers compris
    client.post("/api/activity/queue/remove", json={"id": old["id"]})
    assert s.state["sabnzbd"]["calls"][-1] == {"mode": "queue", "name": "delete", "value": "SABnzbd_nzo_Zz99", "del_files": "1"}
    client.post("/api/activity/queue/remove", json={"id": big["id"]})
    assert s.state["nzbget"]["calls"][-1] == ("editqueue", ["GroupFinalDelete", "", [9]])
    assert journal.feed(1)[0]["detail"]["by"] == "NZBGet"


def test_pas_de_partage_et_sante(stack):
    client, s = stack
    assert client.get("/api/activity/seed").json()["limits"] == []
    r = client.put("/api/activity/seed", json={"ratio": 1, "client": "sabnzbd"})
    assert r.status_code == 400 and r.json()["detail"] == "Pas de partage avec SABnzbd"
    h = client.get("/api/activity/health").json()
    assert {x["id"]: (x["ok"], x["version"]) for x in h["services"] if x["id"] in ("sabnzbd", "nzbget")} == {
        "sabnzbd": (True, "4.4.1"), "nzbget": (True, "24.5")}
    assert {d["path"] for d in h["disks"]} >= {"/data/sab/complete", "/data/nzb/dst"}


def test_connexions(stack):
    client, s = stack
    c = client.get("/api/connections").json()
    assert c["sabnzbd"] == {"set": True, "url": "http://sabnzbd:8080", "user": "", "last": None}
    assert c["nzbget"] == {"set": True, "url": "http://nzbget:6789", "user": "u", "last": None}
    assert "sabkey" not in str(c)
    st = client.get("/api/settings").json()
    assert st["sabnzbd_key_set"] and st["nzbget_password_set"] and "sabnzbd_key" not in st and "nzbget_password" not in st
    assert client.post("/api/settings/test?part=sabnzbd", json={}).json()["sabnzbd"] == {"ok": True, "detail": "SABnzbd 4.4.1"}
    assert client.post("/api/settings/test?part=nzbget", json={}).json()["nzbget"] == {"ok": True, "detail": "NZBGet 24.5"}
    t = client.post("/api/settings/test?part=sabnzbd", json={"sabnzbd_key": "faux"}).json()["sabnzbd"]
    assert t == {"ok": False, "detail": "clé refusée"}
    t = client.post("/api/settings/test?part=nzbget", json={"nzbget_password": "x"}).json()["nzbget"]
    assert t == {"ok": False, "detail": "Identifiant ou mot de passe de NZBGet refusé"}
    every = client.post("/api/settings/test", json={}).json()
    assert every["sabnzbd"]["ok"] and every["nzbget"]["ok"]
    client.post("/api/connections/sabnzbd/forget")
    assert not client.get("/api/connections").json()["sabnzbd"]["set"]
    assert config.load()["sabnzbd_key"] == ""


def test_tags_categorie(stack):
    """Retour du 30 décembre 2026 : la catégorie de NZBGet et de SABnzbd, en tag, un seul par téléchargement, avec le
    dossier final de chacune."""
    client, s = stack
    by = {i["title"]: i for i in client.get("/api/activity/queue").json()["items"]}
    sev, dune, andor = by["Severance S02E05"], by["Dune : Deuxième partie"], by["Andor S02E03"]
    assert (sev["tags"], dune["tags"], andor["tags"]) == (["tv"], ["movies"], [])
    assert not sev["movable"]  # pas de « Changer le chemin » en newsgroup
    d = client.get("/api/activity/queue/tags", params={"id": sev["id"]}).json()
    assert (d["client"], d["multi"], d["current"], d["none_dir"]) == ("NZBGet", False, ["tv"], "/data/nzb/dst")
    assert d["options"] == [{"name": "tv", "dir": "/data/nzb/dst/tv"}, {"name": "movies", "dir": "/data/films"}]
    assert client.post("/api/activity/queue/tags", json={"id": sev["id"], "tags": ["movies"]}).json()["tags"] == ["movies"]
    assert s.state["nzbget"]["calls"][-1] == ("editqueue", ["GroupApplyCategory", "movies", [7]])
    det = journal.feed(1)[0]["detail"]
    assert (det["by"], det["from"], det["to"]) == ("NZBGet", ["tv"], ["movies"])
    r = client.post("/api/activity/queue/tags", json={"id": sev["id"], "tags": ["tv", "movies"]})
    assert r.status_code == 400 and r.json()["detail"] == "NZBGet n'accepte qu'un tag par téléchargement"
    d = client.get("/api/activity/queue/tags", params={"id": dune["id"]}).json()
    assert d["options"] == [{"name": "movies", "dir": "/data/sab/complete/films"}, {"name": "tv", "dir": "/data/tv-done"}]
    client.post("/api/activity/queue/tags", json={"id": dune["id"], "tags": []})
    assert s.state["sabnzbd"]["calls"][-1] == {"mode": "change_cat", "value": "SABnzbd_nzo_Ab12cd", "value2": "*"}
    dune = next(i for i in client.get("/api/activity/queue").json()["items"] if i["id"] == dune["id"])
    assert dune["tags"] == []


def test_repli_par_nom_de_sortie(stack):
    """Retour du 30 décembre 2026 : un NZB que Sonarr suit sans l'identifiant attendu est rattaché par son nom."""
    client, s = stack
    s.state["sonarr"]["queue"][0].update(downloadId="ffffffffffffffffffffffffffffffff")
    s.state["nzbget"]["groups"][0]["NZBName"] = s.state["sonarr"]["queue"][0]["title"] + ".nzb"
    sev = next(i for i in client.get("/api/activity/queue").json()["items"] if i["title"] == "Severance S02E05")
    assert (sev["client"], sev["tags"]) == ("nzbget", ["tv"])
